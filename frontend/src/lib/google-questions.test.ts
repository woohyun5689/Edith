import { describe, expect, it, vi } from 'vitest';
import { googleQuestion, answerGoogleQuestion } from './google-questions';
import { googlePreview } from './google-account';
import type { ChatMessage } from '../types';

vi.mock('./google-account', () => ({ googlePreview: vi.fn() }));
const reply = (localSource: ChatMessage['localSource'], content = ''): ChatMessage => ({ id: '1', role: 'assistant', timestamp: 0, content, localSource });

describe('Google questions in the shared composer', () => {
  it.each([
    ['오늘 일정 뭐 있어?', 'gcalendar', 'today'], ['내일 스케줄 알려 줘', 'gcalendar', 'tomorrow'],
    ['이번 주 약속 보여줘', 'gcalendar', 'week'], ['오늘 뭐 잡혀 있어?', 'gcalendar', 'today'],
    ['새로 온 메일 좀 보여줘', 'gmail', 'recent'], ['오늘 안 읽은 메일 있어?', 'gmail', 'today-unread'],
    ['드라이브에서 최근 파일 찾아줘', 'gdrive', 'recent'],
  ])('routes %s with its filter', (query, service, view) => expect(googleQuestion(query)).toEqual({service, view}));
  it.each(['메일 보내줘', '내일 일정 취소해줘', '드라이브에서 계약서 찾아줘', '구글 메일 연결하는 코드 짜줘',
    '회의 요청 메일 찾아서 준비해 줘', '메일 보여주지 마', '유튜브 영상 다시 연결 해줘'])('leaves other actions untouched: %s', q => expect(googleQuestion(q)).toBeNull());
  it('refers only to the preceding local result', async () => {
    const last = reply('gcalendar', '오늘 일정입니다.\n1. 점심\n2. 회의');
    expect(googleQuestion('그럼 내일은?', last)).toEqual({service:'gcalendar', view:'tomorrow'});
    expect(googleQuestion('그럼 내일은?', reply('youtube'))).toBeNull();
    const lookup = googleQuestion('그중 두 번째는?', last)!;
    expect(await answerGoogleQuestion(lookup, [last], new AbortController().signal)).toBe('2. 회의');
    expect(googlePreview).not.toHaveBeenCalled();
  });
  it('keeps mail subjects verbatim under the conversational introduction', async () => {
    vi.mocked(googlePreview).mockResolvedValueOnce({
      state: 'ready', items: [{ id: '1', url: '', title: '작업을 완료했습니다.', detail: '테스트', when: '' }],
    });
    const lookup = googleQuestion('오늘 받은 메일 보여줘')!;
    expect(await answerGoogleQuestion(lookup, [], new AbortController().signal)).toBe(
      '오늘 받은 메일을 최대 세 건까지 보여드릴게요.\n1. 작업을 완료했습니다. · 테스트',
    );
  });
  it('queries unread mail directly and describes a failed read', async () => {
    vi.mocked(googlePreview).mockResolvedValueOnce({state:'ready', items:[]}).mockResolvedValueOnce({state:'unavailable', items:[]});
    const signal = new AbortController().signal;
    const lookup = googleQuestion('안 읽은 메일 있어?')!;
    expect(await answerGoogleQuestion(lookup, [], signal)).toBe('읽지 않은 메일이 없어요.');
    expect(googlePreview).toHaveBeenCalledWith('gmail', signal, 'unread');
    expect(await answerGoogleQuestion(lookup, [], signal)).toContain('불러오지 못했어요');
  });
});
