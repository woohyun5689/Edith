import { useEffect, useState, type FormEvent } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { open } from '@tauri-apps/plugin-shell';
import { ArrowUpRight, Bell, BellOff, CalendarDays, Mail, MessagesSquare, RefreshCw } from 'lucide-react';
import { isTauri } from '../../lib/api';
import type { GooglePreviewItem } from '../../lib/google-account';
import { DiscordPanel } from './DiscordPanel';
import { PreviewItems } from './GoogleWorkspacePanel';
import '../../pages/voice-console.css';
import './services-window.css';

type NaverPart = { ok: boolean; items: GooglePreviewItem[]; error?: string };
type NaverPreview = { mail: NaverPart; calendar: NaverPart };
type NaverConnection = { account: string | null; preview: NaverPreview };

const sections = [
  { id: 'mail', name: '받은 메일', format: 'gmail', icon: Mail, url: 'https://mail.naver.com/', empty: '받은편지함이 비어 있어요.' },
  { id: 'calendar', name: '예정 일정', format: 'gcalendar', icon: CalendarDays, url: 'https://calendar.naver.com/', empty: '앞으로 7일간 표시할 일정이 없어요.' },
] as const;

function failure(error: unknown, fallback: string) {
  return typeof error === 'string' ? error : fallback;
}

function NaverServices() {
  const [account, setAccount] = useState<string | null>(null);
  const [preview, setPreview] = useState<NaverPreview | null>(null);
  const [editing, setEditing] = useState(false);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const saved = await invoke<string | null>('services_naver_account');
        if (!active) return;
        setAccount(saved);
        setUsername(saved ?? '');
        if (saved) {
          const result = await invoke<NaverPreview | null>('services_naver_preview');
          if (active) setPreview(result);
        }
      } catch (error) {
        if (active) setError(failure(error, '네이버 연결 정보를 읽을 수 없어요.'));
      } finally {
        if (active) setBusy(false);
      }
    }
    void load();
    return () => { active = false; };
  }, []);

  async function refresh() {
    setBusy(true);
    setError('');
    try {
      setPreview(await invoke<NaverPreview | null>('services_naver_preview'));
    } catch (error) {
      setError(failure(error, '네이버 자료를 불러오지 못했어요.'));
    } finally {
      setBusy(false);
    }
  }

  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError('');
    setPassword('');
    try {
      const result = await invoke<NaverConnection>('connect_services_naver', { account: username, password });
      if (result.account) {
        setAccount(result.account);
        setUsername(result.account);
        setPreview(result.preview);
        setEditing(false);
      } else {
        setError('네이버 메일과 캘린더에 연결하지 못했어요. 앱 비밀번호와 IMAP 설정을 확인해 주세요.');
      }
    } catch (error) {
      setError(failure(error, '네이버 계정을 연결하지 못했어요.'));
    } finally {
      setBusy(false);
    }
  }

  async function disconnect() {
    setBusy(true);
    setError('');
    try {
      await invoke('disconnect_services_naver');
      setAccount(null);
      setPreview(null);
      setUsername('');
      setPassword('');
      setEditing(false);
    } catch (error) {
      setError(failure(error, '네이버 연결을 해제하지 못했어요.'));
    } finally {
      setBusy(false);
    }
  }

  const connected = !!account && !editing;
  return <section className="jv-services-naver" aria-label="네이버 메일과 캘린더" aria-busy={busy}>
    {connected && <div className="jv-services-toolbar">
      <span className="jv-services-account">{account}@naver.com</span>
      <div className="jv-services-actions">
        <button type="button" className="jv-settings-button" onClick={() => void refresh()} disabled={busy}>
          <RefreshCw aria-hidden="true" />새로고침
        </button>
        <button type="button" className="jv-settings-button" onClick={() => { setEditing(true); setError(''); }} disabled={busy}>계정 변경</button>
        <button type="button" className="jv-settings-button" onClick={() => void disconnect()} disabled={busy}>연결 해제</button>
      </div>
    </div>}
    {error && <p className="jv-services-status" role="status">{error}</p>}
    {!connected && (busy && !editing && !username ? <p className="jv-services-status" role="status">네이버 연결 확인 중…</p> :
      <form className="jv-services-form" onSubmit={connect} autoComplete="off">
        <h2>네이버 계정 연결</h2>
        <p>네이버에서 발급한 앱 비밀번호로 메일과 일정을 불러와요.</p>
        <label>네이버 아이디<input required value={username} onChange={event => setUsername(event.target.value)} maxLength={75} spellCheck={false} /></label>
        <label>앱 비밀번호<input required type="password" value={password} onChange={event => setPassword(event.target.value)} maxLength={128} /></label>
        <div className="jv-services-actions">
          <button type="submit" className="jv-settings-button jv-services-primary" disabled={busy || !username.trim() || !password.trim()}>{busy ? '연결 확인 중…' : '연결하기'}</button>
          {account && <button type="button" className="jv-settings-button" disabled={busy} onClick={() => {
            setUsername(account); setPassword(''); setError(''); setEditing(false);
          }}>취소</button>}
          <button type="button" className="jv-settings-button" onClick={() => {
            void open('https://help.naver.com/service/30029/contents/21344').catch(() => setError('네이버 도움말을 열 수 없어요.'));
          }}>IMAP 설정 안내<ArrowUpRight aria-hidden="true" /></button>
        </div>
      </form>)}
    {connected && <div className="jv-services-grid">
      {sections.map(({ id, name, format, icon: Icon, url, empty }) => <section className="jv-preview-group jv-services-section" key={id} data-service={format} aria-label={name}>
        <header>
          <h3><Icon aria-hidden="true" />{name}</h3>
          <button type="button" className="jv-icon" aria-label={`${name} 네이버에서 열기`} title="네이버에서 열기"
            onClick={() => void open(url).catch(() => setError('네이버 페이지를 열 수 없어요.'))}><ArrowUpRight aria-hidden="true" /></button>
        </header>
        {preview?.[id].error ? <p className="jv-preview-note">{preview[id].error}</p>
          : <PreviewItems service={format} empty={empty} preview={preview ? { state: 'ready', items: preview[id].items } : undefined} />}
      </section>)}
    </div>}
  </section>;
}

