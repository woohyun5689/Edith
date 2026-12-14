import { describe, expect, it } from 'vitest';
import { hologramClock } from './hologram-clock';

describe('hologram animation budget', () => {
  for (const hz of [60, 120, 144, 240]) {
    for (const activity of ['idle', 'listening', 'processing', 'speaking'] as const) {
      it(`${activity} keeps its pace on a ${hz} Hz display`, () => {
        const tick = hologramClock(activity);
        let frames = 0;
        let seconds = 0;
        for (let i = 0; i <= hz * 10; i++) {
          const dt = tick(i * 1000 / hz);
          if (dt === undefined) continue;
          seconds += dt;
          frames++;
        }
        expect(frames).toBe(activity === 'idle' ? 300 : 600);
        expect(seconds).toBeCloseTo(10, 5);
      });
    }
  }

  it('avoids catch-up frames after the compositor has stalled', () => {
    const tick = hologramClock('idle');
    expect(tick(10)).toBeUndefined();
    expect(tick(5000)).toBe(.05);
    expect(tick(5008)).toBeUndefined();
    expect(tick(5034)).toBeCloseTo(.034);
  });
});
