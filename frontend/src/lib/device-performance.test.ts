import { describe, expect, it } from 'vitest';
import { bytesPerSecond } from './device-performance';

describe('hardware transfer rates', () => {
  it('uses elapsed sample time and preserves a measured zero', () => {
    expect(bytesPerSecond(12000, 2000, 2.5)).toBe(4000);
    expect(bytesPerSecond(0, 0, 2)).toBe(0);
  });

  it('waits for a new baseline after an absent sample, counter reset, or pause', () => {
    expect(bytesPerSecond(200, undefined, 2)).toBeNull();
    expect(bytesPerSecond(10, 200, 2)).toBeNull();
    expect(bytesPerSecond(200, 10, 0)).toBeNull();
    expect(bytesPerSecond(200, 10, 12)).toBeNull();
    expect(bytesPerSecond(NaN, 10, 2)).toBeNull();
  });
});
