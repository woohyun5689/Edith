import { describe, expect, it } from 'vitest';
import { compactWindows, mediaScreen, reachable, type Rect, type ScreenArea } from '../lib/voice-windows';

function display(x: number, y: number, width: number, height: number, scale = 1): ScreenArea {
  return { x, y, width, height, scale, work: { x, y, width, height: height - 40 } };
}
const primary = display(0, 0, 2560, 1440);
const left = display(-1920, 0, 1920, 1080);
const fits = (rect: Rect, { work }: ScreenArea) => rect.x >= work.x && rect.y >= work.y
  && rect.x + rect.width <= work.x + work.width && rect.y + rect.height <= work.y + work.height;

describe('voice windows', () => {
  it('keeps chat on the primary and prefers its left neighbour for media', () => {
    const above = display(100, -1080, 1920, 1080);
    expect(mediaScreen([above, primary, left], primary)).toEqual(left);
    expect(mediaScreen([above, primary], primary)).toEqual(above);
    const pair = compactWindows(primary, left);
    expect(pair.main).toMatchObject({ width: 1600, height: 900 });
    expect(fits(pair.main, primary)).toBe(true);
    expect(fits(pair.media, left)).toBe(true);
  });

  it('preserves the requested main size on a single screen with room for staggered windows', () => {
    const screen = display(0, 0, 1920, 1080);
    const { main, media } = compactWindows(screen);
    expect(main).toMatchObject({ width: 1600, height: 900 });
    expect(fits(main, screen) && fits(media, screen)).toBe(true);
    expect(media.y).toBeGreaterThan(main.y);
  });

  it('places two decorated windows side by side on one small monitor, above its taskbar', () => {
    const small = display(0, 0, 1366, 768, 1.25);
    expect(mediaScreen([small], small)).toBeUndefined();
    const { main, media } = compactWindows(small);
    expect(fits(main, small) && fits(media, small)).toBe(true);
    expect(main.x + main.width).toBeLessThan(media.x);
    expect(media.width / small.scale).toBeGreaterThan(320);
  });

  it('stacks windows on a narrow portrait monitor and drops inaccessible saved positions', () => {
    const portrait = display(120, -1080, 720, 1080, 1.25);
    const { main, media } = compactWindows(portrait);
    expect(main.y + main.height).toBeLessThan(media.y);
    expect(fits(main, portrait) && fits(media, portrait)).toBe(true);
    expect(reachable(left, [primary])).toBe(false);
    expect(reachable(media, [portrait])).toBe(true);
  });

  it('keeps both title bars reachable when a scaled landscape screen cannot fit two windows side by side', () => {
    const small = display(0, 0, 1024, 768, 1.5);
    const { main, media } = compactWindows(small);
    expect(fits(main, small) && fits(media, small)).toBe(true);
    expect(main.width).toBeGreaterThanOrEqual(360 * small.scale);
    expect(media.y - main.y).toBeGreaterThanOrEqual(32 * small.scale);
  });
});
