import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { useMatch, useNavigate } from 'react-router';
import { useWakeWord } from '../../hooks/useWakeWord';
import { isTauri } from '../../lib/api';
import { useAppStore } from '../../lib/store';
import { useTtsStore } from '../../lib/tts';
import { wakeReplyId } from '../../lib/wake-word';
import { petActivity, type PetActivity } from '../../lib/desktop-pet';

type ConsoleWake = {
  paused: boolean;
  settingsOpen: boolean;
  petActivity: PetActivity;
  onAddressed: () => void;
  onWake: () => boolean;
  onQuestion: (text: string) => Promise<void>;
  acceptFollowUp?: (text: string) => boolean;
};

type WakeClient = {
  callbacks: RefObject<ConsoleWake>;
  paused: boolean;
  settingsOpen: boolean;
  followUp: boolean;
  petActivity: PetActivity;
};

const WakeContext = createContext<{
  wake: ReturnType<typeof useWakeWord>;
  visible: boolean;
  backgroundEnabled: boolean;
  toggleBackground: () => void;
  setClient: (client: WakeClient | null) => void;
} | null>(null);

export function VoiceWakeProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  const consoleOpen = !!useMatch('/voice');
  const desktop = isTauri();
  const backgroundEnabled = useAppStore(s => desktop && s.settings.backgroundWakeEnabled && s.settings.wakeWordEnabled === true);
  const chatProcessing = useAppStore(s => s.streamState.isStreaming);
  const chatMic = useAppStore(s => s.chatMicState);
  const ttsState = useTtsStore(s => s.state);
  const speakingId = useTtsStore(s => s.speakingId);
  const chatBusy = chatProcessing || chatMic !== 'idle';
  const speaking = ttsState !== 'idle' && speakingId !== wakeReplyId;
  const [client, setClient] = useState<WakeClient | null>(null);
  const [documentHidden, setDocumentHidden] = useState(() => document.hidden);
  const [trayHidden, setTrayHidden] = useState(false);
  const pendingQuestion = useRef<string | null>(null);

  useEffect(() => {
    const onVisibility = () => setDocumentHidden(document.hidden);
    document.addEventListener('visibilitychange', onVisibility);
    let disposed = false;
    const trayListener = desktop ? listen<boolean>('jarvis-tray-hidden', event => {
      if (!disposed) setTrayHidden(event.payload);
    }).catch(() => undefined) : undefined;
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      disposed = true;
      void trayListener?.then(unlisten => unlisten?.());
    };
  }, [desktop]);

  const visible = !documentHidden && !trayHidden;
  const wasVisible = useRef(visible);
  const consoleClient = consoleOpen ? client : null;
  const wake = useWakeWord({
    active: backgroundEnabled || (consoleOpen && visible),
    paused: chatBusy || speaking || !!(consoleClient?.paused || (visible && consoleClient?.settingsOpen)),
    acceptFollowUp: visible && consoleClient?.followUp ? text =>
      !document.hidden && consoleClient.callbacks.current.acceptFollowUp?.(text) === true : undefined,
    onAddressed: () => {
      consoleClient?.callbacks.current.onAddressed();
      if (backgroundEnabled) void invoke('show_jarvis_for_wake').catch(console.warn);
      if (!consoleOpen) navigate('/voice');
    },
    onWake: () => consoleClient?.callbacks.current.onWake() ?? false,
    onQuestion: async text => {
      if (consoleClient) await consoleClient.callbacks.current.onQuestion(text);
      else pendingQuestion.current = text;
    },
  });

  useEffect(() => {
    // Cancel a command that was already armed when the window was hidden.
    // A later wake while hidden must get its usual follow-up window.
    if (wasVisible.current && !visible && wake.phase === 'armed') wake.cancel();
    wasVisible.current = visible;
  }, [visible, wake.cancel, wake.phase]);

  useEffect(() => {
    if (!consoleClient || pendingQuestion.current === null) return;
    const text = pendingQuestion.current;
    pendingQuestion.current = null;
    void consoleClient.callbacks.current.onQuestion(text).catch(console.warn);
  }, [consoleClient]);

  useLayoutEffect(() => {
    if (desktop) void invoke('set_background_wake', {
      enabled: backgroundEnabled,
      phase: backgroundEnabled ? wake.phase : 'off',
    }).catch(console.warn);
  }, [backgroundEnabled, desktop, wake.phase]);

  const activity = petActivity({
    speaking: ttsState === 'speaking' || consoleClient?.petActivity === 'speaking',
    listening: wake.phase === 'armed' || chatMic === 'recording' || consoleClient?.petActivity === 'listening',
    processing: chatProcessing || chatMic === 'transcribing' || ttsState === 'loading'
      || consoleClient?.petActivity === 'processing',
  });
  useEffect(() => {
    if (desktop) void invoke('set_desktop_pet_activity', { activity }).catch(console.warn);
  }, [activity, desktop]);

  const toggleBackground = () => {
    useAppStore.getState().updateSettings(backgroundEnabled
      ? { backgroundWakeEnabled: false } : { backgroundWakeEnabled: true, wakeWordEnabled: true });
  };

  return <WakeContext.Provider value={{ wake, visible, backgroundEnabled, toggleBackground, setClient }}>
    {children}
  </WakeContext.Provider>;
}

// Tauri can hide a window in the tray while WebView2 still reports it as visible.
export function useVoiceWindowState() {
  const context = useContext(WakeContext);
  if (!context) throw new Error('VoiceWakeProvider is required');
  return { visible: context.visible, backgroundEnabled: context.backgroundEnabled };
}

export function useConsoleWake(options: ConsoleWake) {
  const context = useContext(WakeContext);
  if (!context) throw new Error('VoiceWakeProvider is required');
  const { setClient, wake, visible, backgroundEnabled, toggleBackground } = context;
  const callbacks = useRef(options);
  const { paused, settingsOpen, petActivity } = options;
  const followUp = !!options.acceptFollowUp;
  useLayoutEffect(() => { callbacks.current = options; }, [options]);
  useLayoutEffect(() => {
    setClient({ callbacks, paused, settingsOpen, followUp, petActivity });
  }, [followUp, paused, setClient, settingsOpen, petActivity]);
  useLayoutEffect(() => () => setClient(null), [setClient]);
  return { ...wake, visible, backgroundEnabled, toggleBackground };
}
