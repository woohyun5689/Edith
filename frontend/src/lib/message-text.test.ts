import { describe, expect, it } from 'vitest';
import { speechChunks, spokenClockAnswer, toSpeakableText } from './message-text';

it('uses the device date for direct Korean clock questions', () => {
  const now = new Date(2026, 10, 25, 0, 3);
  expect(spokenClockAnswer('지금 몇 시야?', now)).toBe('지금은 오전 열두 시 3분이에요.');
  expect(spokenClockAnswer('오늘은 무슨 요일이야?', now)).toBe('오늘은 수요일이에요.');
  expect(spokenClockAnswer('파리는 지금 몇 시야?', now)).toBeUndefined();
});

it.each([
  [0, 0, '자정이에요.'], [12, 0, '정오예요.'], [1, 0, '오전 한 시예요.'],
  [12, 15, '오후 열두 시 15분이에요.'], [15, 30, '오후 세 시 반이에요.'],
  [23, 59, '오후 열한 시 59분이에요.'],
] as const)('speaks %i:%i naturally', (hour, minute, expected) => {
  expect(spokenClockAnswer('몇 시야?', new Date(2026, 11, 14, hour, minute))).toBe('지금은 ' + expected);
});

it('splits at sentences first and keeps decimals, versions and Unicode intact', () => {
  const text = '네, 확인했어요. 3.14와 1.2.3 버전이 맞아요.';
  expect(speechChunks(text, 18)).toEqual(['네, 확인했어요.', '3.14와 1.2.3 버전이', '맞아요.']);
  expect(speechChunks('ab𠀋cd', 3)).toEqual(['ab', '𠀋c', 'd']);
  expect(speechChunks('', 160)).toEqual([]);
});

describe('toSpeakableText', () => {
  it('keeps Korean quotes and item titles intact and pauses between fields', () => {
    expect(toSpeakableText('“작업을 완료했습니다.”\n1. 회의 · 오후 3:30\n\n출처\nhttps://example.org')).toBe(
      '“작업을 완료했습니다.” 회의, 오후 3:30.',
    );
    expect(toSpeakableText('검색 결과예요.\n출처\n[공식 안내](https://example.org)')).toContain('공식 안내');
    expect(toSpeakableText('예시예요.\n```js\nrun()\n```')).toBe('예시예요. 코드는 화면에서 확인해 주세요.');
  });

  it('removes emphasis markers so they are not read aloud', () => {
    expect(toSpeakableText('This is **very important** and *useful*.')).toBe(
      'This is very important and useful.',
    );
  });

  it('drops headings, bullets and numbering and pauses between lines', () => {
    const out = toSpeakableText('## Steps\n- first\n- second\n1. third');
    expect(out).toBe('Steps. first. second. third.');
  });

  it('keeps link text, drops URLs and inline code ticks', () => {
    expect(toSpeakableText('See [the docs](https://x.dev/a) and run `ls` now. https://x.dev')).toBe(
      'See the docs and run ls now.',
    );
  });

  it('replaces code blocks and removes emoji and think tags', () => {
    const out = toSpeakableText('<think>hmm</think>Done 😀\n```py\nprint(1)\n```');
    expect(out).toContain('code block omitted');
    expect(out).not.toMatch(/print|😀|think|hmm/);
  });

  it('keeps snake_case words intact', () => {
    expect(toSpeakableText('use file_read now')).toBe('use file_read now');
  });
});
