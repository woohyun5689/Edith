import { useEffect, useRef, useState } from 'react';
import { googleAccountStatus, signInGoogle, type GoogleAccountState } from '../lib/google-account';

const labels: Record<string, string> = { gmail: 'Gmail', gdrive: '드라이브', gcalendar: '캘린더' };

export function GoogleAccountConnect({ onConnected, onAvailability }: {
  onConnected?: () => void; onAvailability?: (ready: boolean) => void;
}) {
  const [account, setAccount] = useState<GoogleAccountState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const pending = useRef<AbortController | null>(null);

  useEffect(() => {
    let active = true;
    googleAccountStatus().then(value => {
      if (active) { setAccount(value); onAvailability?.(value.mode !== 'unconfigured'); }
    })
      .catch((err: Error) => { if (active) setError(err.message); });
    return () => { active = false; pending.current?.abort(); };
  }, [onAvailability]);

  async function connect() {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setError('');
    setBusy(true);
    try {
      await signInGoogle(controller.signal);
      const updated = await googleAccountStatus();
      if (!controller.signal.aborted) { setAccount(updated); onConnected?.(); }
    } catch (err) {
      if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Google에 연결하지 못했습니다.');
    } finally {
      pending.current = null;
      setBusy(false);
    }
  }

  return <section className="hud-panel" style={{ padding: '14px 18px' }} aria-label="Google 계정">
    <h3 style={{ fontSize: 15, fontWeight: 600 }}>Google 계정</h3>
    <p style={{ fontSize: 13, margin: '6px 0 12px', color: 'var(--color-text-secondary)' }}>
      {account?.services.length
        ? [account.email, account.services.map(name => labels[name]).filter(Boolean).join(' · ')].filter(Boolean).join(' — ')
        : '본인의 Google 계정으로 메일, 드라이브 파일, 일정을 연결하세요.'}
    </p>
    <button type="button" className="jv-action" onClick={connect} disabled={busy || account?.mode === 'unconfigured'}>
      {busy ? 'Google 승인 기다리는 중…' : account?.services.length ? 'Google 권한 다시 승인' : 'Google 계정으로 연결'}
    </button>
    {busy && <button type="button" className="jv-action" onClick={() => pending.current?.abort()}>취소</button>}
    {account?.mode === 'unconfigured' && <p role="status">이 설치본에는 배포용 Google 로그인이 아직 설정되지 않았습니다.</p>}
    {error && <p role="alert" style={{ marginTop: 8, color: 'var(--color-error)' }}>{error}</p>}
  </section>;
}
