import { useCallback, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { CalendarDays, Mail, Newspaper, RefreshCw } from 'lucide-react';
import { apiFetch, isLocalApiBase, isTauri } from '../../lib/api';
import { usePreviewRefresh } from '../../hooks/usePreviewRefresh';
import { googlePreview, type GooglePreview } from '../../lib/google-account';
import { PreviewItems } from './GoogleWorkspacePanel';

const sections = [
  { id: 'gcalendar', name: '오늘 일정', icon: CalendarDays, empty: '오늘 일정이 없습니다.', limit: 4 },
  { id: 'gmail', name: '받은 메일', icon: Mail, empty: '받은편지함이 비어 있습니다.', limit: 4 },
  { id: 'news', name: '뉴스', icon: Newspaper, empty: '최근 헤드라인이 없습니다.', limit: 5 },
] as const;
const newsCategories = [
  ['all', '전체'],
  ['politics', '정치'],
  ['economy', '경제'],
  ['society', '사회'],
  ['world', '국제'],
  ['technology', 'IT·바이오'],
  ['sports', '스포츠'],
  ['culture', '문화'],
  ['entertainment', '연예'],
] as const;
type NewsCategory = (typeof newsCategories)[number][0];
const unavailable: GooglePreview = { state: 'unavailable', items: [] };
const disconnected: GooglePreview = { state: 'disconnected', items: [] };
const newsCategoryKey = 'openjarvis.newsCategory';

async function newsPreview(category: NewsCategory, signal: AbortSignal): Promise<GooglePreview> {
  const response = await apiFetch(`/v1/console/headlines?category=${category}`, { signal, cache: 'no-store' });
  if (response.ok) {
    const preview: GooglePreview & { category?: NewsCategory } = await response.json();
    if (preview.category === category || (category === 'all' && !preview.category)) return preview;
  }
  if ((response.status === 404 || response.ok) && isTauri() && isLocalApiBase()) {
    signal.throwIfAborted();
    const preview = await invoke<GooglePreview & { category?: NewsCategory }>('local_news_headlines', { category });
    if (preview.category === category || (category === 'all' && !preview.category)) return preview;
  }
  return unavailable;
}

export function DashboardBriefing({ localGoogle, active }: { localGoogle: boolean; active: boolean }) {
  const [data, setData] = useState<Partial<Record<'gcalendar' | 'gmail', GooglePreview>>>({});
  const [cycle, setCycle] = useState(0);
  const [category, setCategory] = useState<NewsCategory>(() => {
    try {
      const saved = window.localStorage.getItem(newsCategoryKey);
      return newsCategories.find(([id]) => id === saved)?.[0] ?? 'all';
    } catch {
      return 'all';
    }
  });
  const [news, setNews] = useState<{ category: NewsCategory; preview: GooglePreview }>();

  const refreshingGoogle = usePreviewRefresh(active, cycle, useCallback(async (signal: AbortSignal) => {
    if (!localGoogle) return;
    await Promise.all((['gcalendar', 'gmail'] as const).map(async id => {
      const preview = await googlePreview(id, signal, id === 'gcalendar' ? 'today' : 'recent').catch(() => unavailable);
      if (!signal.aborted) setData(current => ({ ...current, [id]: preview }));
    }));
  }, [localGoogle]));
  const refreshingNews = usePreviewRefresh(active, cycle, useCallback(async (signal: AbortSignal) => {
    const preview = await newsPreview(category, signal).catch(() => unavailable);
    if (!signal.aborted) setNews({ category, preview });
  }, [category]));

  function changeCategory(value: string) {
    const selected = newsCategories.find(([id]) => id === value)?.[0];
    if (!selected || selected === category) return;
    setNews(undefined);
    setCategory(selected);
    try {
      window.localStorage.setItem(newsCategoryKey, selected);
    } catch {
      // The current selection still works when WebView storage is unavailable.
    }
  }

  return <aside className="jv-briefing" aria-label="일정, 메일, 뉴스" tabIndex={0}>
    {sections.map(({ id, name, icon: Icon, empty, limit }) => <section key={id} className="jv-preview-group" data-service={id} aria-label={name}>
      <div className="jv-briefing-heading">
        <h3><Icon aria-hidden="true" />{name}</h3>
        {id === 'gcalendar' && <button type="button" className="jv-icon" aria-label="일정, 메일, 뉴스 새로고침" title="새로고침"
          disabled={refreshingGoogle || refreshingNews} onClick={() => setCycle(value => value + 1)}><RefreshCw aria-hidden="true" /></button>}
        {id === 'news' && <select className="jv-news-category" aria-label="뉴스 분야" value={category}
          onChange={event => changeCategory(event.target.value)}>
          {newsCategories.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>}
      </div>
      <PreviewItems preview={id === 'news'
        ? (news?.category === category ? news.preview : undefined)
        : (localGoogle ? data[id] : disconnected)}
        service={id} empty={empty} limit={limit} />
    </section>)}
  </aside>;
}
