import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('./api', () => ({
  synthesizeSpeech: vi.fn(),
  fetchTtsHealth: vi.fn(),
}));

import { synthesizeSpeech, fetchTtsHealth } from './api';
import { useAudioSettings } from './audio-settings';
import { useTtsStore, __resetTtsForTests, isLocalKoreanVoice, shouldAutoplayFinishedReply } from './tts';

const synth = vi.mocked(synthesizeSpeech);
const health = vi.mocked(fetchTtsHealth);

/** Minimal HTMLAudioElement stand-in; jsdom cannot decode or play real audio. */
class FakeAudio {
  static instances: FakeAudio[] = [];
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  src: string;
  paused = false;
  playCalls = 0;
  volume = 1;

  constructor(src: string) {
    this.src = src;
    FakeAudio.instances.push(this);
  }

  play(): Promise<void> {
    this.playCalls += 1;
    return Promise.resolve();
  }

  pause(): void {
    this.paused = true;
  }
}

const created: string[] = [];
const revoked: string[] = [];
let urlCounter = 0;

beforeEach(() => {
  vi.stubGlobal('Audio', FakeAudio as unknown as typeof Audio);
  vi.stubGlobal('URL', {
    createObjectURL: () => {
      const url = `blob:fake/${++urlCounter}`;
      created.push(url);
      return url;
    },
    revokeObjectURL: (url: string) => {
      revoked.push(url);
    },
  });

  synth.mockReset();
  health.mockReset();

  // Reset the store first: it tears down whatever the previous test left
  // playing, and that teardown revokes a URL. Clearing the ledgers afterwards
  // keeps that bookkeeping out of this test's assertions.
  __resetTtsForTests();
  useAudioSettings.setState({ ttsVolume: 100, mediaVolume: 100 });
  FakeAudio.instances = [];
  created.length = 0;
  revoked.length = 0;
  urlCounter = 0;
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('shared voice output', () => {
  it('recognizes the installed Sohee speaker without treating cloud speech as local', () => {
    const voice = { available: true, backend: 'qwen3_tts', voice_id: 'Sohee' };
    expect(isLocalKoreanVoice(voice)).toBe(true);
    expect(isLocalKoreanVoice({ ...voice, available: false })).toBe(false);
    expect(isLocalKoreanVoice({ ...voice, backend: 'elevenlabs' })).toBe(false);
    expect(isLocalKoreanVoice({ ...voice, voice_id: 'Vivian' })).toBe(false);
    expect(isLocalKoreanVoice({ available: true, backend: 'windows_sapi', voice_id: 'TTS_MS_KO-KR_HEAMI_11.0' })).toBe(true);
  });

  it('prepares just one Sohee chunk ahead, plays in order and cancels queued audio', async () => {
    health.mockResolvedValue({ available: true, backend: 'qwen3_tts', voice_id: 'Sohee' });
    await useTtsStore.getState().ensureHealth();
    const sentence = '안녕하세요. 오늘은 차분하게 한 문장씩 읽어 드릴게요.';
    const text = Array(12).fill(sentence).join(' ');
    synth.mockResolvedValue(new Blob(['sohee']));
    await useTtsStore.getState().speak('a', text);
    expect(synth).toHaveBeenCalledTimes(2);
    expect(synth.mock.calls[0][0].length).toBeLessThanOrEqual(96);
    expect(FakeAudio.instances).toHaveLength(1);
    FakeAudio.instances[0].onended?.();
    await Promise.resolve();
    await Promise.resolve();
    expect(synth).toHaveBeenCalledTimes(3);
    expect(FakeAudio.instances).toHaveLength(2);
    const lateEnd = FakeAudio.instances[1].onended;
    useTtsStore.getState().stop();
    expect(synth.mock.calls[2][1]?.signal?.aborted).toBe(true);
    lateEnd?.();
    expect(FakeAudio.instances).toHaveLength(2);
  });

  it('plays one utterance and reports which message owns it', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Hallo');

    expect(FakeAudio.instances).toHaveLength(1);
    expect(FakeAudio.instances[0].playCalls).toBe(1);
    expect(useTtsStore.getState().state).toBe('speaking');
    expect(useTtsStore.getState().speakingId).toBe('m1');
  });

  it('uses the TTS volume before and during playback independently of media volume', async () => {
    synth.mockResolvedValue(new Blob(['wav']));
    const { setVolume } = useAudioSettings.getState();
    setVolume('ttsVolume', 40);
    await useTtsStore.getState().speak('m1', '안녕하세요.');
    const element = FakeAudio.instances[0];
    expect(element.volume).toBe(0.4);

    setVolume('mediaVolume', 20);
    expect(element.volume).toBe(0.4);
    setVolume('ttsVolume', 0);
    expect(element.volume).toBe(0);
    setVolume('ttsVolume', 65);
    expect(element.volume).toBe(0.65);
    expect(element.playCalls).toBe(1);
  });

  it('shows the local voice when the cloud account requires payment', async () => {
    synth.mockResolvedValue(new Blob(['wav']));
    health.mockResolvedValueOnce({ available: true, backend: 'elevenlabs' });
    await useTtsStore.getState().ensureHealth();
    health.mockResolvedValueOnce({
      available: true, backend: 'windows_sapi', fallback_reason: 'payment_required',
    });
    await useTtsStore.getState().speak('m1', '안녕하세요.');
    expect(useTtsStore.getState().health?.fallback_reason).toBe('payment_required');
    expect(useTtsStore.getState().state).toBe('speaking');
  });

  it('starting a second message stops the first instead of overlapping it', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Erste');
    const first = FakeAudio.instances[0];

    await useTtsStore.getState().speak('m2', 'Zweite');

    expect(first.paused).toBe(true);
    expect(useTtsStore.getState().speakingId).toBe('m2');
    expect(revoked).toContain(created[0]);
  });

  it('aborts a synthesis that is superseded before it resolves', async () => {
    const pending = deferred<Blob>();
    synth.mockReturnValueOnce(pending.promise);
    synth.mockResolvedValueOnce(new Blob(['wav']));

    const firstCall = useTtsStore.getState().speak('m1', 'Erste');
    const signal = synth.mock.calls[0][1]?.signal as AbortSignal;
    expect(signal.aborted).toBe(false);

    await useTtsStore.getState().speak('m2', 'Zweite');
    expect(signal.aborted).toBe(true);

    // The stale response must not start playback or leak its blob URL.
    pending.resolve(new Blob(['stale']));
    await firstCall;

    expect(FakeAudio.instances).toHaveLength(1);
    expect(useTtsStore.getState().speakingId).toBe('m2');
  });

  it('stop() halts playback and revokes the blob URL', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Hallo');
    useTtsStore.getState().stop();

    expect(FakeAudio.instances[0].paused).toBe(true);
    expect(revoked).toEqual(created);
    expect(useTtsStore.getState().state).toBe('idle');
    expect(useTtsStore.getState().speakingId).toBeNull();
  });

  it('finishing playback leaves no error behind', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Hallo');
    const el = FakeAudio.instances[0];

    el.onended?.();
    // Clearing src fires a media error; the handler must already be detached.
    el.onerror?.();

    expect(useTtsStore.getState().error).toBeNull();
    expect(useTtsStore.getState().state).toBe('idle');
    expect(revoked).toEqual(created);
  });

  it('surfaces a synthesis failure', async () => {
    synth.mockRejectedValue(new Error('No text-to-speech backend available'));

    await useTtsStore.getState().speak('m1', 'Hallo');

    expect(useTtsStore.getState().error).toBe('No text-to-speech backend available');
    expect(useTtsStore.getState().errorId).toBe('m1');
    expect(useTtsStore.getState().state).toBe('idle');
  });

  it('ignores empty text', async () => {
    await useTtsStore.getState().speak('m1', '   ');
    expect(synth).not.toHaveBeenCalled();
  });

  it('reads a Korean reply longer than the API limit in order and cancels the remaining parts', async () => {
    const line = '긴 답변도 끝까지 읽습니다.';
    const text = Array(420).fill(line).join(' ');
    synth.mockResolvedValue(new Blob(['wav']));
    await useTtsStore.getState().speak('long', text);
    let index = 0;
    while (useTtsStore.getState().speakingId === 'long') {
      FakeAudio.instances[index++].onended?.();
      await Promise.resolve();
      await Promise.resolve();
    }
    const spoken = synth.mock.calls.map(([part]) => part);
    expect(spoken.length).toBeGreaterThan(1);
    expect(spoken.every(part => part.length <= 5000)).toBe(true);
    expect(spoken.join(' ')).toBe(text);
    await useTtsStore.getState().speak('again', text);
    const lateEnd = FakeAudio.instances[FakeAudio.instances.length - 1].onended;
    useTtsStore.getState().stop();
    lateEnd?.();
    expect(synth).toHaveBeenCalledTimes(spoken.length + 1);
  });

  it('probes the backend once no matter how many callers ask', () => {
    health.mockResolvedValue({ available: true });

    useTtsStore.getState().ensureHealth();
    useTtsStore.getState().ensureHealth();
    useTtsStore.getState().ensureHealth();

    expect(health).toHaveBeenCalledTimes(1);
  });

  it('shares a pending health probe so autoplay can wait for model loading', async () => {
    const pending = deferred<{ available: boolean }>();
    health.mockReturnValue(pending.promise);

    const first = useTtsStore.getState().ensureHealth();
    const second = useTtsStore.getState().ensureHealth();
    expect(second).toBe(first);
    expect(health).toHaveBeenCalledTimes(1);

    pending.resolve({ available: true });
    await first;
    expect(useTtsStore.getState().available).toBe(true);
  });

  it('retries health after an unavailable response', async () => {
    health.mockResolvedValueOnce({ available: false });
    health.mockResolvedValueOnce({ available: true });

    await useTtsStore.getState().ensureHealth();
    expect(useTtsStore.getState().available).toBe(false);
    await useTtsStore.getState().ensureHealth();

    expect(health).toHaveBeenCalledTimes(2);
    expect(useTtsStore.getState().available).toBe(true);
  });

  it('retains the new voice when a pre-save health probe finishes later', async () => {
    const initial = deferred<{ available: boolean; backend: string }>();
    health.mockReturnValueOnce(initial.promise);
    const oldProbe = useTtsStore.getState().ensureHealth();
    health.mockResolvedValueOnce({ available: true, backend: 'elevenlabs' });
    await useTtsStore.getState().ensureHealth(true);
    initial.resolve({ available: true, backend: 'windows_sapi' });
    await oldProbe;
    expect(useTtsStore.getState().health?.backend).toBe('elevenlabs');
  });

  it('retries health after a network error', async () => {
    health.mockRejectedValueOnce(new Error('offline'));
    health.mockResolvedValueOnce({ available: true });

    await useTtsStore.getState().ensureHealth();
    expect(useTtsStore.getState().available).toBe(false);
    await useTtsStore.getState().ensureHealth();

    expect(health).toHaveBeenCalledTimes(2);
    expect(useTtsStore.getState().available).toBe(true);
  });
});

