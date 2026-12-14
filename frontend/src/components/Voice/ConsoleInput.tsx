import { ArrowUp, Keyboard, Play } from 'lucide-react';
import type { Ref } from 'react';

type Props = {
  media?: boolean; inputRef?: Ref<HTMLInputElement>; input: string; setInput: (value: string) => void; disabled?: boolean; canSend?: boolean; onSend: () => void;
};

export function ConsoleInput({ media = false, inputRef, input, setInput, disabled = false, canSend = true, onSend }: Props) {
  const label = media ? '영상 제목 또는 유튜브 링크' : '주 모니터 질문 입력';
  return <form className={'jv-type ' + (media ? 'jv-media-type' : 'jv-primary-type')} onSubmit={e => { e.preventDefault(); onSend(); }}>
    <Keyboard aria-hidden="true" />
    <input ref={inputRef} aria-label={label} placeholder={media ? label : '질문을 입력하세요'}
      value={input} onChange={e => setInput(e.target.value)} disabled={disabled}
      onKeyDown={e => { if (e.key === 'Enter' && (e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229)) e.preventDefault(); }} />
    <button type="submit" aria-label={media ? '영상 찾아 재생하기' : '주 모니터에서 질문 보내기'}
      disabled={!input.trim() || disabled || !canSend}>{media ? <Play /> : <ArrowUp />}</button>
  </form>;
}
