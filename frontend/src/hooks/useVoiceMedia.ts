import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react';
import { listen } from '@tauri-apps/api/event';
import { isTauri } from '../lib/api';
import { alternateVideoIndex, recentVideoRequest, recalledPlayback, rememberVideo, type YouTubeCommand, type YouTubeRequest } from '../lib/youtube';
import { ChannelNameNeeded, SearchPageExpired, findYouTubeVideos, type YouTubeResults } from '../lib/youtube-search';
import { useAppStore } from '../lib/store';

export type MediaCommand = YouTubeCommand
  | { kind: 'select'; key: string; index: number }
  | { kind: 'ended'; key: string; videoId: string; title?: string };
export type MediaState = (YouTubeResults & { key: string; request: YouTubeRequest; selected: number; error?: string; needsChannelName?: boolean }) | null;
type Message = { type: 'ready' | 'toggle' } | { type: 'request'; command: MediaCommand } | { type: 'state'; media: MediaState };
const channelName = 'openjarvis-voice-media';
const sameSearch = (query: string) => query.normalize('NFKC').replace(/\s+/gu, ' ').trim().toLowerCase();

// The chat window owns media commands. The player stays mounted in its own window across layout changes.
export function useVoiceMediaHost(detached: boolean, stopPrompt: () => void, onToggle: () => void) {
  const channel = useRef<BroadcastChannel | null>(null);
  const latest = useRef<MediaState>(null);
  const lastVideo = useRef<Extract<YouTubeRequest, {kind: 'video'}> | null>(null);
  const owner = useRef<string | null>(null);
  const lookup = useRef<AbortController | null>(null);
  const [media, setMedia] = useState<MediaState>(null);
  const commit = useCallback((next: MediaState) => {
    latest.current = next;
    setMedia(next);
    channel.current?.postMessage({ type: 'state', media: next } satisfies Message);
    const selected = next?.videos[next.selected];
    if (selected) {
      lastVideo.current = { kind: 'video', ...selected, start: next?.request.kind === 'video' ? next.request.start : 0 };
      rememberVideo(owner.current, lastVideo.current, next?.request.kind === 'search' ? next.request.query : undefined);
    }
  }, []);
  const apply = useCallback(async (command: MediaCommand, signal?: AbortSignal): Promise<string> => {
    signal?.throwIfAborted();
    const current = latest.current;
    if (command.kind === 'select') {
      if (current?.key === command.key && current.videos[command.index]) {
        lookup.current?.abort();
        commit({ ...current, selected: command.index });
      }
      return '';
    }
    const {activeId, messages} = useAppStore.getState();
    const ended = command.kind === 'ended';
    const conversation = ended ? owner.current : activeId;
    const remembered = recalledPlayback(conversation);
    const selected = current?.videos[current.selected];
    if (command.kind === 'next' || command.kind === 'ended') {
      if (command.kind === 'ended' && (current?.key !== command.key || selected?.id !== command.videoId || lookup.current)) return '';
      const query = current?.request.kind === 'search' ? current.request.query : !current ? remembered?.query : undefined;
      if (current && selected && (ended || !query)) {
        const index = current.videos.findIndex((video, i) => i > current.selected && video.id !== selected.id);
        if (index !== -1) {
          lookup.current?.abort();
          commit({ ...current, selected: index });
          return '“' + current.videos[index].title + '” 영상을 재생기에 열었어요.';
        }
      }
      if (query && (!ended || current?.nextCursor)) {
        command = { kind: 'search', query, different: true };
      } else if (command.kind === 'ended' && current?.request.kind === 'video') {
        const title = (command.title || current.request.title)?.trim().slice(0, 200);
        if (!title) return '';
        command = { kind: 'search', query: title, different: true };
      } else return ended ? '' : '지금 목록에 더 재생할 영상이 없어요. 원하는 제목이나 주제를 알려 주세요.';
    }
    const replay = command.kind === 'replay';
    if (replay && current && !current.videos.length && !current.error && (current.request.kind === 'search' || current.request.kind === 'latest')) {
      return '아직 영상을 찾고 있어요.';
    }
    lookup.current?.abort();
    if (command.kind === 'close') { commit(null); return '미디어 대기 화면으로 돌아왔어요.'; }
    if (replay && current && selected) {
      owner.current = conversation;
      commit({ ...current, key: crypto.randomUUID() });
      return '재생기에 “' + selected.title + '” 영상을 다시 열었어요.';
    }
    // The shared composer has already recorded this user turn when it dispatches.
    const previous = command.kind === 'replay' && (current || owner.current === conversation) ? lastVideo.current : null;
    const request = command.kind === 'replay'
      ? (current?.error ? current.request : previous) ?? remembered?.video ?? recentVideoRequest(messages) ?? { kind: 'prompt' as const }
      : command;
    // Older player records only saved the video link. Recover its query from the previous turn when available.
    const olderRequest = !current && remembered && !remembered.query
      ? recentVideoRequest(messages[messages.length - 1]?.role === 'user' ? messages.slice(0, -1) : messages) : undefined;
    const previousQuery = selected && current?.request.kind === 'search' ? current.request.query
      : remembered?.query ?? (olderRequest?.kind === 'search' ? olderRequest.query : undefined);
    const different = !replay && request.kind === 'search'
      && (request.different || (!!previousQuery && sameSearch(request.query) === sameSearch(previousQuery)));
    const reuse = different && request.kind === 'search' && owner.current === conversation
      && current?.request.kind === 'search' && sameSearch(current.request.query) === sameSearch(request.query)
      && (ended || current.reusable !== false) && current.videos.length ? current : null;
    const keepCurrent = different && !!selected;
    const next = { key: ended && reuse ? reuse.key : crypto.randomUUID(), request, videos: [], selected: 0 };
    if (!keepCurrent) {
      owner.current = conversation;
      lastVideo.current = null;
      commit(next);
    }
    if (request.kind === 'prompt') {
      if (replay) return '다시 열 영상이 아직 없어요. 영상 제목이나 유튜브 링크를 알려 주세요.';
      if (request.day) return '어느 채널에서 ' + (request.day === 'yesterday' ? '어제' : '오늘') + ' 올라온 영상을 볼까요?';
      return request.forChannel ? '어느 채널의 최신 영상을 볼까요? 평소 부르는 이름으로 알려 주세요.' : '어떤 노래나 영상을 틀어드릴까요? 제목이나 주제만 알려 주세요.';
    }
    if (request.kind === 'video') {
      const title = request.title ?? 'YouTube 동영상';
      commit({ ...next, videos: [{ id: request.id, title, channel: request.channel }] });
      return '재생기에 “' + title + '”' + (replay ? ' 영상을 다시 열었어요.' : ' 영상을 열었어요.');
    }
    const controller = new AbortController();
    lookup.current = controller;
    const cancel = () => controller.abort();
    if (signal?.aborted) cancel();
    else signal?.addEventListener('abort', cancel, { once: true });
    try {
      let results = reuse ?? await findYouTubeVideos(request, controller.signal);
      controller.signal.throwIfAborted();
      const recentIds = remembered?.recentIds ?? [];
      const skippedIds = ended && reuse ? [...recentIds, ...reuse.videos.map(video => video.id)] : recentIds;
      const select = (page: YouTubeResults) => different
        ? alternateVideoIndex(page.videos, skippedIds, selected?.id ?? remembered?.video.id)
        : page.videos.length ? 0 : -1;
      let index = select(results);
      const visited = new Set<string>();
      let refreshed = false;
      while (index === -1 && results.nextCursor && !visited.has(results.nextCursor)) {
        const cursor = results.nextCursor;
        visited.add(cursor);
        let more: YouTubeResults;
        try {
          more = await findYouTubeVideos(request, controller.signal, cursor);
        } catch (error) {
          if (refreshed || !(error instanceof SearchPageExpired)) throw error;
          refreshed = true;
          visited.clear();
          more = await findYouTubeVideos(request, controller.signal);
        }
        controller.signal.throwIfAborted();
        const known = new Set(results.videos.map(video => video.id));
        results = {
          videos: [...results.videos, ...more.videos.filter(video => !known.has(video.id))],
          nextCursor: more.nextCursor,
          reusable: more.reusable,
        };
        index = select(results);
      }
      if (index === -1) {
        const error = '이 검색에서 아직 재생하지 않은 영상을 더 찾지 못했어요.';
        if (reuse?.nextCursor) commit({ ...reuse, nextCursor: undefined });
        if (!keepCurrent) commit({ ...next, error });
        return error;
      }
      owner.current = conversation;
      commit({ ...next, videos: results.videos, nextCursor: results.nextCursor, reusable: results.reusable, selected: index });
      const video = results.videos[index];
      const title = '“' + video.title + '”';
      if (request.kind === 'latest' && request.day) {
        return video.channel + ' 채널에서 ' + (request.day === 'yesterday' ? '어제' : '오늘') + ' 올라온 영상 ' + title + '을 재생기에 열었어요.';
      }
      return request.kind === 'latest'
        ? video.channel + (request.upload ? ' 채널에서 요청한 시점에 올라온 영상 ' : ' 채널의 최신 공개 영상 ') + title + '을 재생기에 열었어요.'
        : title + ' 영상을 재생기에 열었어요.';
    } catch (err) {
      const error = controller.signal.aborted ? '영상 검색을 중지했어요.' : err instanceof Error && !(err instanceof TypeError) ? err.message : '유튜브에 연결하지 못했어요.';
      if (!keepCurrent && latest.current?.key === next.key) commit({ ...next, error, needsChannelName: err instanceof ChannelNameNeeded });
      return error;
    } finally {
      signal?.removeEventListener('abort', cancel);
      if (lookup.current === controller) lookup.current = null;
    }
  }, [commit]);
  useEffect(() => () => {
    lookup.current?.abort();
  }, []);
  const receive = useEffectEvent((message: Message) => {
    if (message.type === 'ready') channel.current?.postMessage({ type: 'state', media: latest.current } satisfies Message);
    if (message.type === 'request') {
      if (latest.current?.request.kind === 'prompt') stopPrompt();
      void apply(message.command);
    }
    if (message.type === 'toggle' && !document.querySelector('dialog[open]')) onToggle();
  });
  useEffect(() => {
    if (!detached) return;
    const bus = new BroadcastChannel(channelName);
    channel.current = bus;
    bus.onmessage = ({data}: MessageEvent<Message>) => receive(data);
    bus.postMessage({ type: 'state', media: latest.current } satisfies Message);
    let active = true;
    const off = isTauri() ? listen('voice-media-dismissed', () => {
      if (active) receive({ type: 'request', command: { kind: 'close' } });
    }) : undefined;
    return () => { active = false; void off?.then(stop => stop()); channel.current = null; bus.close(); };
  }, [detached]);
  return { media, apply };
}

export function useVoiceMediaClient() {
  const channel = useRef<BroadcastChannel | null>(null);
  const [media, setMedia] = useState<MediaState>(null);
  useEffect(() => {
    const bus = new BroadcastChannel(channelName);
    channel.current = bus;
    bus.onmessage = ({data}: MessageEvent<Message>) => {
      if (data.type === 'state') setMedia(data.media);
    };
    bus.postMessage({ type: 'ready' } satisfies Message);
    const shortcut = (event: KeyboardEvent) => {
      if (event.key === 'F11' && !event.ctrlKey && !event.metaKey && !event.altKey) {
        event.preventDefault();
        if (!event.repeat) bus.postMessage({ type: 'toggle' } satisfies Message);
      }
    };
    window.addEventListener('keydown', shortcut);
    return () => { window.removeEventListener('keydown', shortcut); channel.current = null; bus.close(); };
  }, []);
  const apply = useCallback((command: MediaCommand) => channel.current?.postMessage({ type: 'request', command } satisfies Message), []);
  return { media, apply };
}