describe('autoplay gating', () => {
  it('stays silent when a finished conversation is merely restored', () => {
    expect(
      shouldAutoplayFinishedReply(null, 'chat-1', false, { role: 'assistant', id: 'old' }, null),
    ).toBe(false);
  });

  it('speaks when a stream finishes', () => {
    expect(
      shouldAutoplayFinishedReply('chat-1', 'chat-1', false, { role: 'assistant', id: 'fresh' }, null),
    ).toBe(true);
  });

  it('stays silent while the reply is still streaming', () => {
    expect(
      shouldAutoplayFinishedReply('chat-1', 'chat-1', true, { role: 'assistant', id: 'fresh' }, null),
    ).toBe(false);
  });

  it('never repeats a message it already spoke', () => {
    expect(
      shouldAutoplayFinishedReply('chat-1', 'chat-1', false, { role: 'assistant', id: 'fresh' }, 'fresh'),
    ).toBe(false);
  });

  it('ignores a trailing user message', () => {
    expect(
      shouldAutoplayFinishedReply('chat-1', 'chat-1', false, { role: 'user', id: 'u1' }, null),
    ).toBe(false);
  });

  it('does not speak an old reply when the user switches conversations mid-stream', () => {
    expect(
      shouldAutoplayFinishedReply('chat-1', 'chat-2', true, { role: 'assistant', id: 'old' }, null),
    ).toBe(false);
  });
});
