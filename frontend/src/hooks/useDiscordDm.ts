import { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { isTauri } from '../lib/api';
import { aliasKey, dictatedDmContent, dmDecision, isDmStatusFollowUp, mentionsDiscord, parseDiscordDm, validDiscordId, type DiscordBot, type DmIntent } from '../lib/discord-dm';
import { accountChoice, accountError, searchAccountUsers, selectAccountUser, submitAccountDm, readOpenAccountDm,
  type AccountTarget, type DiscordChoice } from '../lib/discord-account';
import { useAppStore } from '../lib/store';
import type { useKoreanReadout } from './useKoreanReadout';

type Destination = ({ mode: 'account' } & AccountTarget) | { mode: 'bot'; name: string; userId: string };
type Draft = { target: Destination; content: string; nonce: string; spoken: boolean };
type Receipt = { target: Destination; messageId: string };
type Lookup = { query: string; content: string; spoken: boolean; choices: DiscordChoice[] };
const help = '“디스코드로 민수에게 10분 뒤 도착해 라고 보내줘”처럼 받는 사람과 내용을 말씀해 주세요.';

export function useDiscordDm(readout: ReturnType<typeof useKoreanReadout>) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [lookup, setLookup] = useState<Lookup | null>(null);
  const [searching, setSearching] = useState(false);
  const [notice, setNotice] = useState('');
  const [needsSetup, setNeedsSetup] = useState(false);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [sending, setSending] = useState(false);
  const [listenForReply, setListenForReply] = useState(false);
  const lastReceipt = useRef<Receipt | null>(null);
  const lastNotice = useRef('');
  const lastReply = useRef('');
  const current = useRef<Draft | null>(null);
  const pending = useRef<Lookup | null>(null);
  const preparing = useRef(false);
  const inFlight = useRef(false);
  const revision = useRef(0);
  const mounted = useRef(true);
  const changeDraft = useCallback((value: Draft | null) => { current.current = value; setDraft(value); }, []);
  const changeLookup = useCallback((value: Lookup | null) => { pending.current = value; setLookup(value); }, []);
  const reset = useCallback(() => {
    revision.current++; preparing.current = false;
    lastNotice.current = '';
    changeDraft(null); changeLookup(null); setSearching(false); setNotice(''); setNeedsSetup(false); setReceipt(null);
  }, [changeDraft, changeLookup]);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; current.current = null; pending.current = null; }; }, []);
  useEffect(() => {
    const listen = !!(draft?.spoken || (lookup?.spoken && !searching)) && !readout.activeId;
    setListenForReply(listen);
    if (listen) {
      const timer = window.setTimeout(() => setListenForReply(false), 30_000);
      return () => window.clearTimeout(timer);
    }
  }, [draft, lookup, searching, readout.activeId]);

  function say(text: string, generic = text) {
    lastReply.current = text;
    readout.speak('jarvis-discord-dm', text, false, generic);
  }
  function inform(text: string, generic = text, setup = false) {
    lastNotice.current = text;
    setNotice(text); setNeedsSetup(setup);
    say(text, generic);
  }
  function preview(target: Destination, content: string, spoken: boolean) {
    changeLookup(null); setNotice(''); setNeedsSetup(false);
    changeDraft({ target, content, nonce: crypto.randomUUID().replace(/-/g, '').slice(0, 24), spoken });
    if (!content) {
      say(target.name + '에게 어떤 메시지를 보낼까요?', '보낼 메시지 내용을 말씀해 주세요.');
      return;
    }
    say(target.name + '에게 “' + content + '”. 전송하려면 보내, 그만두려면 취소라고 말씀해 주세요.',
      '화면의 받는 사람과 내용을 확인하고 보내 또는 취소라고 말씀해 주세요.');
  }
  async function findPerson(request: Lookup, action: 'retry' | 'current' | number) {
    const attempt = ++revision.current;
    const active = () => mounted.current && revision.current === attempt && useAppStore.getState().settings.discordDmSender === 'account';
    const search = action === 'retry' ? { ...request, choices: [] } : request;
    changeLookup(search); setSearching(true); setNeedsSetup(false); preparing.current = true;
    setNotice(action === 'retry' ? 'Discord에서 이용자를 찾고 있어요…' : 'Discord에 열린 DM 상대를 확인하고 있어요…');
    try {
      if (!active()) return;
      let target: AccountTarget;
      if (action === 'retry') {
        const result = await searchAccountUsers(search.query, active);
        if (!active()) return;
        changeLookup({ ...search, choices: result.choices });
        if (!result.exact) {
          inform('보낼 상대를 선택하세요. 번호로 말씀하셔도 됩니다.');
          return;
        }
        target = await selectAccountUser(search.query, result.choices[0], false, active);
      } else if (action === 'current') {
        await invoke('open_discord_account');
        target = await readOpenAccountDm(search.query, search.choices, active);
      } else {
        const choice = search.choices[action];
        if (!choice) throw new Error('화면에 표시된 번호를 선택해 주세요.');
        target = await selectAccountUser(search.query, choice, search.choices.length > 1, active);
      }
      if (active()) preview({ mode: 'account', ...target }, search.content, search.spoken);
    } catch (error) { if (active()) inform(accountError(error)); }
    finally { if (mounted.current && revision.current === attempt) { preparing.current = false; setSearching(false); } }
  }
  const choose = (choice: 'retry' | 'current' | number) => {
    if (pending.current && !preparing.current && !inFlight.current) void findPerson(pending.current, choice);
  };
  async function decide(decision: 'send' | 'cancel') {
    if (inFlight.current) return;
    const message = current.current;
    if (decision === 'cancel') { reset(); readout.stop(); inform('DM 전송을 취소했어요.'); return; }
    if (!message?.content) return;
    reset(); readout.stop();
    const settings = useAppStore.getState().settings;
    const target = message.target;
    if (settings.discordDmSender !== target.mode) { inform('보내는 계정이 바뀌었어요. 받는 사람을 다시 말씀해 주세요.'); return; }
    if (target.mode === 'bot' && !settings.discordContacts.some(c => c.id === target.userId && aliasKey(c.alias) === aliasKey(target.name))) {
      inform('연락처가 바뀌었어요. 받는 사람을 다시 말씀해 주세요.'); return;
    }
    inFlight.current = true; lastReceipt.current = null; setSending(true); setNotice(target.name + '에게 전송 중…');
    try {
      const id = target.mode === 'account'
        ? await submitAccountDm(target, message.content, message.nonce, () => mounted.current)
        : await invoke<string>('send_discord_dm', { recipientId: target.userId, content: message.content, nonce: message.nonce });
      if (!mounted.current) return;
      if (typeof id !== 'string' || !validDiscordId(id)) {
        inform('Discord의 전송 확인을 받지 못했어요. 다시 보내기 전에 Discord 대화를 확인해 주세요.'); return;
      }
      const confirmed = { target, messageId: id };
      lastReceipt.current = confirmed; setReceipt(confirmed);
      if (target.mode === 'account') inform(target.name + '와의 Discord 대화에 새 메시지가 표시됐어요.', 'Discord 대화에 새 메시지가 표시됐어요.');
      else inform(target.name + '에게 보낸 DM을 Discord가 접수했어요.', 'Discord가 DM을 접수했어요.');
    } catch (err) {
      if (mounted.current) { const text = accountError(err); inform(text, text, target.mode === 'bot' && /토큰|사용자 ID|공유하는 서버/.test(text)); }
    } finally { inFlight.current = false; if (mounted.current) setSending(false); }
  }

  const hasContext = () => !!(current.current || pending.current || preparing.current || notice)
    || useAppStore.getState().messages.slice(-2).some(m => mentionsDiscord(m.content));
  const refersToDraft = (s: string) => !!current.current && /보내|보낼|보냈|전송|취소/u.test(s);
  const classify = (s: string) => parseDiscordDm(s) ?? (isDmStatusFollowUp(s) && hasContext() ? { kind: 'status' as const } : null);
  const followUp = (s: string) => (!!current.current && !current.current.content && !!s.trim()) || !!dmDecision(s)
    || (!!pending.current && accountChoice(s, pending.current.choices) !== null);
  const matches = (s: string) => !!classify(s) || refersToDraft(s) || (followUp(s) && hasContext());
  async function handleIntent(text: string, spoken: boolean) {
    if (inFlight.current) return true;
    const response = dmDecision(text);
    if (pending.current) {
      if (response === 'cancel') { await decide('cancel'); return true; }
      const choice = accountChoice(text, pending.current.choices);
      if (choice !== null) {
        if (!preparing.current) await findPerson(pending.current, choice);
        return true;
      }
      if (response) { inform('먼저 Discord에서 DM 상대를 확인해 주세요.'); return true; }
    }
    const waiting = current.current;
    if (waiting && !waiting.content && response !== 'cancel') {
      const next = classify(text);
      if (response || next?.kind === 'status') { inform('먼저 보낼 문구를 말씀하거나 입력해 주세요.'); return true; }
      if (!next) {
        const content = dictatedDmContent(text);
        if (!content || content.length > 2000) { inform('보낼 메시지를 2,000자 이내로 말씀해 주세요.'); return true; }
        preview(waiting.target, content, spoken || waiting.spoken); return true;
      }
    }
    if (current.current && response) { await decide(response); return true; }
    if (preparing.current && response) { if (response === 'cancel') await decide('cancel'); return true; }
    if (response && hasContext()) {
      if (receipt) inform('이미 확인한 메시지예요. Discord 대화를 확인해 주세요.');
      else if (needsSetup) say('Discord 설정을 먼저 확인해 주세요.');
      else inform('전송할 DM 초안이 없어요. 받는 사람과 내용을 다시 말씀해 주세요.');
      return true;
    }
    const intent = classify(text);
    if (intent?.kind === 'status' && (needsSetup || preparing.current || pending.current)) {
      say('아직 전송을 확인한 메시지가 없어요. 화면의 안내를 확인해 주세요.'); return true;
    }
    if (current.current && (intent?.kind === 'status' || (!intent && refersToDraft(text)))) {
      inform('아직 이 DM을 보내지 않았어요. 보내려면 “보내”, 그만두려면 “취소”라고 말씀하세요.'); return true;
    }
    if (!intent) { if (current.current || pending.current || preparing.current || notice) reset(); return false; }
    reset();
    if (!isTauri()) { inform('이디스 데스크톱 앱에서 Discord DM을 열어 주세요.'); return true; }
    if (intent.kind === 'status') {
      const last = lastReceipt.current;
      if (last) { setReceipt(last); inform('이 창에서 마지막으로 전송을 확인한 상대는 ' + last.target.name + '입니다.', '마지막 전송 확인을 화면에 표시했어요.'); }
      else inform('이 창에서 전송을 확인한 Discord DM이 없어요.');
      return true;
    }
    if (intent.kind !== 'compose' && intent.kind !== 'person') { inform(help); return true; }
    return prepare(intent, spoken);
  }
  async function handle(text: string, spoken: boolean): Promise<string | null> {
    lastReply.current = '';
    if (!await handleIntent(text, spoken)) return null;
    return lastReply.current || 'Discord 화면에서 요청을 확인해 주세요.';
  }
  async function prepare(intent: Extract<DmIntent, {kind: 'compose' | 'person'}>, spoken: boolean) {
    const content = intent.kind === 'compose' ? intent.content : '';
    if (content.length > 2000) { inform('Discord DM은 2,000자 이내로 말씀해 주세요.'); return true; }
    if (useAppStore.getState().settings.discordDmSender === 'account') {
      const query = intent.alias.replace(/^@/, '').trim();
      if (!query || query.length > 100) { inform('Discord에 표시되는 이용자 이름을 말씀해 주세요.'); return true; }
      await findPerson({ query, content, spoken, choices: [] }, 'retry'); return true;
    }
    const attempt = revision.current;
    preparing.current = true; setNotice('Discord 봇 연결을 확인하고 있어요…');
    try {
      const bot = await invoke<DiscordBot | null>('discord_bot_account');
      if (!mounted.current || revision.current !== attempt) return true;
      if (!bot) { const m = '봇이 연결되지 않아 DM을 보내지 않았어요. Discord 설정에서 보내는 계정을 확인해 주세요.'; inform(m, m, true); return true; }
      const contacts = useAppStore.getState().settings.discordContacts.filter(c => aliasKey(c.alias) === aliasKey(intent.alias));
      if (contacts.length !== 1) {
        inform('설정의 Discord 탭에 “' + intent.alias + '”의 별명과 사용자 ID를 등록해 주세요.', 'Discord 연락처의 별명을 확인해 주세요.', true);
        return true;
      }
      preview({ mode: 'bot', name: contacts[0].alias, userId: contacts[0].id }, content, spoken);
    } catch (error) { if (mounted.current && revision.current === attempt) { const m = accountError(error); inform(m, m, true); } }
    finally { if (revision.current === attempt) preparing.current = false; }
    return true;
  }
  async function prepareDraft(alias: string, content: string, spoken: boolean, signal: AbortSignal) {
    signal.throwIfAborted();
    if (inFlight.current || preparing.current || current.current || pending.current) return '먼저 화면에 열린 DM 요청을 확인해 주세요.';
    reset();
    const cancel = () => reset();
    signal.addEventListener('abort', cancel, { once: true });
    try {
      await prepare({kind: 'compose', alias, content}, spoken);
      signal.throwIfAborted();
      const draft = current.current as Draft | null;
      return draft ? draft.target.name + '에게 보낼 초안이 열렸어요. 받는 사람과 내용을 확인해 주세요.'
        : lastNotice.current || 'Discord 창에서 받는 사람을 확인해 주세요.';
    } finally {
      signal.removeEventListener('abort', cancel);
    }
  }
  return { draft, lookup, searching, notice, receipt, needsSetup, sending, listenForReply, choose, decide, reset, handle, matches, followUp, prepareDraft };
}
