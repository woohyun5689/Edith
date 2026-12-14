import { useCallback, useState } from 'react';
import { Link } from 'react-router';
import { CalendarDays, FolderOpen, Mail, RefreshCw, SlidersHorizontal, X } from 'lucide-react';
import { googlePreview, type GooglePreview, type GooglePreviewItem, type GoogleService } from '../../lib/google-account';
import { usePreviewRefresh } from '../../hooks/usePreviewRefresh';
import './google-workspace.css';

const sections = [
  { id: 'gmail', name: '받은메일', icon: Mail, empty: '받은편지함이 비어 있습니다.' },
  { id: 'gcalendar', name: '다가오는 일정', icon: CalendarDays, empty: '향후 7일간 기본 캘린더에 일정이 없습니다.' },
  { id: 'gdrive', name: '최근 파일', icon: FolderOpen, empty: '표시할 드라이브 파일이 없습니다.' },
] as const;
const dayFormat = new Intl.DateTimeFormat('ko-KR', { month: 'numeric', day: 'numeric' });
const timeFormat = new Intl.DateTimeFormat('ko-KR', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
type PreviewSource = GoogleService | 'news';

export function previewTime(value: string, service: PreviewSource, now = new Date()): string {
  if (!value) return '';
  const allDay = /^\d{4}-\d{2}-\d{2}$/.test(value);
  // A date-only event belongs to the calendar day, regardless of the device's UTC offset.
  const date = new Date(allDay ? value + 'T00:00:00' : value);
  if (!Number.isFinite(date.getTime())) return '';
  const today = date.toDateString() === now.toDateString();
  if (service !== 'gcalendar') return today ? timeFormat.format(date) : dayFormat.format(date);
  const tomorrow = new Date(now);
  tomorrow.setDate(tomorrow.getDate() + 1);
  const day = today ? '오늘' : date.toDateString() === tomorrow.toDateString() ? '내일' : dayFormat.format(date);
  return day + ' · ' + (allDay ? '종일' : timeFormat.format(date));
}

function PreviewRow({ item, service }: { item: GooglePreviewItem; service: PreviewSource }) {
  const stamp = previewTime(item.when, service);
  const contents = <>
    <span className="jv-preview-title">
      {item.unread && <i className="jv-preview-unread" aria-label="읽지 않음" role="img" />}
      <span>{item.title}</span>
    </span>
    <span className="jv-preview-meta">
      {(service === 'gmail' || service === 'news') && item.detail && <span>{item.detail}</span>}
      {stamp && <time dateTime={item.when}>{service === 'gdrive' ? '수정 ' : ''}{stamp}</time>}
      {service === 'gcalendar' && item.detail && <span>{item.detail}</span>}
    </span>
  </>;
  // The desktop shell plugin handles external links with target="_blank".
  return <li>{item.url
    ? <a href={item.url} target="_blank" rel="noopener noreferrer" title={[item.title, item.detail, stamp].filter(Boolean).join(' · ')}>{contents}</a>
    : <div className="jv-preview-static">{contents}</div>}</li>;
}

export function PreviewItems({ preview, service, empty, limit }: {
  preview?: GooglePreview; service: PreviewSource; empty: string; limit?: number;
}) {
  if (!preview) return <p className="jv-preview-note" role="status">불러오는 중…</p>;
  if (preview.state === 'ready') {
    const items = preview.items.slice(0, limit ?? preview.items.length);
    return items.length ? <ul>{items.map(item => <PreviewRow key={item.id} service={service} item={item} />)}</ul>
      : <p className="jv-preview-note">{empty}</p>;
  }
  if (preview.state === 'unavailable') return <p className="jv-preview-note">불러오지 못했습니다. 새로고침해 주세요.</p>;
  return <Link to="/data-sources" className="jv-preview-link">{preview.state === 'reconnect' ? 'Google 권한 다시 승인' : '서비스 연결하기'}</Link>;
}

export function GoogleWorkspacePanel({ active, onClose }: { active: boolean; onClose?: () => void }) {
  const [data, setData] = useState<Partial<Record<GoogleService, GooglePreview>>>({});
  const [cycle, setCycle] = useState(0);
  const refreshing = usePreviewRefresh(active, cycle, useCallback(async (signal: AbortSignal) => {
    await Promise.all(sections.map(async ({ id }) => {
      let result: GooglePreview;
      try {
        result = await googlePreview(id, signal);
      } catch {
        result = { state: 'unavailable', items: [] };
      }
      if (!signal.aborted) setData(current => ({ ...current, [id]: result }));
    }));
  }, []));

  const noneConnected = sections.every(({ id }) => data[id]?.state === 'disconnected');
  return <aside id="jv-google-panel" className="jv-workspace" aria-labelledby="jv-workspace-title">
    <header className="jv-workspace-head">
      <h2 id="jv-workspace-title">내 Google 자료</h2>
      <div>
        <button type="button" className="jv-icon" aria-label="Google 자료 새로고침" title="새로고침"
          disabled={refreshing} onClick={() => setCycle(value => value + 1)}><RefreshCw aria-hidden="true" /></button>
        <Link to="/data-sources" className="jv-icon" aria-label="Google 연결 관리" title="Google 연결 관리"><SlidersHorizontal aria-hidden="true" /></Link>
        {onClose && <button type="button" className="jv-icon" aria-label="자료 패널 닫기" title="자료 패널 닫기" onClick={onClose}><X aria-hidden="true" /></button>}
      </div>
    </header>
    <div className="jv-workspace-scroll">
      {noneConnected ? <div className="jv-workspace-connect">
        <p>Google 계정을 연결하면 받은메일, 일정, 파일을 볼 수 있습니다.</p>
        <Link to="/data-sources">Google 계정 연결</Link>
      </div> : sections.map(({ id, name, empty, icon: Icon }) =>
        <section className="jv-preview-group" key={id} data-service={id} aria-label={name}>
          <h3><Icon aria-hidden="true" />{name}</h3>
          <PreviewItems preview={data[id]} service={id} empty={empty} />
        </section>)}
    </div>
  </aside>;
}
