export const DEFAULT_WAKE_WORD = '이디스';

/** Returns the question after a directly addressed name, or null for unrelated speech. */
export function matchWakeWord(transcript: string, word: string, spoken = false): string | null {
  const compact = word.normalize('NFKC').replace(/\s+/g, '');
  if (!compact) return null;
  const text = transcript.normalize('NFKC').trim();
  const aliases = compact === '자비스' ? ['자비스', '차비스', 'Jarvis']
    : compact === DEFAULT_WAKE_WORD ? [compact, 'Edith'] : [compact];
  if (spoken && compact === DEFAULT_WAKE_WORD) {
    // Keep near-sounding names behind a vocative. Never treat a fragment
    // such as "디스" or a sentence starting with "Read" as a command.
    aliases.push('에디스', '이디쓰', '이디수야', '이지스야', '이비스야');
    if (/^read\s+is[.!?]*$/iu.test(text)) return '';
    if (/^이\s+디\s*스\s+플\s*레\s*이/u.test(text)) return null;
  }
  const names = aliases.map(name => Array.from(name, ch =>
    ch.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s*')).join('|');
  const separator = '[\\s\\p{P}]';
  const address = new RegExp('^' + separator + '*(?:(?:헤이|hey)' + separator + '+)?(?:'
    + names + ')(?:\\s*[야아])?(?=$|' + separator + ')' + separator + '*', 'iu');
  const match = address.exec(text);
  return match ? text.slice(match[0].length).trim() : null;
}

export const wakeAcknowledgement = '네, 듣고 있어요.';
export const wakeReplyId = 'jarvis-wake-acknowledgement';

// The microphone stays open during the short acknowledgement so the user can interrupt it.
export function stripWakeAcknowledgement(text: string): string {
  return text.replace(/^[\s\p{P}]*(?:네[\s\p{P}]*)?(?:듣고\s*있어요|말씀\s*하세?요)(?=$|[\s\p{P}])[\s\p{P}]*/u, '').trim();
}

export function pcmWave(samples: Int16Array, rate: number): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const header = new DataView(buffer);
  const tag = (offset: number, value: string) => {
    for (let i = 0; i < value.length; i++) header.setUint8(offset + i, value.charCodeAt(i));
  };
  tag(0, 'RIFF');
  header.setUint32(4, buffer.byteLength - 8, true);
  tag(8, 'WAVE');
  tag(12, 'fmt ');
  header.setUint32(16, 16, true);
  header.setUint16(20, 1, true); // signed linear PCM
  header.setUint16(22, 1, true);
  header.setUint32(24, rate, true);
  header.setUint32(28, rate * 2, true);
  header.setUint16(32, 2, true);
  header.setUint16(34, 16, true);
  tag(36, 'data');
  header.setUint32(40, samples.byteLength, true);
  new Int16Array(buffer, 44).set(samples);
  return new Blob([buffer], { type: 'audio/wav' });
}
