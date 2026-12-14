export type UploadWindow = { age: number; unit: 'minutes' | 'hours' | 'days'; window: 'ago' | 'within' };
type UploadDay = 'today' | 'yesterday';
export type YouTubeRequest =
  | { kind: 'prompt'; forChannel?: boolean; upload?: UploadWindow; day?: UploadDay }
  | { kind: 'search'; query: string; different?: true }
  | { kind: 'latest'; channel: string; upload?: UploadWindow; day?: UploadDay }
  | { kind: 'video'; id: string; start: number; title?: string; channel?: string };

export type YouTubeCommand = YouTubeRequest | { kind: 'close' } | { kind: 'replay' } | { kind: 'next' };
type VideoRequest = Extract<YouTubeRequest, {kind: 'video'}>;

export interface YouTubeVideo {
  id: string;
  title: string;
  channel?: string;
}

export const youtubeId = /^[A-Za-z0-9_-]{11}$/;
const platform = /(?:유\s*튜\s*브|youtube)(?:\s*(?:에서|으로|로|에|의|를))?/iu;
const mediaWord = /(?:동?영상|뮤직\s*비디오|뮤비|비디오|쇼츠|노래|음악)/u;
const play = /(?:재\s*생(?:\s*(?:해|시켜))?|틀어|들려|보여|띄워|켜|플레이(?:\s*해)?)(?:\s*(?:줘요?|주세요|줄래요?|주실래요|주겠니|주라|봐|볼래요?|라|요))?$/u;
const close = /^(?:(?:유튜브\s*)?(?:동?영상|재생기|플레이어|유튜브|음악|노래)(?:을|를)?\s*)?(?:닫아|꺼|(?:재생\s*)?(?:중지|종료|취소)(?:해)?|그만)(?:\s*(?:줘요?|주세요|줄래요?|봐|요))?$/u;
const link = /https?:\/\/[^\s<>"“”]+|(?<![\w./-])(?:(?:(?:www|m|music)\.)?youtube\.com|(?:www\.)?youtu\.be)\/[^\s<>"“”]+/iu;

function startSeconds(value: string) {
  const parts = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$/i.exec(value);
  const seconds = parts ? Number(parts[1] || 0) * 3600 + Number(parts[2] || 0) * 60 + Number(parts[3] || 0)
    : /^\d+$/.test(value) ? Number(value) : 0;
  return Number.isSafeInteger(seconds) ? seconds : 0;
}

function fromLink(raw: string): YouTubeRequest | null {
  let url: URL;
  try { url = new URL(/^https?:/i.test(raw) ? raw : 'https://' + raw); }
  catch { return null; }
  if (url.username || url.password || url.port) return null;
  const host = url.hostname.replace(/^www\./, '');
  let id: string | null = null;
  if (host === 'youtu.be') id = url.pathname.slice(1).replace(/\/$/, '');
  else if (['youtube.com', 'm.youtube.com', 'music.youtube.com', 'youtube-nocookie.com'].includes(host)) {
    id = url.pathname === '/watch' ? url.searchParams.get('v')
      : /^\/(?:shorts|live|embed)\/([^/]+)\/?$/.exec(url.pathname)?.[1] ?? null;
  } else return null;
  if (!id || !youtubeId.test(id)) return { kind: 'prompt' };
  const time = url.searchParams.get('t') || url.searchParams.get('start') || new URLSearchParams(url.hash.slice(1)).get('t') || '';
  return { kind: 'video', id, start: startSeconds(time) };
}

export function videoByTitleOrLink(input: string): YouTubeRequest {
  const query = input.trim();
  const url = link.exec(query);
  if (url) return fromLink(url[0]) ?? { kind: 'prompt' };
  return query ? { kind: 'search', query } : { kind: 'prompt' };
}

