import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { invoke } from '@tauri-apps/api/core';
import { accountChoice, readOpenAccountDm, searchAccountUsers, selectAccountUser, submitAccountDm } from './discord-account';

vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }));
const call = vi.mocked(invoke);
const active = () => true;
const target = { channelId: '123', name: '지우', label: '지우 · @jiwoo.home' };
const home = { key: 'one', label: target.label, names: ['지우', '@jiwoo.home'] };
const work = { key: 'two', label: '지우 · @jiwoo.work', names: ['지우', '@jiwoo.work'] };

describe('Discord user account voice controls', () => {
  beforeEach(() => { vi.useFakeTimers(); vi.stubGlobal('window', globalThis); call.mockReset(); });
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

  it('requires a distinct result when display names match', () => {
    expect(accountChoice('지우', [home, work])).toBeNull();
    expect(accountChoice('이 번', [home, work])).toBe(1);
    expect(accountChoice('@jiwoo.home', [home, work])).toBe(0);
    expect(accountChoice('3번', [home, work])).toBeNull();
  });
  it('never chooses one of two exact display names automatically', async () => {
    call.mockImplementation(async (cmd, args) => {
      if (cmd === 'open_discord_account') return;
      const op = (args as { action: { op: string } }).action.op;
      return op === 'openSearch' ? { kind: 'opened' } : op === 'type' ? { kind: 'typed' }
        : { kind: 'results', choices: [home, work] };
    });
    const result = searchAccountUsers('지우', active);
    await vi.advanceTimersByTimeAsync(1000);
    expect(await result).toEqual({ choices: [home, work], exact: false });
  });
  it('keeps a name search at the login screen until the user logs in', async () => {
    call.mockResolvedValueOnce(undefined).mockResolvedValueOnce({ kind: 'login' });
    await expect(searchAccountUsers('지우', active)).rejects.toThrow('직접 로그인');
    expect(call).toHaveBeenCalledTimes(2);
  });
  it('refreshes an empty cold-start search once and waits for the contacts to load', async () => {
    let initialized = false, refreshes = 0;
    call.mockImplementation(async (cmd, args) => {
      if (cmd === 'open_discord_account') return;
      const { op, refresh } = (args as {action:{op:string;refresh?:boolean}}).action;
      if (op === 'openSearch') return { kind: 'opened' };
      if (op === 'type') return { kind: 'typed' };
      if (refresh) { refreshes++; setTimeout(() => { initialized = true; }, 2500); }
      return { kind: 'results', choices: initialized ? [home] : [] };
    });
    const result = searchAccountUsers('지우', active);
    await vi.advanceTimersByTimeAsync(8000);
    expect(await result).toEqual({ choices: [home], exact: true });
    expect(refreshes).toBe(1);
  });
  it('rejects a manually opened DM with a different recipient', async () => {
    call.mockResolvedValue({ kind: 'ready', name: '다른 사람', channelId: '456' });
    await expect(readOpenAccountDm('지우', [home], active)).rejects.toThrow('이름이 달라요');
  });
  it('requires the selected channel when the quick switcher provided a link', async () => {
    call.mockResolvedValueOnce({ kind: 'picked', oldChannel: '123', expectedChannel: '456' })
      .mockResolvedValue({ kind: 'ready', channelId: '123', name: '지우' });
    const check = expect(selectAccountUser('지우', work, true, active)).rejects.toThrow('대조하지 못했어요');
    await vi.advanceTimersByTimeAsync(5500);
    await check;
  });
  it('accepts the visible message only after the same new ID persists', async () => {
    call.mockResolvedValueOnce({ kind: 'submitted', before: '777' }).mockResolvedValueOnce({ kind: 'inEditor' })
      .mockResolvedValueOnce({ kind: 'shown', messageId: '778' }).mockResolvedValue({ kind: 'shown', messageId: '779' });
    const result = submitAccountDm(target, '안녕!', '0'.repeat(24), active);
    await vi.advanceTimersByTimeAsync(2500);
    expect(await result).toBe('779');
    expect(call.mock.calls.filter(([, args]) => (args as {action:{op:string}}).action.op === 'submit')).toHaveLength(1);
  });
  it('does not retry a submission when Discord leaves the text in the editor', async () => {
    call.mockResolvedValueOnce({ kind: 'submitted', before: '0' }).mockResolvedValue({ kind: 'inEditor' });
    const check = expect(submitAccountDm(target, '안녕!', '0'.repeat(24), active)).rejects.toThrow('입력칸에 있어요');
    await vi.advanceTimersByTimeAsync(5600);
    await check;
    expect(call.mock.calls.filter(([, args]) => (args as {action:{op:string}}).action.op === 'submit')).toHaveLength(1);
  });
  it('surfaces a Discord rejection even if the message briefly appeared', async () => {
    call.mockResolvedValueOnce({ kind: 'submitted', before: '0' }).mockResolvedValueOnce({ kind: 'shown', messageId: '779' })
      .mockResolvedValue({ kind: 'error', message: '메시지를 전달할 수 없어요.' });
    const check = expect(submitAccountDm(target, '안녕!', '0'.repeat(24), active)).rejects.toThrow('전달할 수 없어요');
    await vi.advanceTimersByTimeAsync(1500);
    await check;
  });
});
