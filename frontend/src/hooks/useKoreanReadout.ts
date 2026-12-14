import { useCallback, useEffect, useRef, useState } from 'react';
import { isLocalApiBase } from '../lib/api';
import { useAudioSettings } from '../lib/audio-settings';
import { speechChunks, toSpeakableText } from '../lib/message-text';
import { useAppStore } from '../lib/store';
import { isLocalKoreanVoice, useTtsStore } from '../lib/tts';

export function useKoreanReadout() {
  const enabled = useAppStore(s => s.settings.voiceOutputEnabled && s.settings.voiceAutoplay);
  const healthy = useTtsStore(s => s.available === true);
  const sohee = useTtsStore(s => s.health?.preferred_backend === 'qwen3_tts');
  const serverVoice = useTtsStore(({ health }) => health?.available && (
    (health.backend === 'elevenlabs' && health.preferred_backend === 'elevenlabs')
    || isLocalKoreanVoice(health)
  ));
  const playback = useTtsStore(s => s.state);
  const serverId = useTtsStore(s => s.speakingId);
  const serverError = useTtsStore(s => s.error);
  const [browserVoice, setBrowserVoice] = useState<SpeechSynthesisVoice>();
  const [browserId, setBrowserId] = useState<string | null>(null);
  const [browserSpeaking, setBrowserSpeaking] = useState(false);
  const [browserError, setBrowserError] = useState('');
  const active = useRef(false);
  const version = useRef(0);
  const utterance = useRef<SpeechSynthesisUtterance | null>(null);

  const stop = useCallback(() => {
    version.current++;
    useTtsStore.getState().stop();
    if (utterance.current) {
      window.speechSynthesis?.cancel();
      utterance.current = null;
    }
    if (active.current) {
      setBrowserId(null);
      setBrowserSpeaking(false);
      setBrowserError('');
    }
  }, []);

  useEffect(() => {
    active.current = true;
    const synth = window.speechSynthesis;
    const refresh = () => setBrowserVoice(synth?.getVoices().find(v => v.localService && /^ko\b/i.test(v.lang)));
    refresh();
    synth?.addEventListener('voiceschanged', refresh);
    const unsubscribe = useAudioSettings.subscribe(({ ttsVolume }) => {
      if (ttsVolume === 0 && utterance.current) stop();
    });
    return () => {
      active.current = false;
      unsubscribe();
      synth?.removeEventListener('voiceschanged', refresh);
      stop();
    };
  }, [stop]);

  // The desktop window can open before its local server has finished starting.
  useEffect(() => {
    if (healthy) return;
    const probe = () => { void useTtsStore.getState().ensureHealth(); };
    probe();
    const retry = window.setInterval(probe, 4000);
    return () => window.clearInterval(retry);
  }, [healthy]);

  const toggle = () => {
    useAppStore.getState().updateSettings({ voiceOutputEnabled: true, voiceAutoplay: !enabled });
    if (enabled) stop();
  };

  const speak = useCallback((id: string, answer: string, manual = false, publicFallback?: string) => {
    const { settings } = useAppStore.getState();
    if (!active.current || (!manual && !(settings.voiceOutputEnabled && settings.voiceAutoplay))) return;
    stop();
    const health = useTtsStore.getState().health;
    const cloudReadback = publicFallback !== undefined && (!isLocalKoreanVoice(health)
      || health?.preferred_backend === 'elevenlabs' || !isLocalApiBase());
    if (health?.preferred_backend === 'qwen3_tts' && !serverVoice) {
      setBrowserError('소희 목소리를 불러오지 못했어요. 콘솔 설정에서 음성 상태를 확인해 주세요.');
      return;
    }
    if (serverVoice && (!cloudReadback || !browserVoice)) {
      void useTtsStore.getState().speak(id, cloudReadback ? publicFallback : answer);
      return;
    }
    if (useAudioSettings.getState().ttsVolume === 0) return;
    if (!browserVoice) {
      setBrowserError('한국어 목소리를 준비하지 못했어요. 잠시 뒤 다시 듣기를 눌러 주세요.');
      return;
    }
    const parts = speechChunks(toSpeakableText(answer), 160);
    if (!parts.length) return;
    const mine = version.current;
    setBrowserId(id);
    function read(index: number) {
      if (mine !== version.current) return;
      if (index === parts.length) {
        utterance.current = null;
        setBrowserSpeaking(false);
        setBrowserId(null);
        return;
      }
      const item = new SpeechSynthesisUtterance(parts[index]);
      utterance.current = item;
      item.voice = browserVoice!;
      item.lang = 'ko-KR';
      item.volume = useAudioSettings.getState().ttsVolume / 100;
      item.onstart = () => { if (mine === version.current) setBrowserSpeaking(true); };
      item.onend = () => read(index + 1);
      item.onerror = () => {
        if (mine !== version.current) return;
        stop();
        setBrowserError('음성을 재생하지 못했어요. 답변의 스피커 버튼을 눌러 다시 들어 보세요.');
      };
      window.speechSynthesis.speak(item);
    }
    read(0);
  }, [browserVoice, serverVoice, stop]);

  return {
    enabled, available: !!serverVoice || (!sohee && !!browserVoice), activeId: serverId ?? browserId,
    speaking: playback === 'speaking' || browserSpeaking,
    loading: playback === 'loading' || (!!browserId && !browserSpeaking),
    error: browserError || (sohee && serverError ? '소희 음성을 만들지 못했어요. 잠시 후 다시 들어 주세요.'
      : serverError?.startsWith('ElevenLabs ') ? serverError
      : serverError ? '음성을 재생하지 못했어요. 답변의 스피커 버튼을 눌러 다시 들어 보세요.' : ''),
    speak, stop, toggle,
  };
}
