import { useCallback, useEffect, useState, type ReactNode, type RefCallback, type RefObject } from 'react';
import { Link } from 'react-router';
import { invoke } from '@tauri-apps/api/core';
import { getCurrentWebviewWindow } from '@tauri-apps/api/webviewWindow';
import { getCurrentWindow } from '@tauri-apps/api/window';
import { ArrowUpRight, Check, Cpu, Database, Headphones, MessagesSquare, Mic, Minus, Monitor, Play, Settings, Square, X } from 'lucide-react';
import { SettingsTabs } from '../SettingsTabs';
import { VolumeSlider } from '../VolumeSlider';
import { isTauri } from '../../lib/api';
import { PET_ACTIVITY_EVENT, type PetSnapshot } from '../../lib/desktop-pet';
import { useAppStore } from '../../lib/store';
import { isLocalKoreanVoice, useTtsStore } from '../../lib/tts';
import type { useKoreanReadout } from '../../hooks/useKoreanReadout';
import type { useVoiceDesktop } from '../../hooks/useVoiceDesktop';
import { ElevenLabsVoiceSetup } from './ElevenLabsVoiceSetup';
import { InputTrace } from './Reactor';
import { DiscordSettings } from './DiscordBotSettings';

const tabs = [
  { value: 'voice', label: '음성', icon: Mic },
  { value: 'display', label: '화면', icon: Monitor },
  { value: 'discord', label: 'Discord', icon: MessagesSquare },
  { value: 'system', label: '시스템', icon: Cpu },
] as const;
const previewId = 'jarvis-voice-preview';

function LocalVoiceStatus() {
  const health = useTtsStore(s => s.health);
  if (health?.preferred_backend !== 'qwen3_tts') return null;
  return <div>
    <dt>답변 음성</dt>
    <dd>{health.backend === 'qwen3_tts' && isLocalKoreanVoice(health)
      ? '소희 · Qwen3-TTS 1.7B · 로컬' : '소희 · 모델 연결 확인 중'}</dd>
  </div>;
}

export type ConsoleTab = (typeof tabs)[number]['value'];

type Props = {
  tab: ConsoleTab;
  setTab: (tab: ConsoleTab) => void;
  dialog: RefObject<HTMLDialogElement | null>;
  open: boolean;
  onClose: () => void;
  onOpenDiscord: () => void;
  wakeEnabled: boolean;
  toggleWake: () => void;
  palmEnabled: boolean;
  togglePalm: () => void;
  backgroundEnabled: boolean;
  toggleBackground: () => void;
  readout: ReturnType<typeof useKoreanReadout>;
  desktop: ReturnType<typeof useVoiceDesktop>;
  canPlay: boolean;
  micAvailable: boolean;
  micLevel: RefObject<number>;
  latency?: number;
  device?: { cpu_percent: number; memory_percent: number };
  updateSlot?: RefCallback<HTMLDivElement>;
};

function Switch({ label, checked, onClick, disabled }: {
  label: string; checked: boolean; onClick: () => void; disabled?: boolean;
}) {
  return <button type="button" className="jv-switch" role="switch" aria-label={label}
    aria-checked={checked} disabled={disabled} onClick={onClick}><span /></button>;
}

function Setting({ title, detail, children }: { title: string; detail?: string; children: ReactNode }) {
  return <div className="jv-setting-row">
    <div><strong>{title}</strong>{detail && <p>{detail}</p>}</div>{children}
  </div>;
}

function DesktopPetSetting() {
  const [pet, setPet] = useState<PetSnapshot | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const update = useCallback((next: PetSnapshot) => {
    setPet(current => !current || next.revision >= current.revision ? next : current);
  }, []);

  useEffect(() => {
    let active = true;
    const subscription = getCurrentWebviewWindow().listen<PetSnapshot>(PET_ACTIVITY_EVENT, ({ payload }) => {
      if (active) update(payload);
    });
    void subscription.then(async () => {
      if (!active) return;
      const snapshot = await invoke<PetSnapshot>('get_desktop_pet_snapshot');
      if (active) update(snapshot);
    }).catch(() => {
      if (active) setError('데스크톱 펫 상태를 확인하지 못했어요.');
    });
    return () => {
      active = false;
      void subscription.then(unlisten => unlisten()).catch(() => undefined);
    };
  }, [update]);

  const toggle = async () => {
    if (!pet || saving) return;
    setSaving(true);
    setError('');
    try {
      update(await invoke<PetSnapshot>('set_desktop_pet_visibility', { visible: !pet.visible }));
    } catch {
      setError('데스크톱 펫 표시 설정을 저장하지 못했어요.');
    } finally {
      setSaving(false);
    }
  };

  return <>
    <Setting title="데스크톱 펫 표시">
      <Switch label="데스크톱 펫 표시" checked={pet?.visible ?? false} disabled={!pet || saving} onClick={() => void toggle()} />
    </Setting>
    {error && <p className="jv-notice" role="status">{error}</p>}
  </>;
}

