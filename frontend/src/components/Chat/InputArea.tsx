import { useState, useRef, useCallback, useEffect } from 'react';
import { useNavigate } from 'react-router';
import { Send, Square, Paperclip, Search } from 'lucide-react';
import { toast } from 'sonner';
import { useAppStore, generateId } from '../../lib/store';
import { streamChat, streamResearch } from '../../lib/sse';
import { fetchSavings, getBase, isLocalApiBase } from '../../lib/api';
import { listConnectors, getSyncStatus } from '../../lib/connectors-api';
import { serializeToolCallArguments } from '../../lib/tool-call';
import {
  engineFromCompletionChunk,
  resolveChatEngine,
} from '../../lib/chat-telemetry';
import { MicButton } from './MicButton';
import { useSpeech } from '../../hooks/useSpeech';
import { spokenClockAnswer } from '../../lib/message-text';
import { mentionsDiscord, parseDiscordDm } from '../../lib/discord-dm';
import { matchWakeWord, wakeAcknowledgement } from '../../lib/wake-word';
import { answerGoogleQuestion, googleQuestion } from '../../lib/google-questions';
import { parseYouTubeCommand } from '../../lib/youtube';
import { runConsoleAction, runDesktopTurn, voiceHistory } from '../../lib/desktop-assistant';
import { startPetVoiceCaption, type PetVoiceCaption } from '../../lib/desktop-pet';
import type {
  ChatMessage,
  MessageTelemetry,
  ResearchSearchTrace,
  ResearchSource,
  TokenUsage,
  ToolCallInfo,
} from '../../types';

