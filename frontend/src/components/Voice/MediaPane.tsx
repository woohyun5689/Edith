import { useEffect, useState } from 'react';
import { MonitorPlay, X } from 'lucide-react';
import { useVoiceMediaClient, type MediaCommand, type MediaState } from '../../hooks/useVoiceMedia';
import { videoByTitleOrLink } from '../../lib/youtube';
import { ConsoleInput } from './ConsoleInput';
import { YouTubePlayer } from './YouTubePlayer';
import '../../pages/voice-console.css';

export function MediaPane({ media, apply }: {
  media: MediaState; apply: (command: MediaCommand) => void;
}) {
  const [query, setQuery] = useState('');
  const search = media?.request.kind === 'search' ? media.request.query : media?.request.kind === 'latest' ? media.request.channel : '';
  useEffect(() => { setQuery(search); }, [media?.key, search]);
  return <section className="jv-pane jv-secondary" aria-label="미디어 창">
    <section className="jv-media-pane" aria-label="미디어 재생기">
      <header className="jv-pane-head jv-player-head">
        <h2><MonitorPlay aria-hidden="true" />미디어 재생기</h2>
        <ConsoleInput media input={query} setInput={setQuery} onSend={() => {
          if (!query.trim()) return;
          const command = videoByTitleOrLink(query);
          const request = media?.request;
          const needsName = (request?.kind === 'prompt' && request.forChannel) || (request?.kind === 'latest' && media?.needsChannelName);
          if (needsName && command.kind === 'search') {
            apply({kind: 'latest', channel: query.trim(), upload: request.upload});
          } else apply(command);
        }} />
        {media && <button type="button" className="jv-media-close" onClick={() => apply({ kind: 'close' })}
          aria-label="미디어 대기로 돌아가기" title="미디어 대기로 돌아가기"><X aria-hidden="true" /><span>대기로</span></button>}
      </header>
      <YouTubePlayer key={media?.key ?? 'idle'} media={media} apply={apply} />
    </section>
  </section>;
}

export function MediaWindowPage() {
  const player = useVoiceMediaClient();
  return <main lang="ko" translate="no" className="jv-console jv-media-window"><MediaPane {...player} /></main>;
}
