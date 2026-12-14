import { create } from 'zustand';

const storageKeys = {
  ttsVolume: 'openjarvis-tts-volume',
  mediaVolume: 'openjarvis-media-volume',
};

export type VolumeSetting = keyof typeof storageKeys;

type AudioSettings = Record<VolumeSetting, number> & {
  setVolume: (setting: VolumeSetting, value: number) => void;
};

function normalizeVolume(value: number): number {
  return Number.isFinite(value) ? Math.min(100, Math.max(0, Math.round(value))) : 100;
}

function readVolume(setting: VolumeSetting): number {
  try {
    const saved = localStorage.getItem(storageKeys[setting]);
    if (saved?.trim()) return normalizeVolume(Number(saved));
  } catch {
    // Audio settings can still be adjusted when storage is unavailable.
  }
  return 100;
}

export const useAudioSettings = create<AudioSettings>((set, get) => ({
  ttsVolume: readVolume('ttsVolume'),
  mediaVolume: readVolume('mediaVolume'),
  setVolume: (setting, value) => {
    const volume = normalizeVolume(value);
    if (get()[setting] === volume) return;
    try {
      localStorage.setItem(storageKeys[setting], String(volume));
    } catch {
      // Keep the change for this session when it cannot be saved.
    }
    set({ [setting]: volume });
  },
}));

globalThis.window?.addEventListener?.('storage', ({ key }) => {
  // Read the latest value in case another window has already adjusted it again.
  if (key === storageKeys.ttsVolume || key === null) {
    useAudioSettings.setState({ ttsVolume: readVolume('ttsVolume') });
  }
  if (key === storageKeys.mediaVolume || key === null) {
    useAudioSettings.setState({ mediaVolume: readVolume('mediaVolume') });
  }
});
