export type Rect = { x: number; y: number; width: number; height: number };
export type ScreenArea = Rect & { work: Rect; scale: number };

export function mediaScreen(displays: ScreenArea[], primary: ScreenArea) {
  const others = displays.filter(d => d.x !== primary.x || d.y !== primary.y);
  const distance = (d: Rect) => Math.hypot(
    Math.max(primary.x - d.x - d.width, d.x - primary.x - primary.width, 0),
    Math.max(primary.y - d.y - d.height, d.y - primary.y - primary.height, 0),
  );
  const left = (d: Rect) => d.x + d.width <= primary.x && d.y < primary.y + primary.height && d.y + d.height > primary.y;
  return others.sort((a, b) => distance(a) - distance(b) || Number(left(b)) - Number(left(a)))[0];
}

function centered(area: Rect, width: number, height: number, margin: number): Rect {
  const w = Math.round(Math.min(width, Math.max(1, area.width - margin * 2)));
  const h = Math.round(Math.min(height, Math.max(1, area.height - margin * 2)));
  return { x: Math.round(area.x + (area.width - w) / 2), y: Math.round(area.y + (area.height - h) / 2), width: w, height: h };
}

// These are outer window rectangles, including the Windows title bars.
export function compactWindows(primary: ScreenArea, secondary?: ScreenArea): { main: Rect; media: Rect } {
  const s = primary.scale, gap = Math.round(12 * s), area = primary.work;
  const mainWidth = Math.round(1600 * s), mainHeight = Math.round(900 * s);
  const mediaWidth = Math.round(960 * s), mediaHeight = Math.round(660 * s);
  const mediaMinimum = Math.ceil(340 * s);
  if (secondary) return {
    main: centered(area, mainWidth, mainHeight, gap),
    media: centered(secondary.work, 960 * secondary.scale, 660 * secondary.scale, Math.round(12 * secondary.scale)),
  };
  const enoughWidth = area.width - 3 * gap >= 700 * s;
  if (!enoughWidth && area.height - 3 * gap >= 740 * s) {
    const bounds = centered(area, mainWidth, mainHeight + mediaHeight + gap, gap);
    const top = Math.max(Math.ceil(380 * s), Math.round((bounds.height - gap) / 2));
    return {
      main: { ...bounds, height: top },
      media: { ...bounds, y: bounds.y + top + gap, height: bounds.height - gap - top },
    };
  }
  const mainFits = area.width - 2 * gap >= mainWidth && area.height - 2 * gap >= mainHeight;
  if (!enoughWidth || (mainFits && area.width - 3 * gap < mainWidth + mediaMinimum)) {
    // Stagger title bars when the requested main size and media cannot share one display side by side.
    const offset = Math.round(36 * s);
    const main = centered(area, mainWidth, mainHeight, gap);
    const media = centered(area, mediaWidth, mediaHeight, gap);
    if (!mainFits) {
      main.width = Math.min(main.width, Math.max(Math.ceil(360 * s), area.width - 2 * gap - offset));
      main.height = Math.min(main.height, Math.max(Math.ceil(380 * s), area.height - 2 * gap - offset));
    }
    media.width = Math.min(media.width, Math.max(Math.ceil(340 * s), area.width - 2 * gap - offset));
    media.height = Math.min(media.height, Math.max(Math.ceil(360 * s), area.height - 2 * gap - offset));
    return {
      main: { ...main, x: area.x + gap, y: area.y + gap },
      media: { ...media, x: area.x + area.width - gap - media.width, y: area.y + area.height - gap - media.height },
    };
  }
  const bounds = centered(area, mainWidth + mediaWidth + gap, mainHeight, gap);
  const available = bounds.width - gap;
  const left = available >= mainWidth + mediaMinimum ? mainWidth : Math.min(available - mediaMinimum,
    Math.max(Math.ceil(360 * s), Math.round(available * mainWidth / (mainWidth + mediaWidth))));
  const mediaTop = Math.round(bounds.y + (bounds.height - Math.min(mediaHeight, bounds.height)) / 2);
  return {
    main: { ...bounds, width: left },
    media: { x: bounds.x + left + gap, y: mediaTop, width: available - left, height: Math.min(mediaHeight, bounds.height) },
  };
}

export function reachable(rect: Rect, displays: ScreenArea[]) {
  return displays.some(({work}) => rect.x + rect.width > work.x + 50 && rect.x < work.x + work.width - 50
    && rect.y >= work.y - 8 && rect.y < work.y + work.height - 40);
}
