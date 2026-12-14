import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiFetch } from './api';
import { answerGoogleQuestion } from './google-questions';
import { playerCommand, runDesktopTurn, voiceHistory } from './desktop-assistant';
import type { ChatMessage } from '../types';

vi.mock('./api', () => ({apiFetch: vi.fn(), isTauri: () => true}));
vi.mock('./google-questions', () => ({answerGoogleQuestion: vi.fn(), googleQuestion: () => null}));
const fetchStep = vi.mocked(apiFetch);
const reply = (value: unknown) => Promise.resolve(Response.json(value));
const call = (text: string, host = vi.fn(), signal = new AbortController().signal) =>
  runDesktopTurn('local', [], text, signal, host, vi.fn());

describe('desktop assistant', () => {
  beforeEach(() => vi.clearAllMocks());

  it('keeps the current question and recent complete exchanges without modifying the conversation', () => {
    const messages: ChatMessage[] = Array.from({length: 15}, (_, i) => ({
      id: String(i), role: i % 2 === 0 ? 'user' : 'assistant', content: '가'.repeat(1800), timestamp: i,
    }));
    expect(voiceHistory(messages)).toEqual(messages.slice(-5));
    expect(messages).toHaveLength(15);
    messages[14].content = '나'.repeat(15000);
    expect(voiceHistory(messages)).toEqual(messages.slice(-3));
  });

  it('skips the tool selector for a greeting or a direct name question only', async () => {
    expect(await call('안녕하세요!')).toBeNull();
    expect(await call('너 이름이 뭐야?')).toBeNull();
    expect(fetchStep).not.toHaveBeenCalled();
    fetchStep.mockImplementationOnce(() => reply({kind: 'chat'}));
    await call('안녕, 오늘 일정 알려줘');
    expect(fetchStep).toHaveBeenCalledOnce();
  });

  it.each([[422, '요청 형식'], [403, '사용 권한'], [503, '서버 오류']] as const)(
    'distinguishes HTTP %s from losing connectivity', async (status, message) => {
      fetchStep.mockResolvedValueOnce(new Response(null, {status}));
      await expect(call('일정 확인해 줘')).rejects.toThrow(message);
    },
  );

  it('continues with the host receipt and the result of a second tool', async () => {
    vi.mocked(answerGoogleQuestion).mockResolvedValue('테스트 영수증 84,000원');
    fetchStep.mockImplementationOnce(() => reply({kind: 'host', name: 'gmail', arguments: {view: 'recent'}}))
      .mockImplementationOnce(() => reply({kind: 'observed', name: 'calculator', arguments: {expression: '84000 / 4'}, content: '21000.0'}))
      .mockImplementationOnce(() => reply({kind: 'answer', content: '한 명당 21,000원이에요.'}));
    const result = await call('최근 받은 테스트 영수증 금액을 넷이 나눠 줘');
    expect(result?.content).toContain('21,000원');
    const last = JSON.parse(String(fetchStep.mock.calls[2][1]?.body));
    expect(last.observations.map((o: {content: string}) => o.content)).toEqual(['테스트 영수증 84,000원', '21000.0']);
    expect(result?.toolCalls?.[0]).toMatchObject({tool: 'calculator', status: 'success', result: '21000.0'});
  });

  it('uses the same channel and age when opening a time-filtered upload', () => {
    expect(playerCommand({operation: 'channel_upload', subject: '아무탈', age: 1, unit: 'hours', window: 'ago'}))
      .toEqual({kind: 'latest', channel: '아무탈', upload: {age: 1, unit: 'hours', window: 'ago'}});
  });

  it.each([
    ['다른 거 틀어봐', {kind: 'next'}],
    ['다른거 틀어 볼래?', {kind: 'next'}],
    ['다른 신나는 팝 노래 틀어줘', {kind: 'search', query: '신나는 팝 노래', different: true}],
    ['왈도쿤 영상 틀어 줄래?', {kind: 'search', query: '왈도쿤'}],
    ['유튜브에서 왈도쿤 노래 틀어줘', {kind: 'search', query: '왈도쿤 노래'}],
    ['유튜브에서 왈도쿤 노래 틀ㅇ', {kind: 'search', query: '왈도쿤 노래'}],
    ['유튜브에서 왈도쿤 노래 틀 어 줘.', {kind: 'search', query: '왈도쿤 노래'}],
    ['유튜브에서 왈도쿤 영상 틀어줘', {kind: 'search', query: '왈도쿤'}],
    ['유튜브에서 왈도쿤 다른 영상 틀어', {kind: 'search', query: '왈도쿤', different: true}],
    ['유튜브에서 왈도쿤 어제 영상 틀어줘', {kind: 'latest', channel: '왈도쿤', day: 'yesterday'}],
    ['영상 틀어줘', {kind: 'prompt'}],
    ['노래 틀어줘', {kind: 'prompt'}],
  ])('does not replay the last video for %s', async (text, command) => {
    const history: ChatMessage[] = [
      {id: 'previous', role: 'assistant', timestamp: 0, content: '이전 영상을 열었어요.', localSource: 'youtube'},
    ];
    const host = vi.fn().mockResolvedValue('재생기 결과');
    const result = await runDesktopTurn('local', history, text, new AbortController().signal, host, vi.fn());
    expect(result).toEqual({content: '재생기 결과', localSource: 'youtube'});
    expect(host).toHaveBeenCalledExactlyOnceWith({name: 'youtube', command});
    expect(fetchStep).not.toHaveBeenCalled();
  });

  it('keeps a newly requested title if the model tries to replay the previous video', async () => {
    fetchStep.mockImplementationOnce(() => reply({kind: 'host', name: 'youtube_player', arguments: {operation: 'replay'}}));
    const host = vi.fn().mockResolvedValue('새 영상');
    expect(await call('아이유 밤편지 영상 찾아서 틀어줘', host)).toEqual({content: '새 영상', localSource: 'youtube'});
    expect(host).toHaveBeenCalledExactlyOnceWith({name: 'youtube', command: {kind: 'search', query: '아이유 밤편지'}});
  });

  it('passes an indirect request for the next video to the existing playlist', async () => {
    fetchStep.mockImplementationOnce(() => reply({kind: 'host', name: 'youtube_player', arguments: {operation: 'next'}}))
      .mockImplementationOnce(() => reply({kind: 'answer', content: '다음 영상 열었어요.'}));
    const host = vi.fn().mockResolvedValue('다음 영상 열었어요.');
    expect(await call('이미 본 편이니까 건너뛰자', host)).toMatchObject({content: '다음 영상 열었어요.', localSource: 'youtube'});
    expect(host).toHaveBeenCalledExactlyOnceWith({name: 'youtube', command: {kind: 'next'}});
    const followUp = JSON.parse(String(fetchStep.mock.calls[1][1]?.body));
    expect(followUp.observations).toEqual([
      {name: 'youtube_player', arguments: {operation: 'next'}, content: '다음 영상 열었어요.'},
    ]);
  });

  it('routes a request with multiple actions through the assistant', async () => {
    fetchStep.mockImplementationOnce(() => reply({kind: 'chat'}));
    const host = vi.fn();
    expect(await call('왈도쿤 영상 요약하고 다른 영상 틀어줘', host)).toBeNull();
    expect(fetchStep).toHaveBeenCalledTimes(1);
    expect(host).not.toHaveBeenCalled();
  });

  it('returns an actual player receipt if the next request fails without reopening the player', async () => {
    fetchStep.mockImplementationOnce(() => reply({kind: 'host', name: 'youtube_player', arguments: {operation: 'replay'}}))
      .mockRejectedValueOnce(new TypeError('network'));
    const host = vi.fn().mockResolvedValue('재생할 영상이 없어요.');
    expect(await call('그거 한 번 더', host)).toMatchObject({content: '재생할 영상이 없어요.', localSource: 'youtube'});
    expect(host).toHaveBeenCalledTimes(1);
  });

  it('stops at the Discord draft and leaves approval with the user', async () => {
    fetchStep.mockImplementationOnce(() => reply({kind: 'host', name: 'discord_draft', arguments: {recipient: '예시', content: '안녕'}}));
    const host = vi.fn().mockResolvedValue('받는 사람 확인 대기');
    expect((await call('디스코드 초안', host))?.content).toBe('받는 사람 확인 대기');
    expect(host).toHaveBeenCalledWith({name: 'discord', recipient: '예시', content: '안녕'});
    expect(fetchStep).toHaveBeenCalledTimes(1);
  });

  it('does not open a player for quoted examples or a cancelled turn', async () => {
    const host = vi.fn();
    fetchStep.mockImplementationOnce(() => reply({kind: 'chat'}));
    expect(await call('유튜브에서 노래 틀어줘를 영어로 하면?', host)).toBeNull();
    const cancel = new AbortController();
    fetchStep.mockImplementationOnce(() => {
      cancel.abort();
      return reply({kind: 'host', name: 'youtube_player', arguments: {operation: 'replay'}});
    });
    await expect(call('다시 틀어 줘', host, cancel.signal)).rejects.toThrow();
    expect(host).not.toHaveBeenCalled();
  });
});
