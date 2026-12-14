import { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { PhysicalPosition, PhysicalSize } from '@tauri-apps/api/dpi';
import { availableMonitors, getCurrentWindow, primaryMonitor, Window as NativeWindow, type Monitor } from '@tauri-apps/api/window';
import { isTauri } from '../lib/api';
import { compactWindows, mediaScreen, reachable, type Rect, type ScreenArea } from '../lib/voice-windows';

const preference = 'jarvis-voice-dual-display';
const mediaLabel = 'voice-media';
type Desktop = { available: boolean; dual: boolean; detached: boolean; error?: string };
type Geometry = { bounds: Rect; maximized?: boolean };
type SavedWindows = { main?: Geometry; media?: Geometry };
type Reveal = 'background' | 'show' | 'focus';
const inline: Desktop = { available: false, dual: false, detached: false };
let layout: { dual: boolean; signature: string } | undefined;
let original: Geometry | undefined;
let compact: SavedWindows = {};
let operations = Promise.resolve<unknown>(undefined);

function serialized<T>(work: () => Promise<T>): Promise<T> {
  const result = operations.then(work);
  operations = result.catch(() => {});
  return result;
}

function screen(m: Monitor): ScreenArea {
  return { x: m.position.x, y: m.position.y, width: m.size.width, height: m.size.height, scale: m.scaleFactor,
    work: { x: m.workArea.position.x, y: m.workArea.position.y, width: m.workArea.size.width, height: m.workArea.size.height } };
}

async function capture(w: NativeWindow): Promise<Geometry | undefined> {
  if (await w.isMinimized()) return;
  const maximized = await w.isMaximized();
  if (maximized) await w.unmaximize();
  const [p, s] = await Promise.all([w.outerPosition(), w.outerSize()]);
  return { bounds: { x: p.x, y: p.y, width: s.width, height: s.height }, maximized };
}

async function place(w: NativeWindow, target: Geometry, full: boolean) {
  if (await w.isMinimized()) await w.unminimize();
  if (await w.isMaximized()) await w.unmaximize();
  await w.setDecorations(!full);
  await w.setResizable(!full);
  await w.setShadow(!full);
  const { x, y, width, height } = target.bounds;
  await w.setPosition(new PhysicalPosition(x, y));
  let frameWidth = 0, frameHeight = 0;
  if (!full) {
    const [outer, inner] = await Promise.all([w.outerSize(), w.innerSize()]);
    frameWidth = Math.max(0, outer.width - inner.width);
    frameHeight = Math.max(0, outer.height - inner.height);
  }
  await w.setSize(new PhysicalSize(Math.max(1, width - frameWidth), Math.max(1, height - frameHeight)));
  if (!full && target.maximized) await w.maximize();
}

function compactTarget(saved: Geometry | undefined, fallback: Rect, monitors: ScreenArea[]): Geometry {
  return saved && reachable(saved.bounds, monitors) ? saved : { bounds: fallback };
}

async function leave() {
  const main = getCurrentWindow();
  const media = await NativeWindow.getByLabel(mediaLabel);
  try {
    if (media) await media.destroy();
  } finally {
    const saved = original;
    original = undefined;
    compact = {};
    layout = undefined;
    if (saved) {
      const displays = (await availableMonitors()).map(screen);
      const fallback = displays[0] && compactWindows(displays[0]).main;
      await place(main, !fallback || reachable(saved.bounds, displays) ? saved : { bounds: fallback }, false);
    }
  }
}

async function arrange(wantDual: boolean, reveal: Reveal): Promise<Desktop> {
  const main = getCurrentWindow();
  const [monitors, primaryMonitorInfo] = await Promise.all([availableMonitors(), primaryMonitor()]);
  const displays = monitors.map(screen);
  const primary = primaryMonitorInfo ? screen(primaryMonitorInfo) : displays[0];
  if (!primary) throw Error('No desktop monitor');
  const secondary = mediaScreen(displays, primary);
  const dual = wantDual && !!secondary;
  const signature = JSON.stringify([primary, secondary, dual]);
  let media = await NativeWindow.getByLabel(mediaLabel);
  const created = !media;
  if (!media) {
    await invoke('ensure_voice_media');
    media = await NativeWindow.getByLabel(mediaLabel);
    if (!media) throw Error('Media window was not created');
  }
  if (!original) original = await capture(main);
  const changed = signature !== layout?.signature;
  if (changed || created) {
    if (layout?.dual === false && dual) compact = { main: await capture(main), media: await capture(media) };
    const targets = compactWindows(primary, secondary);
    if (changed) await place(main, dual ? { bounds: primary } : compactTarget(compact.main, targets.main, displays), dual);
    await place(media, dual && secondary ? { bounds: secondary } : compactTarget(compact.media, targets.media, displays), dual);
    if (created || layout?.dual !== dual) await media.show();
    if (created && reveal !== 'focus') await main.setFocus();
    layout = { dual, signature };
  }
  if (reveal !== 'background') {
    if (!await media.isVisible()) await media.show();
    if (await media.isMinimized()) await media.unminimize();
    if (reveal === 'focus') await media.setFocus();
  }
  return { available: !!secondary, dual, detached: true };
}

export function useVoiceDesktop(visible: boolean) {
  const [wantDual, setWantDual] = useState(() => localStorage.getItem(preference) === 'dual');
  const [desktop, setDesktop] = useState<Desktop>(() => ({ ...inline, detached: isTauri() }));
  const generation = useRef(0);
  const sync = useCallback(async (reveal: Reveal = 'background') => {
    if (!isTauri()) return;
    const id = generation.current;
    const next = await serialized(async () => {
      try { return await arrange(wantDual, reveal); }
      catch (error) {
        console.warn('Voice window placement failed', error);
        await leave().catch(() => {});
        return { ...inline, error: '미디어 창을 열 수 없어 이 창에 함께 표시합니다.' };
      }
    });
    if (id === generation.current) setDesktop(last => last.available === next.available && last.dual === next.dual
      && last.detached === next.detached && last.error === next.error ? last : next);
  }, [wantDual]);
  useEffect(() => {
    if (!isTauri() || !visible) return;
    let checking = false;
    const check = async () => {
      if (checking || document.hidden) return;
      checking = true;
      try { await sync(); } finally { checking = false; }
    };
    void check();
    const timer = window.setInterval(check, 3500);
    window.addEventListener('focus', check);
    return () => { generation.current++; window.clearInterval(timer); window.removeEventListener('focus', check); };
  }, [sync, visible]);
  useEffect(() => () => { if (isTauri()) void serialized(leave).catch(console.warn); }, []);

  const toggle = useCallback(() => {
    if (!desktop.available) return;
    const next = !desktop.dual;
    localStorage.setItem(preference, next ? 'dual' : 'window');
    setWantDual(next);
  }, [desktop.available, desktop.dual]);
  const openMedia = useCallback((focus = true) => sync(focus ? 'focus' : 'show'), [sync]);
  return { ...desktop, toggle, openMedia };
}
