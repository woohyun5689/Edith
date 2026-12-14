import { describe, expect, it } from 'vitest';
import { DEFAULT_WAKE_WORD, matchWakeWord, stripWakeAcknowledgement, wakeAcknowledgement } from './wake-word';

describe('directly addressing the voice console', () => {
  it('wakes for 이디스 by itself or before a question', () => {
    expect(matchWakeWord('이 디스.', DEFAULT_WAKE_WORD)).toBe('');
    expect(matchWakeWord('이디스.', DEFAULT_WAKE_WORD)).toBe('');
    expect(matchWakeWord('이디스야.', DEFAULT_WAKE_WORD)).toBe('');
    expect(matchWakeWord('헤이, 이 디스야! 지금 몇 시야?', DEFAULT_WAKE_WORD)).toBe('지금 몇 시야?');
    expect(matchWakeWord('자비스, 안녕?', DEFAULT_WAKE_WORD)).toBeNull();
    expect(matchWakeWord('나는 이디스를 불렀어.', DEFAULT_WAKE_WORD)).toBeNull();
    expect(matchWakeWord('이디스라는 이름은 어때?', DEFAULT_WAKE_WORD)).toBeNull();
  });

  it('recognizes spoken Edith variants only as direct calls', () => {
    expect(matchWakeWord('Hey Edith, 안녕!', DEFAULT_WAKE_WORD)).toBe('안녕!');
    for (const name of ['에디스', '이디쓰', '이디수야', '이 지스야', '이비스야']) {
      expect(matchWakeWord(name + '.', DEFAULT_WAKE_WORD, true)).toBe('');
      expect(matchWakeWord(name + ', 지금 몇 시야?', DEFAULT_WAKE_WORD, true)).toBe('지금 몇 시야?');
      expect(matchWakeWord(name, DEFAULT_WAKE_WORD)).toBeNull();
      expect(matchWakeWord(name, '아리아', true)).toBeNull();
    }
    expect(matchWakeWord('Read is.', DEFAULT_WAKE_WORD, true)).toBe('');
    for (const text of ['Read is a verb.', '자비스', '디스', '비스', '키스', '이비스 호텔',
      '이지스', '이 디스플레이 켜 줘', '이 디스 플레 이를 켜 줘.', '나는 에디스가 좋아', '이디스야구단']) {
      expect(matchWakeWord(text, DEFAULT_WAKE_WORD, true)).toBeNull();
    }
  });

  it('recognizes a standalone call, vocative and an inline question', () => {
    expect(matchWakeWord('차비스.', '자비스')).toBe('');
    expect(matchWakeWord('헤이, 자 비스야! 지금 몇 시야?', '자비스')).toBe('지금 몇 시야?');
    expect(matchWakeWord('Hey Jarvis, 안녕?', '자비스')).toBe('안녕?');
  });
  it('ignores unrelated speech and mentions of the name', () => {
    for (const text of ['오늘은 날씨가 좋다.', '나는 자비스가 좋아.', '자비스라는 이름은 어때?', '자비스야구단']) {
      expect(matchWakeWord(text, '자비스')).toBeNull();
    }
  });
  it('switches exclusively to the customized word', () => {
    expect(matchWakeWord('아리아, 안녕?', '아리아')).toBe('안녕?');
    expect(matchWakeWord('자비스, 안녕?', '아리아')).toBeNull();
  });
  it('removes the spoken acknowledgement without losing an overlapping question', () => {
    expect(stripWakeAcknowledgement(wakeAcknowledgement)).toBe('');
    expect(stripWakeAcknowledgement('네 듣고있어요. 지금 몇 시야?')).toBe('지금 몇 시야?');
    expect(stripWakeAcknowledgement('지금 듣고 있어요?')).toBe('지금 듣고 있어요?');
    expect(stripWakeAcknowledgement('네, 말씀하세요.')).toBe('');
    expect(stripWakeAcknowledgement('네 말씀 하세요. 오늘 몇 시야?')).toBe('오늘 몇 시야?');
    expect(stripWakeAcknowledgement('내일 비 와?')).toBe('내일 비 와?');
  });
});
