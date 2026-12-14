import type { PetActivity } from './desktop-pet';

// Keep motion tied to wall time, even on displays whose refresh rate
// is not an integer multiple of the animation rate.
export function hologramClock(activity: PetActivity) {
  const interval = 1000 / (activity === 'idle' ? 30 : 60);
  let next: number | undefined;
  let last: number | undefined;
  return (now: number) => {
    if (next === undefined || last === undefined) {
      last = now;
      next = now + interval;
      return;
    }
    if (now + .25 < next) return;
    const elapsed = Math.min((now - last) / 1000, .05);
    last = now;
    next = now - next >= interval ? now + interval : next + interval;
    return elapsed;
  };
}
