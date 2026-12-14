import { apiFetch, isLocalApiBase, isTauri } from './api';

export interface GoogleAccountState {
  mode: 'personal' | 'external' | 'unconfigured';
  email: string;
  services: string[];
}

const root = '/v1/connectors/google-account';

export type GoogleService = 'gmail' | 'gcalendar' | 'gdrive';
export type GoogleView = 'recent' | 'today' | 'tomorrow' | 'week' | 'unread' | 'today-unread';

export interface GooglePreviewItem {
  id: string;
  title: string;
  detail: string;
  when: string;
  url: string;
  unread?: boolean;
}

export interface GooglePreview {
  state: 'ready' | 'disconnected' | 'reconnect' | 'unavailable';
  items: GooglePreviewItem[];
}

export async function googlePreview(service: GoogleService, signal: AbortSignal, view: GoogleView = 'recent'): Promise<GooglePreview> {
  const response = await apiFetch(root + '/preview/' + service + (view === 'recent' ? '' : '/' + view), { signal, cache: 'no-store' });
  // An existing backend can continue an inbox sync across a desktop update.
  // Use the same verified OS profile until that server picks up the new route.
  if (response.status === 404 && isTauri() && isLocalApiBase()) {
    const account = await googleAccountStatus();
    signal.throwIfAborted();
    if (!account.email || !account.services.includes(service)) return { state: 'disconnected', items: [] };
    const { invoke } = await import('@tauri-apps/api/core');
    return invoke<GooglePreview>('local_google_preview', { service, expectedEmail: account.email, ...(view === 'recent' ? {} : {view}) });
  }
  return (await checked(response)).json();
}

async function checked(response: Response): Promise<Response> {
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === 'string' ? body.detail : '이디스에서 Google 연결을 확인하지 못했습니다.');
  }
  return response;
}

export async function googleAccountStatus(): Promise<GoogleAccountState> {
  return (await checked(await apiFetch(root + '/status'))).json();
}

export async function signInGoogle(signal: AbortSignal): Promise<void> {
  // Open synchronously from the click on the web, before popup blockers apply.
  const desktop = isTauri();
  const popup = desktop ? null : window.open('about:blank', '_blank');
  if (!desktop && !popup) throw new Error('브라우저에서 이디스의 로그인 팝업을 허용해 주세요.');
  if (popup) popup.opener = null;
  let sessionPath = '';
  let opened = false;
  try {
    const response = await checked(await apiFetch(root + '/login', { method: 'POST' }));
    const session = await response.json();
    if (!/^[A-Za-z0-9_-]+$/.test(session.id)) throw new Error('잘못된 Google 로그인 요청입니다.');
    sessionPath = root + '/login/' + encodeURIComponent(session.id);
    const url = new URL(session.url);
    if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port ||
        url.username || url.password || !/^\/start\/[A-Za-z0-9_-]+$/.test(url.pathname) || url.search || url.hash) {
      throw new Error('이디스의 로컬 로그인 주소를 확인할 수 없습니다.');
    }
    signal.throwIfAborted();
    if (desktop) {
      const { open } = await import('@tauri-apps/plugin-shell');
      await open(url.href);
    } else if (popup) {
      popup.location.replace(url.href);
    }
    opened = true;
    const deadline = Date.now() + Number(session.expires_in) * 1000 + 30000;
    while (Date.now() < deadline) {
      signal.throwIfAborted();
      const progress = await checked(await apiFetch(sessionPath, { signal }));
      const { status, message } = await progress.json();
      if (status === 'connected') return;
      if (status === 'error') throw new Error(message || 'Google 연결을 완료하지 못했습니다.');
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
    throw new Error('Google 로그인 시간이 만료되었습니다.');
  } finally {
    if (!opened) popup?.close();
    if (sessionPath) void apiFetch(sessionPath, { method: 'DELETE' }).catch(() => {});
  }
}
