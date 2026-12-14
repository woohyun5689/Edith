import { afterEach, describe, expect, it, vi } from 'vitest';

const settingsKey = 'openjarvis-settings';

function mockSettingsStorage(saved?: Record<string, unknown>) {
  const values = new Map<string, string>();
  if (saved) values.set(settingsKey, JSON.stringify(saved));
  const storage = {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  };
  vi.stubGlobal('localStorage', storage);
  return storage;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe('saved wake word', () => {
  it('uses 이디스 for a new profile', async () => {
    mockSettingsStorage();
    const { useAppStore } = await import('./store');
    expect(useAppStore.getState().settings.wakeWord).toBe('이디스');
  });

  it('migrates the previous default together with the existing wake preferences', async () => {
    const storage = mockSettingsStorage({ wakeWord: '자비스', wakeWordEnabled: true, backgroundWakeEnabled: true });
    const { useAppStore } = await import('./store');
    expect(useAppStore.getState().settings).toMatchObject({
      wakeWord: '이디스', wakeWordEnabled: true, backgroundWakeEnabled: true,
    });
    expect(JSON.parse(storage.getItem(settingsKey) ?? '{}').wakeWord).toBe('이디스');

    useAppStore.getState().updateSettings({ wakeWord: '자비스' });
    vi.resetModules();
    const reloaded = await import('./store');
    expect(reloaded.useAppStore.getState().settings.wakeWord).toBe('자비스');
  });

  it('keeps a different custom wake word from an existing profile', async () => {
    mockSettingsStorage({ wakeWord: '아리아' });
    const { useAppStore } = await import('./store');
    expect(useAppStore.getState().settings.wakeWord).toBe('아리아');
  });
});
