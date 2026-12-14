import { afterEach, describe, expect, it, vi } from 'vitest';
import { connectYouTubePlayer, youtubeOrigin } from './youtube-player';

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const videoId = 'jNQXAC9IVRw';

function playerFixture() {
  vi.useFakeTimers();
  const parent = Object.assign(new EventTarget(), { setInterval, clearInterval });
  vi.stubGlobal('window', parent);
  const contentWindow = { postMessage: vi.fn() };
  const frame = Object.assign(new EventTarget(), { contentWindow });
  const onEnded = vi.fn();
  const player = connectYouTubePlayer(frame as unknown as HTMLIFrameElement, videoId, 70, onEnded);
  const receive = (message: object, origin = youtubeOrigin, source: object = contentWindow) => {
    parent.dispatchEvent(Object.assign(new Event('message'), { origin, source, data: JSON.stringify(message) }));
  };
  return { receive, onEnded, frame, player, postMessage: contentWindow.postMessage };
}

describe('YouTube playback completion', () => {
  it('subscribes to the current iframe and reports one completion with its title', () => {
    const { receive, onEnded, postMessage, player } = playerFixture();
    vi.advanceTimersByTime(250);
    expect(postMessage).toHaveBeenLastCalledWith(expect.stringContaining('"event":"listening"'), youtubeOrigin);

    receive({ event: 'initialDelivery', info: { videoData: { video_id: videoId, title: '현재 영상' } } });
    expect(postMessage).toHaveBeenCalledWith(expect.stringContaining('"args":["onStateChange"]'), youtubeOrigin);
    expect(postMessage).toHaveBeenLastCalledWith(expect.stringContaining('"func":"setVolume","args":[70]'), youtubeOrigin);
    expect(vi.getTimerCount()).toBe(0);

    const end = { event: 'onStateChange', info: 0 };
    receive(end, 'https://example.test');
    receive(end, youtubeOrigin, {});
    receive({ event: 'onStateChange', info: 2 });
    expect(onEnded).not.toHaveBeenCalled();

    receive(end);
    receive(end);
    expect(onEnded).toHaveBeenCalledExactlyOnceWith('현재 영상');
    player.disconnect();
  });

  it('cleans up the connection and ignores further messages when the player is replaced', () => {
    const { receive, onEnded, frame, postMessage, player } = playerFixture();
    player.disconnect();
    postMessage.mockClear();
    frame.dispatchEvent(new Event('load'));
    receive({ event: 'onStateChange', info: 0 });
    vi.advanceTimersByTime(500);
    expect(postMessage).not.toHaveBeenCalled();
    expect(onEnded).not.toHaveBeenCalled();
  });

  it('applies the latest volume once ready and updates an already connected player', () => {
    const { receive, frame, player, postMessage } = playerFixture();
    const initialDelivery = { event: 'initialDelivery' };
    player.setVolume(25);
    receive(initialDelivery, 'https://example.test');
    expect(postMessage).not.toHaveBeenCalledWith(expect.stringContaining('setVolume'), youtubeOrigin);

    receive(initialDelivery);
    expect(postMessage).toHaveBeenLastCalledWith(expect.stringContaining('"func":"setVolume","args":[25]'), youtubeOrigin);

    player.setVolume(0);
    expect(postMessage).toHaveBeenLastCalledWith(expect.stringContaining('"func":"setVolume","args":[0]'), youtubeOrigin);
    player.setVolume(34);
    expect(postMessage).toHaveBeenLastCalledWith(expect.stringContaining('"func":"setVolume","args":[34]'), youtubeOrigin);

    frame.dispatchEvent(new Event('load'));
    receive(initialDelivery);
    expect(postMessage).toHaveBeenLastCalledWith(expect.stringContaining('"func":"setVolume","args":[34]'), youtubeOrigin);
    player.disconnect();
  });
});
