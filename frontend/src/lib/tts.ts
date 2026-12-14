import { create } from 'zustand';
import { synthesizeSpeech, fetchTtsHealth, type TtsHealth } from './api';
import { useAudioSettings } from './audio-settings';
import { speechChunks, toSpeakableText } from './message-text';

export type TtsState = 'idle' | 'loading' | 'speaking';

/**
 * Voice output is a single shared resource: one utterance at a time, for the
 * whole app. The state lives in one store rather than per component, because a
 * per-component hook would give every message its own audio element -- two
 * replies would then talk over each other, and autoplay would make that the
 * normal case rather than the exception.
 */
interface TtsStore {
  state: TtsState;
  /** id of the message currently loading or speaking, if any. */
  speakingId: string | null;
  error: string | null;
  /** Message whose read-aloud attempt failed, if any. */
  errorId: string | null;
  /** null until the health probe has answered. */
  available: boolean | null;
  health: TtsHealth | null;
  /** Last message spoken by autoplay, so a re-render never repeats it. */
  autoSpokenId: string | null;
  speak: (id: string, text: string) => Promise<void>;
  stop: () => void;
  ensureHealth: (refresh?: boolean) => Promise<void>;
  markAutoSpoken: (id: string) => void;
}

// Playback handles are not render state -- keeping them out of the store avoids
// re-rendering every subscriber when an audio element is swapped.
let audio: HTMLAudioElement | null = null;
let objectUrl: string | null = null;
let controller: AbortController | null = null;
let token = 0;
let healthProbe: Promise<void> | null = null;

useAudioSettings.subscribe(({ ttsVolume }, previous) => {
  if (audio && ttsVolume !== previous.ttsVolume) audio.volume = ttsVolume / 100;
});

/** Only a stream ending in the active conversation may trigger autoplay. */
export function shouldAutoplayFinishedReply(
  previousStreamingConversationId: string | null,
  activeId: string | null,
  streamIsActive: boolean,
  lastMessage: { id: string; role: string } | undefined,
  autoSpokenId: string | null,
): boolean {
  return previousStreamingConversationId !== null
    && previousStreamingConversationId === activeId
    && !streamIsActive
    && lastMessage !== undefined
    && lastMessage.role === 'assistant'
    && lastMessage.id !== autoSpokenId;
}

function teardown(): void {
  if (audio) {
    // Detach first: clearing src re-runs the media load algorithm, which fails
    // on an empty source and dispatches an `error` event. With the handler
    // still attached that surfaces as a bogus "Playback failed" after every
    // successful utterance.
    audio.onended = null;
    audio.onerror = null;
    audio.pause();
    audio.src = '';
    audio = null;
  }
  if (objectUrl) {
    URL.revokeObjectURL(objectUrl);
    objectUrl = null;
  }
  if (controller) {
    controller.abort();
    controller = null;
  }
}

export const useTtsStore = create<TtsStore>((set, get) => ({
  state: 'idle',
  speakingId: null,
  error: null,
  errorId: null,
  available: null,
  health: null,
  autoSpokenId: null,

  ensureHealth: (refresh = false) => {
    if (healthProbe && !refresh) return healthProbe;
    const probe = fetchTtsHealth()
      .then((health) => {
        if (healthProbe !== probe) return;
        set({ available: health.available, health });
        if (!health.available) healthProbe = null;
      })
      .catch(() => {
        if (healthProbe !== probe) return;
        set({ available: false, health: null });
        healthProbe = null;
      });
    healthProbe = probe;
    return probe;
  },

  markAutoSpoken: (id: string) => set({ autoSpokenId: id }),

  speak: async (id: string, text: string) => {
    const trimmed = toSpeakableText(text);
    if (!trimmed) return;
    // The API accepts up to 5,000 characters. Split long answers at a word boundary
    // where possible, and fetch the next part only while this reply is still active.
    const parts = speechChunks(trimmed, 1800);

    // Bump before teardown so a synthesis still in flight is both aborted and
    // fenced off by the token, even if the abort loses the race.
    token += 1;
    const mine = token;
    teardown();
    set({ state: 'loading', speakingId: id, error: null, errorId: null });

    async function playPart(index: number) {
      const ac = new AbortController();
      controller = ac;
      try {
        const blob = await synthesizeSpeech(parts[index].trim(), { signal: ac.signal });
        if (mine !== token) return;
        if (get().health?.backend === 'elevenlabs') void get().ensureHealth(true);
        objectUrl = URL.createObjectURL(blob);
        const el = new Audio(objectUrl);
        audio = el;
        el.volume = useAudioSettings.getState().ttsVolume / 100;
        el.onended = () => {
          if (mine !== token) return;
          teardown();
          if (index + 1 < parts.length) {
            set({ state: 'loading' });
            void playPart(index + 1);
          } else {
            set({ state: 'idle', speakingId: null });
          }
        };
        el.onerror = () => {
          if (mine !== token) return;
          teardown();
          set({ state: 'idle', speakingId: null, error: 'Playback failed', errorId: id });
        };
        await el.play();
        if (mine === token && audio === el) set({ state: 'speaking', speakingId: id });
      } catch (err) {
        if (mine !== token) return;
        if (err instanceof DOMException && err.name === 'AbortError') return;
        teardown();
        set({
          state: 'idle', speakingId: null, errorId: id,
          error: err instanceof Error ? err.message : 'Speech synthesis failed',
        });
      }
    }
    await playPart(0);
  },

  stop: () => {
    token += 1;
    teardown();
    set({ state: 'idle', speakingId: null, error: null, errorId: null });
  },
}));

/** Test seam: reset module-level playback handles between cases. */
export function __resetTtsForTests(): void {
  teardown();
  token = 0;
  healthProbe = null;
  useTtsStore.setState({
    state: 'idle',
    speakingId: null,
    error: null,
    errorId: null,
    available: null,
    health: null,
    autoSpokenId: null,
  });
}
