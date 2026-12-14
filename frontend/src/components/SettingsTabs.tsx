import type { KeyboardEvent } from 'react';
import type { LucideIcon } from 'lucide-react';

type Props<T extends string> = {
  id: string;
  label: string;
  items: ReadonlyArray<{ value: T; label: string; icon: LucideIcon }>;
  value: T;
  onChange: (value: T) => void;
};

export function SettingsTabs<T extends string>({ id, label, items, value, onChange }: Props<T>) {
  function move(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let next: number;
    switch (event.key) {
      case 'ArrowRight': next = (index + 1) % items.length; break;
      case 'ArrowLeft': next = (index - 1 + items.length) % items.length; break;
      case 'Home': next = 0; break;
      case 'End': next = items.length - 1; break;
      default: return;
    }
    event.preventDefault();
    onChange(items[next].value);
    document.getElementById(id + '-tab-' + items[next].value)?.focus();
  }

  return <div role="tablist" aria-label={label} className="oj-settings-tabs">
    {items.map(({ value: item, label: title, icon: Icon }, index) =>
      <button key={item} id={id + '-tab-' + item} role="tab" type="button"
        aria-selected={item === value} tabIndex={item === value ? 0 : -1} aria-controls={id + '-panel-' + item}
        onClick={() => onChange(item)} onKeyDown={event => move(event, index)}>
        <Icon aria-hidden="true" />{title}
      </button>)}
  </div>;
}
