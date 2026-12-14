import { useLayoutEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { ArrowUpRight, MessagesSquare, X } from 'lucide-react';
import './discord-window.css';

let operations = Promise.resolve();

// A slow first WebView2 launch must finish before a close or a later layout update.
function serialize(operation: () => Promise<void>) {
  const next = operations.then(operation);
  operations = next.catch(() => {});
  return next;
}

export function DiscordPanel({ embedded, onClose, closingDisabled = false, onReady }: {
  embedded: boolean; onClose?: () => void; closingDisabled?: boolean; onReady?: (ready: boolean) => void;
}) {
  const [ready, setReady] = useState(false);
  const [error, setError] = useState(false);
  const slot = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const host = slot.current;
    if (!embedded || !host) return;
    let active = true;
    let queued = false;
    let last = '';
    function sync() {
      if (queued || !active) return;
      queued = true;
      void serialize(async () => {
        queued = false;
        if (!active) return;
        const box = host!.getBoundingClientRect();
        const scale = window.devicePixelRatio;
        const x = Math.round(box.left * scale), y = Math.round(box.top * scale);
        const width = Math.round(box.right * scale) - x, height = Math.round(box.bottom * scale) - y;
        if (width < 1 || height < 1) return;
        const bounds = { x, y, width, height };
        const key = JSON.stringify(bounds);
        if (key === last) return;
        await invoke('set_discord_panel', { bounds });
        last = key;
        if (active) {
          setReady(true);
          onReady?.(true);
        }
      }).catch(() => { if (active) setError(true); });
    }
    const observer = new ResizeObserver(sync);
    observer.observe(host, { box: 'device-pixel-content-box' });
    window.addEventListener('resize', sync);
    sync();
    return () => {
      active = false;
      onReady?.(false);
      observer.disconnect();
      window.removeEventListener('resize', sync);
      void serialize(() => invoke('set_discord_panel', { bounds: null })).catch(() => {});
    };
  }, [embedded, error, onReady]);

  return <section className="jv-discord" id="jv-discord-panel" aria-label="Discord">
    {onClose && <header className="jv-discord-head">
      <h2><MessagesSquare aria-hidden="true" />Discord</h2>
      <div className="jv-discord-actions">
        <button type="button" onClick={onClose} disabled={closingDisabled} aria-label="Discord 닫기" title="Discord 닫기"><X aria-hidden="true" /></button>
      </div>
    </header>}
    {embedded && !error ? <div className="jv-discord-host" ref={slot}>
      {!ready && <span role="status">Discord 여는 중…</span>}
    </div> : <div className="jv-discord-actions jv-discord-launch">
      {error ? <>
        <p className="jv-discord-note" role="status">Discord를 열 수 없어요.</p>
        <button type="button" className="jv-discord-connect" onClick={() => { setReady(false); setError(false); }}>다시 열기</button>
      </> : <a href="https://discord.com/channels/@me" target="_blank" rel="noopener noreferrer">
        브라우저에서 열기<ArrowUpRight aria-hidden="true" />
      </a>}
    </div>}
  </section>;
}
