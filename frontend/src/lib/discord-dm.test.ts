import { describe, expect, it } from 'vitest';
import { aliasKey, dictatedDmContent, dmDecision, parseDiscordDm, validContacts, validDiscordId } from './discord-dm';

describe('Korean Discord DM commands', () => {
  it.each([
    ['디스코드로 민수에게 “10분 뒤 도착해!”라고 보내줘', '민수', '10분 뒤 도착해!'],
    ['민수한테 디스코드로 10분 뒤에 도착한다고 보내 줘.', '민수', '10분 뒤에 도착한다'],
    ['민수에게 내일 만나자고 디엠 보내줘', '민수', '내일 만나자'],
    ['Discord DM으로 윤 지께 "메시지에 DM"이라고 전송해 주세요', '윤 지', '메시지에 DM'],
    ['민수에게 디엠으로 “줄 1\n줄 2” 보내줘', '민수', '줄 1\n줄 2'],
    ['디스코드로 민수에게 내가 쓰는 앱은 Discord라고 보내줘', '민수', '내가 쓰는 앱은 Discord'],
    ['디스코드로 민수에게 내일 논의할 주제는 DM 보내줘', '민수', '내일 논의할 주제는 DM'],
    ['디스코드로 민수한테 디스코드로 이야기하자 보내줘', '민수', '디스코드로 이야기하자'],
    ['디스 코드로 민수에게 연락 달라고 보내줘', '민수', '연락 달라'],
    ['디스코드로 민수에게 이번에는 호출어라고 보내줘', '민수', '이번에는 호출어'],
    ['민수에게 디 엠으로 일찍 만나자고 보내줘', '민수', '일찍 만나자'],
    ['디스코드에서 DM으로 민수에게 “안녕”이라고 보내줘', '민수', '안녕'],
    ['민수에게 디스코드에서 DM으로 안녕 보내 줄 수 있어?', '민수', '안녕'],
    ['디스코드에서 디엠 민수한테 한 시간 뒤 보자고 전송해 주세요', '민수', '한 시간 뒤 보자'],
    ['디스코드에서 민수에게 소식 알려 달라고 전해 줘', '민수', '소식 알려 달라'],
    ['디스코드에서 민수를 찾아서 “나에게 전화해”라고 보내줘', '민수', '나에게 전화해'],
    ['디스코드로 민수에게 뭐하냐고 물어봐줘', '민수', '뭐하냐?'],
    ['디스코드로 윤 지한테 “지금 통화 돼?”라고 물어봐 줘', '윤 지', '지금 통화 돼?'],
    ['디스코드에서 민수에게 DM으로 “ㅇㅇ”을 보내줘', '민수', 'ㅇㅇ'],
  ])('extracts recipient and content from %s', (text, alias, content) => {
    expect(parseDiscordDm(text)).toEqual({ kind: 'compose', alias, content });
  });

  it.each(['디스코드에서 민수를 찾아줘', '디스코드로 민수에게 보내줘', '민수에게 디엠 보내줘'])('can find the recipient before dictation: %s', text => {
    expect(parseDiscordDm(text)).toEqual({ kind: 'person', alias: '민수' });
  });
  it('preserves an ordinary dictation and understands an explicitly quoted reply', () => {
    expect(dictatedDmContent('이걸 집으로 보내줘')).toBe('이걸 집으로 보내줘');
    expect(dictatedDmContent('“내일 만나!”라고 보내줘')).toBe('내일 만나!');
  });
  it.each(['디엠 보내줘', '내 디스코드 친구 중 한 명 골라서 안녕 보내줘',
    '지금 디스코드 열고 인사 보내 줘'])('asks for missing details in %s', text => {
    expect(parseDiscordDm(text)).toEqual({ kind: 'help' });
  });

  it.each(['민수에게 내일 보자고 보내줘', '디스코드 DM 보내는 방법 알려줘', '유튜브로 음악 틀어줘',
    '민수에게 이메일로 “디스코드”라고 보내줘', 'admin에게 이메일로 안녕 보내줘',
    '민수에게 https://discord.com 링크를 메일로 보내줘'])('leaves ordinary requests alone', text => {
    expect(parseDiscordDm(text)).toBeNull();
  });
  it.each(['DM 보냈어?', '디스코드 DM 전송됐어요?'])('keeps receipt questions out of the language model', text => {
    expect(parseDiscordDm(text)).toEqual({ kind: 'status' });
  });

  it.each(['보내', '네, 보내 줘.', '전송해 주세요', '그대로 보내줘', '응, 지금 보내줘'])('accepts explicit confirmation only', text => {
    expect(dmDecision(text)).toBe('send');
  });
  it.each(['취소', '보내지 마', '안 보낼래'])('recognizes cancellation', text => {
    expect(dmDecision(text)).toBe('cancel');
  });
  it.each(['네', '보내면 안 돼', '아직 보내지 말고 기다려', '보내려다가 취소했어'])('ignores ambiguous or longer replies', text => {
    expect(dmDecision(text)).toBeNull();
  });
});

describe('Discord contacts', () => {
  it('keeps the whole user ID as text and rejects malformed IDs', () => {
    expect(validDiscordId('1234567890123456789')).toBe(true);
    expect(validDiscordId('18446744073709551615')).toBe(true);
    for (const id of ['18446744073709551616', '0', '0123', '12e3', '-123', '']) expect(validDiscordId(id)).toBe(false);
    expect(aliasKey(' 찬 우 ')).toBe(aliasKey('찬우'));
  });
  it('loads legacy settings and drops damaged address entries', () => {
    const contact = { alias: '민수', id: '1234567890123456789' };
    expect(validContacts(undefined)).toEqual([]);
    expect(validContacts([null, { alias: ' ', id: '12' }, {alias:'민수', id:12}, contact])).toEqual([contact]);
  });
});
