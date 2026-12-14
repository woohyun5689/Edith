// AudioWorklet: keep pre-roll and segment speech on the audio thread, even when the window is unfocused.
const BLOCK_MS = 20;
const END_SILENCE_MS = 1080;
const SHORT_SILENCE_MS = 980;
const NAME_SILENCE_MS = 820;
const MIN_RMS = 0.00075;
const MIN_VOICED_BLOCKS = 3;

class WakeCapture extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.waitingForName = !!options?.processorOptions?.waitingForName;
    this.port.onmessage = ({ data }) => { this.waitingForName = !!data.waitingForName; };
    this.blockSize = Math.round(sampleRate * BLOCK_MS / 1000);
    this.block = new Int16Array(this.blockSize);
    this.offset = 0;
    this.energy = 0;
    this.floor = 0.0005;
    this.noise = new Float32Array(1000 / BLOCK_MS);
    this.room = [0, 0, 0];
    this.recent = [];
    this.maxRms = 0;
    this.blocks = 0;
    this.preRoll = [];
    this.clip = null;
    this.quiet = 0;
    this.voiced = 0;
  }

  finishBlock() {
    const rms = Math.sqrt(this.energy / this.blockSize);
    // Suppressed webcam audio can drop to zero for a few blocks every
    // second. A single minimum would keep the gate open indefinitely.
    this.noise[this.blocks] = rms;
    this.maxRms = Math.max(this.maxRms, rms);
    if (++this.blocks * BLOCK_MS >= 1000) {
      this.noise.sort();
      this.floor = this.noise[Math.floor(this.noise.length * 0.35)];
      // Repeated bursts interleaved with digital silence defeat a low
      // percentile. Learn a louder baseline only if it persists over three
      // consecutive seconds. One quiet second clears it again.
      this.room.shift();
      this.room.push(this.noise[Math.floor(this.noise.length * 0.8)]);
      this.port.postMessage({ type: 'heartbeat', signal: this.maxRms > 0 });
      this.blocks = 0;
      this.maxRms = 0;
    }
    const persistent = this.waitingForName ? Math.min(...this.room) : 0;
    const loud = rms >= Math.max(MIN_RMS, this.floor * 2.4, persistent * 2.1);
    this.recent.push(loud ? 1 : 0);
    if (this.recent.length > 5) this.recent.shift();
    // Isolated impacts should neither start a command nor restart the
    // silence timer. The pre-roll preserves the first consonant.
    const voiced = loud && this.recent.reduce((n, v) => n + v, 0) >= MIN_VOICED_BLOCKS;
    const block = this.block;
    if (!this.clip && !voiced) {
      if (!loud) this.floor = 0.96 * this.floor + 0.04 * rms;
      this.preRoll.push(block);
      if (this.preRoll.length > 20) this.preRoll.shift();
    } else {
      if (!this.clip) {
        this.clip = this.preRoll;
        this.leading = this.clip.length;
        this.preRoll = [];
        this.voiced = MIN_VOICED_BLOCKS - 1;
        this.peak = 0;
        this.quiet = 0;
      }
      this.clip.push(block);
      this.quiet = voiced ? 0 : this.quiet + 1;
      if (voiced) {
        this.voiced++;
        this.peak = Math.max(this.peak, rms);
      }
      if (voiced && this.voiced === MIN_VOICED_BLOCKS) this.port.postMessage({ type: 'start' });
      if (this.clip.length % 5 === 0) this.port.postMessage({ type: 'level', value: Math.min(1, rms * 8) });
      // A short call can end early. Keep the normal pause allowance for
      // complete questions and every clip after the listener is armed.
      const span = (this.clip.length - this.leading - this.quiet) * BLOCK_MS;
      // Very quiet syllables can fall below the gate well before the actual pause.
      const silence = this.peak < 0.0025 ? 1260
        : this.waitingForName && span <= 860 ? NAME_SILENCE_MS
        : this.voiced * BLOCK_MS <= 800 ? SHORT_SILENCE_MS : END_SILENCE_MS;
      if (this.quiet * BLOCK_MS >= silence || this.clip.length >= 1000) {
        const samples = new Int16Array(this.clip.length * this.blockSize);
        this.clip.forEach((part, i) => samples.set(part, i * this.blockSize));
        this.port.postMessage({ type: 'clip', samples }, [samples.buffer]);
        this.port.postMessage({ type: 'end' });
        this.preRoll = this.quiet ? this.clip.slice(-Math.min(20, this.quiet)) : [];
        this.clip = null;
        this.recent.length = 0;
      }
    }
    this.block = new Int16Array(this.blockSize);
    this.offset = 0;
    this.energy = 0;
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (channel) {
      for (const sample of channel) {
        this.block[this.offset++] = Math.max(-32768, Math.min(32767, Math.round(sample * 32768)));
        this.energy += sample * sample;
        if (this.offset === this.blockSize) this.finishBlock();
      }
    }
    return true;
  }
}

registerProcessor('jarvis-wake-capture', WakeCapture);
