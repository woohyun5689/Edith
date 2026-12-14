import { useRef, useState, type FormEvent } from 'react';
import { isTauri, saveCloudKey } from '../../lib/api';
import { useTtsStore } from '../../lib/tts';

export function ElevenLabsVoiceSetup() {
  const health = useTtsStore(s => s.health);
  const dialog = useRef<HTMLDialogElement>(null);
  const [key, setKey] = useState('');
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');
  if (health?.preferred_backend !== 'elevenlabs') return null;

  const name = health.preferred_voice_name || 'ElevenLabs';
  const connected = health.backend === 'elevenlabs' && health.available;
  const localForBilling = health.fallback_reason === 'payment_required';
  let label = name + ' 연결';
  let description = '키를 연결할 때까지 Windows 한국어 음성으로 읽습니다.';
  if (localForBilling) {
    label = 'Windows 한국어';
    description = `API 키는 연결됐습니다. 현재 요금제 또는 남은 크레딧으로 ${name} 음성을 사용할 수 없어 Windows 한국어 음성으로 읽습니다. 요금제나 크레딧을 변경한 뒤 이디스를 다시 열면 ${name} 음성을 다시 시도합니다.`;
  } else if (connected) {
    label = name + ' · ElevenLabs';
    description = `기본 답변 음성은 ${name}입니다.`;
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    if (saving || !key.trim()) return;
    if (!/^[!-~]+$/.test(key.trim()) || key.trim() === health?.preferred_voice_id) {
      setMessage('ElevenLabs 개발자 페이지에서 발급한 API 키를 입력해 주세요.');
      return;
    }
    setSaving(true);
    setMessage('');
    try {
      await saveCloudKey('ELEVENLABS_API_KEY', key.trim());
      setKey('');
      await useTtsStore.getState().ensureHealth(true);
      if (useTtsStore.getState().health?.backend === 'elevenlabs') {
        dialog.current?.close();
      } else {
        setMessage('키를 저장했어요. 앱을 다시 열면 적용됩니다.');
      }
    } catch {
      setMessage('키를 저장하지 못했어요. 다시 시도해 주세요.');
    } finally {
      setSaving(false);
    }
  }

  return <div>
    <dt>답변 음성</dt>
    <dd>
      {isTauri() ? <button type="button" className="jv-voice-link"
        onClick={() => dialog.current?.showModal()}>{label}</button> : label}
      <dialog ref={dialog} className="jv-key-dialog" aria-labelledby="jv-key-title"
        onClose={() => { setKey(''); setMessage(''); }}>
        <form onSubmit={save}>
          <h2 id="jv-key-title">{name} 음성 연결</h2>
          <p>{description}</p>
          <p>ElevenLabs 음성을 사용할 때는 읽을 텍스트를 ElevenLabs로 전송하고 계정의 크레딧을 사용합니다.</p>
          <label htmlFor="jv-eleven-key">ElevenLabs API 키</label>
          <input id="jv-eleven-key" type="password" autoComplete="off" spellCheck={false}
            value={key} onChange={event => setKey(event.target.value)} disabled={saving}
            placeholder={health.needs_api_key ? 'API 키 입력' : '교체할 API 키 입력'} />
          <small>키는 Windows 자격 증명 관리자에 저장됩니다.</small>
          {message && <p role="status">{message}</p>}
          <footer>
            <button type="button" disabled={saving} onClick={() => dialog.current?.close()}>닫기</button>
            <button type="submit" disabled={saving || !key.trim()}>{saving ? '저장 중…' : '키 저장'}</button>
          </footer>
        </form>
      </dialog>
    </dd>
  </div>;
}
