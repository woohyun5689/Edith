import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { googlePreview, signInGoogle } from './google-account';

const { apiFetch, open, invoke } = vi.hoisted(() => ({ apiFetch: vi.fn(), open: vi.fn(), invoke: vi.fn() }));
vi.mock('./api', () => ({ apiFetch, isTauri: () => true, isLocalApiBase: () => true }));
vi.mock('@tauri-apps/api/core', () => ({ invoke }));
vi.mock('@tauri-apps/plugin-shell', () => ({ open }));
const json = (body: unknown) => new Response(JSON.stringify(body));
const start = (url = 'http://127.0.0.1:54321/start/local-ticket') => json({ id: 'attempt', url, expires_in: 900 });

describe('Google main window preview', () => {
  beforeEach(() => { apiFetch.mockReset(); invoke.mockReset(); });

  it('reads a newer endpoint directly and leaves permission errors intact', async () => {
    const signal = new AbortController().signal;
    apiFetch.mockResolvedValueOnce(json({ state: 'ready', items: [] }));
    expect((await googlePreview('gmail', signal)).state).toBe('ready');
    expect(apiFetch).toHaveBeenCalledWith('/v1/connectors/google-account/preview/gmail', { signal, cache: 'no-store' });
    apiFetch.mockResolvedValueOnce(new Response('{}', { status: 403 }));
    await expect(googlePreview('gmail', signal)).rejects.toThrow();
    expect(invoke).not.toHaveBeenCalled();
  });

  it('uses the matching account on a running older desktop server', async () => {
    apiFetch.mockResolvedValueOnce(new Response('{}', { status: 404 }))
      .mockResolvedValueOnce(json({ email: 'reader@example.org', services: ['gmail'] }));
    invoke.mockResolvedValueOnce({ state: 'ready', items: [] });
    expect((await googlePreview('gmail', new AbortController().signal)).state).toBe('ready');
    expect(invoke).toHaveBeenCalledWith('local_google_preview', { service: 'gmail', expectedEmail: 'reader@example.org' });
    apiFetch.mockResolvedValueOnce(new Response('{}', { status: 404 }))
      .mockResolvedValueOnce(json({ email: 'reader@example.org', services: ['gmail'] }));
    expect((await googlePreview('gdrive', new AbortController().signal)).state).toBe('disconnected');
    expect(invoke).toHaveBeenCalledTimes(1);
  });
});

describe('Google desktop sign-in', () => {
  beforeEach(() => { apiFetch.mockReset(); open.mockReset(); vi.useFakeTimers(); });
  afterEach(() => vi.useRealTimers());

  it('waits for the new consent and uses the system browser', async () => {
    apiFetch.mockResolvedValueOnce(start()).mockResolvedValueOnce(json({ status: 'waiting' }))
      .mockResolvedValueOnce(json({ status: 'connected' })).mockResolvedValueOnce(json({}));
    let complete = false;
    const work = signInGoogle(new AbortController().signal).then(() => { complete = true; });
    await vi.advanceTimersByTimeAsync(500);
    expect(complete).toBe(false);
    expect(open).toHaveBeenCalledWith('http://127.0.0.1:54321/start/local-ticket');
    await vi.advanceTimersByTimeAsync(600);
    await work;
    expect(apiFetch.mock.calls.map(call => call[0])).toEqual([
      '/v1/connectors/google-account/login', '/v1/connectors/google-account/login/attempt',
      '/v1/connectors/google-account/login/attempt', '/v1/connectors/google-account/login/attempt',
    ]);
  });

  it('refuses an unrelated browser destination and cancels the session', async () => {
    apiFetch.mockResolvedValueOnce(start('https://other.example/start/local-ticket')).mockResolvedValueOnce(json({}));
    await expect(signInGoogle(new AbortController().signal)).rejects.toThrow('로컬 로그인 주소');
    expect(open).not.toHaveBeenCalled();
    expect(apiFetch).toHaveBeenLastCalledWith('/v1/connectors/google-account/login/attempt', { method: 'DELETE' });
  });
});