// A channel lookup already asked a question. Accept a name directly, while
// leaving a new request or question to the shared assistant.
export function channelNameReply(input: string): string | undefined {
  const text = input.normalize('NFKC').trim().replace(/[.!。！…]+$/u, '').trim();
  const quoted = /^(?:“([^”]+)”|"([^"]+)"|‘([^’]+)’|'([^']+)')(?:이에요|예요|이요|요)?$/u.exec(text);
  if (quoted) return quoted.slice(1).find(Boolean)?.trim();
  if (!text || text.length > 200 || /[?？\n/]/u.test(text) || text.split(/\s+/u).length > 6) return;
  if (/(?:줘요?|주세요|줄래요?|해봐|해라|해요|할래|어때|뭐야|인가요|있어|있나요|할까|하자|하지\s*마|(?:설명|계산|검색|재생|취소|요약)해)$/u.test(text)
      || /(?:^|\s)(?:취소|그만|아니|몇\s*시|언제|어떻게|왜)(?:\s|$)/u.test(text)
      || /^(?:please|can you|could you|what|when|how|play|show|search|stop)\b/iu.test(text)) return;
  return text.replace(/(?:이에요|예요|이요)$/u, '').trim() || undefined;
}

const again = /^(?:(?:아까|방금|이전|전에|마지막)(?:\s*(?:보던|봤던|본|틀었던|틀어\s*준))?\s*)?(?:(?:그거|그걸|그|이|같은)\s*)?(?:(?:유\s*튜\s*브|youtube)\s*)?(?:(?:동?영상|재생기|노래|음악)(?:을|를)?\s*)?(?:(?:다시|한\s*번\s*더|처음부터|재차)\s*)?(?:재\s*연결(?:\s*해)?|연결\s*해|재생(?:\s*해)?|틀어|보여|보배|들려|열어)(?:\s*(?:줘요?|주세요|줄래요?|봐|요))?$/iu;
const excludeCurrent = /^(?:(?:그|이)\s*(?:거|걸|영상|노래|곡)|(?:지금|방금)\s*(?:나오는|재생\s*중인|틀어\s*준)\s*(?:거|걸|영상|노래|곡)?)\s*(?:말고|빼고)\s*/u;
const another = /^(?:다른|다음)\s*(동?영상|비디오|뮤비|쇼츠|노래|음악|곡|거|것|걸)(?:으로|로|을|를|도)?$/u;
const anotherTopic = /^다른\s+/u;
const anotherBeforeMedia = /\s+다른(?=\s*(?:동?영상|비디오|뮤직\s*비디오|뮤비|쇼츠|노래|음악|곡)(?:을|를)?$)/u;
const uploadDay = /(?:^|\s)(오늘|어제)(?:\s*(?:올라\s*온|올린|업로드\s*(?:된|한)|게시\s*된))?\s*(?:동?영상|비디오)(?:을|를)?$/u;
const finalMediaWord = /(?:동?영상|비디오|뮤비|쇼츠|노래|음악)(?:을|를)?$/u;
const compoundRequest = /말고|빼고|제외|이내|번째|부터|짜리|조회수|틀어|재생|찾아|검색|요약|보여|설명|정리|알려|보내|계산|(?:하고|해서|그리고|또는|이나|한 뒤)\s/u;

function cleanPlaybackText(text: string): string {
  return text.normalize('NFKC').trim().replace(/[.!?。！？…~]+$/u, '').trim()
    // Spaced Korean transcripts and an unfinished final syllable in the IME.
    .replace(/틀\s*어\s*줘(요)?$/u, '틀어줘$1')
    .replace(/틀\s*줘(요)?$/u, '틀어줘$1')
    .replace(/틀[ㅇᄋ]$/u, '틀어');
}

function channelName(subject: string): string {
  return subject.trim().replace(/\s*(?:채널(?:에서|의|에)?|에서|의)$/u, '').trim();
}

function latestChannel(subject: string): string | undefined {
  const latest = /(?:가장\s*|제일\s*)?(?:최신(?:\s*에)?|최근(?:\s*에)?|마지막(?:\s*으로)?|새로|방금)\s*(?:(?:업로드\s*(?:한|된)|올라온|올린|올린\s*것|나온)\s*)?(?:(?:동?영상|비디오|업로드|거|것|편)(?:으로|로|을|를)?\s*)?$/u.exec(subject);
  if (!latest) return;
  let channel = subject.slice(0, latest.index).trim();
  if (/(?:올린|업로드\s*한)/u.test(latest[0])) channel = channel.replace(/(?:이가|이|가)$/u, '');
  return channelName(channel) || undefined;
}

