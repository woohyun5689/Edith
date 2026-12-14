import { useCallback, useEffect, useEffectEvent, useLayoutEffect, useMemo, useRef, useState, type RefCallback } from 'react';
import { useSearchParams } from 'react-router';
import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { Activity, AppWindow, Cpu, FolderOpen, Gamepad2, MessageSquareText, MessagesSquare, Mic, MonitorPlay, Plus, Settings, Square, Volume2, X } from 'lucide-react';
import { InputArea, type ComposerControls } from '../components/Chat/InputArea';
import { Reactor } from '../components/Voice/Reactor';
import { MediaPane } from '../components/Voice/MediaPane';
import { ConsoleInput } from '../components/Voice/ConsoleInput';
import { DevicePerformance, DeviceSummary } from '../components/Voice/DevicePerformance';
import { DashboardBriefing } from '../components/Voice/DashboardBriefing';
import { DiscordPanel } from '../components/Voice/DiscordPanel';
import { useConsoleWake, useVoiceWindowState } from '../components/Voice/VoiceWakeProvider';
import { useVoiceMediaHost } from '../hooks/useVoiceMedia';
import { useDevicePerformance } from '../hooks/useDevicePerformance';
import { useGameMode } from '../hooks/useGameMode';
import { ConsoleSettings, type ConsoleTab } from '../components/Voice/ConsoleSettings';
import { AnswerText } from '../components/Voice/AnswerText';
import { GoogleWorkspacePanel } from '../components/Voice/GoogleWorkspacePanel';
import { useKoreanReadout } from '../hooks/useKoreanReadout';
import { useSpeech } from '../hooks/useSpeech';
import { useDiscordDm } from '../hooks/useDiscordDm';
import { usePalmWake } from '../hooks/usePalmWake';
import { useVoiceDesktop } from '../hooks/useVoiceDesktop';
import { apiFetch, isLocalApiBase, isTauri } from '../lib/api';
import { useAppStore } from '../lib/store';
import { matchWakeWord, wakeAcknowledgement, wakeReplyId } from '../lib/wake-word';
import { channelNameReply, parseYouTubeCommand, recentVideoRequest } from '../lib/youtube';
import { googleQuestion } from '../lib/google-questions';
import { parseDiscordDm } from '../lib/discord-dm';
import { registerConsoleTools, type ConsoleAction } from '../lib/desktop-assistant';
import { PET_OPEN_CHAT_EVENT, petActivity, startPetVoiceCaption, type PetActivity, type PetVoiceCaption } from '../lib/desktop-pet';
import './voice-console.css';
import './voice-hud.css';

const shortTime = new Intl.DateTimeFormat('ko-KR', { hour12: false, hour: '2-digit', minute: '2-digit' });
const dateFormat = new Intl.DateTimeFormat('ko-KR', { year: 'numeric', month: '2-digit', day: '2-digit', weekday: 'short' });

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    let timer: number;
    function schedule() {
      timer = window.setTimeout(() => {
        setNow(new Date());
        schedule();
      }, 60000 - Date.now() % 60000);
    }
    schedule();
    return () => window.clearTimeout(timer);
  }, []);
  return <time className="jv-clock" dateTime={now.toISOString()} title={dateFormat.format(now)}>{shortTime.format(now)}</time>;
}

type VoicePageProps = { updateSlot?: RefCallback<HTMLDivElement> };
type DashboardTool = 'workspace' | 'performance';

