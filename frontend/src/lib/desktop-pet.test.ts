import { describe, expect, it } from 'vitest';
import { petActivity } from './desktop-pet';

describe('desktop pet activity', () => {
  it('shows active input before processing and returns to idle when the request ends', () => {
    expect(petActivity({ speaking: false, listening: true, processing: true })).toBe('listening');
    expect(petActivity({ speaking: false, listening: false, processing: true })).toBe('processing');
    expect(petActivity({ speaking: false, listening: false, processing: false })).toBe('idle');
  });

  it('shows actual playback while a wake session is still armed', () => {
    expect(petActivity({ speaking: true, listening: true, processing: false })).toBe('speaking');
    expect(petActivity({ speaking: false, listening: true, processing: false })).toBe('listening');
  });
});
