import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiFetch } from '../../lib/api';
import { useAppStore } from '../../lib/store';
import { wakeAcknowledgement } from '../../lib/wake-word';
import { spokenClockAnswer } from '../../lib/message-text';
import { InputArea, type ComposerControls } from './InputArea';

vi.mock('../../lib/api', () => ({ apiFetch: vi.fn(), isLocalApiBase: () => true, isTauri: () => true }));
vi.mock('../../lib/store', () => {
  const state = {
    activeId: 'chat', selectedModel: 'local', settings: { wakeWord: '이디스' },
    streamState: { isStreaming: false }, messages: [],
    addMessage: vi.fn(), addLogEntry: vi.fn(), setStreamState: vi.fn(), resetStream: vi.fn(),
  };
  return {
    generateId: () => crypto.randomUUID(),
    useAppStore: Object.assign((select: (s: typeof state) => unknown) => select(state), {
      getState: () => state, subscribe: () => () => {},
    }),
  };
});

function composer() {
  let controls!: ComposerControls;
  renderToStaticMarkup(
    <MemoryRouter>
      <InputArea renderComposer={value => { controls = value; return null; }} />
    </MemoryRouter>,
  );
  return controls;
}

describe('sending a directly addressed message', () => {
  beforeEach(() => vi.clearAllMocks());

  it.each([
    ['이디스', false],
    ['헤이, 이 디스야!', true],
    ['Read is.', true],
    ['이디수야!', true],
    ['Edith', false],
  ] as const)('acknowledges %s locally without submitting an empty tool request', async (text, spoken) => {
    const caption = { progress: vi.fn(), finish: vi.fn() };
    const answer = await composer().send(text, spoken, undefined, caption);
    expect(apiFetch).not.toHaveBeenCalled();
    expect(answer?.content).toBe(wakeAcknowledgement);
    expect(caption.finish).toHaveBeenCalledWith(wakeAcknowledgement);
    const { addMessage } = useAppStore.getState();
    expect(addMessage).toHaveBeenNthCalledWith(1, 'chat', expect.objectContaining({ role: 'user', content: text }));
    expect(addMessage).toHaveBeenNthCalledWith(2, 'chat', expect.objectContaining({ role: 'assistant', content: wakeAcknowledgement }));
  });

  it('answers a spoken clock question after the name using the local clock', async () => {
    const answer = await composer().send('이디스, 지금 몇 시야?', true);
    const sent = vi.mocked(useAppStore.getState().addMessage).mock.calls[0][1];
    expect(answer?.content).toBe(spokenClockAnswer('지금 몇 시야?', new Date(sent.timestamp)));
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it('requests a spoken tool answer without changing its contents', async () => {
    const content = '제목은 “작업을 완료했습니다.”예요.';
    vi.mocked(apiFetch).mockResolvedValueOnce(Response.json({ kind: 'answer', content }));
    const answer = await composer().send('이디스, 첫 번째 제목은 뭐야?', true);
    const body = JSON.parse(String(vi.mocked(apiFetch).mock.calls[0][1]?.body));
    expect(body.spoken).toBe(true);
    expect(answer?.content).toBe(content);
  });

  it('still routes the request after the name to the desktop assistant', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(Response.json({ kind: 'answer', content: '4' }));
    const answer = await composer().send('이디스, 2 더하기 2는?');
    expect(answer?.content).toBe('4');
    expect(apiFetch).toHaveBeenCalledTimes(1);
    const body = JSON.parse(String(vi.mocked(apiFetch).mock.calls[0][1]?.body));
    expect(body.spoken).toBe(false);
    expect(body.messages).toEqual([{ role: 'user', content: '2 더하기 2는?' }]);
  });
});
