export const youtubeOrigin = 'https://www.youtube.com';

type PlayerMessage = {
  event?: string;
  info?: number | { videoData?: { video_id?: string; title?: string } };
};

export function connectYouTubePlayer(
  frame: HTMLIFrameElement, videoId: string, initialVolume: number, onEnded: (title?: string) => void,
) {
  const id = crypto.randomUUID();
  let poll: number | undefined;
  let subscribed = false;
  let ended = false;
  let title: string | undefined;
  let volume = initialVolume;
  const send = (message: object) => {
    frame.contentWindow?.postMessage(JSON.stringify({ ...message, id, channel: 'widget' }), youtubeOrigin);
  };
  const applyVolume = () => send({ event: 'command', func: 'setVolume', args: [volume] });
  const announce = () => send({ event: 'listening' });
  const connect = () => {
    window.clearInterval(poll);
    subscribed = false;
    let attempts = 0;
    announce();
    poll = window.setInterval(() => {
      announce();
      if (++attempts >= 40) window.clearInterval(poll);
    }, 250);
  };

  const receive = ({ origin, source, data }: MessageEvent) => {
    if (origin !== youtubeOrigin || source !== frame.contentWindow || typeof data !== 'string') return;
    let message: PlayerMessage | null;
    try { message = JSON.parse(data); } catch { return; }
    if (!message) return;
    if (message.event === 'readyToListen') announce();
    if (message.event === 'initialDelivery' || message.event === 'alreadyInitialized') {
      window.clearInterval(poll);
      if (!subscribed) {
        subscribed = true;
        send({ event: 'command', func: 'addEventListener', args: ['onStateChange'] });
        applyVolume();
      }
    }
    if (message.event === 'initialDelivery' || message.event === 'infoDelivery') {
      const video = typeof message.info === 'object' ? message.info?.videoData : undefined;
      if (video?.video_id === videoId && typeof video.title === 'string') title = video.title;
    }
    if (message.event === 'onStateChange') {
      if (message.info === 1) ended = false;
      if (message.info === 0 && !ended) {
        ended = true;
        onEnded(title);
      }
    }
  };

  // Subscribe through the iframe so YouTube scripts stay in the player origin.
  window.addEventListener('message', receive);
  frame.addEventListener('load', connect);
  connect();
  return {
    setVolume(value: number) {
      volume = value;
      if (subscribed) applyVolume();
    },
    disconnect() {
      subscribed = false;
      window.clearInterval(poll);
      window.removeEventListener('message', receive);
      frame.removeEventListener('load', connect);
    },
  };
}
