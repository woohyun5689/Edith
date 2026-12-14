import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { PalmHold } from '../lib/palm-hold';
import type { createPalmRecognizer } from '../lib/palm-recognizer';

type Recognizer = Awaited<ReturnType<typeof createPalmRecognizer>>;

export function usePalmWake(canStart: boolean, onWake: () => void) {
  const [enabled, setEnabled] = useState(false);
  const [hint, setHint] = useState('');
  const [error, setError] = useState('');
  const video = useRef<HTMLVideoElement>(null);
  const overlay = useRef<HTMLCanvasElement>(null);
  const action = useRef({ canStart, onWake });
  useLayoutEffect(() => { action.current = { canStart, onWake }; }, [canStart, onWake]);

  useEffect(() => {
    const feed = video.current;
    const canvas = overlay.current;
    if (!enabled || !feed || !canvas) return;
    let disposed = false;
    let camera: MediaStream | undefined;
    let recognizer: Recognizer | undefined;
    let timer: number | undefined;
    let lastVideoTime = -1;
    const hold = new PalmHold();

    function fail(message: string) {
      if (disposed) return;
      setError(message);
      setEnabled(false);
    }
    const disconnect = () => fail('웹캠 연결이 끊겼어요. 다시 연결한 뒤 손바닥 호출을 켜 주세요.');
    const leave = () => setEnabled(false);
    const visibility = () => { if (document.hidden) leave(); };
    document.addEventListener('visibilitychange', visibility);
    window.addEventListener('pagehide', leave);

    function sample() {
      if (disposed || !recognizer || !feed) return;
      if (feed.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA && feed.currentTime !== lastVideoTime) {
        lastVideoTime = feed.currentTime;
        try {
          const now = performance.now();
          const open = recognizer.detect(feed, now);
          const modalOpen = !!document.querySelector('dialog[open], [aria-modal="true"]:not([hidden])');
          const state = hold.observe(open, now, action.current.canStart && !document.hidden && !modalOpen);
          if (state === 'trigger') action.current.onWake();
          setHint(state === 'waiting' ? '손바닥을 0.7초 펴 주세요'
            : state === 'holding' ? '그대로 잠깐 유지하세요' : '다시 부르려면 손을 내려 주세요');
        } catch {
          fail('손 추적이 중단됐어요. 손바닥 호출을 다시 켜 주세요.');
          return;
        }
      }
      timer = window.setTimeout(sample, 100);
    }

    async function start(feed: HTMLVideoElement, canvas: HTMLCanvasElement) {
      if (!navigator.mediaDevices?.getUserMedia) {
        fail('이 이디스 창에서 웹캠을 열 수 없어요. Windows의 카메라 연결과 권한을 확인해 주세요.');
        return;
      }
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: false,
          video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 15 } },
        });
      } catch (reason) {
        const denied = reason instanceof DOMException && reason.name === 'NotAllowedError';
        fail(denied ? '카메라 사용을 허용한 뒤 손바닥 호출을 다시 켜 주세요.'
          : '웹캠을 열 수 없어요. 장치 연결과 다른 앱의 카메라 사용을 확인해 주세요.');
        return;
      }
      if (disposed) { stream.getTracks().forEach(track => track.stop()); return; }
      camera = stream;
      stream.getVideoTracks()[0]?.addEventListener('ended', disconnect);
      feed.srcObject = stream;
      try {
        await feed.play();
        if (disposed) return;
        setHint('손 인식 모델을 여는 중');
        const { createPalmRecognizer } = await import('../lib/palm-recognizer');
        if (disposed) return;
        const loaded = await createPalmRecognizer(canvas);
        if (disposed) { loaded.close(); return; }
        recognizer = loaded;
        sample();
      } catch {
        fail('손 인식 모델을 시작할 수 없어요. 창을 새로 고친 뒤 다시 켜 주세요.');
      }
    }
    void start(feed, canvas);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', visibility);
      window.removeEventListener('pagehide', leave);
      camera?.getVideoTracks()[0]?.removeEventListener('ended', disconnect);
      camera?.getTracks().forEach(track => track.stop());
      feed.srcObject = null;
      recognizer?.close();
    };
  }, [enabled]);

  function toggle() {
    setError('');
    setHint('이디스에서 카메라를 여는 중');
    setEnabled(value => !value);
  }

  return { enabled, toggle, video, overlay, hint, error };
}
