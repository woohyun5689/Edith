import { invoke } from '@tauri-apps/api/core';
import { validDiscordId } from './discord-dm';

export type DiscordChoice = { key: string; label: string; names: string[] };
export type AccountTarget = { channelId: string; name: string; label: string };
type AccountScreen = {
  kind: string; message?: string; choices?: DiscordChoice[]; more?: boolean;
  channelId?: string; name?: string; oldChannel?: string; expectedChannel?: string;
  before?: string; messageId?: string;
};
type Active = () => boolean;
const sleep = (ms: number) => new Promise<void>(resolve => window.setTimeout(resolve, ms));
const sameName = (a: string, b: string) => a.normalize('NFKC').trim().replace(/^@/, '').toLowerCase()
  === b.normalize('NFKC').trim().replace(/^@/, '').toLowerCase();
export function accountChoice(text: string, choices: DiscordChoice[]): 'retry' | 'current' | number | null {
  const phrase = text.trim().replace(/[.!?。！？]/gu, '').replace(/\s+/gu, '');
  if (/^(?:다시찾기|다시찾아(?:줘)?|로그인했어(?:요)?)$/u.test(phrase)) return 'retry';
  if (/^(?:열린(?:DM|디엠|대화)확인|이대화확인|선택했어(?:요)?)$/iu.test(phrase)) return 'current';
  const ordinals = ['일|첫|첫째|한', '이|두|둘째', '삼|세|셋째', '사|네|넷째', '오|다섯', '육|여섯', '칠|일곱', '팔|여덟', '구|아홉', '십|열'];
  const ordinal = ordinals.findIndex((word, i) => new RegExp('^(?:' + (i + 1) + '|' + word + ')(?:번|번째)(?:으로|로|선택)?$','u').test(phrase));
  if (ordinal >= 0 && ordinal < choices.length) return ordinal;
  const matches = choices.map((c, i) => c.names.some(n => sameName(n, text)) ? i : -1).filter(i => i >= 0);
  return matches.length === 1 ? matches[0] : null;
}
export const accountError = (error: unknown) => error instanceof Error ? error.message
  : typeof error === 'string' ? error : 'Discord 패널의 상태를 확인해 주세요.';

async function step(action: Record<string, string | boolean>, active: Active): Promise<AccountScreen> {
  if (!active()) throw new Error('취소됐어요.');
  const status = await invoke<AccountScreen>('discord_account_step', { action });
  if (!active()) throw new Error('취소됐어요.');
  if (status.kind === 'login') throw new Error('메인 창의 Discord에 직접 로그인한 뒤 다시 찾기를 눌러 주세요.');
  if (status.kind === 'error') throw new Error(status.message || 'Discord 패널의 상태를 확인해 주세요.');
  return status;
}

async function until(read: () => Promise<AccountScreen>, accept: (screen: AccountScreen) => boolean,
  timeout: number, failure: string): Promise<AccountScreen> {
  const end = Date.now() + timeout;
  do {
    const screen = await read();
    if (accept(screen)) return screen;
    await sleep(175);
  } while (Date.now() < end);
  throw new Error(failure);
}

export async function searchAccountUsers(query: string, active: Active) {
  await invoke('open_discord_account');
  await until(() => step({ op: 'openSearch' }, active), s => s.kind === 'opened', 8500,
    'Discord가 준비되면 다시 찾기를 눌러 주세요.');
  await until(() => step({ op: 'type', query }, active), s => s.kind === 'typed', 3000,
    'Discord에서 Ctrl+K로 빠른 전환기를 열고 다시 찾기를 눌러 주세요.');
  const typedAt = Date.now();
  let previous = '', stableSince = 0, refreshed = false;
  const found = await until(() => {
    const refresh = !refreshed && !previous && Date.now() - typedAt >= 3200;
    if (refresh) refreshed = true;
    return step({ op: 'search', query, refresh }, active);
  }, s => {
    if (!s.choices?.length) { previous = ''; return false; }
    const keys = JSON.stringify(s.choices.map(c => c.key));
    if (keys !== previous) { previous = keys; stableSince = Date.now(); return false; }
    return Date.now() - stableSince >= 400;
  }, 11000, 'Discord 검색에서 일치하는 이용자를 찾지 못했어요. @사용자명을 말하거나 상대의 DM을 열어 주세요.');
  const choices = found.choices!;
  return { choices, exact: !found.more && choices.length === 1 && choices[0].names.some(n => sameName(n, query)) };
}

export async function selectAccountUser(query: string, choice: DiscordChoice, ambiguous: boolean, active: Active): Promise<AccountTarget> {
  const picked = await step({ op: 'pick', query, choice: choice.key }, active);
  if (picked.kind !== 'picked') throw new Error('Discord에서 검색 결과를 다시 확인해 주세요.');
  await sleep(300);
  const target = await until(() => step({ op: 'current' }, active), s => {
    if (s.kind !== 'ready' || !s.channelId || !validDiscordId(s.channelId) || !s.name) return false;
    if (!choice.names.some(n => sameName(n, s.name!))) return false;
    if (picked.expectedChannel) return s.channelId === picked.expectedChannel;
    return !ambiguous || s.channelId !== picked.oldChannel;
  }, 4500, '선택한 이용자와 열린 DM을 대조하지 못했어요. Discord에서 상대를 확인한 뒤 열린 DM 확인을 눌러 주세요.');
  return { channelId: target.channelId!, name: target.name!, label: choice.label };
}

export async function readOpenAccountDm(query: string, choices: DiscordChoice[], active: Active): Promise<AccountTarget> {
  const now = await step({ op: 'current' }, active);
  if (now.kind !== 'ready' || !now.name || !now.channelId || !validDiscordId(now.channelId)) {
    throw new Error('Discord에서 상대방과의 1:1 대화를 먼저 열어 주세요.');
  }
  if (!sameName(now.name, query) && !choices.some(c => c.names.some(n => sameName(n, query))
    && c.names.some(n => sameName(n, now.name!)))) throw new Error('열린 DM의 상대와 요청한 이름이 달라요. 상대의 표시 이름을 다시 확인해 주세요.');
  return { name: now.name, channelId: now.channelId, label: now.name };
}

export async function submitAccountDm(target: AccountTarget, content: string, nonce: string, active: Active) {
  const data = { channelId: target.channelId, name: target.name, content };
  const first = await step({ op: 'submit', ...data, nonce }, active);
  if (first.kind !== 'submitted' || !first.before) throw new Error('전송 동작을 확인할 수 없어요. Discord에서 확인해 주세요.');
  let inEditor = false, candidate = '', firstSeen = 0;
  const end = Date.now() + 5000;
  do {
    await sleep(250);
    const screen = await step({ op: 'check', ...data, before: first.before }, active);
    if (screen.kind === 'shown' && screen.messageId && validDiscordId(screen.messageId)) {
      if (screen.messageId === candidate && Date.now() - firstSeen >= 800) return candidate;
      if (screen.messageId !== candidate) { candidate = screen.messageId; firstSeen = Date.now(); }
    } else {
      candidate = '';
    }
    inEditor = screen.kind === 'inEditor';
  } while (Date.now() < end);
  throw new Error(inEditor ? '문구가 아직 Discord 입력칸에 있어요. 문구를 확인하고 Enter로 보내세요.'
    : 'Discord 대화에 새 메시지가 표시됐는지 확인하지 못했어요. 다시 보내기 전에 Discord 대화를 확인해 주세요.');
}