function VoiceConsole({ input, setInput, rememberVoiceDraft, takeVoiceDraft, send, stop, busy, ready, updateSlot }: ComposerControls & VoicePageProps) {
  const messages = useAppStore(s => s.messages);
  const selectedModel = useAppStore(s => s.selectedModel);
  const createConversation = useAppStore(s => s.createConversation);
  const idleMotion = useAppStore(s => s.settings.idleMotion);
  const [online, setOnline] = useState<boolean | null>(null);
  const gameMode = useGameMode(online === true);
  const [note, setNote] = useState('');
  const wakeWord = useAppStore(s => s.settings.wakeWord);
  const readout = useKoreanReadout();
  const { visible, backgroundEnabled } = useVoiceWindowState();
  const desktop = useVoiceDesktop(visible);
  const dm = useDiscordDm(readout);
  const endOfSpeech = useRef<() => void>(() => {});
  const mic = useSpeech({ language: 'ko', onEndOfSpeech: () => endOfSpeech.current() });
  const log = useRef<HTMLDivElement>(null);
  const followLog = useRef(true);
  const [activeTool, setActiveTool] = useState<DashboardTool | null>(null);
  const [discordOpen, setDiscordOpen] = useState(false);
  const showDashboard = !activeTool && !discordOpen;
  const localWorkspace = isLocalApiBase();
  const workspaceToggle = useRef<HTMLButtonElement>(null);
  const performanceToggle = useRef<HTMLButtonElement>(null);
  const discordToggle = useRef<HTMLButtonElement>(null);
  const chatInput = useRef<HTMLInputElement>(null);
  const menu = useRef<HTMLDialogElement>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [menuTab, setMenuTab] = useState<ConsoleTab>('voice');
  const [params, setParams] = useSearchParams();
  const openServices = (tab?: 'discord') => {
    void invoke('show_voice_services', { tab }).catch(() => setNote('연결 서비스 창을 열 수 없어요.'));
  };
  const openDiscord = useCallback(() => {
    if (menu.current?.open) menu.current.close();
    setMenuOpen(false);
    setActiveTool(null);
    setDiscordOpen(true);
  }, []);
  function openDiscordViewer() {
    if (!isTauri()) { openDiscord(); return; }
    if (menu.current?.open) menu.current.close();
    setMenuOpen(false);
    openServices('discord');
  }
  const closeDiscord = useCallback(() => {
    if (dm.sending) return;
    setDiscordOpen(false);
    discordToggle.current?.focus({ preventScroll: true });
  }, [dm.sending]);
  useEffect(() => {
    if (!isTauri()) return;
    let disposed = false;
    const petSubscription = listen(PET_OPEN_CHAT_EVENT, () => {
      if (disposed) return;
      requestAnimationFrame(() => chatInput.current?.focus({ preventScroll: true }));
    }).catch(() => undefined);
    const discordSubscription = listen('jarvis-open-account-discord', () => {
      if (!disposed) openDiscord();
    }, { target: 'main' }).catch(() => undefined);
    return () => {
      disposed = true;
      void petSubscription.then(unlisten => unlisten?.());
      void discordSubscription.then(unlisten => unlisten?.());
    };
  }, [openDiscord]);
  const closeTool = useCallback(() => {
    const trigger = { workspace: workspaceToggle, performance: performanceToggle };
    if (activeTool) trigger[activeTool].current?.focus({ preventScroll: true });
    setActiveTool(null);
  }, [activeTool]);
  const toggleTool = (next: DashboardTool) => {
    if (discordOpen && dm.sending) return;
    if (activeTool === next) { closeTool(); return; }
    setDiscordOpen(false);
    setActiveTool(next);
  };
  const openMenu = (tab: ConsoleTab) => {
    if (discordOpen && dm.sending) return;
    if (!dm.sending && !dm.receipt && (dm.draft || dm.notice)) { readout.stop(); dm.reset(); }
    setDiscordOpen(false);
    setMenuTab(tab);
    if (menu.current && !menu.current.open) menu.current.showModal();
    setMenuOpen(true);
  };
  useEffect(() => {
    if (params.get('settings') !== 'discord') return;
    setDiscordOpen(false);
    setMenuTab('discord');
    if (menu.current && !menu.current.open) menu.current.showModal();
    setMenuOpen(true);
    const next = new URLSearchParams(params);
    next.delete('settings');
    setParams(next, { replace: true });
  }, [params, setParams]);
  const dashboardVisible = visible && showDashboard;
  const readings = useDevicePerformance(visible && (showDashboard || activeTool === 'performance' || menuOpen));
  const { media, apply: applyMedia } = useVoiceMediaHost(desktop.detached, readout.stop, desktop.toggle);
  const runTool = useEffectEvent(async (action: ConsoleAction, signal: AbortSignal, spoken: boolean) => {
    signal.throwIfAborted();
    if (action.name === 'discord') return dm.prepareDraft(action.recipient, action.content, spoken, signal);
    let command = action.command;
    if (media?.needsChannelName && media.request.kind === 'latest' && (command.kind === 'search' || command.kind === 'latest')) {
      const turns = useAppStore.getState().messages;
      const question = turns[turns.length - 1];
      const previous = turns[turns.length - 2];
      const subject = command.kind === 'latest' ? command.channel : command.query;
      if (previous?.localSource === 'youtube' && question?.role === 'user') {
        const words = (matchWakeWord(question.content, wakeWord) ?? question.content).trim().replace(/[.!?。！？]+$/u, '').trim();
        if (words.normalize('NFKC') === subject.normalize('NFKC')) {
          command = {...media.request, channel: words};
        }
      }
    }
    if (command.kind !== 'close' && desktop.detached) await desktop.openMedia(false);
    signal.throwIfAborted();
    return applyMedia(command, signal);
  });
  useEffect(() => registerConsoleTools((...args) => runTool(...args)), []);

  // Keep the connection status current for commands spoken from the tray.
  const monitorConnection = visible || backgroundEnabled;
  useEffect(() => {
    if (!monitorConnection) return;
    const controller = new AbortController();
    let sampling = false;
    async function poll() {
      if (sampling || controller.signal.aborted) return;
      sampling = true;
      try {
        const connected = await apiFetch('/health', { signal: controller.signal })
          .then(async res => res.ok && (await res.json()).status === 'ok').catch(() => false);
        if (controller.signal.aborted) return;
        setOnline(connected);
      } finally { sampling = false; }
    }
    void poll();
    const timer = window.setInterval(poll, 4000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [monitorConnection]);

  const scrollToLatest = useCallback(() => {
    if (followLog.current && log.current) log.current.scrollTop = log.current.scrollHeight;
  }, []);
  useLayoutEffect(scrollToLatest, [scrollToLatest, messages, dm.draft, dm.lookup, dm.notice, dm.receipt]);
  useEffect(() => {
    if (!log.current) return;
    const observer = new ResizeObserver(scrollToLatest);
    observer.observe(log.current);
    return () => observer.disconnect();
  }, [scrollToLatest]);

  const canSend = ready && online !== false;
  const voiceReady = canSend || (isTauri() && online === true);
  const listening = mic.state === 'recording';
  const recognizing = mic.state === 'transcribing';
  const waitingForMic = mic.state === 'requesting';
  const lastMessage = messages[messages.length - 1];
  const recentMedia = lastMessage?.localSource === 'youtube' || (!lastMessage?.localSource && !!recentVideoRequest(messages));
  const awaitingChannel = !!media?.needsChannelName && recentMedia && media.request.kind === 'latest';
  const mediaCommand = useCallback((text: string, transcribed = false) => {
    const context = awaitingChannel && media?.request.kind === 'latest'
      ? {kind: 'prompt' as const, forChannel: true, upload: media.request.upload, day: media.request.day} : media?.request;
    return parseYouTubeCommand(matchWakeWord(text, wakeWord, transcribed) ?? text, context, transcribed, recentMedia);
  }, [wakeWord, media, recentMedia, awaitingChannel]);
  const isGoogleQuestion = useCallback((text: string) =>
    localWorkspace && !!googleQuestion(matchWakeWord(text, wakeWord) ?? text, lastMessage), [localWorkspace, wakeWord, lastMessage]);
  const sendAndRead = useCallback(async (text?: string, transcribed = text !== undefined, voiceCaption?: PetVoiceCaption) => {
    const utterance = text ?? input;
    const caption = voiceCaption ?? (text === undefined ? takeVoiceDraft(utterance) : undefined);
    const addressed = matchWakeWord(utterance, wakeWord, transcribed) ?? utterance;
    const google = isGoogleQuestion(addressed);
    const legacyMedia = !canSend || !localWorkspace || media?.request.kind === 'prompt';
    const name = awaitingChannel && media?.request.kind === 'latest' ? channelNameReply(addressed) : undefined;
    const command = google || parseDiscordDm(addressed) ? null
      : name && media?.request.kind === 'latest' ? { ...media.request, channel: name }
      : legacyMedia ? mediaCommand(utterance, transcribed) : null;
    if (google || command) {
      if (dm.draft || dm.lookup || dm.notice) dm.reset();
    } else if (addressed) {
      if (text === undefined && dm.matches(addressed)) setInput('');
      const dmIntent = parseDiscordDm(addressed);
      if (!canSend || !localWorkspace || dmIntent?.kind !== 'help' || dm.draft || dm.lookup) {
        const dmReply = await dm.handle(addressed, transcribed);
        if (dmReply) { caption?.finish(dmReply); return; }
      }
    }
    if (command) {
      const answer = await send(text, true, { source: 'youtube', run: async signal => {
        if (command.kind !== 'close' && desktop.detached) void desktop.openMedia(false);
        return applyMedia(command, signal);
      } }, caption);
      if (answer && command.kind === 'prompt') readout.speak(answer.id, answer.content);
      return;
    }
    if (addressed && media?.request.kind === 'prompt') void applyMedia({ kind: 'close' });
    const answer = await send(text, true, undefined, caption);
    if (answer && answer.localSource !== 'youtube') readout.speak(answer.id, answer.content);
  }, [input, takeVoiceDraft, wakeWord, canSend, localWorkspace, awaitingChannel, dm, setInput, media, mediaCommand, isGoogleQuestion, applyMedia, desktop.detached, desktop.openMedia, send, readout.speak]);
  useEffect(() => {
    const command = useAppStore.getState().pendingConsoleCommand;
    if (command) {
      useAppStore.setState({ pendingConsoleCommand: null });
      void sendAndRead(command.text, false, command.caption);
    }
  }, [sendAndRead]);
  const wake = useConsoleWake({
    settingsOpen: menuOpen,
    petActivity: petActivity({
      listening,
      speaking: readout.speaking,
      processing: busy || recognizing || readout.loading || dm.sending,
    }),
    paused: dm.sending || mic.state !== 'idle'
      || (!!readout.activeId && readout.activeId !== wakeReplyId),
    acceptFollowUp: dm.listenForReply ? dm.followUp : undefined,
    onAddressed: () => {
      if (menu.current?.open) {
        menu.current.close();
        setMenuOpen(false);
      }
    },
    onWake: () => {
      setNote('');
      startPetVoiceCaption(wakeWord)?.finish(wakeAcknowledgement);
      if (!readout.enabled || !readout.available) return false;
      readout.speak(wakeReplyId, wakeAcknowledgement);
      return true;
    },
    onQuestion: async text => {
      const caption = startPetVoiceCaption(text);
      if (busy || dm.sending) {
        caption?.finish('앞 요청을 처리 중이에요. 잠시 후 다시 말씀해 주세요.');
        return;
      }
      if (!canSend && !dm.matches(text) && !mediaCommand(text, true) && !isGoogleQuestion(text)) {
        if (dm.draft) dm.reset();
        const note = '인식한 문장을 입력란에 넣었어요. 대화 모델이 준비되면 보낼 수 있어요.';
        rememberVoiceDraft(text, caption);
        setInput(text); setNote(note); caption?.finish(note); return;
      }
      followLog.current = true;
      setNote('');
      readout.stop();
      await sendAndRead(text, true, caption);
    },
  });
  const armed = wake.phase === 'armed';
  const palm = usePalmWake(
    !gameMode.enabled && online === true && mic.available && mic.state === 'idle' && !armed && !menuOpen && showDashboard && !busy && !dm.sending && !readout.activeId,
    () => { setNote(''); void mic.startRecording(); },
  );
  const finishRecording = useCallback(async () => {
    try {
      const text = await mic.stopRecording();
      if (!text) return;
      const caption = startPetVoiceCaption(text);
      followLog.current = true;
      setNote('');
      const local = dm.matches(matchWakeWord(text, wakeWord, true) ?? text) || !!mediaCommand(text, true) || isGoogleQuestion(text);
      if (input.trim() || (!canSend && !local) || busy || dm.sending) {
        const note = '인식한 문장을 입력란에서 확인한 뒤 보내세요.';
        rememberVoiceDraft(text, caption);
        setInput([input.trim(), text].filter(Boolean).join(' '));
        setNote(note);
        caption?.finish(note);
        return;
      }
      await sendAndRead(text, true, caption);
    } catch { /* The microphone hook supplies the visible error. */ }
  }, [busy, canSend, dm.matches, dm.sending, input, wakeWord, mediaCommand, isGoogleQuestion, mic.stopRecording, rememberVoiceDraft, sendAndRead, setInput]);
  useEffect(() => { endOfSpeech.current = () => { void finishRecording(); }; }, [finishRecording]);

  const micAction = useCallback(() => {
    setNote('');
    if (armed) { wake.cancel(); readout.stop(); return; }
    if (listening) { void finishRecording(); return; }
    if (busy) { stop(); return; }
    if (readout.activeId) { readout.stop(); return; }
    if (recognizing || waitingForMic || !mic.available || !voiceReady || dm.sending) return;
    readout.stop();
    void mic.startRecording();
  }, [armed, busy, voiceReady, dm.sending, finishRecording, listening, mic.available, mic.startRecording, readout.activeId, readout.stop, recognizing, stop, waitingForMic, wake.cancel]);

  useEffect(() => {
    function keydown(event: KeyboardEvent) {
      if (event.repeat || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key === 'F11' && desktop.available) {
        event.preventDefault();
        if (!document.querySelector('dialog[open]')) desktop.toggle();
        return;
      }
      if (document.querySelector('dialog[open]')) return;
      if (event.key === 'Escape') {
        if (mic.state !== 'idle') mic.cancelRecording();
        else if (armed) { wake.cancel(); readout.stop(); }
        else if (readout.activeId) readout.stop();
        else if (busy) stop();
        else if (activeTool) closeTool();
        else if (discordOpen) closeDiscord();
        return;
      }
      if (event.code !== 'Space' || event.shiftKey || !(event.target instanceof Element)) return;
      if (event.target.closest('input,textarea,button,a,select,.jv-chat-thread,.jv-briefing,[contenteditable="true"],[role="dialog"]') || document.querySelector('[aria-modal="true"]')) return;
      event.preventDefault();
      micAction();
    }
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [armed, busy, activeTool, closeTool, discordOpen, closeDiscord, desktop.available, desktop.toggle, mic.cancelRecording, mic.state, micAction, readout.activeId, readout.stop, stop, wake.cancel]);

  const watching = wake.phase === 'watching' && wake.enabled;
  const wakeLabel = !wake.enabled ? '호출어 꺼짐'
    : wake.phase === 'starting' ? '마이크 연결 중'
    : wake.phase === 'unavailable' ? '마이크 연결 확인'
    : !watching ? '호출 일시 정지'
    : wake.activity === 'hearing' ? '소리 감지'
    : wake.activity === 'checking' ? '호출어 확인 중'
    : wake.activity === 'silent' ? '호출 대기 · 무음'
    : wake.word.length <= 8 ? wake.word + ' 호출 대기' : '호출어 대기 중';
  const hearingWake = watching && wake.activity === 'hearing';
  const mode: PetActivity = listening || armed || hearingWake ? 'listening' : busy || recognizing || readout.loading ? 'processing' : readout.speaking ? 'speaking' : 'idle';
  const modeLabel = armed ? (wake.activity === 'checking' ? '질문 인식 중' : '말씀하세요') : hearingWake ? wakeLabel
    : { idle: wakeLabel, listening: '듣는 중', processing: '처리 중', speaking: '답변 중' }[mode];
  const buttonLabel = armed ? '호출 취소' : listening ? '입력 완료' : recognizing ? '음성 인식 중' : waitingForMic ? '마이크 여는 중'
    : busy ? '응답 중지' : readout.activeId ? '읽기 중지' : '음성 입력';
  const canSubmitTyped = canSend || !!mediaCommand(input) || isGoogleQuestion(input) || dm.matches(matchWakeWord(input, wakeWord) ?? input);
  const typedSend = () => {
    if (!input.trim() || busy || dm.sending || !canSubmitTyped || mic.state !== 'idle') return;
    followLog.current = true;
    setNote('');
    readout.stop();
    void sendAndRead();
  };
  const composer = { input, setInput, canSend: canSubmitTyped, disabled: busy || dm.sending || mic.state !== 'idle', onSend: typedSend };
  const latency = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      const message = messages[i];
      if (message.role === 'assistant' && message.telemetry) return message.telemetry.total_ms;
    }
  }, [messages]);
  const notice = palm.error || mic.error || wake.error || readout.error || note || desktop.error;
  const microphoneUnavailable = !mic.available && mic.state === 'idle';
  const canPlay = readout.available && mic.state === 'idle' && !busy;
  const toggleWake = () => {
    if (readout.activeId === wakeReplyId) readout.stop();
    wake.toggle();
  };
  const togglePalm = () => {
    if (!palm.enabled) {
      setActiveTool(null);
      menu.current?.close();
    }
    palm.toggle();
  };

  const warn = gameMode.error || notice || (waitingForMic ? '마이크 사용을 허용해 주세요.' : online === false ? '로컬 서버 연결을 기다리고 있어요.'
    : microphoneUnavailable ? '음성 엔진 확인 중 · 키보드로도 입력할 수 있어요.' : '');
  const stopping = busy || listening || armed || !!readout.activeId;
  const connectionLabel = online == null ? '연결 확인 중' : online ? '로컬 연결' : '연결 끊김';
  return (
    <main lang="ko" translate="no" className={'jv-console ' + (desktop.detached ? 'jv-chat-window' : 'jv-combined')} data-mode={mode}>
      <section className="jv-pane jv-core" aria-label="이디스 메인 창">
        <header className="jv-pane-head jv-hud-head">
          <h1 className="jv-brand"><span className="jv-mark" aria-hidden="true"><i /><i /><i /></span>이디스</h1>
          <div className="jv-head-actions">
            <span className="jv-online" data-online={online === true} title={connectionLabel}><i aria-hidden="true" /><span>{connectionLabel}</span></span>
            {gameMode.available && <button type="button" className="jv-settings-button jv-game-mode" aria-label="게임 모드"
              aria-pressed={gameMode.enabled} aria-busy={gameMode.busy} disabled={gameMode.busy || online !== true}
              title={gameMode.enabled ? '게임 모드 사용 중 · CPU 응답' : '게임 모드 · 이디스의 GPU 부하 줄이기'}
              onClick={() => void gameMode.toggle()}><Gamepad2 aria-hidden="true" /><span>{gameMode.busy ? '전환 중' : '게임 모드'}</span></button>}
            {desktop.detached && <button type="button" className="jv-settings-button jv-show-media" aria-label="미디어 창 열기"
              title="미디어 창 열기" onClick={() => void desktop.openMedia()}><MonitorPlay aria-hidden="true" /><span>미디어 창</span></button>}
            {isTauri() && <button type="button" className="jv-settings-button" aria-label="연결 서비스 창 열기"
              title="연결 서비스 창 열기" onClick={() => openServices()}><AppWindow aria-hidden="true" /><span>연결 서비스</span></button>}
            <button type="button" className="jv-settings-button" aria-label="콘솔 설정" aria-haspopup="dialog" aria-expanded={menuOpen}
              title="콘솔 설정" disabled={discordOpen && dm.sending}
              onClick={() => openMenu(menuTab)}><Settings aria-hidden="true" /><span>설정</span></button>
          </div>
        </header>
        <div className="jv-body" data-tool-open={showDashboard ? undefined : true}>
          <div className="jv-dashboard" id="jv-dashboard">
            <div className="jv-stage" hidden={!showDashboard}>
              <DeviceSummary readings={readings} />
              <div className="jv-hud-center">
                {palm.enabled && !gameMode.enabled ? <figure className="jv-palm-preview">
                  <div>
                    <video ref={palm.video} muted playsInline autoPlay aria-label="손 추적 카메라 미리보기" />
                    <canvas ref={palm.overlay} aria-hidden="true" />
                  </div>
                  <figcaption role="status">{mode !== 'idle' ? modeLabel : palm.hint}</figcaption>
                </figure> : <Reactor mode={mode} label={modeLabel} level={armed || watching ? wake.level : mic.level}
                  visible={dashboardVisible} animated={!gameMode.enabled && (mode !== 'idle' || idleMotion)} clock={dashboardVisible && <Clock />} />}
              </div>
              <DashboardBriefing localGoogle={localWorkspace} active={dashboardVisible} />
            </div>
            {activeTool === 'workspace' && localWorkspace && <GoogleWorkspacePanel active={visible} onClose={closeTool} />}
            {activeTool === 'performance' && <DevicePerformance readings={readings} onClose={closeTool} />}
            {discordOpen && <DiscordPanel embedded={isTauri()} onClose={closeDiscord} closingDisabled={dm.sending} />}
          </div>
          <section className="jv-dialogue" aria-labelledby="jv-chat-heading">
            <header className="jv-chat-heading">
              <h2 id="jv-chat-heading"><MessageSquareText aria-hidden="true" />채팅</h2>
              <button type="button" className="jv-icon jv-new" aria-label="새 대화" title="새 대화" disabled={!messages.length || busy || dm.sending || mic.state !== 'idle'}
                onClick={() => { readout.stop(); dm.reset(); createConversation(selectedModel); setInput(''); setNote(''); followLog.current = true; }}><Plus /></button>
            </header>
            <div className="jv-chat-thread" ref={log} tabIndex={0} role="group" aria-label="대화 내역"
              onScroll={event => { const box = event.currentTarget; followLog.current = box.scrollHeight - box.clientHeight - box.scrollTop < 70; }}>
              <div className="jv-log" role="log" aria-label="인식된 질문과 답변" aria-live={busy ? 'off' : 'polite'}>
                {!messages.length && <p className="jv-empty">아직 대화가 없어요</p>}
                {messages.map(m => <article key={m.id} className={'jv-message ' + m.role}>
                  <header><b>{m.role === 'user' ? '나' : '이디스'}</b>
                    <time>{shortTime.format(new Date(m.timestamp))}</time>
                    {m.role === 'assistant' && m.content && <button type="button" className="jv-icon jv-replay" disabled={!canPlay}
                      aria-label={readout.activeId === m.id ? '답변 읽기 중지' : '답변 다시 듣기'}
                      title={readout.activeId === m.id ? '답변 읽기 중지' : '답변 다시 듣기'}
                      onClick={() => readout.activeId === m.id ? readout.stop() : readout.speak(m.id, m.content, true)}>
                      {readout.activeId === m.id ? <Square /> : <Volume2 />}
                    </button>}
                  </header>
                  {m.role === 'assistant' && m.content
                    ? <AnswerText text={m.content} />
                    : <p>{m.content || (busy ? '답변 작성 중…' : '응답 없음')}</p>}
                </article>)}
              </div>
              {(dm.draft || dm.lookup || dm.notice) && <section className="jv-dm-draft" aria-label="Discord DM">
                {dm.draft ? <>
                  <strong>{dm.draft.target.mode === 'account' ? '내 계정' : '봇'} → {dm.draft.target.name}</strong>{' '}
                  <small>{dm.draft.target.mode === 'bot' ? '수신자 ID ' + dm.draft.target.userId : dm.draft.target.label !== dm.draft.target.name ? dm.draft.target.label : 'Discord 1:1 대화'}</small>
                  <p>{dm.draft.content || '어떤 메시지를 보낼까요?'}</p>
                  <div><small>{dm.notice || (!dm.draft.content ? '보낼 문구를 말씀하거나 입력해 주세요.' : dm.listenForReply ? '“보내” 또는 “취소”라고 말씀하세요.' : '받는 사람과 내용을 확인해 주세요.')}</small>
                    <button type="button" className="jv-action" onClick={() => void dm.decide('cancel')}>취소</button>
                    {dm.draft.content && <button type="button" className="jv-action" onClick={() => void dm.decide('send')}>보내기</button>}
                  </div>
                </> : dm.lookup ? <>
                  <strong>Discord 이용자 · {dm.lookup.query}</strong>
                  <p role="status">{dm.notice}</p>
                  {!dm.searching && dm.lookup.choices.length > 0 && <ol className="jv-dm-options">{dm.lookup.choices.map((c, i) =>
                    <li key={i + '-' + c.key}><button type="button" className="jv-action" onClick={() => dm.choose(i)}>{i + 1}번 · {c.label}</button></li>)}</ol>}
                  <div>{!dm.searching && <>
                    <button type="button" className="jv-action" onClick={() => dm.choose('retry')}>다시 찾기</button>
                    <button type="button" className="jv-action" onClick={() => dm.choose('current')}>열린 DM 확인</button></>}
                    <button type="button" className="jv-action" onClick={() => void dm.decide('cancel')}>취소</button>
                  </div>
                </> : <div><span role="status">{dm.notice}{dm.receipt && <small className="jv-dm-receipt">{dm.receipt.target.mode === 'bot' ? '수신자 ID ' + dm.receipt.target.userId : '내 계정 · ' + dm.receipt.target.name} · 메시지 ID {dm.receipt.messageId}</small>}</span>
                  {dm.needsSetup && <button type="button" className="jv-action" onClick={() => openMenu('discord')}>Discord 설정 열기</button>}
                  {!dm.sending && <button type="button" className="jv-icon" aria-label="DM 안내 닫기" onClick={dm.reset}><X /></button>}
                </div>}
              </section>}
            </div>
          </section>
        </div>
        <footer className="jv-controls">
          {warn && <p className="jv-notice" role="status">{warn}</p>}
          <div className="jv-ask-row">
            <div className="jv-voice-command" role="group" aria-label="음성 입력">
              <button type="button" className="jv-talk" onClick={micAction} aria-keyshortcuts="Space" aria-label={buttonLabel} title={buttonLabel}
                disabled={dm.sending || (!stopping && (recognizing || waitingForMic || microphoneUnavailable || !voiceReady))}>
                {stopping ? <Square aria-hidden="true" /> : <Mic aria-hidden="true" />}<span>{buttonLabel}</span><kbd aria-hidden="true">Space</kbd>
              </button>
              {(listening || waitingForMic || recognizing) && <button type="button" className="jv-sound" onClick={mic.cancelRecording}
                aria-label="음성 입력 취소" title="음성 입력 취소 (Esc)"><X aria-hidden="true" /></button>}
            </div>
            <ConsoleInput {...composer} inputRef={chatInput} />
          </div>
          <div className="jv-control-footer">
            <nav className="jv-hud-nav" aria-label="메인 창 도구">
              {localWorkspace && <button type="button" ref={workspaceToggle} className="jv-settings-button"
                aria-label="내 Google 자료" title="내 Google 자료" aria-controls="jv-dashboard" aria-expanded={activeTool === 'workspace'}
                disabled={discordOpen && dm.sending} onClick={() => toggleTool('workspace')}>
                <FolderOpen aria-hidden="true" /><span>내 자료</span>
              </button>}
              <button type="button" ref={performanceToggle} className="jv-settings-button"
                aria-label="하드웨어 성능 상세" title="하드웨어 성능 상세" aria-controls="jv-dashboard" aria-expanded={activeTool === 'performance'}
                disabled={discordOpen && dm.sending} onClick={() => toggleTool('performance')}>
                <Activity aria-hidden="true" /><span>성능</span>
              </button>
              <button type="button" ref={discordToggle} className="jv-settings-button" aria-label="Discord" title="Discord"
                aria-controls={!isTauri() || discordOpen ? 'jv-dashboard' : undefined} aria-expanded={!isTauri() || discordOpen ? discordOpen : undefined}
                disabled={discordOpen && dm.sending} onClick={discordOpen ? closeDiscord : openDiscordViewer}>
                <MessagesSquare aria-hidden="true" /><span>Discord</span>
              </button>
            </nav>
            {selectedModel && <span className="jv-model" title={'현재 모델 · ' + selectedModel}><Cpu aria-hidden="true" /><span>{selectedModel}</span></span>}
          </div>
        </footer>
        <ConsoleSettings dialog={menu} open={menuOpen} onClose={() => setMenuOpen(false)} tab={menuTab} setTab={setMenuTab}
          onOpenDiscord={openDiscordViewer}
          wakeEnabled={wake.enabled} toggleWake={toggleWake} readout={readout} desktop={desktop}
          palmEnabled={palm.enabled} togglePalm={togglePalm}
          backgroundEnabled={wake.backgroundEnabled} toggleBackground={wake.toggleBackground}
          canPlay={canPlay} micAvailable={mic.available} micLevel={mic.level} latency={latency} device={readings.current} updateSlot={updateSlot} />
      </section>

      {!desktop.detached && <MediaPane media={media} apply={command => {
        if (media?.request.kind === 'prompt') readout.stop();
        applyMedia(command);
      }} />}
    </main>
  );
}

export function VoicePage({ updateSlot }: VoicePageProps) {
  useLayoutEffect(() => {
    const previous = document.documentElement.lang;
    document.documentElement.lang = 'ko';
    return () => { document.documentElement.lang = previous; };
  }, []);
  return <InputArea renderComposer={controls => <VoiceConsole {...controls} updateSlot={updateSlot} />} />;
}
