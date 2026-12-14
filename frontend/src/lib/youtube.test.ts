import { describe, expect, it, vi } from 'vitest';
import { alternateVideoIndex, channelNameReply, parseYouTubeCommand, recentVideoRequest, recalledPlayback, recalledVideo, rememberVideo, videoByTitleOrLink } from './youtube';

describe('YouTube commands in the voice console', () => {
  it('accepts a spoken display name after a channel question and permits a topic switch', () => {
    expect(channelNameReply('왈도쿤.')).toBe('왈도쿤');
    expect(channelNameReply('푸른 숲 다시보기예요')).toBe('푸른 숲 다시보기');
    expect(channelNameReply('“달빛 아래”요')).toBe('달빛 아래');
    for (const words of ['내일 일정 보여줘', '그럼 한 시간 전에 올라온 걸 찾아줘', '오늘 날씨 어때?', '취소']) {
      expect(channelNameReply(words)).toBeUndefined();
    }
  });

  it.each([
    ['보조 화면에서 유튜브로 아이유 밤편지 공식 뮤직비디오 틀어 줘.', '아이유 밤편지 공식 뮤직비디오'],
    ['고양이 골골송 영상을 유튜브에서 재생해 줄래?', '고양이 골골송'],
    ['유튜브 영상 달 착륙 재생해줘', '달 착륙'],
    ['아이유 밤편지 뮤직비디오 보여 줘', '아이유 밤편지 뮤직비디오'],
    ['YouTube에서 NASA Artemis 찾아서 틀어주세요', 'NASA Artemis'],
  ])('extracts a title from %s', (text, query) => {
    expect(parseYouTubeCommand(text)).toEqual({ kind: 'search', query });
  });

  it.each([
    ['https://www.youtube.com/watch?v=M7lc1UVf-VE&t=1m2s', 62],
    ['youtu.be/M7lc1UVf-VE?t=15 틀어줘', 15],
    ['https://m.youtube.com/shorts/M7lc1UVf-VE', 0],
    ['https://www.youtube.com/live/M7lc1UVf-VE#t=1h', 3600],
  ])('opens an exact video from %s', (text, start) => {
    expect(parseYouTubeCommand(text)).toEqual({ kind: 'video', id: 'M7lc1UVf-VE', start });
  });

  it.each([
    '유튜브 영상 재생하는 방법을 알려줘', '유튜브 영상 재생하지 마', '고양이 영상 추천해 줘',
    '유튜브 https://youtube.com/watch?v=M7lc1UVf-VE 요약해 줘', '에어컨 틀어줘',
    'https://youtube.com.example.org/watch?v=M7lc1UVf-VE 재생해줘',
    'https://youtube.com@example.org/watch?v=M7lc1UVf-VE 재생해줘',
  ])('leaves other requests in chat: %s', text => {
    expect(parseYouTubeCommand(text)).toBeNull();
  });

  it('asks for a missing title and accepts the next title or cancellation', () => {
    const prompt = { kind: 'prompt' } as const;
    expect(parseYouTubeCommand('유튜브 영상 재생해줘')).toEqual(prompt);
    expect(parseYouTubeCommand('https://www.youtube.com/playlist?list=pl')).toEqual(prompt);
    expect(parseYouTubeCommand('아이유 밤편지', prompt)).toEqual({ kind: 'search', query: '아이유 밤편지' });
    expect(parseYouTubeCommand('오늘 날씨 어때?', prompt)).toBeNull();
    expect(parseYouTubeCommand('취소', prompt)).toEqual({ kind: 'close' });
    expect(parseYouTubeCommand('영상 꺼줘', { kind: 'search', query: '고양이' })).toEqual({ kind: 'close' });
  });

  it.each([
    ['지금 유튜브에서 왈도쿤 최신 영상 틀어줘', '왈도쿤'],
    ['왈도쿤 채널에서 가장 최근에 올라온 동영상 보여 줘', '왈도쿤'],
    ['유튜브에서 왈도쿤이 최근에 올린 거 틀어줘', '왈도쿤'],
    ['@10dokun 최신 영상 재생해 주세요', '@10dokun'],
  ])('looks up a channel upload for %s', (text, channel) => {
    expect(parseYouTubeCommand(text)).toEqual({ kind: 'latest', channel });
  });

  it('uses the recent media turn for a short retry, without taking another topic', () => {
    const current = { kind: 'latest', channel: '왈도쿤' } as const;
    for (const text of ['다시 보배줘', '그거 다시 틀어줘', '그 영상 한 번 더 보여 줘']) {
      expect(parseYouTubeCommand(text, current)).toEqual({ kind: 'replay' });
    }
    expect(parseYouTubeCommand('유튜브 영상 다시 연결 해줘', undefined)).toEqual({ kind: 'replay' });
    expect(parseYouTubeCommand('다시 보여줘', current, false, false)).toBeNull();
    expect(parseYouTubeCommand('메일 다시 보여줘', current)).toBeNull();
    expect(parseYouTubeCommand('다시 보내줘', current)).toBeNull();
    expect(parseYouTubeCommand('영상 다시 연결하는 방법 알려줘', current)).toBeNull();
    expect(parseYouTubeCommand('유튜브에서 왈도쿤 영상 아무거나 하나 틀어줘')).toEqual({ kind: 'search', query: '왈도쿤' });
  });

  it.each([
    '다른 거 틀어봐',
    '다른 영상을 틀어 줘',
    '지금 나오는 거 말고 다른 노래 틀어줘',
    '다음 곡 재생해 주세요',
  ])('recognizes a request for a different result: %s', text => {
    const current = { kind: 'search', query: '아이유 밤편지' } as const;
    expect(parseYouTubeCommand(text, current)).toEqual({ kind: 'next' });
    expect(parseYouTubeCommand('다른 거 틀어봐')).toBeNull();
  });

  it('keeps the topic and marks explicit alternatives for the player', () => {
    const alternate = {kind: 'search', query: '신나는 팝 노래', different: true};
    expect(parseYouTubeCommand('다른 신나는 팝 노래 틀어줘')).toEqual(alternate);
    expect(parseYouTubeCommand('지금 나오는 거 말고 신나는 팝 노래 틀어줘')).toEqual(alternate);
    expect(parseYouTubeCommand('신나는 팝 노래 틀어줘')).toEqual({kind: 'search', query: '신나는 팝 노래'});
    expect(parseYouTubeCommand('“다른 길” 노래 틀어줘')).not.toHaveProperty('different');
  });

  it('recovers an older request from adjacent user turns and respects a topic switch', () => {
    const messages = [
      { role: 'user', content: '지금 유튜브에서 왈도쿤 최신 영상 틀어줘' },
      { role: 'assistant', content: '검색할게요' },
      { role: 'user', content: '다시 보배줘' },
      { role: 'assistant', content: '어떤 것을 다시 보여드릴까요?' },
      { role: 'user', content: '유튜브 영상 다시 연결 해줘' },
      { role: 'user', content: '다른 거 틀어봐' },
    ];
    expect(recentVideoRequest(messages)).toEqual({kind:'latest', channel:'왈도쿤'});
    expect(recentVideoRequest([...messages, {role:'user', content:'오늘 날씨 어때?'}])).toBeUndefined();
    const prompt = parseYouTubeCommand('유튜브 최신 영상 틀어줘');
    expect(prompt).toEqual({kind:'prompt', forChannel:true});
    expect(parseYouTubeCommand('왈도쿤', {kind:'prompt', forChannel:true})).toEqual({kind:'latest', channel:'왈도쿤'});
    const upload = {age: 1, unit: 'hours', window: 'ago'} as const;
    expect(parseYouTubeCommand('왈도쿤 다시보기', {kind:'prompt', forChannel:true, upload}))
      .toEqual({kind:'latest', channel:'왈도쿤 다시보기', upload});
  });

  it('remembers the actual selected item for reconnection in its conversation', () => {
    const items = new Map<string,string>();
    vi.stubGlobal('localStorage', {getItem: (k: string) => items.get(k), setItem: (k: string,v: string) => items.set(k,v)});
    try {
      const video = {kind:'video', id:'M7lc1UVf-VE', title:'직접 선택한 두 번째 영상', start:0} as const;
      items.set('openjarvis-last-youtube-video', JSON.stringify({conversation: 'a', video}));
      expect(recalledVideo('a')).toEqual(video);
      expect(recalledPlayback('a')?.recentIds).toEqual([video.id]);
      expect(recalledVideo('b')).toBeUndefined();
      const alternate = {kind: 'video', id: 'swpn1rsIUFw', start: 0} as const;
      rememberVideo('a', alternate, '신나는 팝 노래');
      expect(recalledPlayback('a')).toEqual({video: alternate, query: '신나는 팝 노래', recentIds: [alternate.id, video.id]});
    } finally { vi.unstubAllGlobals(); }
  });

  it('prefers unseen search results and never picks the current video as an alternative', () => {
    const ids = ['L3fvGsxqpFc', 'swpn1rsIUFw', '8X6mVeCH2tM'];
    const videos = ids.map(id => ({id, title: id}));
    expect(alternateVideoIndex(videos, [ids[1], ids[0]], ids[1])).toBe(2);
    expect(alternateVideoIndex(videos, [ids[2], ids[1], ids[0]], ids[2])).toBe(-1);
    expect(alternateVideoIndex(videos.slice(0, 1), [ids[0]], ids[0])).toBe(-1);
  });

  it('keeps watched IDs after more than one search page has been played', () => {
    const items = new Map<string, string>();
    vi.stubGlobal('localStorage', {getItem: (k: string) => items.get(k), setItem: (k: string, v: string) => items.set(k, v)});
    try {
      const ids = Array.from({length: 25}, (_, index) => `${index}`.padStart(11, '0'));
      for (const id of ids) rememberVideo('a', {kind: 'video', id, start: 0}, '예시 채널');
      expect(recalledPlayback('a')?.recentIds).toEqual([...ids].reverse());
    } finally { vi.unstubAllGlobals(); }
  });

  it('recognizes the local speech engine’s playback ending only for microphone input', () => {
    const heard = '유튜브에서 고양이 골골송 틀어져.';
    expect(parseYouTubeCommand(heard)).toBeNull();
    expect(parseYouTubeCommand(heard, undefined, true)).toEqual({ kind: 'search', query: '고양이 골골송' });
    expect(parseYouTubeCommand('지금 유튜브에서 왈도쿤 최신 영상 틀어져', undefined, true)).toEqual({kind:'latest', channel:'왈도쿤'});
    expect(parseYouTubeCommand('유튜브에서 뮤직비디오를 들어주세요.', undefined, true)).toEqual({ kind: 'prompt' });
  });

  it('accepts a corrected literal title in the player while validating pasted links', () => {
    expect(videoByTitleOrLink('오늘 날씨 어때')).toEqual({ kind: 'search', query: '오늘 날씨 어때' });
    expect(videoByTitleOrLink('youtu.be/M7lc1UVf-VE')).toEqual({ kind: 'video', id: 'M7lc1UVf-VE', start: 0 });
    expect(videoByTitleOrLink('https://example.org/private')).toEqual({ kind: 'prompt' });
  });
});
