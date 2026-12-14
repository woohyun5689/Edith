import { ArrowUpRight, Play } from 'lucide-react';
import { useEffect, useEffectEvent, useRef } from 'react';
import type { MediaCommand, MediaState } from '../../hooks/useVoiceMedia';
import { useAudioSettings } from '../../lib/audio-settings';
import { connectYouTubePlayer, youtubeOrigin } from '../../lib/youtube-player';
import './youtube-player.css';

export function YouTubePlayer({ media, apply }: { media: MediaState; apply: (command: MediaCommand) => void }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const request = media?.request;
  const video = media?.videos[media.selected];
  const videoId = video?.id;
  const mediaKey = media?.key;
  const onEnded = useEffectEvent((key: string, id: string, title?: string) => {
    apply({ kind: 'ended', key, videoId: id, title });
  });
  useEffect(() => {
    if (frame.current && mediaKey && videoId) {
      const player = connectYouTubePlayer(frame.current, videoId, useAudioSettings.getState().mediaVolume,
        title => onEnded(mediaKey, videoId, title));
      const unsubscribe = useAudioSettings.subscribe(({ mediaVolume }, previous) => {
        if (mediaVolume !== previous.mediaVolume) player.setVolume(mediaVolume);
      });
      return () => {
        unsubscribe();
        player.disconnect();
      };
    }
  }, [mediaKey, videoId]);
  const query = request?.kind === 'search' ? request.query : request?.kind === 'latest' ? request.channel : '';
  const start = request?.kind === 'video' ? request.start : 0;
  const params = new URLSearchParams({ autoplay: '1', enablejsapi: '1', playsinline: '1', fs: '0', hl: 'ko' });
  const origin = globalThis.location?.origin;
  if (origin && origin !== 'null') params.set('origin', origin);
  if (start) params.set('start', String(start));
  const watchUrl = video && 'https://www.youtube.com/watch?v=' + video.id + (start ? '&t=' + start + 's' : '');
  const prompt = request?.kind === 'prompt' && request.forChannel
    ? request.day ? '어느 채널에서 ' + (request.day === 'yesterday' ? '어제' : '오늘') + ' 올라온 영상을 볼까요?' : '어느 채널의 최신 영상을 볼까요?'
    : '어떤 노래나 영상을 틀까요?';

  return <>
    {video && <div className="jv-media-tools">
      {media && media.videos.length > 1 && <label><span>{request?.kind === 'latest' ? '최신순' : '검색 결과'}</span>
        <select value={media.selected} aria-label="재생할 검색 결과" onChange={e => apply({ kind: 'select', key: media.key, index: Number(e.target.value) })}>
          {media.videos.map((item, index) => <option key={item.id} value={index}>{item.title}{item.channel ? ' · ' + item.channel : ''}</option>)}
        </select>
      </label>}
      <a href={watchUrl} target="_blank" rel="noopener noreferrer" aria-label="YouTube에서 보기" title="YouTube에서 보기">
        <span>YouTube에서 보기</span><ArrowUpRight aria-hidden="true" />
      </a>
    </div>}
    <div className="jv-video-stage" data-standby={!request}>
      {video ? <iframe ref={frame} key={media.key + ':' + video.id} title={video.title} src={youtubeOrigin + '/embed/' + video.id + '?' + params}
        allow="autoplay; encrypted-media; picture-in-picture" referrerPolicy="strict-origin-when-cross-origin"
        sandbox="allow-scripts allow-same-origin allow-presentation allow-popups allow-popups-to-escape-sandbox" />
        : <div className="jv-media-status" role="status">
          <span className="jv-play-mark" aria-hidden="true"><Play /></span>
          <p>{!request ? '재생 대기' : media?.error || (request.kind === 'prompt' ? prompt : '“' + query + '” 검색 중…')}</p>
          {!request && <small>영상 제목이나 유튜브 링크를 입력하세요.</small>}
          {request?.kind === 'prompt' && <small>제목이나 원하는 종류를 말하거나 유튜브 링크를 입력하세요.</small>}
          {media?.error && request && <button type="button" onClick={() => apply(request)}>다시 검색</button>}
        </div>}
    </div>
  </>;
}
