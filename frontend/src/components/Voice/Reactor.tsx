import { useEffect, useRef, type ReactNode, type RefObject } from 'react';
import { Hologram } from '../Hologram';
import type { PetActivity } from '../../lib/desktop-pet';

type ReactorProps = {
  mode: PetActivity;
  label: string;
  level: RefObject<number>;
  visible: boolean;
  animated: boolean;
  clock: ReactNode;
};

export function Reactor({ mode, label, level, visible, animated, clock }: ReactorProps) {
  return <div className="jv-orb">
    <div className="jv-hud-dial">
      <span className="jv-dial-crosshair" aria-hidden="true" />
      <Hologram activity={mode} inputLevel={level} visible={visible} animated={animated} className="jv-hologram" />
      {clock}
    </div>
    <div className="jv-core-label" role="status"><span aria-hidden="true" />{label}</div>
  </div>;
}
export function InputTrace({ level }: { level: RefObject<number> }) {
  const surface = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const ctx = surface.current?.getContext('2d');
    if (!ctx) return;
    const samples = new Float32Array(64);
    const draw = () => {
      if (document.hidden) return;
      samples.copyWithin(0,1);
      samples[samples.length-1] = level.current;
      ctx.clearRect(0,0,256,32); ctx.beginPath();
      samples.forEach((v,i) => { const h = Math.max(.6, v * 15); ctx.moveTo(i*4,16-h); ctx.lineTo(i*4,16+h); });
      ctx.strokeStyle = '#ddd'; ctx.lineWidth = 2; ctx.stroke();
    };
    draw();
    const timer = window.setInterval(draw, 80);
    return () => window.clearInterval(timer);
  }, [level]);
  return <canvas ref={surface} width={256} height={32} aria-label="마이크 입력 레벨" />;
}