export function parseYouTubeCommand(input: string, current?: YouTubeRequest, transcribed = false, recentMedia = !!current): YouTubeCommand | null {
  const clean = cleanPlaybackText(input);
  // Korean Whisper can hear 틀어 주세요 as 들어 주세요 and the final 줘 as 져.
  const text = transcribed ? clean.replace(/들어\s*(주세요|줘요?)$/u, '틀어$1')
    .replace(/(틀어|재생\s*해|보여|들려|띄워)\s*져(요)?$/u, '$1줘$2') : clean;
  if (!text) return null;
  if (current && (recentMedia || current.kind === 'prompt' || mediaWord.test(text) || platform.test(text)) && close.test(text)) return { kind: 'close' };
  if (again.test(text) && (recentMedia || platform.test(text) || mediaWord.test(text))
      && /다시|한\s*번\s*더|처음부터|연결|방금|아까|그거|그걸/u.test(text)) return { kind: 'replay' };
  const action = play.exec(text);
  const url = link.exec(text);
  if (url) {
    if (!action && text !== url[0]) return null; // Link summaries and questions still go to chat.
    return fromLink(url[0].replace(/[),.!]+$/u, ''));
  }
  const awaitingTitle = current?.kind === 'prompt';
  if (current?.kind === 'latest' && recentMedia && /^@[\p{L}\p{N}_.-]+$/u.test(text)) return { ...current, channel: text };
  if (awaitingTitle && !action && /(?:알려\s*줘|설명해\s*줘|어때|몇\s*시야|뭐야|인가요|있어|있나요|보내\s*줘|찾아\s*줘)$/u.test(text)) return null;

  const subject = action ? text.slice(0, action.index) : text;
  const stripped = subject.replace(/^(?:지금|지금\s*바로|바로)\s+(?=(?:유\s*튜\s*브|youtube|보조\s*화면))/iu, '')
    .replace(/(?:보조|두\s*번째|서브)\s*(?:화면|모니터)(?:에서|에다가|에다|에|으로|로)?/gu, ' ')
    .replace(platform, ' ').replace(/\s+좀\s*$/u, '').trim();
  const target = stripped.replace(excludeCurrent, '');
  const alternative = action && another.exec(target)?.[1];
  if (alternative && (recentMedia || platform.test(text) || !/^(?:거|것|걸)$/u.test(alternative))) return { kind: 'next' };
  if (!awaitingTitle && (!action || !(platform.test(text) || mediaWord.test(text)))) return null;
  const dated = uploadDay.exec(stripped);
  if (dated) {
    const channel = channelName(stripped.slice(0, dated.index));
    const day = dated[1] === '어제' ? 'yesterday' : 'today';
    return channel ? { kind: 'latest', channel, day } : { kind: 'prompt', forChannel: true, day };
  }
  const channel = latestChannel(stripped);
  if (channel) return { kind: 'latest', channel };
  if (/^(?:가장\s*)?(?:최신|최근(?:에)?)\s*(?:올라온\s*)?(?:동?영상|거|것)(?:을|를)?$/u.test(stripped)) return { kind: 'prompt', forChannel: true };
  if (awaitingTitle && current.forChannel && stripped) {
    return current.day ? {kind: 'latest', channel: stripped, day: current.day} : {kind: 'latest', channel: stripped, upload: current.upload};
  }
  const different = !!action && (target !== stripped || anotherTopic.test(target) || anotherBeforeMedia.test(target));
  const query = (different ? target.replace(anotherTopic, '').replace(anotherBeforeMedia, '') : stripped)
    .replace(/\s*(?:아무\s*거나(?:\s*(?:하나|한\s*편))?|(?:영상|노래)\s*하나만?)\s*$/u, '')
    .replace(/\s*(?:찾아서|검색해서)\s*$/u, '')
    .replace(/^(?:동?영상|비디오)(?:으로|로|을|를)?(?:\s+|$)/u, '')
    .replace(/(?:^|\s)(?:동?영상|비디오)(?:으로|로|을|를)?$/u, '')
    .replace(/(뮤직\s*비디오|뮤비|음악|노래)(?:을|를)$/u, '$1')
    .replace(/^[\s"'“‘]+|[\s"'”’]+$/gu, '').replace(/\s+/g, ' ').trim();
  if (!query || /^(?:동?영상|뮤비|뮤직\s*비디오|음악|노래)(?:을|를)?$/u.test(query)) return { kind: 'prompt' };
  return different ? { kind: 'search', query, different: true } : { kind: 'search', query };
}

export function isStandalonePlayback(input: string, request: YouTubeCommand | null): boolean {
  if (request?.kind !== 'search' && request?.kind !== 'latest') return false;
  const text = cleanPlaybackText(input);
  const action = play.exec(text);
  if (!action) return false;
  const subject = text.slice(0, action.index).trim().replace(excludeCurrent, '');
  if (!/^[\p{L}\p{N} @+&._-]{1,200}$/u.test(subject) || compoundRequest.test(subject)) return false;
  if (request.kind === 'search' && /올라\s*온|올린|업로드|게시|(?:^|\s)(?:오늘|어제|최근|최신|지난|다시)(?:\s|$)/u.test(subject)) return false;
  return platform.test(subject) || finalMediaWord.test(subject);
}

// Older conversations stored only the words. Recover the requested search from
// adjacent user turns without treating an assistant's promise as a player receipt.
export function recentVideoRequest(messages: readonly {role: string; content: string; localSource?: string}[]): YouTubeRequest | undefined {
  for (let i = messages.length - 1; i >= Math.max(0, messages.length - 10); i--) {
    const message = messages[i];
    if (message.role !== 'user') {
      if (message.localSource && message.localSource !== 'youtube') return;
      continue;
    }
    const command = parseYouTubeCommand(message.content, undefined, false, true);
    if (command?.kind === 'replay' || command?.kind === 'next') continue;
    return command?.kind === 'latest' || command?.kind === 'search' || command?.kind === 'video' ? command : undefined;
  }
}

const lastVideoKey = 'openjarvis-last-youtube-video';

export function rememberVideo(conversation: string | null, video: VideoRequest, query?: string) {
  if (!conversation) return;
  try {
    const previous = recalledPlayback(conversation);
    const recentIds = [video.id, ...(previous?.recentIds ?? []).filter(id => id !== video.id)];
    localStorage.setItem(lastVideoKey, JSON.stringify({conversation, video, query, recentIds}));
  } catch { /* The visible player still owns the selection. */ }
}

export function recalledPlayback(conversation: string | null): {video: VideoRequest; query?: string; recentIds: string[]} | undefined {
  if (!conversation) return;
  try {
    const saved = JSON.parse(localStorage.getItem(lastVideoKey) || 'null');
    const video = saved?.video;
    if (saved?.conversation === conversation && video?.kind === 'video' && typeof video.id === 'string' && youtubeId.test(video.id)
        && Number.isSafeInteger(video.start) && video.start >= 0 && (video.title === undefined || typeof video.title === 'string')
        && (video.channel === undefined || typeof video.channel === 'string')) {
      const recentIds = Array.isArray(saved.recentIds)
        ? saved.recentIds.filter((id: unknown) => typeof id === 'string' && youtubeId.test(id)) : [];
      return {
        video,
        query: typeof saved.query === 'string' ? saved.query : undefined,
        recentIds: [...new Set<string>([video.id, ...recentIds])],
      };
    }
  } catch { /* A missing record is a normal first run. */ }
}

export function recalledVideo(conversation: string | null): VideoRequest | undefined {
  return recalledPlayback(conversation)?.video;
}

export function alternateVideoIndex(videos: readonly YouTubeVideo[], recentIds: readonly string[], currentId?: string): number {
  const watched = new Set(recentIds);
  return videos.findIndex(video => video.id !== currentId && !watched.has(video.id));
}
