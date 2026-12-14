import { useEffect, useState } from 'react';
import { emit, listen } from '@tauri-apps/api/event';
import { apiFetch, isLocalApiBase, isTauri } from '../lib/api';

type GameModeStatus = { enabled: boolean; available: boolean };

const eventName = 'jarvis-game-mode';
const path = '/v1/desktop/game-mode';
const initialStatus: GameModeStatus = { enabled: false, available: false };

export function useGameMode(ready = true) {
  const [status, setStatus] = useState(initialStatus);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!ready || !isTauri() || !isLocalApiBase()) return;
    const controller = new AbortController();
    let changed = false;
    const subscription = listen<GameModeStatus>(eventName, event => {
      if (controller.signal.aborted) return;
      changed = true;
      setStatus(event.payload);
    });
    void subscription.catch(console.warn);
    void apiFetch(path, { signal: controller.signal, cache: 'no-store' }).then(async response => {
      if (!response.ok) return;
      const next = await response.json() as GameModeStatus;
      if (!changed && !controller.signal.aborted) setStatus(next);
    }).catch(reason => {
      if (!controller.signal.aborted) console.warn(reason);
    });
    return () => {
      controller.abort();
      void subscription.then(unlisten => unlisten()).catch(() => undefined);
    };
  }, [ready]);

  const toggle = async () => {
    if (!ready || busy || !status.available) return;
    setBusy(true);
    setError('');
    try {
      const response = await apiFetch(path, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !status.enabled }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || '게임 모드를 전환하지 못했어요.');
      setStatus(result);
      void emit(eventName, result).catch(console.warn);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '게임 모드를 전환하지 못했어요.');
    } finally {
      setBusy(false);
    }
  };

  return { ...status, busy, error, toggle };
}
