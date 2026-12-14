import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchSpeechHealth, transcribeAudio } from '../lib/api';
import { useAppStore } from '../lib/store';

export type SpeechState = 'idle' | 'requesting' | 'recording' | 'transcribing';

interface Options {
  enabled?: boolean;
  language?: string;
  onEndOfSpeech?: () => void;
}

interface Capture {
  recorder: MediaRecorder;
  stream: MediaStream;
  chunks: Blob[];
  context?: AudioContext;
  timer?: number;
  heard: boolean;
}

function release(capture: Capture) {
  window.clearInterval(capture.timer);
  capture.stream.getTracks().forEach(track => track.stop());
  if (capture.context && capture.context.state !== 'closed') {
    void capture.context.close().catch(() => {});
  }
}

export function useSpeech({ enabled = true, language, onEndOfSpeech }: Options = {}) {
  const microphoneId = useAppStore(s => s.settings.microphoneId);
  const [state, setState] = useState<SpeechState>('idle');
  const [error, setError] = useState<string | null>(null);
  const [available, setAvailable] = useState(false);
  const capture = useRef<Capture | null>(null);
  const phase = useRef<SpeechState>('idle');
  const revision = useRef(0);
  const level = useRef(0);
  const finish = useRef(onEndOfSpeech);
  useEffect(() => { finish.current = onEndOfSpeech; }, [onEndOfSpeech]);
  const korean = language === 'ko';

  const changePhase = useCallback((value: SpeechState) => {
    phase.current = value;
    setState(value);
  }, []);

  useEffect(() => {
    if (!enabled) return;
    let active = true;
    const check = () => {
      void fetchSpeechHealth().then(result => {
        if (active) setAvailable(result.available);
      }).catch(() => { if (active) setAvailable(false); });
    };
    check();
    window.addEventListener('focus', check);
    const interval = window.setInterval(check, 30000);
    return () => {
      active = false;
      window.removeEventListener('focus', check);
      window.clearInterval(interval);
    };
  }, [enabled]);

  const discard = useCallback(() => {
    revision.current++;
    const current = capture.current;
    capture.current = null;
    if (current) {
      if (current.recorder.state !== 'inactive') current.recorder.stop();
      release(current);
    }
    phase.current = 'idle';
    level.current = 0;
  }, []);

  useEffect(() => {
    window.addEventListener('pagehide', discard);
    return () => { window.removeEventListener('pagehide', discard); discard(); };
  }, [discard]);

  const cancelRecording = useCallback(() => {
    discard();
    setError(null);
    setState('idle');
  }, [discard]);

  const startRecording = useCallback(async () => {
    if (phase.current !== 'idle') return;
    setError(null);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setError(korean ? '이 창에서는 마이크를 사용할 수 없어요. 데스크톱 앱에서 다시 시도하세요.' : 'Microphone recording is unavailable in this browser.');
      return;
    }
    const token = ++revision.current;
    changePhase('requesting');
    let stream: MediaStream | undefined;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true,
          ...(microphoneId && { deviceId: { exact: microphoneId } }) },
      });
      if (token !== revision.current) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      const preferred = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4']
        .find(type => MediaRecorder.isTypeSupported(type));
      const recorder = new MediaRecorder(stream, preferred ? { mimeType: preferred } : undefined);
      const session: Capture = { recorder, stream, chunks: [], heard: false };
      capture.current = session;
      recorder.ondataavailable = event => {
        if (event.data.size) session.chunks.push(event.data);
      };
      recorder.onerror = () => {
        if (capture.current !== session) return;
        discard();
        setState('idle');
        setError(korean ? '마이크 연결이 끊겼어요. 연결을 확인하고 다시 시도하세요.' : 'The recording device disconnected.');
      };
      recorder.start(200);
      changePhase('recording');
      if (!finish.current) return;

      // Stop after the user has spoken and paused. The mic never opens on page load.
      const started = performance.now();
      let lastVoice = started;
      let voicedFrames = 0;
      let analyser: AnalyserNode | undefined;
      const samples = new Float32Array(1024);
      try {
        session.context = new AudioContext();
        analyser = session.context.createAnalyser();
        analyser.fftSize = samples.length;
        session.context.createMediaStreamSource(stream).connect(analyser);
        void session.context.resume().catch(() => {});
      } catch { /* Manual stop and the maximum recording length still work. */ }
      const meter = analyser;
      session.timer = window.setInterval(() => {
        const now = performance.now();
        if (meter && session.context?.state === 'running') {
          meter.getFloatTimeDomainData(samples);
          let squares = 0;
          for (const sample of samples) squares += sample * sample;
          const rms = Math.sqrt(squares / samples.length);
          level.current = Math.min(1, rms * 7.5);
          if (rms > 0.013) {
            lastVoice = now;
            voicedFrames++;
            if (voicedFrames >= 3) session.heard = true;
          }
          if ((!session.heard && now - started >= 8000) ||
              (session.heard && now - lastVoice >= 1350)) {
            window.clearInterval(session.timer);
            finish.current?.();
            return;
          }
        }
        if (now - started >= 30000) {
          window.clearInterval(session.timer);
          finish.current?.();
        }
      }, 60);
    } catch (err) {
      stream?.getTracks().forEach(track => track.stop());
      if (token !== revision.current) return;
      discard();
      setState('idle');
      const name = err instanceof DOMException ? err.name : '';
      const message = name === 'NotAllowedError'
        ? (korean ? '마이크 사용 권한이 필요해요. 이 앱의 마이크 접근을 허용한 뒤 다시 눌러 주세요.' : 'Allow microphone access and try again.')
        : (korean ? '마이크를 열 수 없어요. 콘솔 설정에서 입력 마이크를 확인해 주세요.' : 'Could not open the input device. Check your microphone.');
      setError(message);
    }
  }, [changePhase, discard, korean, microphoneId]);

  const stopRecording = useCallback(async (): Promise<string> => {
    const session = capture.current;
    if (!session || phase.current !== 'recording') return '';
    const token = revision.current;
    changePhase('transcribing');
    window.clearInterval(session.timer);
    const silent = !!finish.current && session.context?.state === 'running' && !session.heard;
    try {
      await new Promise<void>((resolve, reject) => {
        session.recorder.onstop = () => resolve();
        session.recorder.onerror = () => reject(new Error(korean ? '녹음을 읽을 수 없어요.' : 'Recording failed.'));
        if (session.recorder.state === 'inactive') resolve();
        else session.recorder.stop();
      });
      release(session);
      level.current = 0;
      if (token !== revision.current) return '';
      if (silent || !session.chunks.length) {
        setError(korean ? '목소리가 안 들렸어요. 마이크를 누르고 다시 말씀해 주실래요?' : 'No speech detected.');
        return '';
      }
      const mime = session.recorder.mimeType || 'audio/webm';
      const ext = mime.includes('mp4') ? 'm4a' : mime.includes('ogg') ? 'ogg' : 'webm';
      const blob = new Blob(session.chunks, { type: mime });
      const result = await transcribeAudio(blob, 'recording.' + ext, language);
      if (token !== revision.current) return '';
      const text = result.text.trim();
      if (!text) {
        setError(korean ? '잘 못 들었어요. 한 번만 더 말씀해 주실래요?' : 'No words were recognized. Please try speaking again.');
      }
      return text;
    } catch (err) {
      if (token !== revision.current) return '';
      const message = err instanceof Error ? err.message : String(err);
      setError(korean ? '음성 인식에 실패했어요. ' + message : message);
      throw err;
    } finally {
      release(session);
      if (token === revision.current) {
        capture.current = null;
        level.current = 0;
        changePhase('idle');
      }
    }
  }, [changePhase, korean, language]);

  return {
    state, error, available, startRecording, stopRecording, cancelRecording, level,
    isRecording: state === 'recording', isTranscribing: state === 'transcribing',
  };
}