export function ServicesWindowPage() {
  const [service, setService] = useState<'naver' | 'discord'>(() =>
    new URLSearchParams(window.location.search).get('tab') === 'discord' ? 'discord' : 'naver');
  const [discordReady, setDiscordReady] = useState(false);
  const [alerts, setAlerts] = useState(false);
  const [toggling, setToggling] = useState(false);
  const [newAlert, setNewAlert] = useState(false);
  const [alertError, setAlertError] = useState('');
  const desktop = isTauri();
  const windows = desktop && /Windows/i.test(navigator.userAgent);

  useEffect(() => {
    if (!desktop) return;
    let active = true;
    const switchTab = listen<string>('services-tab-selected', ({ payload }) => {
      if (active && (payload === 'naver' || payload === 'discord')) {
        setService(payload);
        if (payload === 'discord') setNewAlert(false);
      }
    }).catch(() => undefined);
    const alert = windows ? listen('services-discord-notification', () => {
      if (active) setNewAlert(true);
    }).catch(() => undefined) : undefined;
    return () => {
      active = false;
      void switchTab.then(stop => stop?.());
      void alert?.then(stop => stop?.());
    };
  }, [desktop, windows]);

  async function toggleAlerts() {
    setToggling(true);
    setAlertError('');
    try {
      await invoke('set_services_discord_alerts', { enabled: !alerts });
      setAlerts(!alerts);
      if (alerts) setNewAlert(false);
    } catch (error) {
      setAlertError(failure(error, 'Discord 알림을 설정할 수 없어요.'));
    } finally {
      setToggling(false);
    }
  }

  return <main lang="ko" translate="no" className="jv-console jv-services-window">
    <header className="jv-pane-head jv-services-head">
      <h1>연결 서비스</h1>
      <div className="jv-services-actions" role="group" aria-label="볼 서비스">
        <button type="button" className="jv-settings-button" aria-pressed={service === 'naver'} onClick={() => setService('naver')}>
          <Mail aria-hidden="true" />네이버
        </button>
        <button type="button" className="jv-settings-button" aria-pressed={service === 'discord'} onClick={() => { setService('discord'); setNewAlert(false); }}>
          <MessagesSquare aria-hidden="true" />Discord{newAlert && <i className="jv-preview-unread" aria-label="새 알림" role="img" />}
        </button>
      </div>
    </header>
    {desktop ? <>
      <div className="jv-services-content" hidden={service !== 'naver'}><NaverServices /></div>
      {service === 'discord' && <section className="jv-services-discord" aria-label="Discord 받은편지함">
        {windows && <div className="jv-services-toolbar">
          <span role="status">{alertError || (alerts ? 'Discord 설정에서 데스크톱 알림을 켜 주세요.' : 'Discord 웹 알림을 받을 수 있어요.')}</span>
          <button type="button" className="jv-settings-button" aria-pressed={alerts} disabled={!discordReady || toggling} onClick={() => void toggleAlerts()}>
            {alerts ? <Bell aria-hidden="true" /> : <BellOff aria-hidden="true" />}
            {alerts ? '알림 켜짐' : '알림 켜기'}
          </button>
        </div>}
        <DiscordPanel embedded onReady={setDiscordReady} />
      </section>}
    </> : <p className="jv-services-status">이디스 데스크톱에서 연결 서비스 창을 열어 주세요.</p>}
  </main>;
}
