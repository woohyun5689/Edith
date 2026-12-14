import { useEffect, useRef, type RefObject } from 'react';
import type { PetActivity } from '../lib/desktop-pet';
import { hologramClock } from '../lib/hologram-clock';

type Point = readonly [x: number, y: number, z: number];
type Trace = readonly Point[];
type Project = (point: Point) => Point;

const turn = Math.PI * 2;
const motion = {
  idle: { speed: .65, period: 3.6 },
  listening: { speed: .48, period: 2.2 },
  processing: { speed: 1.5, period: 2.7 },
  speaking: { speed: .82, period: .78 },
} satisfies Record<PetActivity, { speed: number; period: number }>;

function arc(from: number, to: number, steps: number, point: (angle: number) => Point): Trace {
  return Array.from({ length: steps + 1 }, (_, index) => point(from + (to - from) * index / steps));
}

function globePoint(longitude: number, latitude: number, radius = .81): Point {
  const parallel = radius * Math.cos(latitude);
  return [parallel * Math.cos(longitude), radius * Math.sin(latitude), parallel * Math.sin(longitude)];
}

const latitudes = [-1.05, -.68, -.34, 0, .34, .68, 1.05];
const longitudes = Array.from({ length: 12 }, (_, index) => index * turn / 12);
const globe = [
  ...latitudes.map(latitude => arc(0, turn, 40, longitude => globePoint(longitude, latitude))),
  ...longitudes.map(longitude => arc(-Math.PI / 2, Math.PI / 2, 20, latitude => globePoint(longitude, latitude))),
];
const dataTraces = longitudes.map((longitude, index) => {
  const latitude = latitudes[(index * 5) % latitudes.length];
  const corner = longitude + .24;
  return [
    ...arc(longitude - .19, corner, 5, angle => globePoint(angle, latitude, .825)),
    ...arc(latitude, latitude + .18, 3, angle => globePoint(corner, angle, .825)).slice(1),
  ];
});
const dataNodes = dataTraces.map(trace => trace[trace.length - 1]);

function orbitalBand(radius: number, tilt: number, roll: number, speed: number, phase: number) {
  const tiltCos = Math.cos(tilt);
  const tiltSin = Math.sin(tilt);
  const rollCos = Math.cos(roll);
  const rollSin = Math.sin(roll);
  const point = (angle: number, distance = radius): Point => {
    const x = distance * Math.cos(angle);
    const y = distance * Math.sin(angle) * tiltCos;
    return [x * rollCos - y * rollSin, x * rollSin + y * rollCos, distance * Math.sin(angle) * tiltSin];
  };

  const marks = Array.from({ length: 36 }, (_, index) => index * turn / 36);
  return {
    speed,
    phase,
    track: [arc(0, turn, 56, point)],
    marks: [
      ...marks.map((angle, index) => [point(angle), point(angle, radius - (index % 3 === 0 ? .055 : .026))]),
      ...[.14, 1.15, 2.73, 4.92].map(angle => arc(angle, angle + .38, 7, a => point(a, radius - .045))),
    ],
    nodes: [1.53, 3.11, 5.30].map(angle => point(angle, radius - .045)),
  };
}

const bands = [
  orbitalBand(1.05, 1.09, .63, .75, .32),
  orbitalBand(1.13, .78, -.67, -.54, .68),
  orbitalBand(.93, 1.19, -1.12, 1.08, 1.48),
];

function project(yaw: number, radius: number, centerX: number, centerY: number): Project {
  const cosYaw = Math.cos(yaw);
  const sinYaw = Math.sin(yaw);
  const cosPitch = Math.cos(.32);
  const sinPitch = Math.sin(.32);
  return ([x, y, z]) => {
    const depth = z * cosYaw - x * sinYaw;
    const viewZ = y * sinPitch + depth * cosPitch;
    const scale = radius * 5 / (5 - viewZ);
    return [
      centerX + (x * cosYaw + z * sinYaw) * scale,
      centerY + (y * cosPitch - depth * sinPitch) * scale,
      viewZ,
    ];
  };
}

function splitTraces(traces: readonly Trace[], toScreen: Project) {
  const far = new Path2D();
  const near = new Path2D();
  for (const trace of traces) {
    let previous = toScreen(trace[0]);
    let currentPath: Path2D | undefined;
    for (let i = 1; i < trace.length; i++) {
      const next = toScreen(trace[i]);
      const path = previous[2] + next[2] >= 0 ? near : far;
      if (path !== currentPath) path.moveTo(previous[0], previous[1]);
      path.lineTo(next[0], next[1]);
      previous = next;
      currentPath = path;
    }
  }
  return { far, near };
}

type LightStop = readonly [offset: number, color: string];

function paintLight(ctx: CanvasRenderingContext2D, x: number, y: number, radius: number, stops: LightStop[]) {
  const gradient = ctx.createRadialGradient(x, y, 0, x, y, radius);
  for (const [offset, color] of stops) gradient.addColorStop(offset, color);
  ctx.fillStyle = gradient;
  ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2);
}

