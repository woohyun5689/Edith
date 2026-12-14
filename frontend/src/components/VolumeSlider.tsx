import { useAudioSettings, type VolumeSetting } from '../lib/audio-settings';

export function VolumeSlider({ label, setting }: { label: string; setting: VolumeSetting }) {
  const value = useAudioSettings(s => s[setting]);
  const setVolume = useAudioSettings(s => s.setVolume);

  return <div className="flex w-[clamp(8rem,32vw,13rem)] max-w-full items-center gap-2">
    <input type="range" min={0} max={100} value={value} aria-label={label} aria-valuetext={`${value}%`}
      onChange={event => setVolume(setting, event.currentTarget.valueAsNumber)}
      className="min-w-0 flex-1 cursor-pointer accent-[var(--jv-accent,var(--color-accent))]" />
    <span aria-hidden="true" className="w-[4ch] shrink-0 text-right text-xs tabular-nums">{value}%</span>
  </div>;
}
