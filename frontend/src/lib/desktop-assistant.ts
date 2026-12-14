import { apiFetch, isTauri } from './api';
import { answerGoogleQuestion, googleQuestion } from './google-questions';
import type { GoogleService, GoogleView } from './google-account';
import { isStandalonePlayback, parseYouTubeCommand, recentVideoRequest, videoByTitleOrLink, type UploadWindow, type YouTubeCommand } from './youtube';
import type { ChatMessage, ToolCallInfo } from '../types';

type Receipt = Pick<ChatMessage, 'content' | 'localSource' | 'toolCalls'>;
type Observation = {name: string; arguments: Record<string, unknown>; content: string};
type PlayerArgs = {operation: 'search' | 'channel_upload' | 'next' | 'close' | 'replay'; subject?: string} & Partial<UploadWindow>;
type HostStep =
  | {kind: 'host'; name: GoogleService; arguments: {view: GoogleView}}
  | {kind: 'host'; name: 'youtube_player'; arguments: PlayerArgs}
  | {kind: 'host'; name: 'discord_draft'; arguments: {recipient: string; content: string}};
type Step = HostStep | ({kind: 'observed'} & Observation) | {kind: 'chat'} | {kind: 'legacy'} | {kind: 'answer'; content: string};
export type ConsoleAction = {name: 'youtube'; command: YouTubeCommand} | {name: 'discord'; recipient: string; content: string};
type ConsoleHandler = (action: ConsoleAction, signal: AbortSignal, spoken: boolean) => Promise<string>;

// The player and the DM confirmation UI live on the console route. Chat can
// mount that route and await the actual handler without resubmitting the user's turn.
let consoleHandler: ConsoleHandler | undefined;
const hostEvents = new EventTarget();
export function registerConsoleTools(handler: ConsoleHandler) {
  consoleHandler = handler;
  hostEvents.dispatchEvent(new Event('ready'));
  return () => { if (consoleHandler === handler) consoleHandler = undefined; };
}

export async function runConsoleAction(action: ConsoleAction, signal: AbortSignal, spoken: boolean, openConsole: () => void) {
  signal.throwIfAborted();
  if (!consoleHandler) {
    await new Promise<void>((resolve, reject) => {
      function finish(error?: Error) {
        clearTimeout(timer);
        hostEvents.removeEventListener('ready', ready);
        signal.removeEventListener('abort', abort);
        if (error) reject(error); else resolve();
      }
      const ready = () => finish();
      const abort = () => finish(new DOMException('Aborted', 'AbortError'));
      const timer = setTimeout(() => finish(new Error('이디스 콘솔을 열지 못했어요.')), 8000);
      hostEvents.addEventListener('ready', ready, { once: true });
      signal.addEventListener('abort', abort, { once: true });
      openConsole();
    });
  }
  signal.throwIfAborted();
  if (!consoleHandler) throw new Error('이디스 콘솔이 닫혔어요.');
  return consoleHandler(action, signal, spoken);
}

export function playerCommand(args: PlayerArgs): YouTubeCommand {
  if (args.operation === 'next' || args.operation === 'replay' || args.operation === 'close') return {kind: args.operation};
  if (args.operation === 'search') return videoByTitleOrLink(args.subject ?? '');
  const upload = args.age && args.unit && args.window ? {age: args.age, unit: args.unit, window: args.window} : undefined;
  return {kind: 'latest', channel: args.subject ?? '', upload};
}

/** Keep recent exchanges within the local voice model's context, leaving the saved chat intact. */
export function voiceHistory(messages: ChatMessage[]): ChatMessage[] {
  let start = messages.length;
  let size = 0;
  for (let i = messages.length - 1; i >= 0; i--) {
    size += messages[i].content.length;
    if (messages[i].role !== 'user') continue;
    // Always include the current request and its directly preceding exchange.
    if (start < messages.length - 1 && size > 12000) break;
    start = i;
  }
  return messages.slice(start);
}

