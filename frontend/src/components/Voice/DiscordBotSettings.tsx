import { useEffect, useState, type FormEvent } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { isTauri } from '../../lib/api';
import { aliasKey, validDiscordId, type DiscordBot } from '../../lib/discord-dm';
import { useAppStore } from '../../lib/store';
import './discord-dm.css';

export function DiscordSettings({ onOpenDiscord }: { onOpenDiscord: () => void }) {
  const sender = useAppStore(s => s.settings.discordDmSender);
  const update = useAppStore(s => s.updateSettings);
  if (!isTauri()) return <p>Discord 음성 입력은 이디스 데스크톱 앱에서 사용할 수 있어요.</p>;
  return <div className="jv-dm-settings">
    <section><h3>보내는 계정</h3>
      <div className="jv-dm-sender" role="group" aria-label="DM을 보낼 계정">
        <button type="button" className="jv-action" aria-pressed={sender === 'account'} onClick={() => update({ discordDmSender: 'account' })}>내 Discord 계정</button>
        <button type="button" className="jv-action" aria-pressed={sender === 'bot'} onClick={() => update({ discordDmSender: 'bot' })}>봇 계정</button>
      </div>
      {sender === 'account' && <><p>메인 창의 Discord에 로그인하면 표시 이름이나 @사용자명으로 상대를 찾을 수 있어요.</p>
        <button type="button" className="jv-action" onClick={onOpenDiscord}>Discord 패널 열기</button></>}
    </section>
    {sender === 'bot' && <DiscordBotSettings />}
  </div>;
}

function DiscordBotSettings() {
  const desktop = isTauri();
  const contacts = useAppStore(s => s.settings.discordContacts);
  const update = useAppStore(s => s.updateSettings);
  const [bot, setBot] = useState<DiscordBot | null>(null);
  const [busy, setBusy] = useState(desktop);
  const [token, setToken] = useState('');
  const [status, setStatus] = useState('');
  const [alias, setAlias] = useState('');
  const [id, setId] = useState('');
  const [contactStatus, setContactStatus] = useState('');
  useEffect(() => {
    if (!desktop) return;
    let active = true;
    void invoke<DiscordBot | null>('discord_bot_account').then(result => { if (active) setBot(result); })
      .catch(err => { if (active) setStatus(String(err)); }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [desktop]);

  async function save(value: string) {
    setBusy(true); setStatus('');
    try {
      const result = await invoke<DiscordBot | null>('save_discord_bot', { value });
      setToken(''); setBot(result); setStatus(result ? '봇 계정을 확인했어요.' : '봇 연결을 해제했어요.');
    } catch (err) { setStatus(String(err)); }
    finally { setBusy(false); }
  }

  function add(event: FormEvent) {
    event.preventDefault();
    const name = alias.trim(), userId = id.trim();
    if (!validDiscordId(userId)) { setContactStatus('Discord에서 복사한 숫자 사용자 ID를 입력하세요.'); return; }
    if (!name) { setContactStatus('부를 별명을 입력하세요.'); return; }
    if (contacts.some(c => aliasKey(c.alias) === aliasKey(name))) { setContactStatus('이미 쓰는 별명입니다. 다른 별명을 입력하세요.'); return; }
    update({ discordContacts: [...contacts, { alias: name, id: userId }] });
    setAlias(''); setId(''); setContactStatus('연락처를 등록했어요.');
  }

  if (!desktop) return <p>Discord 봇 전송 설정은 이디스 데스크톱 앱에서 열 수 있습니다.</p>;
  return <div className="jv-dm-settings">
    <section>
      <h3>보내는 봇</h3>
      <p>{bot ? bot.name + ' · ' + (bot.environment ? '환경 변수로 연결됨' : '연결됨')
        : busy ? '봇 연결 확인 중…' : status ? '봇 연결 상태를 확인해 주세요.' : '봇 미연결 · Discord 개발자 포털에서 만든 봇의 토큰을 연결하세요.'}</p>
      <form onSubmit={e => { e.preventDefault(); if (token.trim() && !busy) void save(token.trim()); }}>
        <label>봇 토큰<input type="password" value={token} autoComplete="off" spellCheck={false}
          placeholder={bot ? '새 토큰으로 교체' : 'Discord 봇 토큰'} onChange={e => setToken(e.target.value)} /></label>
        <button type="submit" className="jv-action" disabled={busy || !token.trim()}>연결</button>
        {bot && !bot.environment && <button type="button" className="jv-action" disabled={busy} onClick={() => void save('')}>연결 해제</button>}
      </form>
      <div className="jv-dm-links">
        <a target="_blank" rel="noopener noreferrer" href="https://discord.com/developers/applications">Discord 개발자 포털</a>
        {bot && <a target="_blank" rel="noopener noreferrer"
          href={'https://discord.com/oauth2/authorize?client_id=' + bot.id + '&scope=bot&permissions=0&integration_type=0'}>서버에 봇 추가</a>}
      </div>
      {status && <p role="status">{status}</p>}
    </section>
    <section>
      <h3>DM 연락처</h3>
      <p>별명은 음성 명령에 씁니다. 사용자 ID는 Discord에서 개발자 모드를 켠 뒤 상대방 프로필에서 복사하세요.</p>
      <form onSubmit={add}>
        <label>별명<input value={alias} placeholder="민수" onChange={e => setAlias(e.target.value)} /></label>
        <label>사용자 ID<input value={id} inputMode="numeric" placeholder="Discord 사용자 ID" onChange={e => setId(e.target.value)} /></label>
        <button type="submit" disabled={!alias.trim() || !id.trim()} className="jv-action">추가</button>
      </form>
      {contacts.length > 0 && <ul>{contacts.map(c => <li key={aliasKey(c.alias)}>
        <span>{c.alias} <small>{c.id}</small></span>
        <button type="button" className="jv-action" aria-label={c.alias + ' 연락처 삭제'}
          onClick={() => { update({ discordContacts: contacts.filter(item => item !== c) }); setContactStatus('연락처를 삭제했어요.'); }}>삭제</button>
      </li>)}</ul>}
      {contactStatus && <p role="status">{contactStatus}</p>}
    </section>
  </div>;
}