function MicrophonePicker() {
  const selected = useAppStore(s => s.settings.microphoneId);
  const update = useAppStore(s => s.updateSettings);
  const [inputs, setInputs] = useState<MediaDeviceInfo[]>([]);
  useEffect(() => {
    const devices = navigator.mediaDevices;
    if (!devices?.enumerateDevices) return;
    let active = true;
    const refresh = () => void devices.enumerateDevices().then(list => {
      if (active) setInputs(list.filter(d => d.kind === 'audioinput' && d.deviceId && d.label));
    }).catch(() => {});
    refresh();
    devices.addEventListener('devicechange', refresh);
    return () => { active = false; devices.removeEventListener('devicechange', refresh); };
  }, []);
  const system = inputs.find(d => d.deviceId === 'default');
  return <Setting title="입력 마이크" detail="호출어와 음성 입력에 함께 사용합니다.">
    <select className="jv-microphone" aria-label="입력 마이크" value={selected}
      onChange={e => update({ microphoneId: e.target.value })}>
      <option value="">{system?.label || '시스템 기본 마이크'}</option>
      {selected && !inputs.some(d => d.deviceId === selected) && <option value={selected}>선택한 마이크 연결 확인</option>}
      {inputs.filter(d => d !== system).map(d => <option key={d.deviceId} value={d.deviceId}>{d.label}</option>)}
    </select>
  </Setting>;
}

function WakeWordForm() {
  const word = useAppStore(s => s.settings.wakeWord);
  const updateSettings = useAppStore(s => s.updateSettings);
  const [draft, setDraft] = useState(word);
  const [saved, setSaved] = useState(false);
  const value = draft.trim().replace(/\s+/g, ' ');
  return <form className="jv-wake-settings" onSubmit={event => {
    event.preventDefault();
    if (!value || value === word) return;
    updateSettings({ wakeWord: value });
    setDraft(value);
    setSaved(true);
  }}>
    <label htmlFor="jv-wake-word">호출어</label>
    <div>
      <input id="jv-wake-word" value={draft} required maxLength={40} pattern="[\p{L}\p{N} ]+"
        title="한글, 영문, 숫자와 공백으로 입력하세요."
        onChange={event => { setDraft(event.target.value); setSaved(false); }}
        onKeyDown={event => { if (event.key === 'Enter' && (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229)) event.preventDefault(); }} />
      <button type="submit" className="jv-action" disabled={!value || value === word}>{saved && <Check />}저장</button>
    </div>
    {saved && <small role="status">호출어를 저장했습니다.</small>}
  </form>;
}

