import type { CSSProperties, ReactNode } from 'react';
import { useEffect, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { Activity, HardDrive, Network, X, type LucideIcon } from 'lucide-react';
import type { DeviceReadings } from '../../hooks/useDevicePerformance';
import { isTauri } from '../../lib/api';
import { bytesPerSecond } from '../../lib/device-performance';
import './device-performance.css';

const clock = new Intl.DateTimeFormat('ko-KR', { hourCycle: 'h23', hour: '2-digit', minute: '2-digit', second: '2-digit' });
const decimal = new Intl.NumberFormat('ko-KR', { maximumFractionDigits: 1 });
const dialSweep = 260;

function usage(value?: number | null) {
  return value == null || !Number.isFinite(value) ? null : Math.max(0, Math.min(100, value));
}

function capacity(used?: number | null, total?: number | null) {
  if (used == null || total == null || !Number.isFinite(used) || !Number.isFinite(total) || total <= 0) return null;
  return decimal.format(used / 2 ** 30) + ' / ' + decimal.format(total / 2 ** 30) + ' GiB';
}

function speed(bytes: number | null) {
  if (bytes == null) return '—';
  if (bytes >= 1e9) return decimal.format(bytes / 1e9) + ' GB/s';
  if (bytes >= 1e6) return decimal.format(bytes / 1e6) + ' MB/s';
  if (bytes >= 1e3) return decimal.format(bytes / 1e3) + ' kB/s';
  return decimal.format(bytes) + ' B/s';
}

function Card({ name, icon: Icon, children }: { name: string; icon: LucideIcon; children: ReactNode }) {
  return <article className="jv-device-card" aria-label={name}>
    <h3><Icon aria-hidden="true" />{name}</h3>{children}
  </article>;
}

function InstrumentDial({ name, value, tone }: {
  name: string; value?: number | null; tone: 'cyan' | 'amber';
}) {
  const percent = usage(value);
  const sweep = (percent ?? 0) * dialSweep / 100;
  const style = {
    '--jv-gauge-sweep': sweep + 'deg',
    '--jv-gauge-angle': sweep - dialSweep / 2 + 'deg',
  } as CSSProperties;

  return <div className="jv-instrument" style={style} data-tone={tone} data-available={percent != null}
    role={percent == null ? undefined : 'meter'}
    aria-label={percent == null ? undefined : name + ' 사용률'}
    aria-valuemin={percent == null ? undefined : 0} aria-valuemax={percent == null ? undefined : 100}
    aria-valuenow={percent == null ? undefined : Math.round(percent)}>
    <div className="jv-instrument-face" aria-hidden="true">
      <span className="jv-instrument-arc" />
      <span className="jv-instrument-ticks" />
      <span className="jv-instrument-scale"><span>0</span><span>50</span><span>100</span></span>
      {percent != null && <span className="jv-instrument-needle" />}
      <span className="jv-instrument-hub" />
    </div>
    <div className="jv-instrument-readout" aria-hidden={percent == null ? undefined : true}>
      <span>{name}</span>
      <strong>{percent == null ? '—' : <>{Math.round(percent)}<small>%</small></>}</strong>
    </div>
  </div>;
}

function Rates({ first, second, input, output }: { first: string; second: string; input: number | null; output: number | null }) {
  return <dl className="jv-rates">
    <div><dt>{first}</dt><dd>{speed(input)}</dd></div>
    <div><dt>{second}</dt><dd>{speed(output)}</dd></div>
  </dl>;
}

function sampleSeconds({ current, previous }: DeviceReadings) {
  if (current?.sample_time == null || previous?.sample_time == null) return undefined;
  return current.sample_time - previous.sample_time;
}

type JarvisProcess = {
  pid: number;
  name: string;
  kind: 'app' | 'managed' | 'connected';
  port: number | null;
};

function JarvisProcesses() {
  const [processes, setProcesses] = useState<JarvisProcess[] | null>();
  const [failed, setFailed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    if (!expanded) return;
    let mounted = true;
    let timer: number;
    async function refresh() {
      try {
        const rows = await invoke<JarvisProcess[] | null>('get_jarvis_processes');
        if (!mounted) return;
        setProcesses(rows);
        setFailed(false);
        if (rows === null) return;
      } catch {
        if (mounted) setFailed(true);
      }
      if (mounted) timer = window.setTimeout(refresh, 2500);
    }
    void refresh();
    return () => { mounted = false; window.clearTimeout(timer); };
  }, [expanded]);

  if (!isTauri() || processes === null) return null;
  return <details className="jv-device-card jv-process-group" onToggle={event => setExpanded(event.currentTarget.open)}>
    <summary>이디스{processes ? ` (${processes.length}개)` : ''}</summary>
    {failed && <p role="status">프로세스 목록을 불러오지 못했어요.</p>}
    {!processes && !failed && <p role="status">프로세스 목록 확인 중</p>}
    {processes && <ul>{processes.map(process => <li key={process.pid}>
      <span title={process.name}>{process.name}</span>
      <span>PID {process.pid}{process.port != null ? ` · 포트 ${process.port}` : ''}</span>
      <span>{process.kind === 'app' ? '이디스 본체' : process.kind === 'managed' ? '이디스에서 실행' : '연결된 서비스'}</span>
    </li>)}</ul>}
  </details>;
}