// While Deep Research is toggled on, poll connected sources for sync
// progress so we can surface "Searching over N items — sync in progress"
// next to the toggle. Polling is gated on `enabled` so toggling DR off
// stops the network chatter immediately.
function useResearchCorpusSync(enabled: boolean): {
  syncing: boolean;
  itemsSynced: number;
} {
  const [state, setState] = useState({ syncing: false, itemsSynced: 0 });

  useEffect(() => {
    if (!enabled) {
      setState({ syncing: false, itemsSynced: 0 });
      return;
    }
    let cancelled = false;

    const poll = async () => {
      try {
        const list = await listConnectors();
        const connected = list.filter((c) => c.connected);
        if (connected.length === 0) {
          if (!cancelled) setState({ syncing: false, itemsSynced: 0 });
          return;
        }
        const results = await Promise.all(
          connected.map(async (c) => {
            try {
              return await getSyncStatus(c.connector_id);
            } catch {
              return null;
            }
          }),
        );
        let syncing = false;
        let itemsSynced = 0;
        for (const r of results) {
          if (!r) continue;
          if (r.state === 'syncing') syncing = true;
          itemsSynced += r.items_synced ?? 0;
        }
        if (!cancelled) setState({ syncing, itemsSynced });
      } catch {
        // Network blip — leave previous state intact.
      }
    };

    poll();
    const interval = setInterval(poll, 5000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [enabled]);

  return state;
}

type LocalAction = {source: NonNullable<ChatMessage['localSource']>; run: (signal: AbortSignal) => Promise<string>};
let desktopTurnController: AbortController | null = null;

export interface ComposerControls {
  input: string;
  setInput: (value: string) => void;
  rememberVoiceDraft: (text: string, caption: PetVoiceCaption | undefined) => void;
  takeVoiceDraft: (content: string) => PetVoiceCaption | undefined;
  send: (content?: string, spoken?: boolean, action?: LocalAction, caption?: PetVoiceCaption) => Promise<Pick<ChatMessage, 'id' | 'content' | 'localSource'> | undefined>;
  stop: () => void;
  busy: boolean;
  ready: boolean;
}

export function InputArea({ renderComposer }: {
  renderComposer?: (controls: ComposerControls) => React.ReactNode;
}) {
  const [input, setInput] = useState('');
  const navigate = useNavigate();
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const voiceDraft = useRef<{ text: string; caption: PetVoiceCaption } | null>(null);
  const rememberVoiceDraft = useCallback((text: string, caption: PetVoiceCaption | undefined) => {
    voiceDraft.current = caption ? { text, caption } : null;
  }, []);
  const takeVoiceDraft = useCallback((content: string) => {
    const draft = voiceDraft.current;
    voiceDraft.current = null;
    if (!draft || !content.includes(draft.text)) return;
    draft.caption.progress('');
    return draft.caption;
  }, []);

  const activeId = useAppStore((s) => s.activeId);
  const selectedModel = useAppStore((s) => s.selectedModel);
  const streamState = useAppStore((s) => s.streamState);
  const messages = useAppStore((s) => s.messages);
  const speechEnabled = useAppStore((s) => s.settings.speechEnabled);
  const maxTokens = useAppStore((s) => s.settings.maxTokens);
  const temperature = useAppStore((s) => s.settings.temperature);
  const createConversation = useAppStore((s) => s.createConversation);
  const addMessage = useAppStore((s) => s.addMessage);
  const updateLastAssistant = useAppStore((s) => s.updateLastAssistant);
  const setStreamState = useAppStore((s) => s.setStreamState);
  const resetStream = useAppStore((s) => s.resetStream);
  const deepResearch = useAppStore((s) => s.deepResearch);
  const setDeepResearch = useAppStore((s) => s.setDeepResearch);
  const corpusSync = useResearchCorpusSync(deepResearch);
  const isCurrentChatStreaming = streamState.isStreaming && streamState.conversationId === activeId;
  const wakeWord = useAppStore(s => s.settings.wakeWord);
  const addressedInput = matchWakeWord(input, wakeWord) ?? input;
  const lastMessage = messages[messages.length - 1];
  const consoleCommand = !renderComposer && (!!parseDiscordDm(addressedInput) || !!parseYouTubeCommand(addressedInput, undefined, false, lastMessage?.localSource === 'youtube'));
  const googleLookup = isLocalApiBase() && googleQuestion(addressedInput, lastMessage);

  const {
    state: speechState,
    error: speechError,
    available: speechAvailable,
    startRecording,
    stopRecording,
  } = useSpeech({ enabled: !renderComposer });
  useEffect(() => {
    if (!renderComposer) useAppStore.setState({ chatMicState: speechState });
  }, [renderComposer, speechState]);
  useEffect(() => {
    if (!renderComposer) return () => useAppStore.setState({ chatMicState: 'idle' });
  }, [renderComposer]);

  // Abort in-flight stream when the user switches models mid-generation.
  // This prevents errors from trying to continue a stream with a stale model.
  const prevModelRef = useRef(selectedModel);
  useEffect(() => {
    if (prevModelRef.current !== selectedModel && streamState.isStreaming) {
      abortRef.current?.abort();
      desktopTurnController?.abort();
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
      resetStream();
      abortRef.current = null;
    }
    prevModelRef.current = selectedModel;
  }, [selectedModel, streamState.isStreaming, resetStream]);

  const micDisabled = !speechEnabled || !speechAvailable || streamState.isStreaming;
  const micReason: 'not-enabled' | 'no-backend' | 'streaming' | undefined =
    !speechEnabled ? 'not-enabled'
    : !speechAvailable ? 'no-backend'
    : streamState.isStreaming ? 'streaming'
    : undefined;

  useEffect(() => {
    if (speechError) {
      toast.error(speechError, { duration: 8000 });
    }
  }, [speechError]);

  const handleMicClick = useCallback(async () => {
    if (speechState === 'recording') {
      try {
        const text = await stopRecording();
        if (text) {
          const caption = startPetVoiceCaption(text);
          rememberVoiceDraft(text, caption);
          caption?.finish('인식한 문장을 확인한 뒤 보내세요.');
          setInput((prev) => (prev ? prev + ' ' + text : text));
        }
      } catch {
        // Error is captured in useSpeech
      }
    } else {
      await startRecording();
    }
  }, [rememberVoiceDraft, speechState, startRecording, stopRecording]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 200) + 'px';
  }, [input]);

  const stopStreaming = useCallback(() => {
    desktopTurnController?.abort();
    abortRef.current?.abort();
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    resetStream();
  }, [resetStream]);

  const sendMessage = useCallback(async (override?: string, spoken = false, action?: LocalAction, voiceCaption?: PetVoiceCaption) => {
    const content = (override ?? input).trim();
    if (!content) return;
    if (useAppStore.getState().streamState.isStreaming) {
      voiceCaption?.finish('앞 요청을 처리 중이에요. 잠시 후 다시 말씀해 주세요.');
      return;
    }
    const caption = voiceCaption ?? (override === undefined ? takeVoiceDraft(content) : undefined);
    const addressed = matchWakeWord(content, wakeWord, spoken) ?? content;
    const useTools = isLocalApiBase() && selectedModel && !deepResearch && !action
      && !addressed.startsWith('/') && addressed.length <= 6000;
    if (!renderComposer && consoleCommand && override === undefined && (!useTools || parseDiscordDm(addressed))) {
      useAppStore.setState({ pendingConsoleCommand: { text: content, caption } });
      setInput('');
      navigate('/voice');
      return;
    }
    const history = useAppStore.getState().messages;
    const lookup = !action && isLocalApiBase() ? googleQuestion(addressed, history[history.length - 1]) : null;
    const local = action ?? (lookup ? { source: lookup.service, run: (signal: AbortSignal) => answerGoogleQuestion(lookup, history, signal) } : undefined);
    if (!selectedModel && !local) {
      caption?.finish('대화 모델을 선택한 뒤 다시 말씀해 주세요.');
      toast.error('Pick a model first (⌘K)');
      return;
    }

    if (override === undefined) setInput('');

    let convId = activeId;
    if (!convId) {
      convId = createConversation(selectedModel);
    }

    const userMsg: ChatMessage = {
      id: generateId(),
      role: 'user',
      content,
      timestamp: Date.now(),
    };
    addMessage(convId, userMsg);
    const excerpt = content.slice(0, 80) + (content.length > 80 ? '...' : '');
    useAppStore.getState().addLogEntry({
      timestamp: userMsg.timestamp, level: 'info', category: 'chat',
      message: spoken ? `질문 · ${excerpt}` : deepResearch ? `Research: "${excerpt}"` : `Request: "${excerpt}" → ${selectedModel}`,
    });

    // A bare wake word leaves no question to send to the desktop assistant.
    const immediateReply = addressed === ''
      ? wakeAcknowledgement
      : spoken && spokenClockAnswer(addressed, new Date(userMsg.timestamp));
    if (local || (useTools && !immediateReply)) {
      const controller = new AbortController();
      abortRef.current = controller;
      desktopTurnController = controller;
      const unsubscribe = useAppStore.subscribe(state => { if (state.activeId !== convId) controller.abort(); });
      setStreamState({ conversationId: convId, isStreaming: true, phase: '요청 확인 중', content: '', elapsedMs: 0, activeToolCalls: [] });
      let receipt: {content: string; localSource?: ChatMessage['localSource']} | null = null;
      try {
        if (useTools && !lookup?.repeat && !lookup?.entry) {
          receipt = await runDesktopTurn(selectedModel, history, addressed, controller.signal,
            command => runConsoleAction(command, controller.signal, spoken, () => navigate('/voice')),
            name => {
              setStreamState({phase: '도구 실행 중'});
              useAppStore.getState().addLogEntry({timestamp: Date.now(), level: 'info', category: 'tool', message: name});
            }, spoken);
        }
        if (!receipt && local) receipt = {content: await local.run(controller.signal), localSource: local.source};
        controller.signal.throwIfAborted();
      } catch (error) {
        receipt = {content: controller.signal.aborted ? '요청을 중지했어요.'
          : error instanceof Error && !(error instanceof TypeError) ? error.message : '연결된 서비스에서 결과를 확인하지 못했어요. 다시 시도해 주세요.'};
      } finally {
        unsubscribe();
        if (abortRef.current === controller) abortRef.current = null;
        if (desktopTurnController === controller) { desktopTurnController = null; resetStream(); }
      }
      if (receipt) {
        const reply: ChatMessage = {id: generateId(), role: 'assistant', ...receipt, timestamp: Date.now()};
        addMessage(convId, reply, userMsg.id);
        caption?.finish(reply.content);
        if (!controller.signal.aborted && useAppStore.getState().activeId === convId) return reply;
        return;
      }
    }
    if (immediateReply) {
      const reply: ChatMessage = { id: generateId(), role: 'assistant', content: immediateReply, timestamp: Date.now() };
      addMessage(convId, reply);
      caption?.finish(reply.content);
      useAppStore.getState().addLogEntry({ timestamp: reply.timestamp, level: 'info', category: 'chat',
        message: spoken ? `답변 완료 · ${immediateReply.length}자` : `Response: ${immediateReply.length} chars` });
      return reply;
    }

    // Build API messages before adding assistant placeholder
    const allMessages = useAppStore.getState().messages;
    const currentMessages = spoken && isLocalApiBase() && /^qwen3\.5:4b(?:-|$)/i.test(selectedModel)
      ? voiceHistory(allMessages) : allMessages;
    const apiMessages: Array<{ role: string; content: string; name?: string }> = currentMessages.map((m) => ({
      role: m.role,
      content: m.content,
    }));
    const discordContext = currentMessages.slice(-4).some(m => mentionsDiscord(m.content))
      ? 'Discord DM 전송은 이디스 콘솔이 처리합니다. 완료 여부를 물으면 콘솔에 표시된 상대와 Discord의 전송 결과를 확인하도록 안내하세요. 결과를 추측하지 마세요.' : '';
    if (spoken || discordContext) {
      const localTime = new Intl.DateTimeFormat('ko-KR', { dateStyle: 'full', timeStyle: 'long' }).format(new Date());
      const voiceContext = spoken ? [
        '한국어로 대화할 땐 마지막 문장까지 다정한 존댓말인 해요체를 써요. 사용자가 반말로 물어도 ‘해요’, ‘이에요’, ‘할까요?’처럼 끝맺어요.',
        '간단한 질문은 한두 문장으로 바로 답하고, 설명이 길면 문장을 나눠 자연스럽게 쉬어 가요. 불필요한 자기소개나 매번 같은 인사는 생략해요.',
        '실제로 확인한 일만 했다고 말해요. 사용자가 지정한 언어, 문체, 형식과 그대로 읽을 원문은 우선해서 지켜요.',
        '오늘이나 지금을 기준으로 계산할 때 사용할 기기 시각은 ' + localTime + '입니다.',
      ].join(' ') : '';
      apiMessages.unshift({
        role: 'system',
        name: spoken ? 'openjarvis_voice_context' : 'openjarvis_discord_context',
        content: [voiceContext, discordContext].filter(Boolean).join(' '),
      });
    }

    const assistantMsg: ChatMessage = {
      id: generateId(),
      role: 'assistant',
      content: '',
      timestamp: Date.now(),
      isResearch: deepResearch || undefined,
    };
    addMessage(convId, assistantMsg);

    // Start streaming
    const startTime = Date.now();
    const timer = setInterval(() => {
      setStreamState({ elapsedMs: Date.now() - startTime });
    }, 100);
    timerRef.current = timer;

    const controller = new AbortController();
    abortRef.current = controller;

    let accumulatedContent = '';
    let usage: TokenUsage | undefined;
    let complexity: { score: number; tier: string; suggested_max_tokens: number } | undefined;
    let routedEngine: string | undefined;
    const toolCalls: ToolCallInfo[] = [];
    const researchTraces: ResearchSearchTrace[] = [];
    const researchSourcesByRef = new Map<number, ResearchSource>();
    const flushSources = () =>
      Array.from(researchSourcesByRef.values()).sort((a, b) => a.ref - b.ref);
    let lastFlush = 0;
    let ttftMs: number | undefined;

    setStreamState({
      conversationId: convId,
      isStreaming: true,
      phase: deepResearch ? 'Researching...' : 'Generating...',
      elapsedMs: 0,
      activeToolCalls: [],
      content: '',
    });

    try {
      if (deepResearch) {
        for await (const ev of streamResearch(
          content,
          selectedModel,
          controller.signal,
        )) {
          if (ev.type === 'search_call') {
            const trace: ResearchSearchTrace = {
              id: generateId(),
              query: ev.arguments?.query ?? '',
              person: ev.arguments?.person,
              timeRange: ev.arguments?.time_range,
              status: 'pending',
            };
            researchTraces.push(trace);
            setStreamState({ phase: `Searching: ${trace.query}` });
            updateLastAssistant(
              convId,
              accumulatedContent,
              undefined,
              undefined,
              undefined,
              undefined,
              [...researchTraces],
              flushSources(),
            );
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(),
              level: 'info',
              category: 'tool',
              message: `Search: "${trace.query}"${trace.person ? ` (person: ${trace.person})` : ''}`,
            });
          } else if (ev.type === 'search_result') {
            const pending = [...researchTraces].reverse().find((t) => t.status === 'pending');
            if (pending) {
              pending.status = 'complete';
              pending.numHits = ev.num_hits;
              pending.topTitles = ev.top_titles;
            }
            if (ev.sources) {
              for (const src of ev.sources) {
                if (src && typeof src.ref === 'number' && !researchSourcesByRef.has(src.ref)) {
                  researchSourcesByRef.set(src.ref, src);
                }
              }
            }
            updateLastAssistant(
              convId,
              accumulatedContent,
              undefined,
              undefined,
              undefined,
              undefined,
              [...researchTraces],
              flushSources(),
            );
          } else if (ev.type === 'synthesis') {
            if (!ttftMs) ttftMs = Date.now() - startTime;
            accumulatedContent += ev.text;
            setStreamState({ content: accumulatedContent, phase: '' });
            const now = Date.now();
            if (now - lastFlush >= 80) {
              caption?.progress(accumulatedContent);
              updateLastAssistant(
                convId,
                accumulatedContent,
                undefined,
                undefined,
                undefined,
                undefined,
                [...researchTraces],
                flushSources(),
              );
              lastFlush = now;
            }
          } else if (ev.type === 'system_metrics') {
            // Live GPU sample — feed straight to the System panel so Power
            // (W) and Energy (kJ) tick up in real time as the agent runs.
            useAppStore.getState().setLiveEnergy({
              power_w: ev.power_w,
              energy_j: ev.energy_j,
              duration_s: ev.duration_s,
            });
          } else if (ev.type === 'error') {
            // Backend setup/worker failure (Ollama down, planner model
            // missing, KnowledgeStore locked, etc.). Without surfacing the
            // message, the user sees only the generic "No response was
            // generated" fallback and has no way to self-diagnose.
            const msg = ev.message || 'Research failed (no detail provided)';
            accumulatedContent = accumulatedContent
              ? `${accumulatedContent}\n\n**Research stopped:** ${msg}`
              : `**Research failed:** ${msg}`;
            setStreamState({ content: accumulatedContent, phase: '' });
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(),
              level: 'error',
              category: 'chat',
              message: `Deep Research error: ${msg}`,
            });
            toast.error(msg, { duration: 8000 });
          } else if (ev.type === 'done') {
            if (ev.usage) {
              usage = {
                prompt_tokens: ev.usage.prompt_tokens ?? 0,
                completion_tokens: ev.usage.completion_tokens ?? 0,
                total_tokens:
                  ev.usage.total_tokens ??
                  (ev.usage.prompt_tokens ?? 0) +
                    (ev.usage.completion_tokens ?? 0),
              };
              // Optimistically roll this research turn into the session
              // counters so the Session panel updates the moment the
              // stream finishes, regardless of how /v1/savings aggregates
              // research telemetry server-side.
              useAppStore.getState().incrementSavings(usage);
            }
            // Hold the final live numbers visible for a beat so the panel
            // doesn't flash to 0 between the SSE close and the next
            // /v1/telemetry/energy poll picking up the persisted record.
            window.setTimeout(() => {
              useAppStore.getState().setLiveEnergy(null);
            }, 1500);
            break;
          }
        }
      } else {
      for await (const sseEvent of streamChat(
        { model: selectedModel, messages: apiMessages, stream: true, temperature, max_tokens: maxTokens },
        controller.signal,
      )) {
        const eventName = sseEvent.event;

        if (eventName === 'agent_turn_start') {
          setStreamState({ phase: 'Agent thinking...' });
        } else if (eventName === 'inference_start') {
          setStreamState({ phase: 'Generating...' });
          useAppStore.getState().addLogEntry({
            timestamp: Date.now(), level: 'info', category: 'chat',
            message: spoken ? `${selectedModel} 모델이 답변을 생성합니다.` : `Generating with ${selectedModel}...`,
          });
        } else if (eventName === 'tool_call_start') {
          try {
            const data = JSON.parse(sseEvent.data);
            const tc: ToolCallInfo = {
              id: generateId(),
              tool: data.tool,
              arguments: serializeToolCallArguments(data.arguments),
              status: 'running',
            };
            toolCalls.push(tc);
            setStreamState({
              phase: `Calling ${data.tool}...`,
              activeToolCalls: [...toolCalls],
            });
            updateLastAssistant(convId, accumulatedContent, [...toolCalls]);
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(), level: 'info', category: 'tool',
              message: spoken ? `도구 호출 · ${data.tool}(${tc.arguments})` : `Calling ${data.tool}(${tc.arguments})`,
            });
          } catch {}
        } else if (eventName === 'tool_call_end') {
          try {
            const data = JSON.parse(sseEvent.data);
            const tc = toolCalls.find(
              (t) => t.tool === data.tool && t.status === 'running',
            );
            if (tc) {
              tc.status = data.success ? 'success' : 'error';
              tc.latency = data.latency;
              tc.result = data.result;
            }
            setStreamState({
              phase: 'Generating...',
              activeToolCalls: [...toolCalls],
            });
            updateLastAssistant(convId, accumulatedContent, [...toolCalls]);
          } catch {}
        } else {
          try {
            const data = JSON.parse(sseEvent.data);
            const delta = data.choices?.[0]?.delta;
            if (data.usage) usage = data.usage;
            if (data.complexity) complexity = data.complexity;
            routedEngine = engineFromCompletionChunk(data) ?? routedEngine;
            if (delta?.content) {
              if (!ttftMs) ttftMs = Date.now() - startTime;
              accumulatedContent += delta.content;
              setStreamState({ content: accumulatedContent, phase: '' });

              const now = Date.now();
              if (now - lastFlush >= 80) {
                caption?.progress(accumulatedContent);
                updateLastAssistant(
                  convId,
                  accumulatedContent,
                  toolCalls.length > 0 ? [...toolCalls] : undefined,
                );
                lastFlush = now;
              }
            }
            if (data.choices?.[0]?.finish_reason === 'stop') break;
          } catch {}
        }
      }
      }
      if (accumulatedContent && !controller.signal.aborted && useAppStore.getState().activeId === convId) {
        return { id: assistantMsg.id, content: accumulatedContent };
      }
    } catch (err: any) {
      if (err.name === 'AbortError') {
        // User cancelled or model switch — keep whatever was accumulated
        if (!accumulatedContent) accumulatedContent = '(Generation stopped)';
      } else {
        const errMsg = err?.message || String(err);
        accumulatedContent =
          accumulatedContent || `Error: ${errMsg}`;
        useAppStore.getState().addLogEntry({
          timestamp: Date.now(), level: 'error', category: 'chat',
          message: spoken ? `응답 연결 오류 · ${errMsg}` : `Stream error: ${errMsg}`,
        });
      }
      // If we tore out mid-research, make sure the live System panel
      // numbers don't get stuck on the last sample.
      useAppStore.getState().setLiveEnergy(null);
    } finally {
      caption?.finish(accumulatedContent || '답변을 받지 못했어요. 다시 말씀해 주세요.');
      if (!accumulatedContent) {
        accumulatedContent = 'No response was generated. Please try again.';
      }
      const totalMs = Date.now() - startTime;
      const appState = useAppStore.getState();
      const selectedOwner = appState.models.find((m) => m.id === selectedModel)?.owned_by;
      const engineLabel = resolveChatEngine({
        routedEngine,
        serverEngine: appState.serverInfo?.engine,
        selectedModel,
        selectedOwner,
      });
      const telemetry: MessageTelemetry = {
        engine: engineLabel,
        model_id: selectedModel,
        total_ms: totalMs,
        ttft_ms: ttftMs,
        tokens_per_sec: usage?.completion_tokens
          ? usage.completion_tokens / (totalMs / 1000)
          : undefined,
        complexity_score: complexity?.score,
        complexity_tier: complexity?.tier,
        suggested_max_tokens: complexity?.suggested_max_tokens,
      };
      // Check if the response has digest audio available
      let audioMeta: { url: string } | undefined;
      try {
        const digestRes = await fetch(`${getBase()}/api/digest`);
        if (digestRes.ok) {
          const digest = await digestRes.json();
          if (digest.audio_available) {
            audioMeta = { url: `${getBase()}/api/digest/audio` };
          }
        }
      } catch {
        // Not a digest response or server unavailable — skip
      }

      updateLastAssistant(
        convId,
        accumulatedContent,
        toolCalls.length > 0 ? toolCalls : undefined,
        usage,
        telemetry,
        audioMeta,
        researchTraces.length > 0 ? researchTraces : undefined,
        researchSourcesByRef.size > 0 ? flushSources() : undefined,
      );
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
      resetStream();
      useAppStore.getState().addLogEntry({
        timestamp: Date.now(), level: 'info', category: 'chat',
        message: spoken ? `응답 기록 · ${accumulatedContent.length}자` : `Response: ${accumulatedContent.length} chars`,
      });
      abortRef.current = null;

      // Research path updates session counters optimistically from the
      // `done` event's usage payload — re-fetching here would overwrite
      // it with a potentially stale snapshot if the server's research
      // telemetry hasn't been merged into /v1/savings yet.
      if (!deepResearch) {
        fetchSavings()
          .then((data) => useAppStore.getState().setSavings(data))
          .catch(() => {});
      }
    }
  }, [
    input,
    renderComposer, consoleCommand, navigate, wakeWord,
    activeId,
    selectedModel,
    streamState.isStreaming,
    createConversation,
    addMessage,
    updateLastAssistant,
    setStreamState,
    resetStream,
    deepResearch,
    temperature,
    maxTokens,
    takeVoiceDraft,
  ]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.nativeEvent.keyCode !== 229) {
      e.preventDefault();
      sendMessage();
    }
  };

  if (renderComposer) {
    return renderComposer({
      input, setInput, rememberVoiceDraft, takeVoiceDraft, send: sendMessage, stop: stopStreaming,
      busy: streamState.isStreaming, ready: !!selectedModel,
    });
  }

  return (
    <div className="px-4 pb-4 pt-2" style={{ maxWidth: 'var(--chat-max-width)', margin: '0 auto', width: '100%' }}>
      <div className="mb-2 flex flex-col gap-1">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setDeepResearch(!deepResearch)}
            disabled={streamState.isStreaming}
            aria-pressed={deepResearch}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs transition-colors cursor-pointer disabled:cursor-default disabled:opacity-50"
            style={{
              background: deepResearch ? 'var(--color-accent-subtle)' : 'transparent',
              border: `1px solid ${deepResearch ? 'var(--color-accent)' : 'var(--color-border)'}`,
              color: deepResearch ? 'var(--color-accent)' : 'var(--color-text-tertiary)',
            }}
            title={deepResearch ? 'Deep Research: on' : 'Deep Research: off'}
          >
            <Search size={12} />
            Deep Research
          </button>
        </div>
        {deepResearch && corpusSync.syncing && corpusSync.itemsSynced > 0 && (
          <div
            className="text-[11px] leading-snug"
            style={{ color: 'var(--color-text-tertiary)' }}
          >
            Searching over{' '}
            <span key={corpusSync.itemsSynced} className="sync-bump" style={{ color: 'var(--color-text-secondary)' }}>
              {corpusSync.itemsSynced.toLocaleString()}
            </span>{' '}
            items — sync in progress, results will improve as more data is indexed.
          </div>
        )}
      </div>
      <div
        className="flex items-center gap-2 rounded-2xl px-4 py-3 transition-shadow"
        style={{
          background: 'var(--color-input-bg)',
          border: '1px solid var(--color-input-border)',
          boxShadow: 'var(--shadow-sm)',
        }}
      >
        <textarea
          ref={textareaRef}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={selectedModel ? '이디스에게 메시지 보내기…' : 'Pick a model first (⌘K)...'}
          rows={1}
          className="flex-1 bg-transparent outline-none resize-none text-sm leading-relaxed"
          style={{ color: 'var(--color-text)', maxHeight: '200px' }}
          disabled={streamState.isStreaming}
        />
        {isCurrentChatStreaming ? (
          <button
            onClick={stopStreaming}
            className="p-2 rounded-xl transition-colors shrink-0 cursor-pointer"
            style={{ background: 'var(--color-error)', color: 'var(--color-on-accent)' }}
            title="Stop generating"
          >
            <Square size={16} />
          </button>
        ) : (
          <div className="flex items-center gap-1">
            <MicButton
              state={speechState}
              onClick={handleMicClick}
              disabled={micDisabled}
              reason={micReason}
            />
            <button
              onClick={() => void sendMessage()}
              disabled={streamState.isStreaming || !input.trim() || (!selectedModel && !consoleCommand && !googleLookup)}
              title={selectedModel ? 'Send message' : 'Pick a model first (⌘K)'}
              className="p-2 rounded-xl transition-colors shrink-0 cursor-pointer disabled:opacity-30 disabled:cursor-default"
              style={{
                background: input.trim() ? 'var(--color-accent)' : 'var(--color-bg-tertiary)',
                color: input.trim() ? 'white' : 'var(--color-text-tertiary)',
              }}
            >
              <Send size={16} />
            </button>
          </div>
        )}
      </div>
      <div className="flex items-center justify-center mt-2 text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>
        <span>
          <kbd className="font-mono">Enter</kbd> to send &middot;{' '}
          <kbd className="font-mono">Shift+Enter</kbd> for new line
        </span>
      </div>
    </div>
  );
}