export function ConsoleSettings({ dialog, open, onClose, onOpenDiscord, tab, setTab, wakeEnabled, toggleWake, palmEnabled, togglePalm,
  backgroundEnabled, toggleBackground, readout,
  desktop, canPlay, micAvailable, micLevel, latency, device, updateSlot }: Props) {
  const model = useAppStore(s => s.selectedModel);
  const idleMotion = useAppStore(s => s.settings.idleMotion);
  const updateSettings = useAppStore(s => s.updateSettings);
  const previewing = readout.activeId === previewId;

  return <dialog ref={dialog} className="jv-settings" aria-labelledby="jv-settings-title"
    onClose={event => {
      if (event.target !== event.currentTarget) return;
      if (previewing) readout.stop();
      onClose();
    }}>
    <header className="jv-settings-head">
      <h2 id="jv-settings-title"><Settings aria-hidden="true" />콘솔 설정</h2>
      <button type="button" className="jv-icon" aria-label="설정 닫기" onClick={() => dialog.current?.close()}><X /></button>
    </header>
    <SettingsTabs id="console" label="콘솔 설정 분류" items={tabs} value={tab} onChange={setTab} />
    <div className="jv-settings-content">
      <section role="tabpanel" id="console-panel-voice" aria-labelledby="console-tab-voice" hidden={tab !== 'voice'}>
        <Setting title="TTS 볼륨" detail="답변 읽기와 목소리 미리 듣기">
          <VolumeSlider label="TTS 볼륨" setting="ttsVolume" />
        </Setting>
        <Setting title="미디어 볼륨" detail="YouTube와 채팅의 오디오 재생">
          <VolumeSlider label="미디어 볼륨" setting="mediaVolume" />
        </Setting>
        {open && tab === 'voice' && <MicrophonePicker />}
        <Setting title="호출어로 시작" detail="설정을 닫고 이름을 부른 뒤 질문하세요. 한 번에 이어 말해도 됩니다.">
          <Switch label="호출어로 시작" checked={wakeEnabled} onClick={toggleWake} />
        </Setting>
        {isTauri() && <Setting title="백그라운드 호출 대기" detail="창을 닫거나 최소화해도 호출어를 듣습니다. 완전히 끄려면 트레이에서 종료하세요.">
          <Switch label="백그라운드 호출 대기" checked={backgroundEnabled} onClick={toggleBackground} />
        </Setting>}
        {isTauri() && <Setting title="손바닥 호출" detail="카메라 앞에서 손바닥을 펴면 음성 입력을 시작합니다.">
          <Switch label="손바닥 호출" checked={palmEnabled} onClick={togglePalm} />
        </Setting>}
        {open && <WakeWordForm />}
        <Setting title="답변 자동 읽기" detail="완성된 답변을 한국어 음성으로 읽습니다.">
          <Switch label="답변 자동 읽기" checked={readout.enabled} onClick={readout.toggle} disabled={!readout.available} />
        </Setting>
        <Setting title="목소리 미리 듣기">
          <button type="button" className="jv-action" disabled={!canPlay} onClick={() => previewing
            ? readout.stop() : readout.speak(previewId, '안녕하세요, 이디스예요. 오늘은 뭘 도와드릴까요?', true)}>
            {previewing ? <Square /> : <Play />}{previewing ? '재생 중지' : '재생'}
          </button>
        </Setting>
        <dl className="jv-specs"><LocalVoiceStatus /><ElevenLabsVoiceSetup /></dl>
      </section>
      <section role="tabpanel" id="console-panel-display" aria-labelledby="console-tab-display" hidden={tab !== 'display'}>
        {isTauri() && open && tab === 'display' && <DesktopPetSetting />}
        <Setting title="대기 애니메이션" detail="대기 중에 빛의 고리가 천천히 움직입니다.">
          <Switch label="대기 애니메이션" checked={idleMotion} onClick={() => updateSettings({ idleMotion: !idleMotion })} />
        </Setting>
        <Setting title="두 모니터 전체 화면" detail={desktop.available ? '켜면 각 모니터를 채웁니다. 끄면 메인 창과 미디어 창을 따로 옮기고 크기를 조절할 수 있습니다.'
          : desktop.detached ? '현재 모니터에서 메인 창과 미디어 창을 따로 사용합니다.' : '데스크톱 앱에서 모니터 두 대를 연결하면 사용할 수 있습니다.'}>
          <Switch label="두 모니터 전체 화면" checked={desktop.dual} disabled={!desktop.available} onClick={desktop.toggle} />
        </Setting>
        <div className="jv-keys">
          <h3>단축키</h3>
          <dl className="jv-specs">
            <div><dt>음성 입력</dt><dd><kbd>Space</kbd></dd></div>
            <div><dt>입력 취소·응답 중지</dt><dd><kbd>Esc</kbd></dd></div>
            {desktop.available && <div><dt>작은 창·전체 화면 전환</dt><dd><kbd>F11</kbd></dd></div>}
          </dl>
        </div>
        {desktop.dual && <div className="jv-window-actions">
          <button type="button" className="jv-action" onClick={() => { dialog.current?.close(); void getCurrentWindow().minimize(); }}><Minus />최소화</button>
          <button type="button" className="jv-action" onClick={() => {
            dialog.current?.close();
            void getCurrentWindow().close();
          }}><X />{backgroundEnabled ? '트레이로 숨기기' : '이디스 닫기'}</button>
        </div>}
      </section>
      <section role="tabpanel" id="console-panel-discord" aria-labelledby="console-tab-discord" hidden={tab !== 'discord'}>
        {open && tab === 'discord' && <DiscordSettings onOpenDiscord={onOpenDiscord} />}
      </section>
      <section role="tabpanel" id="console-panel-system" aria-labelledby="console-tab-system" hidden={tab !== 'system'}>
        <dl className="jv-specs">
          <div><dt>대화 모델</dt><dd>{model || '확인 중'}</dd></div>
          <div><dt>음성 인식</dt><dd>{micAvailable ? 'Whisper · 한국어' : '확인 중'}</dd></div>
          <div><dt>최근 응답 시간</dt><dd>{latency == null ? '기록 없음' : (latency / 1000).toFixed(1) + '초'}</dd></div>
          <div><dt>CPU / 메모리</dt><dd>{device ? Math.round(device.cpu_percent) + '% / ' + Math.round(device.memory_percent) + '%' : '확인 중'}</dd></div>
          <div><dt>마이크 입력 신호</dt><dd>{open && tab === 'system' && <InputTrace level={micLevel} />}</dd></div>
        </dl>
        <div className="jv-update-slot" ref={updateSlot} />
      </section>
    </div>
    <footer className="jv-settings-footer">
      <Link to="/"><Headphones />기본 채팅</Link>
      <Link to="/data-sources"><Database />Google 자료 연결</Link>
      <Link to="/settings">전체 설정<ArrowUpRight /></Link>
    </footer>
  </dialog>;
}
