import type { ChatMessage } from '../types';
import { googlePreview, type GoogleService, type GoogleView } from './google-account';

type Lookup = {service: GoogleService; view: GoogleView; entry?: number; repeat?: boolean};
const calendar = /(?:캘린더|캘린다|달력|일정|스케[줄쥴]|약속)/u;
const mail = /(?:이메일|지메일|gmail|메일|편지함)/iu;
const drive = /(?:구글)?드라이브|googledrive/iu;
const ignored = /취소|추가|만들|만드|변경해|수정해|삭제|보내|전송|공유|옮겨|등록|요약|설정|연결|방법|코드|하지마/u;
const readEnd = /(?:좀)?(?:내용|목록|리스트)?(?:좀)?(?:뭐가?|어떤게|무슨)?(?:있(?:어|나|니|지|나요|을까|는지)|잡혀있(?:어|나|지)|보여|알려|말해|불러|읽어|확인|찾아|조회)(?:봐|해)?(?:줘|주세요|줄래|주실래|요)?$/u;
const modifiers = /^(?:(?:내|나의|제|구글|google|지금|오늘|내일|이번주|앞으로|다가오는|향후7일|최근에?|최신|방금|새로|새|받은|들어온|도착한|온|읽지않은|안읽은|미확인|수정한|수정된|작업한|변경된|저장한|어떤|무슨|뭐|들|좀|모두|목록|내역|파일|문서|에서|으로|에는|에|은|는|이|가|을|를|와|과|의))*$/iu;

export function googleQuestion(input: string, previous?: ChatMessage): Lookup | null {
  const text = input.normalize('NFKC').toLowerCase().replace(/[\s,.?!~。！？]+/gu, '');
  if (!text || text.length > 120 || ignored.test(text)) return null;
  const context = previous?.role === 'assistant' ? previous.localSource : undefined;
  if (context && context !== 'youtube') {
    if (/^(?:그거|그걸)?(?:다시|한번더)(?:보여|보배|읽어)(?:줘|주세요|줄래)?$/u.test(text)) return {service: context, view: 'recent', repeat: true};
    const ordinal = /^(?:(?:그|이)중(?:에서)?|그럼)?(첫(?:번째|째)|두번째|둘째|세번째|셋째|[1-3](?:번(?:째)?))(?:항목|메일|일정|파일)?(?:은|는|이|가|을|를)?(?:뭐야|뭔데|알려줘|보여줘|읽어줘)?$/u.exec(text);
    if (ordinal) {
      const entry = /^[첫1]/u.test(ordinal[1]) ? 1 : /^[두둘2]/u.test(ordinal[1]) ? 2 : 3;
      return {service: context, view: 'recent', entry};
    }
    if (context === 'gcalendar' && /^(?:그럼|그러면)?(?:오늘|내일|이번주)(?:은|는|일정은)?$/u.test(text)) {
      return {service: context, view: text.includes('내일') ? 'tomorrow' : text.includes('이번주') ? 'week' : 'today'};
    }
    if (context === 'gmail' && /^(?:그럼)?(?:안읽은|읽지않은)(?:거|건|것|메일)(?:만|은|는)?(?:보여줘)?$/u.test(text)) return {service: context, view: 'unread'};
  }
  const service = mail.test(text) ? 'gmail' : calendar.test(text) ? 'gcalendar' : drive.test(text) ? 'gdrive'
    : /^(?:오늘|내일|이번주)(?:은|는)?(?:뭐|뭐가|무슨약속이)잡혀있/u.test(text) ? 'gcalendar' : null;
  if (!service) return null;
  const noun = service === 'gmail' ? mail : service === 'gdrive' ? drive : calendar;
  const subject = text.replace(readEnd, '').replace(noun, '').replace(/(?:뭐야|뭐지|어때|뭔가요|알려줘)$/u, '');
  if (!modifiers.test(subject)) return null;
  const today = text.includes('오늘');
  const unread = /안읽은|읽지않은|미확인/u.test(text);
  if (service === 'gmail' && !/내일|이번주/u.test(text)) return {service, view: today ? (unread ? 'today-unread' : 'today') : unread ? 'unread' : 'recent'};
  if (service === 'gcalendar') return {service, view: today ? 'today' : text.includes('내일') ? 'tomorrow' : text.includes('이번주') ? 'week' : 'recent'};
  if (service === 'gdrive' && !/오늘|내일|이번주/u.test(text)) return {service, view: 'recent'};
  return null;
}

const names = { gmail: '받은메일', gcalendar: '기본 캘린더', gdrive: '구글 드라이브' };
const periods = { today: '오늘', tomorrow: '내일', week: '이번 주', recent: '향후 7일', unread: '', 'today-unread': '오늘' };
const dayTime = new Intl.DateTimeFormat('ko-KR', { month: 'long', day: 'numeric', hour: 'numeric', minute: '2-digit' });

export async function answerGoogleQuestion(lookup: Lookup, history: ChatMessage[], signal: AbortSignal): Promise<string> {
  const {service, view, entry} = lookup;
  if (entry || lookup.repeat) {
    for (let i = history.length - 1; i >= 0; i--) {
      const msg = history[i];
      if (msg.role === 'user') continue;
      if (msg.localSource !== service) break;
      const rows = msg.content.split('\n').filter(line => /^\d+\. /u.test(line));
      if (lookup.repeat) return msg.content;
      if (entry && msg.content.includes('\n') && rows.length) return rows[entry - 1] || '방금 보여드린 목록에는 ' + entry + '번째 항목이 없어요.';
      if (!/^\d+\. |^방금 보여드린 목록/u.test(msg.content)) break;
    }
    return '다시 확인할 목록이 없어요. ' + names[service] + ' 목록을 먼저 요청해 주세요.';
  }
  const label = service === 'gdrive' ? '드라이브에서 최근 수정된 파일' : service === 'gcalendar' ? periods[view] + ' 기본 캘린더 일정'
    : view.includes('today') ? (view.includes('unread') ? '오늘 받은 메일 중 아직 읽지 않은 메일' : '오늘 받은 메일')
    : view === 'unread' ? '읽지 않은 메일' : '최근 받은 메일';
  const result = await googlePreview(service, signal, view);
  if (result.state === 'disconnected' || result.state === 'reconnect') return names[service] + ' 조회를 위해 Google 연결 관리에서 계정을 확인해 주세요.';
  if (result.state !== 'ready') return names[service] + ' 자료를 불러오지 못했어요. 잠시 후 다시 시도해 주세요.';
  if (!result.items.length) return service === 'gcalendar' ? periods[view] + ' 기본 캘린더에 일정이 없어요.' : label + '이 없어요.';
  const rows = result.items.map((item, i) => {
    const allDay = /^\d{4}-\d{2}-\d{2}$/u.test(item.when);
    const date = new Date(item.when);
    const when = allDay ? item.when + ' 종일' : Number.isFinite(date.getTime()) ? dayTime.format(date) : '';
    return (i + 1) + '. ' + [item.title, item.detail, when].filter(Boolean).map(s => s.replace(/\s+/gu, ' ').trim()).join(' · ');
  });
  return label + '을 최대 세 건까지 보여드릴게요.\n' + rows.join('\n');
}
