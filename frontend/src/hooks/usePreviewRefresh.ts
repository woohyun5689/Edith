import { useEffect, useRef, useState } from 'react';

const refreshInterval = 5 * 60 * 1000;

// The dashboard stays mounted behind other panels. Suspend its requests
// without throwing away fresh data on every tab or tray transition.
export function usePreviewRefresh(active: boolean, cycle: number, load: (signal: AbortSignal) => Promise<void>) {
  const [refreshing, setRefreshing] = useState(true);
  const nextDue = useRef(0);

  // A manual refresh or a different category must bypass the old deadline.
  useEffect(() => { nextDue.current = 0; }, [cycle, load]);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number;
    async function refresh() {
      const delay = nextDue.current - Date.now();
      if (delay > 0) {
        timer = window.setTimeout(refresh, delay);
        return;
      }
      setRefreshing(true);
      try {
        await load(signal);
      } finally {
        if (!signal.aborted) {
          setRefreshing(false);
          nextDue.current = Date.now() + refreshInterval;
          timer = window.setTimeout(refresh, refreshInterval);
        }
      }
    }
    void refresh();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [active, cycle, load]);
  return refreshing;
}
