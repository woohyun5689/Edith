export type DiskCounters = { name: string; read_bytes: number; write_bytes: number };
export type GpuReading = {
  index: number; name: string | null; percent: number | null; used_bytes: number | null; total_bytes: number | null;
};

export type DeviceSample = {
  cpu_percent: number; memory_percent: number;
  // Older local servers expose only the two percentages.
  sample_time?: number; cpu_name?: string; cpu_threads?: number;
  memory_used_bytes?: number; memory_total_bytes?: number;
  disks?: DiskCounters[] | null;
  network?: { received_bytes: number; sent_bytes: number } | null;
  gpus?: GpuReading[];
};

export function bytesPerSecond(current?: number, previous?: number, seconds?: number): number | null {
  if (current == null || previous == null || seconds == null || !Number.isFinite(current)
    || !Number.isFinite(previous) || !Number.isFinite(seconds) || seconds <= 0 || seconds > 10
    || current < previous || previous < 0) return null;
  return (current - previous) / seconds;
}
