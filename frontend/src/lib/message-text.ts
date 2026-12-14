/** Text helpers shared between the message renderer and voice output. */

/** Remove <think> reasoning blocks so they are neither shown nor spoken. */
export function stripThinkTags(text: string): string {
  let cleaned = text.replace(/<think>[\s\S]*?<\/think>\s*/gi, '');
  cleaned = cleaned.replace(/^[\s\S]*?<\/think>\s*/i, '');
  return cleaned.trim();
}

/**
 * Turn a (usually markdown) answer into text that sounds right when read aloud: no emphasis
 * markers, heading hashes, list bullets, link syntax, bare URLs or emoji, code blocks replaced
 * by a short note, and a pause after lines that lack final punctuation.
 */
export function toSpeakableText(text: string): string {
  let t = stripThinkTags(text);
  const korean = /[가-힣]/u.test(t);
  t = t.replace(/```[\s\S]*?```/g, korean ? ' 코드는 화면에서 확인해 주세요. ' : ' (code block omitted). ');
  t = t.replace(/`([^`]*)`/g, '$1');
  t = t.replace(/\[([^\]]+)\]\([^)]+\)/g, '$1');
  if (korean) {
    // Avoid reading an empty sources heading and separate mail/calendar fields.
    t = t.replace(/\n출처(?:\s+https?:\/\/\S+)+\s*$/u, '').replace(/[ \t]+·[ \t]+/gu, ', ');
  }
  t = t.replace(/https?:\/\/\S+/g, '');
  t = t.replace(/^\s{0,3}#{1,6}\s*/gm, '');
  t = t.replace(/^\s*(?:[-*•]|\d+[.)])\s+/gm, '');
  t = t.replace(/\*{1,3}|~~/g, '');
  t = t.replace(/(?<![\p{L}\p{N}])_+|_+(?![\p{L}\p{N}])/gu, '');
  t = t.replace(/[\p{Extended_Pictographic}️‍]/gu, '');
  const lines = t
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  // Only separate multiple lines; a single line is spoken as written.
  const sentences =
    lines.length > 1 ? lines.map((l) => (/[.!?:;。！？…]["'”’」]?$/u.test(l) ? l : `${l}.`)) : lines;
  return sentences.join(' ').replace(/\s{2,}/g, ' ').trim();
}

/** End a playback chunk at a sentence or word boundary where possible. */
export function speechChunks(text: string, limit: number): string[] {
  if (!Number.isInteger(limit) || limit < 2) throw new RangeError('Speech chunks must fit a full character');
  const chunks: string[] = [];
  let rest = text.trim();
  while (rest.length > limit) {
    const start = rest.slice(0, limit + 1);
    const sentence = start.match(/^.*[.!?。！？…]["'”’」]?(?=\s)/u)?.[0];
    let end = sentence?.length ?? start.lastIndexOf(' ');
    if (end <= 0) end = limit;
    if (/[\uD800-\uDBFF]/.test(rest[end - 1])) end--;
    chunks.push(rest.slice(0, end));
    rest = rest.slice(end).trimStart();
  }
  if (rest) chunks.push(rest);
  return chunks;
}

/** Use the device clock for simple Korean clock questions in the voice console. */
export function spokenClockAnswer(text: string, now: Date): string | undefined {
  const query = text.replace(/[\s?？!！.,。~]/g, '');
  if (/^(?:지금은?|현재는?)?몇시(?:야|냐|니|지|예요|에요|인가요|입니까)?$/.test(query)) {
    const hour = now.getHours();
    const minute = now.getMinutes();
    if (!minute && hour === 0) return '지금은 자정이에요.';
    if (!minute && hour === 12) return '지금은 정오예요.';
    const hours = ['열두', '한', '두', '세', '네', '다섯', '여섯', '일곱', '여덟', '아홉', '열', '열한'];
    const clock = '지금은 ' + (hour < 12 ? '오전 ' : '오후 ') + hours[hour % 12] + ' 시';
    if (!minute) return clock + '예요.';
    return clock + (minute === 30 ? ' 반이에요.' : ' ' + minute + '분이에요.');
  }
  if (/^(?:오늘은?)?무슨요일(?:이야|이냐|이니|이지|이에요|인가요|입니까)?$/.test(query)) {
    return '오늘은 ' + new Intl.DateTimeFormat('ko-KR', { weekday: 'long' }).format(now) + '이에요.';
  }
}
