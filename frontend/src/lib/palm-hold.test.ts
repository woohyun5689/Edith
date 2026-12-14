import { describe, expect, it } from 'vitest';
import { PalmHold } from './palm-hold';

describe('palm activation', () => {
  it('requires a sustained palm and a sustained release before the next activation', () => {
    const hand = new PalmHold();
    expect(hand.observe(true, 0, true)).toBe('holding');
    expect(hand.observe(false, 200, true)).toBe('waiting');
    for (const time of [400, 650, 900]) expect(hand.observe(true, time, true)).toBe('holding');
    expect(hand.observe(true, 1100, true)).toBe('trigger');
    expect(hand.observe(false, 1200, true)).toBe('release');
    expect(hand.observe(true, 1400, true)).toBe('release');
    expect(hand.observe(false, 1600, true)).toBe('release');
    expect(hand.observe(false, 2000, true)).toBe('waiting');
    for (const time of [2100, 2450]) expect(hand.observe(true, time, true)).toBe('holding');
    expect(hand.observe(true, 2800, true)).toBe('trigger');
  });

  it('does not queue a gesture made while recording, reading a reply or in settings', () => {
    const hand = new PalmHold();
    expect(hand.observe(true, 0, false)).toBe('release');
    for (const time of [300, 650, 950]) expect(hand.observe(true, time, true)).toBe('release');
  });

  it('does not count a gap in camera frames as observation time', () => {
    const hand = new PalmHold();
    hand.observe(true, 0, true);
    expect(hand.observe(true, 1100, true)).toBe('holding');
    expect(hand.observe(true, 1450, true)).toBe('holding');
    expect(hand.observe(true, 1800, true)).toBe('trigger');
  });
});
