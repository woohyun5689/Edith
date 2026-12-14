import { apiFetch, isLocalApiBase, isTauri } from './api';
import { youtubeId, type YouTubeRequest, type YouTubeVideo } from './youtube';

export class ChannelNameNeeded extends Error {}
export class SearchPageExpired extends Error {}

export type YouTubeResults = { videos: YouTubeVideo[]; nextCursor?: string; reusable?: boolean };

export async function findYouTubeVideos(request: Extract<YouTubeRequest, { kind: 'search' | 'latest' }>, signal: AbortSignal, after?: string): Promise<YouTubeResults> {
  const latest = request.kind === 'latest';
  const query = latest ? request.channel : request.query;
  const path = '/v1/media/youtube/' + (latest ? 'latest' : 'search-page');
  const params = new URLSearchParams({ q: query });
  if (!latest && after) params.set('after', after);
  if (latest && request.upload) {
    for (const [key, value] of Object.entries(request.upload)) params.set(key, String(value));
  }
  if (latest && request.day) {
    const now = new Date();
    const day = now.getDate() - (request.day === 'yesterday' ? 1 : 0);
    const midnight = (date: number) => new Date(now.getFullYear(), now.getMonth(), date).toISOString();
    params.set('published_from', midnight(day));
    params.set('published_before', midnight(day + 1));
  }
  let res = await apiFetch(path + '?' + params, { signal, cache: 'no-store' });
  if (!latest && !after && res.status === 404 && (await res.clone().json().catch(() => ({}))).detail === 'Not Found') {
    res = await apiFetch('/v1/media/youtube/search?' + params, { signal, cache: 'no-store' });
  }
  let rows: YouTubeVideo[];
  let nextCursor: string | undefined;
  let reusable: boolean | undefined;
  if (latest && !request.upload && !request.day && res.status === 404 && isTauri() && isLocalApiBase()) {
    const { invoke } = await import('@tauri-apps/api/core');
    const result = await invoke<{videos?: YouTubeVideo[]; error?: string}>('local_youtube_latest', { channel: query });
    signal.throwIfAborted();
    if (result.error) throw new Error(result.error);
    rows = result.videos ?? [];
  } else {
    if (!res.ok) {
      const detail = (await res.json().catch(() => ({}))).detail;
      if (latest && res.status === 409) throw new ChannelNameNeeded(typeof detail === 'string' ? detail : '채널 이름을 말씀해 주세요.');
      if (!latest && after && res.status === 410) throw new SearchPageExpired('이어 보던 검색 결과를 갱신하지 못했어요.');
      throw new Error(typeof detail === 'string' ? detail : '유튜브 검색에 연결하지 못했어요.');
    }
    const data = await res.json();
    rows = Array.isArray(data) ? data : data.videos;
    if (typeof data.next_cursor === 'string' && data.next_cursor) nextCursor = data.next_cursor;
    if (!latest) reusable = !Array.isArray(data) && data.reusable !== false;
  }
  const videos = rows.filter(row => youtubeId.test(row.id) && typeof row.title === 'string' && row.title);
  if (!videos.length && !nextCursor && !after) throw new Error(latest ? '이 채널에서 공개된 일반 영상을 찾지 못했어요.' : '찾아봤는데, 맞는 영상이 없어요. 다른 제목이나 유튜브 링크를 알려 주실래요?');
  return { videos, nextCursor, reusable };
}
