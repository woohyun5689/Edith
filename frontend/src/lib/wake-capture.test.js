import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { describe, expect, it } from 'vitest';

const sampleRate = 16000;
const source = readFileSync(new URL('../../public/audio/wake-capture.js', import.meta.url), 'utf8');

function openCapture(waitingForName = false) {
  const messages = [];
  let processor;
  runInNewContext(source, {
    sampleRate,
    AudioWorkletProcessor: class {
      port = { postMessage: message => messages.push(message) };
    },
    registerProcessor: (_name, Capture) => { processor = new Capture({ processorOptions: { waitingForName } }); },
  });
  return {
    feed(milliseconds, volume = 0) {
      const samples = new Float32Array(milliseconds * sampleRate / 1000).fill(volume);
      for (let offset = 0; offset < samples.length; offset += 128) {
        processor.process([[samples.subarray(offset, offset + 128)]]);
      }
    },
    clips: () => messages.filter(message => message.type === 'clip'),
    starts: () => messages.filter(message => message.type === 'start'),
    heartbeats: () => messages.filter(message => message.type === 'heartbeat'),
    arm: () => processor.port.onmessage({data: {waitingForName: false}}),
  };
}

describe('hands-free speech capture', () => {
  it('finishes a quiet standalone name quickly but allows a pause inside the follow-up', () => {
    const capture = openCapture(true);
    capture.feed(1000, 0.0003);
    capture.feed(260, 0.003);
    capture.feed(800);
    expect(capture.clips()).toHaveLength(0);
    capture.feed(20);
    expect(capture.clips()).toHaveLength(1);
    capture.arm();
    capture.feed(320, 0.1);
    capture.feed(900);
    expect(capture.clips()).toHaveLength(1);
    capture.feed(480, 0.1);
    capture.feed(1500);
    expect(capture.clips()).toHaveLength(2);
  });

  it('preserves a quiet trailing syllable even if most of the name fell below the gate', () => {
    const capture = openCapture(true);
    capture.feed(1000, 0.0002);
    capture.feed(80, 0.0012);
    capture.feed(1140, 0.0001);
    capture.feed(280, 0.0026);
    capture.feed(1300);
    expect(capture.clips()).toHaveLength(1);
    expect(capture.clips()[0].samples).toContain(85);
  });

  it('keeps a name and question together with a brief pause', () => {
    const capture = openCapture(true);
    capture.feed(600);
    capture.feed(400, 0.03);
    capture.feed(640);
    capture.feed(700, 0.02);
    capture.feed(800);
    expect(capture.clips()).toHaveLength(0);
    capture.feed(600);
    expect(capture.clips()).toHaveLength(1);
  });

  it('distinguishes a live but silent microphone from a stalled input stream', () => {
    const capture = openCapture();
    capture.feed(1000);
    capture.feed(1000, 0.0003);
    expect(capture.heartbeats().map(m => m.signal)).toEqual([false, true]);
    expect(capture.clips()).toHaveLength(0);
  });

  it('picks up a quiet name over a low noise floor', () => {
    const capture = openCapture();
    capture.feed(800, 0.0004);
    capture.feed(220, 0.003);
    capture.feed(160, 0.0004);
    capture.feed(180, 0.002);
    capture.feed(1200, 0.0004);
    expect(capture.starts()).toHaveLength(1);
    expect(capture.clips()).toHaveLength(1);
    expect(capture.clips()[0].samples).toContain(98);
  });

  it('does not trigger on background hiss or a single tap', () => {
    const capture = openCapture();
    capture.feed(900, 0.001);
    capture.feed(40, 0.09);
    capture.feed(1800, 0.001);
    expect(capture.starts()).toHaveLength(0);
    expect(capture.clips()).toHaveLength(0);
  });

  it('recovers from continuous noise instead of waiting for the 20 second limit', () => {
    const capture = openCapture();
    capture.feed(3500, 0.012);
    const before = capture.clips().length;
    capture.feed(380, 0.06);
    capture.feed(1600, 0.012);
    expect(capture.clips()).toHaveLength(before + 1);
    expect(capture.clips()[before].samples.length).toBeLessThan(3 * sampleRate);
  });

  it('detects a name over room noise with dropouts and isolated keyboard taps', () => {
    const capture = openCapture(true);
    function room(seconds) {
      for (let i = 0; i < seconds * 5; i++) {
        capture.feed(20, 0);     // noise suppression briefly cuts out
        capture.feed(80, 0.004);
        capture.feed(20, 0.03);  // tap
        capture.feed(80, 0.007);
      }
    }
    room(5);
    const before = capture.clips().length;
    capture.feed(420, 0.036);
    room(2);
    const after = capture.clips().slice(before);
    expect(after).toHaveLength(1);
    expect(after[0].samples.length).toBeLessThan(2 * sampleRate);
    expect(after[0].samples).toContain(1180);
    expect(capture.starts().length).toBe(capture.clips().length);
  });

  it('keeps both parts of a question together across a short pause', () => {
    const capture = openCapture();
    capture.feed(300);
    capture.feed(400, 0.05);
    capture.feed(900);
    expect(capture.clips()).toHaveLength(0);

    capture.feed(360, 0.1);
    capture.feed(1500);
    const clips = capture.clips();
    expect(clips).toHaveLength(1);
    expect(clips[0].samples).toContain(1638);
    expect(clips[0].samples).toContain(3277);
  });

  it('returns to standby when noise suppression repeatedly opens and closes', () => {
    const capture = openCapture(true);
    function noise(seconds) {
      for (let i = 0; i < seconds * 4; i++) {
        capture.feed(100, 0);
        capture.feed(60, 0.0015);
        capture.feed(80, 0.004);
        capture.feed(10, 0.007);
      }
    }
    noise(8);
    expect(capture.starts().length).toBeGreaterThan(0);
    expect(capture.starts().length).toBe(capture.clips().length);
    const before = capture.clips().length;
    capture.feed(400, 0.045);
    noise(3);
    expect(capture.clips()).toHaveLength(before + 1);
    const last = capture.clips().at(-1).samples;
    expect(last).toContain(1475);
    expect(last.length).toBeLessThan(2 * sampleRate);
  });

  it('still sends a standalone wake word and a later question as separate clips', () => {
    const capture = openCapture();
    capture.feed(300);
    capture.feed(400, 0.05);
    capture.feed(1600);
    expect(capture.clips()).toHaveLength(1);

    capture.feed(720, 0.1);
    capture.feed(1600);
    expect(capture.clips()).toHaveLength(2);
  });
});
