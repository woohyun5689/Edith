import { describe, expect, it } from 'vitest';
import { previewTime } from './GoogleWorkspacePanel';

describe('main Google panel dates', () => {
  const now = new Date(2026, 10, 27, 18, 0);
  it('keeps all-day dates on the original local calendar day', () => {
    expect(previewTime('2026-11-27', 'gcalendar', now)).toBe('오늘 · 종일');
    expect(previewTime('2026-11-28', 'gcalendar', now)).toBe('내일 · 종일');
  });
  it('reads timed events in device time and handles missing values', () => {
    const morning = new Date(2026, 10, 28, 9, 30).toISOString();
    expect(previewTime(morning, 'gcalendar', now)).toBe('내일 · 09:30');
    expect(previewTime(new Date(2026, 10, 27, 13, 46).toISOString(), 'gmail', now)).toBe('13:46');
    expect(previewTime('invalid', 'gdrive', now)).toBe('');
  });
});