function paintHologram(ctx: CanvasRenderingContext2D, width: number, height: number, yaw: number, phase: number, input: number) {
  const size = Math.min(width, height);
  const pulse = (1 + Math.sin(phase)) / 2;
  const radius = size * (.332 + .052 * pulse + .023 * input);
  const strokeScale = Math.sqrt(Math.max(1, size / 115));
  const x = width / 2;
  const y = height / 2 - Math.sin(yaw * .72) * 1.2;
  const gray = (lightness: number, alpha: number) => `hsl(0 0% ${lightness}% / ${alpha})`;
  const toScreen = project(yaw, radius, x, y);
  const grid = splitTraces(globe, toScreen);
  const circuits = splitTraces(dataTraces, toScreen);
  const rings = bands.map(band => {
    const projectBand = project(yaw * band.speed + band.phase, radius, x, y);
    return {
      track: splitTraces(band.track, projectBand),
      marks: splitTraces(band.marks, projectBand),
      nodes: band.nodes.map(projectBand),
    };
  });
  const stroke = (path: Path2D, color: string, weight: number) => {
    ctx.strokeStyle = color;
    ctx.lineWidth = weight * strokeScale;
    ctx.stroke(path);
  };

  ctx.clearRect(0, 0, width, height);
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  paintLight(ctx, x, y, Math.min(radius * 1.32, size * .51), [
    [0, gray(8, .96)], [.58, gray(5, .9)], [.79, gray(7, .72)], [.90, gray(8, .31)], [1, gray(8, 0)],
  ]);
  stroke(grid.far, gray(42, .31), .55);
  stroke(circuits.far, gray(53, .39), .8);
  for (const ring of rings) {
    stroke(ring.track.far, gray(53, .58), .72);
    stroke(ring.marks.far, gray(59, .55), .7);
  }

  paintLight(ctx, x, y, radius * (.40 + .12 * pulse + .08 * input), [
    [0, '#fff'], [.11, gray(95, .98)], [.23, gray(74, .9)],
    [.39, gray(61, .44)], [.68, gray(53, .15)], [1, gray(52, 0)],
  ]);
  stroke(grid.near, gray(65, .54), .6);
  stroke(circuits.near, gray(89, .93), .85);
  for (const ring of rings) {
    stroke(ring.track.near, gray(79, .20), 2.7);
    stroke(ring.track.near, gray(89, .92), .95);
    stroke(ring.marks.near, gray(98, .93), .84);
  }
  for (const [nodeX, nodeY, depth] of [...dataNodes.map(toScreen), ...rings.flatMap(ring => ring.nodes)]) {
    if (depth < 0) continue;
    ctx.fillStyle = gray(100, .94);
    ctx.beginPath();
    ctx.arc(nodeX, nodeY, (1 + depth * .6) * strokeScale, 0, turn);
    ctx.fill();
  }
}

type HologramProps = {
  activity: PetActivity;
  className: string;
  visible: boolean;
  animated?: boolean;
  inputLevel?: RefObject<number>;
};

export function Hologram({ activity, className, visible, animated = true, inputLevel }: HologramProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const pose = useRef({ yaw: .6, phase: 0 });

  useEffect(() => {
    if (!visible) return;
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return;

    const surface = canvas;
    const context = ctx;
    const { period, speed } = motion[activity];
    const listeningLevel = activity === 'listening' ? inputLevel : undefined;
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let width = 0;
    let height = 0;
    let density = 0;
    let frame: number | undefined;
    let tick = hologramClock(activity);

    function paint() {
      const input = Math.min(1, Math.max(0, listeningLevel?.current ?? 0));
      paintHologram(context, width, height, pose.current.yaw, pose.current.phase, input);
    }

    function animate(time: number) {
      if (document.hidden) {
        frame = undefined;
        return;
      }
      const elapsed = tick(time);
      if (elapsed !== undefined) {
        pose.current.yaw += elapsed * speed;
        pose.current.phase = (pose.current.phase + elapsed * turn / period) % turn;
        paint();
      }
      frame = requestAnimationFrame(animate);
    }

    function refresh() {
      if (frame !== undefined) cancelAnimationFrame(frame);
      frame = undefined;
      tick = hologramClock(activity);
      if (document.hidden || !width || !height) return;
      paint();
      if (animated && !reducedMotion.matches) frame = requestAnimationFrame(animate);
    }

    function resize() {
      const w = surface.clientWidth;
      const h = surface.clientHeight;
      const scale = Math.min(window.devicePixelRatio, 2, 1120 / Math.max(w, h, 1));
      if (w === width && h === height && scale === density) return;
      width = w;
      height = h;
      density = scale;
      surface.width = Math.round(width * density);
      surface.height = Math.round(height * density);
      context.setTransform(density, 0, 0, density, 0, 0);
      refresh();
    }

    const observer = new ResizeObserver(resize);
    observer.observe(surface);
    window.addEventListener('resize', resize);
    document.addEventListener('visibilitychange', refresh);
    reducedMotion.addEventListener('change', refresh);
    resize();
    return () => {
      if (frame !== undefined) cancelAnimationFrame(frame);
      observer.disconnect();
      window.removeEventListener('resize', resize);
      document.removeEventListener('visibilitychange', refresh);
      reducedMotion.removeEventListener('change', refresh);
    };
  }, [activity, animated, inputLevel, visible]);

  return <canvas ref={canvasRef} className={className} aria-hidden="true" />;
}
