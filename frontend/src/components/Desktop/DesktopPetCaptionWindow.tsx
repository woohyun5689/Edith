import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { invoke, isTauri } from '@tauri-apps/api/core';
import { getCurrentWebviewWindow } from '@tauri-apps/api/webviewWindow';
import { PET_CAPTION_EVENT, type PetCaptionSnapshot } from '../../lib/desktop-pet';
import './desktop-pet.css';

export function DesktopPetCaptionWindow() {
  const [snapshot, setSnapshot] = useState<PetCaptionSnapshot>({ turn: null, revision: -1 });
  const card = useRef<HTMLElement>(null);
  const turn = snapshot.turn;
  const turnId = turn?.id;

  useEffect(() => {
    if (!isTauri()) return;
    let active = true;
    const update = (snapshot: PetCaptionSnapshot) => {
      if (active) setSnapshot(current => snapshot.revision >= current.revision ? snapshot : current);
    };
    const subscription = getCurrentWebviewWindow().listen<PetCaptionSnapshot>(
      PET_CAPTION_EVENT, event => update(event.payload),
    );
    void subscription.then(async () => {
      if (active) update(await invoke<PetCaptionSnapshot>('desktop_pet_caption_ready'));
    }).catch(console.warn);
    return () => {
      active = false;
      void subscription.then(unlisten => unlisten()).catch(() => undefined);
    };
  }, []);

  useLayoutEffect(() => {
    const panel = card.current;
    if (!turnId || !panel || !isTauri()) return;
    let lastHeight = 0;
    const fitCard = () => {
      const height = Math.ceil(panel.getBoundingClientRect().height);
      if (!height || height === lastHeight) return;
      lastHeight = height;
      void invoke('resize_desktop_pet_caption', { turnId, height }).catch(console.warn);
    };
    const observer = new ResizeObserver(fitCard);
    observer.observe(panel);
    fitCard();
    return () => observer.disconnect();
  }, [turnId]);

  if (!turn) return null;
  return <main ref={card} className="desktop-pet-caption" lang="ko" aria-labelledby="pet-caption-title">
    <header>
      <h1 id="pet-caption-title">음성 대화</h1>
      <button type="button" title="음성 자막 닫기" aria-label="음성 자막 닫기"
        onClick={() => void invoke('dismiss_desktop_pet_caption', { turnId: turn.id }).catch(console.warn)}>×</button>
    </header>
    <dl key={turn.id}>
      <div>
        <dt>나</dt>
        <dd>{turn.question}</dd>
      </div>
      <div>
        <dt>이디스</dt>
        <dd aria-live="polite" aria-busy={turn.pending}>
          {turn.answer || <span>{turn.pending ? '답변을 준비하고 있어요…' : '표시할 답변이 없어요.'}</span>}
        </dd>
      </div>
    </dl>
  </main>;
}
