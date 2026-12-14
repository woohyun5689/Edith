export type DiscordContact = { alias: string; id: string };
export type DiscordBot = { id: string; name: string; environment: boolean };
export type DmIntent = { kind: 'help' | 'status' } | { kind: 'person'; alias: string } | { kind: 'compose'; alias: string; content: string };

export const aliasKey = (alias: string) => alias.normalize('NFKC').replace(/\s+/gu, '').toLocaleLowerCase('ko');
export const validDiscordId = (id: string) => /^[1-9]\d{0,19}$/u.test(id) && BigInt(id) <= 18446744073709551615n;

export function validContacts(value: unknown): DiscordContact[] {
  if (!Array.isArray(value)) return [];
  return value.filter(c => c && typeof c.alias === 'string' && c.alias.trim()
    && typeof c.id === 'string' && validDiscordId(c.id));
}

const platform = '(?:디스\\s*코드|discord)';
const direct = '(?:디\\s*[엠앰]|DM|다이렉트\\s*메[시세]지)';
const via = '(?:으로|에서|로|에|을|를)?';
const route = '(?:' + platform + via + '(?:\\s*(?:' + direct + '|메[시세]지)' + via + ')?|' + direct + via + ')';
const before = new RegExp('^' + route + '[\\s,:，：]+', 'iu');
const after = new RegExp('(?:^|\\s+)' + route + '$', 'iu');
const routeOnly = new RegExp('^' + route + '$', 'iu');
const quotedMessage = /^["“‘'「]([\s\S]*)["”’'」]\s*(?:이?라고|하고|고|을|를)?$/u;
const explicit = /디스\s*코드|(?<![a-z0-9])discord(?![a-z0-9])|디\s*[엠앰]|(?<![a-z0-9])dm(?![a-z0-9])|다이렉트\s*메[시세]지/iu;
const receiptQuery = /(?:보냈|전송했|전송됐|전송되었|발송됐)(?:어|어요|나요|니|는지\s*확인해\s*줘)[\s.!?。！？~]*$/u;
const imperative = /(?:보내|전해|물어\s*봐|(?:전송|발송|전달)(?:\s*해)?)(?:\s*(?:줘요?|주세요|줄래요?|줄\s*수\s*있(?:어|어요|나요)|봐요?))?[\s.!?。！？~]*$/iu;

export const mentionsDiscord = (text: string) => explicit.test(text);
export function isDmStatusFollowUp(text: string): boolean {
  const query = text.trim().replace(/^(?:아까|방금|이미|정말)\s*/u, '');
  return receiptQuery.exec(query)?.index === 0;
}

export function parseDiscordDm(input: string): DmIntent | null {
  const raw = input.trim();
  const outsideQuotes = raw.replace(/https?:\/\/\S+|["“‘'「][\s\S]*?["”’'」]/giu, ' ');
  if (!mentionsDiscord(outsideQuotes)) return null;
  if (receiptQuery.test(raw)) return { kind: 'status' };
  if (before.test(raw)) {
    const person = /^(.+?)(?:을|를)?\s+찾아\s*(?:줘요?|주세요|줄래요?)?[\s.!?。！？]*$/u.exec(raw.replace(before, ''));
    if (person) return { kind: 'person', alias: person[1].trim() };
  }
  const end = imperative.exec(raw);
  if (!end) return null;
  let body = raw.slice(0, end.index).trim();
  const prefix = before.test(body);
  if (prefix) body = body.replace(before, '').trim();
  const recipient = (prefix ? /^(.+?)(?:을|를)?\s+찾아서\s+([\s\S]*)$/u.exec(body) : null)
    ?? /^(.+?)(?:에게|한테|께)\s*[,，:：]?\s*([\s\S]*)$/u.exec(body);
  if (!recipient) return { kind: 'help' };
  let content = recipient[2].trim();
  if (routeOnly.test(content) && !prefix) return { kind: 'person', alias: recipient[1].trim() };
  if (!prefix) {
    if (before.test(content)) content = content.replace(before, '').trim();
    else if (after.test(content)) content = content.replace(after, '').trim();
    else return { kind: 'help' };
  }
  const quoted = quotedMessage.exec(content) || (prefix && before.test(content) ? quotedMessage.exec(content.replace(before, '')) : null);
  if (quoted) content = quoted[1];
  else if (/^물어/u.test(end[0]) && /냐고$/u.test(content)) content = content.replace(/냐고$/u, '냐?');
  else content = content.replace(/([달으])라고$/u, '$1라').replace(/\s*이?라고$/u, '').replace(/([다자])고$/u, '$1').trim();
  return content.trim() ? { kind: 'compose', alias: recipient[1].trim(), content } : { kind: 'person', alias: recipient[1].trim() };
}

export function dictatedDmContent(text: string): string {
  const end = imperative.exec(text.trim());
  if (end) {
    const body = text.trim().slice(0, end.index).trim();
    const quoted = quotedMessage.exec(body);
    if (quoted) return quoted[1];
    if (/^물어/u.test(end[0]) && /냐고$/u.test(body)) return body.replace(/냐고$/u, '냐?');
    if (/이?라고$/u.test(body)) return body.replace(/\s*이?라고$/u, '');
  }
  return text.trim();
}

export function dmDecision(input: string): 'send' | 'cancel' | null {
  const text = input.trim().replace(/[.!?。！？,，~]/gu, '').replace(/\s+/gu, '');
  if (/^(?:응|네|그래)?(?:지금|그대로|그렇게|그내용으로)?(?:보내(?:줘요?|주세요)?|전송(?:해(?:줘요?|주세요)?)?)$/u.test(text)) return 'send';
  if (/^(?:취소(?:해(?:줘요?|주세요)?)?|보내지마(?:세요)?|안보낼래)$/u.test(text)) return 'cancel';
  return null;
}
