import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { checkWakeBackend, isTauri, transcribeWakeClip } from '../lib/api';
import { useAppStore } from '../lib/store';
import { matchWakeWord, pcmWave, stripWakeAcknowledgement } from '../lib/wake-word';

type Phase = 'off' | 'starting' | 'watching' | 'armed' | 'paused' | 'unavailable';
type Signal = { type: 'clip'; samples: Int16Array } | { type: 'level'; value: number }
  | { type: 'heartbeat'; signal: boolean } | { type: 'start' | 'end' };
interface Options {
  active: boolean;
  paused: boolean;
  onAddressed: () => void;
  onWake: () => boolean;
  onQuestion: (text: string) => Promise<void>;
  acceptFollowUp?: (text: string) => boolean;
}

export function useWakeWord({ active, paused, onAddressed, onWake, onQuestion, acceptFollowUp }: Options) {
  const word = useAppStore(s => s.settings.wakeWord);
  const microphoneId = useAppStore(s => s.settings.microphoneId);
  const preference = useAppStore(s => s.settings.wakeWordEnabled);
  const update = useAppStore(s => s.updateSettings);
  const [granted, setGranted] = useState(false);
  const [phase, setPhase] = useState<Phase>('off');
  const [activity, setActivity] = useState<'idle' | 'silent' | 'hearing' | 'checking'>('idle');
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const level = useRef(0);
  const followUp = !!acceptFollowUp;
  const callbacks = useRef({ onAddressed, onWake, onQuestion, acceptFollowUp });
  useLayoutEffect(() => {
    callbacks.current = { onAddressed, onWake, onQuestion, acceptFollowUp };
  }, [onAddressed, onWake, onQuestion, acceptFollowUp]);

  // With no saved preference, only an already-authorized desktop microphone starts on launch.
  useEffect(() => {
    if (preference !== null || !isTauri() || !navigator.permissions) return;
    let active = true;
    let permission: PermissionStatus | undefined;
    const changed = () => { if (active) setGranted(permission?.state === 'granted'); };
    void navigator.permissions.query({ name: 'microphone' as PermissionName }).then(result => {
      if (!active) return;
      permission = result;
      changed();
      result.addEventListener('change', changed);
    }).catch(() => {});
    return () => { active = false; permission?.removeEventListener('change', changed); };
  }, [preference]);
  const enabled = preference ?? granted;
  const cancel = useCallback(() => setRevision(value => value + 1), []);

  useEffect(() => {
    if (!active || (!enabled && !followUp) || paused) {
      setPhase(enabled ? 'paused' : 'off');
      return;
    }
    setPhase('starting');
    setActivity('idle');
    setError('');
    const controller = new AbortController();
    const { signal } = controller;
    let stream: MediaStream | undefined;
    let context: AudioContext | undefined;
    let node: AudioWorkletNode | undefined;
    let deadline = 0;
    let timer: number | undefined;
    let startTimer: number | undefined;
    let retryTimer: number | undefined;
    let captureTimer: number | undefined;
    let silentSeconds = 0;
    let hearing = false;
    let heardAt = 0;
    let decoding = false;
    let delivering = false;
    let acknowledging = false;
    const queue: { audio: Blob; started: number }[] = [];

    function stopCapture() {
      if (signal.aborted) return;
      controller.abort();
      window.clearTimeout(timer);
      window.clearTimeout(startTimer);
      window.clearTimeout(captureTimer);
      if (node) {
        node.port.onmessage = null;
        node.port.close();
        node.disconnect();
      }
      stream?.getTracks().forEach(track => track.stop());
      if (context && context.state !== 'closed') void context.close().catch(() => {});
      queue.length = 0;
      level.current = 0;
    }
    function dispose() {
      window.clearTimeout(retryTimer);
      stopCapture();
    }
    function failed(err: unknown) {
      if (signal.aborted) return;
      stopCapture();
      const code = err instanceof DOMException ? err.name : '';
      setPhase('unavailable');
      setError(code === 'NotAllowedError' ? '마이크 사용을 허용한 뒤 호출어를 켜 주세요.'
        : code === 'NotFoundError' || code === 'OverconstrainedError' ? '콘솔 설정에서 입력 마이크를 확인해 주세요. 연결되면 자동으로 다시 시작합니다.'
        : err instanceof Error && /[가-힣]/.test(err.message) ? err.message
        : '마이크 또는 로컬 서버 연결을 기다리고 있어요.');
      if (code !== 'NotAllowedError' && code !== 'SecurityError') {
        retryTimer = window.setTimeout(cancel, 5000);
      }
    }
    // A live media track can stop delivering audio frames after a device change
    // or sleep. Silence still produces heartbeats and must not reopen the mic.
    function expectFrames() {
      window.clearTimeout(captureTimer);
      captureTimer = window.setTimeout(() => failed(new Error('마이크 입력이 멈춰 다시 연결하고 있어요.')), 8000);
    }
    function disarm() {
      window.clearTimeout(timer);
      deadline = 0;
      acknowledging = false;
      node?.port.postMessage({ waitingForName: enabled && !followUp });
      setPhase('watching');
    }
    function expire() {
      if (signal.aborted) return;
      if (hearing || decoding || queue.length) timer = window.setTimeout(expire, 250);
      else disarm();
    }
    async function decode() {
      if (decoding) return;
      decoding = true;
      setActivity('checking');
      try {
        while (!signal.aborted && queue.length) {
          const clip = queue.shift()!;
          if (deadline && clip.started > deadline) disarm();
          const text = await transcribeWakeClip(clip.audio, deadline || followUp ? '' : word, signal);
          if (!text || signal.aborted) continue;
          const heard = deadline && acknowledging ? stripWakeAcknowledgement(text) : text;
          if (!heard) continue;
          const addressed = matchWakeWord(heard, word, true);
          const reply = callbacks.current.acceptFollowUp?.(addressed ?? heard);
          if (!reply && (!enabled || (addressed === null && !deadline))) continue;
          if (!deadline && addressed !== null && enabled) callbacks.current.onAddressed();
          if (addressed === '') {
            window.clearTimeout(timer);
            deadline = performance.now() + 9000;
            node?.port.postMessage({ waitingForName: false });
            setPhase('armed');
            // An immediately following phrase can already be in the recognition queue.
            acknowledging = !hearing && !queue.length && callbacks.current.onWake();
            timer = window.setTimeout(expire, 9000);
            continue;
          }
          disarm();
          delivering = true;
          queue.length = 0;
          await callbacks.current.onQuestion(addressed ?? heard);
          delivering = false;
        }
      } catch (err) { failed(err); }
      finally {
        decoding = false;
        if (!signal.aborted) setActivity(hearing ? 'hearing' : 'idle');
      }
    }

    async function open() {
      await checkWakeBackend(signal);
      if (signal.aborted) return;
      if (!navigator.mediaDevices?.getUserMedia || typeof AudioWorkletNode === 'undefined') {
        throw new Error('이 창에서는 호출어 마이크를 사용할 수 없어요.');
      }
      const media = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true,
          ...(microphoneId && { deviceId: { exact: microphoneId } }) },
      });
      if (signal.aborted) { media.getTracks().forEach(track => track.stop()); return; }
      stream = media;
      media.getAudioTracks().forEach(track => track.addEventListener('ended',
        () => failed(new Error('마이크 연결이 끊겼어요. 연결되면 잠시 뒤 다시 시도합니다.')), { signal }));
      const audio = new AudioContext({ sampleRate: 16000 });
      context = audio;
      // A WebView with suspended autoplay may need one user gesture after a cold launch.
      if (audio.state !== 'running') {
        startTimer = window.setTimeout(() => failed(new Error('호출어 켜기를 눌러 마이크를 시작해 주세요.')), 2500);
        await audio.resume();
        window.clearTimeout(startTimer);
      }
      await audio.audioWorklet.addModule(import.meta.env.BASE_URL + 'audio/wake-capture.js');
      if (signal.aborted) return;
      node = new AudioWorkletNode(audio, 'jarvis-wake-capture', {
        processorOptions: { waitingForName: enabled && !followUp },
      });
      node.onprocessorerror = () => failed(new Error('호출어 마이크를 다시 켜 주세요.'));
      node.port.onmessage = ({ data }: MessageEvent<Signal>) => {
        if (signal.aborted) return;
        if (data.type === 'heartbeat') {
          expectFrames();
          silentSeconds = data.signal ? 0 : silentSeconds + 1;
          if (!decoding && !hearing) setActivity(silentSeconds >= 10 ? 'silent' : 'idle');
          return;
        }
        if (delivering) return;
        if (data.type === 'start') {
          hearing = true;
          heardAt = performance.now();
          setActivity('hearing');
        }
        if (data.type === 'end') {
          hearing = false;
          level.current = 0;
          setActivity(decoding ? 'checking' : 'idle');
        }
        if (data.type === 'level') level.current = data.value;
        if (data.type === 'clip') {
          // Bound latency when recognition is slower than speech.
          if (queue.length >= 3) queue.shift();
          queue.push({ audio: pcmWave(data.samples, audio.sampleRate), started: heardAt });
          void decode();
        }
      };
      audio.createMediaStreamSource(media).connect(node);
      node.connect(audio.destination); // The processor's output is silence.
      expectFrames();
      setPhase('watching');
    }
    void open().catch(failed);
    window.addEventListener('pagehide', dispose);
    return () => { window.removeEventListener('pagehide', dispose); dispose(); };
  }, [active, cancel, enabled, followUp, microphoneId, paused, revision, word]);

  return {
    enabled, phase, activity, word, error, level,
    toggle: () => {
      setError('');
      update(enabled ? { wakeWordEnabled: false, backgroundWakeEnabled: false } : { wakeWordEnabled: true });
    },
    cancel,
  };
}
