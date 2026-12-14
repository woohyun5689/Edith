export type PalmState = 'waiting' | 'holding' | 'release' | 'trigger';

// Measure time on distinct camera frames. A stalled camera or a single missed
// detection must not turn a held palm into a second microphone request.
export class PalmHold {
  private heldSince: number | null = null;
  private releasedSince: number | null = null;
  private lastFrame = -Infinity;
  private latched = false;

  observe(open: boolean, now: number, canStart: boolean): PalmState {
    if (now - this.lastFrame > 500) {
      this.heldSince = this.releasedSince = null;
    }
    this.lastFrame = now;
    if (!open) {
      this.heldSince = null;
      this.releasedSince ??= now;
      if (now - this.releasedSince >= 400) this.latched = false;
      return this.latched ? 'release' : 'waiting';
    }

    this.releasedSince = null;
    if (!canStart) this.latched = true;
    if (this.latched) return 'release';
    this.heldSince ??= now;
    if (now - this.heldSince < 700) return 'holding';
    this.latched = true;
    return 'trigger';
  }
}