export async function runDesktopTurn(model: string, history: ChatMessage[], utterance: string, signal: AbortSignal,
  handleConsole: (action: ConsoleAction) => Promise<string>, onTool: (name: string) => void, spoken = false): Promise<Receipt | null> {
  signal.throwIfAborted();
  // Simple conversational turns have no tool to select.
  if (/^(?:안녕(?:하세요|하십니까)?|반가워(?:요)?|(?:너|네|니|당신)?\s*이름(?:은|이)?\s*뭐(?:야|예요|에요|니|죠)|(?:너|넌)\s*누구(?:야|니|세요))[.!?。！？~]*$/u.test(utterance.trim())) return null;
  const previous = history[history.length - 1];
  const recentMedia = previous?.localSource === 'youtube' || (!previous?.localSource && !!recentVideoRequest(history));
  const mediaCommand = parseYouTubeCommand(utterance, undefined, false, recentMedia);
  const anotherSearch = mediaCommand?.kind === 'search' && mediaCommand.different;
  if (mediaCommand && (isStandalonePlayback(utterance, mediaCommand) || mediaCommand.kind === 'next'
      || (mediaCommand.kind === 'prompt' && (!mediaCommand.forChannel || mediaCommand.day)))) {
    onTool('youtube_player');
    const content = await handleConsole({name: 'youtube', command: mediaCommand});
    signal.throwIfAborted();
    return {content, localSource: 'youtube'};
  }
  const messages: {role: string; content: string; tools_used?: Observation[]}[] =
    history.filter(m => m.role === 'assistant' || m.role === 'user').slice(-11).map(m => {
      const used = (m.toolCalls ?? []).filter(t => t.status === 'success').slice(-6)
        .flatMap(t => {
          try {
            const args = JSON.parse(t.arguments);
            if (args && typeof args === 'object' && !Array.isArray(args)) {
              return [{name: t.tool, arguments: args, content: (t.result ?? m.content).slice(0, 480)}];
            }
          } catch { /* Older conversations can contain partial streamed arguments. */ }
          return [];
        });
      if (m.localSource) used.push({name: m.localSource === 'youtube' ? 'youtube_player' : m.localSource,
        arguments: {}, content: m.content.slice(0, 480)});
      return {role: m.role, content: m.content.slice(0, 2400), tools_used: used.slice(0, 6)};
    });
  messages.push({role: 'user', content: utterance});
  const observations: Observation[] = [];
  const toolCalls: ToolCallInfo[] = [];
  let localSource: ChatMessage['localSource'];
  const observedReply = () => ({content: observations.map(o => o.content).join('\n\n'), localSource, toolCalls});
  for (let i = 0; i <= 6; i++) {
    signal.throwIfAborted();
    let response: Response;
    try {
      response = await apiFetch('/v1/desktop/assistant/step', {
        method: 'POST', signal, redirect: 'error', cache: 'no-store', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({model, messages, observations, player: true, discord: isTauri(), spoken}),
      });
    } catch (error) {
      signal.throwIfAborted();
      if (observations.length) return observedReply();
      throw error;
    }
    if (!response.ok && response.status !== 404) {
      if (observations.length) return observedReply();
      if (response.status === 400 || response.status === 422) {
        throw new Error('도구 요청 형식을 확인할 수 없어요. 질문을 다시 입력해 주세요.');
      }
      if (response.status === 401 || response.status === 403) {
        throw new Error('도구 사용 권한을 확인해 주세요. 로컬 서버 설정에서 연결을 확인할 수 있어요.');
      }
      throw new Error('도구 선택 중 서버 오류가 발생했어요. 잠시 후 다시 시도해 주세요. (HTTP ' + response.status + ')');
    }
    const step: Step = response.status === 404 ? {kind: 'legacy'} : await response.json();
    signal.throwIfAborted();
    if (step.kind === 'legacy' || step.kind === 'chat') {
      if (observations.length) return observedReply();
      const command = step.kind === 'legacy' && mediaCommand;
      return command ? {content: await handleConsole({name: 'youtube', command}), localSource: 'youtube'} : null;
    }
    if (step.kind === 'answer') return {content: step.content, localSource, toolCalls};
    onTool(step.name);
    let content: string;
    if (step.kind === 'observed') {
      content = step.content;
      localSource = undefined;
      toolCalls.push({id: crypto.randomUUID(), tool: step.name, arguments: JSON.stringify(step.arguments), status: 'success',
        result: ['calculator', 'date_info', 'unit_convert', 'text_length'].includes(step.name) ? content : undefined});
    } else if (step.name === 'youtube_player') {
      const planned = playerCommand(step.arguments);
      if (planned.kind === 'replay' && !observations.length) {
        const requested = mediaCommand ?? parseYouTubeCommand(utterance, undefined, false, true);
        if (requested && requested.kind !== 'replay' && requested.kind !== 'close') {
          content = await handleConsole({name: 'youtube', command: requested});
          signal.throwIfAborted();
          return {content, localSource: 'youtube'};
        }
      }
      const command = anotherSearch && planned.kind === 'search' ? {...planned, different: true as const} : planned;
      content = await handleConsole({name: 'youtube', command});
      localSource = 'youtube';
    } else if (step.name === 'discord_draft') {
      content = await handleConsole({name: 'discord', ...step.arguments});
      // Confirmation needs a new, genuine user interaction with the draft.
      return {content, toolCalls};
    } else if (step.name === 'gmail' || step.name === 'gcalendar' || step.name === 'gdrive') {
      content = await answerGoogleQuestion({service: step.name, view: step.arguments.view}, history, signal);
      localSource = step.name;
      const direct = googleQuestion(utterance, previous);
      if (!observations.length && direct?.service === step.name && direct.view === step.arguments.view) {
        return {content, localSource};
      }
    } else {
      throw new Error('선택한 기능을 이 화면에서 실행할 수 없어요.');
    }
    signal.throwIfAborted();
    observations.push({name: step.name, arguments: step.arguments, content: content.slice(0, 6000)});
  }
  return observedReply();
}
