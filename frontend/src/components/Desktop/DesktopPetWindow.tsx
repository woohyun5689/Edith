import { useEffect, useRef, useState, type PointerEvent } from 'react';
import { invoke, isTauri } from '@tauri-apps/api/core';
import { getCurrentWebviewWindow } from '@tauri-apps/api/webviewWindow';
import { PET_ACTIVITY_EVENT, type PetActivity, type PetSnapshot } from '../../lib/desktop-pet';
import { useGameMode } from '../../hooks/useGameMode';
import { Hologram } from '../Hologram';
import './desktop-pet.css';

const labels: Record<PetActivity, string> = {
  idle: '대기 중',
  listening: '듣는 중',
  processing: '처리 중',
  speaking: '말하는 중',
};

type Drag = {
  pointerId: number;
  offsetX: number;
  offsetY: number;
  frame?: number;
};

export function DesktopPetWindow() {
  const [snapshot, setSnapshot] = useState<PetSnapshot>({ activity: 'idle', visible: !isTauri(), revision: -1 });
  const { enabled: gameMode } = useGameMode();
  const drag = useRef<Drag | null>(null);

  useEffect(() => {
    if (!isTauri()) return;
    let active = true;
    const update = (next: PetSnapshot) => {
      if (active) setSnapshot(current => next.revision >= current.revision ? next : current);
    };
    const subscription = getCurrentWebviewWindow().listen<PetSnapshot>(
      PET_ACTIVITY_EVENT, event => update(event.payload),
    );
    void subscription.then(async () => {
      if (active) update(await invoke<PetSnapshot>('desktop_pet_ready'));
    }).catch(console.warn);
    return () => {
      active = false;
      void subscription.then(unlisten => unlisten()).catch(() => undefined);
    };
  }, []);

  const openChat = () => {
    if (isTauri()) void invoke('open_desktop_pet_chat').catch(console.warn);
  };
  const hide = () => {
    if (isTauri()) void invoke('hide_desktop_pet').catch(console.warn);
  };
  const beginDrag = (event: PointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0 || !isTauri() || drag.current) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const scale = window.devicePixelRatio;
    drag.current = {
      pointerId: event.pointerId,
      offsetX: Math.round(event.clientX * scale),
      offsetY: Math.round(event.clientY * scale),
    };
  };
  const moveDrag = (event: PointerEvent<HTMLButtonElement>) => {
    const current = drag.current;
    if (!current || current.pointerId !== event.pointerId) return;
    if (current.frame !== undefined) cancelAnimationFrame(current.frame);
    const { offsetX, offsetY } = current;
    if (event.type === 'pointermove') {
      current.frame = requestAnimationFrame(() => {
        void invoke('move_desktop_pet', { offsetX, offsetY, finished: false }).catch(console.warn);
      });
      return;
    }
    drag.current = null;
    if (event.type === 'pointerup') {
      void invoke('move_desktop_pet', { offsetX, offsetY, finished: true }).catch(console.warn);
    }
  };

  return (
    <main className="desktop-pet" data-activity={snapshot.activity} aria-label="이디스 펫">
      <button type="button" className="desktop-pet__grip"
        onPointerDown={beginDrag} onPointerMove={moveDrag} onPointerUp={moveDrag}
        onPointerCancel={moveDrag} onLostPointerCapture={moveDrag}
        title="끌어서 펫 이동" aria-label="끌어서 펫 이동" tabIndex={-1}>
        <span aria-hidden="true" />
      </button>
      <button type="button" className="desktop-pet__hide" onClick={hide} title="펫 숨기기" aria-label="펫 숨기기" />
      <button type="button" className="desktop-pet__character" onClick={openChat} title="이디스 대화 열기" aria-label="이디스 대화 열기">
        <Hologram activity={snapshot.activity} visible={snapshot.visible} animated={!gameMode} className="desktop-pet__hologram" />
      </button>
      <output className="desktop-pet__status" aria-live="polite">
        <span aria-hidden="true" />
        {labels[snapshot.activity]}
      </output>
    </main>
  );
}
