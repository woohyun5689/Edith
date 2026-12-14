import { DrawingUtils, GestureRecognizer } from '@mediapipe/tasks-vision';
import wasmLoaderPath from '@mediapipe/tasks-vision/vision_wasm_internal.js?url';
import wasmBinaryPath from '@mediapipe/tasks-vision/vision_wasm_internal.wasm?url';
// Google MediaPipe gesture_recognizer/float16/1, bundled for offline use.
import modelAssetPath from '../assets/gesture_recognizer.task?url';

export async function createPalmRecognizer(overlay: HTMLCanvasElement) {
  const context = overlay.getContext('2d');
  if (!context) throw new Error('카메라 미리보기를 표시할 수 없어요.');
  const recognizer = await GestureRecognizer.createFromOptions({ wasmLoaderPath, wasmBinaryPath }, {
    baseOptions: { modelAssetPath, delegate: 'CPU' },
    runningMode: 'VIDEO',
    numHands: 1,
    cannedGesturesClassifierOptions: { scoreThreshold: 0.5 },
  });
  const drawing = new DrawingUtils(context);
  return {
    detect(video: HTMLVideoElement, now: number) {
      const result = recognizer.recognizeForVideo(video, now);
      if (overlay.width !== video.videoWidth || overlay.height !== video.videoHeight) {
        overlay.width = video.videoWidth;
        overlay.height = video.videoHeight;
      }
      context.clearRect(0, 0, overlay.width, overlay.height);
      for (const hand of result.landmarks) {
        drawing.drawConnectors(hand, GestureRecognizer.HAND_CONNECTIONS, { color: '#70d6f2', lineWidth: 3 });
        drawing.drawLandmarks(hand, { color: '#103345', fillColor: '#e2faff', radius: 3, lineWidth: 1 });
      }
      return result.gestures[0]?.[0]?.categoryName === 'Open_Palm';
    },
    close() {
      drawing.close();
      recognizer.close();
    },
  };
}
