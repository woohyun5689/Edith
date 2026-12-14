import { useEffect, useState } from 'react';
import { fetchConsoleDevice } from '../lib/api';
import type { DeviceSample } from '../lib/device-performance';

export type DeviceReadings = { current?: DeviceSample; previous?: DeviceSample; receivedAt?: number; failed?: boolean };

export function useDevicePerformance(enabled = true) {
  const [readings, setReadings] = useState<DeviceReadings>({});
  useEffect(() => {
    if (!enabled) return;
    setReadings({});
    let previous: DeviceSample | undefined;
    let pending: AbortController | undefined;
    let timer: number;

    async function sample() {
      if (document.hidden || pending) return;
      const controller = new AbortController();
      pending = controller;
      const deadline = window.setTimeout(() => controller.abort(), 5000);
      try {
        const current = await fetchConsoleDevice(controller.signal);
        if (pending !== controller) return;
        setReadings({ current, previous, receivedAt: Date.now() });
        previous = current;
      } catch {
        if (pending !== controller) return;
        previous = undefined;
        setReadings({ failed: true });
      } finally {
        window.clearTimeout(deadline);
        if (pending === controller) {
          pending = undefined;
          timer = window.setTimeout(sample, 2000);
        }
      }
    }
    function stop() {
      window.clearTimeout(timer);
      pending?.abort();
      pending = undefined;
      previous = undefined;
    }
    function visibility() {
      stop();
      if (!document.hidden) { setReadings({}); void sample(); }
    }
    void sample();
    document.addEventListener('visibilitychange', visibility);
    return () => { stop(); document.removeEventListener('visibilitychange', visibility); };
  }, [enabled]);
  return readings;
}