export function DeviceSummary({ readings }: { readings: DeviceReadings }) {
  const { current: sample } = readings;
  const gpu = sample?.gpus?.find(device => usage(device.percent) != null) ?? sample?.gpus?.[0];
  const ram = capacity(sample?.memory_used_bytes, sample?.memory_total_bytes);
  const vram = capacity(gpu?.used_bytes, gpu?.total_bytes);
  return <aside className="jv-hud-telemetry" aria-label="CPU, GPU 및 메모리 사용량">
    <div className="jv-hud-instrument" title={sample?.cpu_name}>
      <InstrumentDial name="CPU" value={sample?.cpu_percent} tone="cyan" />
      {sample?.cpu_threads ? <small className="jv-hud-detail">{sample.cpu_threads} 스레드</small> : null}
    </div>
    <div className="jv-hud-instrument" title={gpu?.name || undefined}>
      <InstrumentDial name="GPU" value={gpu?.percent} tone="amber" />
      {vram && <small className="jv-hud-detail">VRAM {vram}</small>}
    </div>
    <div className="jv-hud-instrument">
      <InstrumentDial name="메모리" value={sample?.memory_percent} tone="cyan" />
      {ram && <small className="jv-hud-detail">{ram}</small>}
    </div>
  </aside>;
}

export function DevicePerformance({ readings, onClose }: { readings: DeviceReadings; onClose: () => void }) {
  const { current, previous, receivedAt, failed } = readings;
  const seconds = sampleSeconds(readings);
  const missing = failed ? '연결 대기' : current ? '측정 불가' : '측정 중';
  const ram = capacity(current?.memory_used_bytes, current?.memory_total_bytes);
  const gpus = current?.gpus ?? [];
  const network = current?.network;
  const networkBefore = previous?.network;
  return <section className="jv-hardware" aria-labelledby="jv-hardware-title">
    <header>
      <h2 id="jv-hardware-title"><Activity aria-hidden="true" />하드웨어 성능</h2>
      <div className="jv-panel-actions">
        <span className="jv-sample-time">{receivedAt ? clock.format(receivedAt) + ' 갱신' : missing}</span>
        <button type="button" className="jv-icon" aria-label="성능 패널 닫기" title="성능 패널 닫기" onClick={onClose}><X aria-hidden="true" /></button>
      </div>
    </header>
    <div className="jv-device-grid" tabIndex={0} aria-label="부품별 현재 사용량">
      <div className="jv-device-instruments">
        <article className="jv-device-card jv-device-instrument" aria-label="CPU">
          <InstrumentDial name="CPU" value={current?.cpu_percent} tone="cyan" />
          <p>{current?.cpu_name || (current?.cpu_threads ? current.cpu_threads + '개 논리 프로세서' : missing)}</p>
        </article>
        {gpus.length ? gpus.map(gpu => {
          const vram = capacity(gpu.used_bytes, gpu.total_bytes);
          const label = gpus.length > 1 ? 'GPU ' + gpu.index : 'GPU';
          return <article key={gpu.index} className="jv-device-card jv-device-instrument" aria-label={label}>
            <InstrumentDial name={label} value={gpu.percent} tone="amber" />
            <p title={gpu.name || undefined}>{gpu.name || label}</p>
            <p>VRAM {vram || '측정 불가'}</p>
          </article>;
        }) : <article className="jv-device-card jv-device-instrument" aria-label="GPU">
          <InstrumentDial name="GPU" tone="amber" />
          <p>{missing}</p>
        </article>}
        <article className="jv-device-card jv-device-instrument" aria-label="메모리">
          <InstrumentDial name="메모리" value={current?.memory_percent} tone="cyan" />
          <p>{ram || missing}</p>
        </article>
      </div>
      <div className="jv-device-transfers">
        {current?.disks?.length ? current.disks.map(disk => {
          const before = previous?.disks?.find(row => row.name === disk.name);
          const name = /^PhysicalDrive(\d+)$/i.exec(disk.name);
          return <Card key={disk.name} name={name ? '디스크 ' + name[1] : '디스크 · ' + disk.name} icon={HardDrive}>
            <Rates first="읽기" second="쓰기" input={bytesPerSecond(disk.read_bytes, before?.read_bytes, seconds)}
              output={bytesPerSecond(disk.write_bytes, before?.write_bytes, seconds)} />
            {!before && <p>속도 측정 중</p>}
          </Card>;
        }) : <Card name="디스크" icon={HardDrive}><span className="jv-metric-missing">{missing}</span></Card>}
        <Card name="네트워크" icon={Network}>
          {network ? <><Rates first="수신" second="송신" input={bytesPerSecond(network.received_bytes, networkBefore?.received_bytes, seconds)}
            output={bytesPerSecond(network.sent_bytes, networkBefore?.sent_bytes, seconds)} /><p>{networkBefore ? '어댑터 합계' : '속도 측정 중'}</p></>
            : <span className="jv-metric-missing">{missing}</span>}
        </Card>
      </div>
      <JarvisProcesses />
    </div>
  </section>;
}
