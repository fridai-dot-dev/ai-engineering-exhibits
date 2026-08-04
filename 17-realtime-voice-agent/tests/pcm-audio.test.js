import { describe, expect, it, vi } from 'vitest';
import {
  base64Pcm16ToFloat32,
  createPcm16Resampler,
  createPcmInput,
  createPcmOutput,
  pcm16BytesToBase64,
} from '../gemini/pcm-audio.js';

function int16Values(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return Array.from({ length: bytes.byteLength / 2 }, (_, index) => view.getInt16(index * 2, true));
}

describe('Gemini PCM audio bridge', () => {
  it('resamples across arbitrary worklet boundaries and clips PCM16 samples', () => {
    const source = new Float32Array(480).fill(0.5);
    const resampler = createPcm16Resampler(48_000, 16_000);
    const first = resampler.encode(source.subarray(0, 127));
    const second = resampler.encode(source.subarray(127));
    const combined = new Uint8Array(first.length + second.length);
    combined.set(first);
    combined.set(second, first.length);

    expect(combined).toHaveLength(160 * 2);
    expect(int16Values(combined).every((value) => value === 16_384)).toBe(true);

    const identity = createPcm16Resampler(16_000, 16_000);
    expect(int16Values(identity.encode(Float32Array.from([-2, -1, 0, 1, 2]))))
      .toEqual([-32_768, -32_768, 0, 32_767, 32_767]);
  });

  it('round-trips little-endian PCM16 through the Live base64 representation', () => {
    const bytes = new Uint8Array([0x00, 0x80, 0x00, 0x00, 0xff, 0x7f]);
    const decoded = base64Pcm16ToFloat32(pcm16BytesToBase64(bytes));

    expect(decoded).toHaveLength(3);
    expect(decoded[0]).toBe(-1);
    expect(decoded[1]).toBe(0);
    expect(decoded[2]).toBeCloseTo(32_767 / 32_768, 6);
  });

  it('loads the capture worklet, emits 16 kHz chunks, and releases its nodes', async () => {
    const port = {};
    const worklet = { port, connect: vi.fn(), disconnect: vi.fn() };
    const source = { connect: vi.fn(), disconnect: vi.fn() };
    const gain = { gain: { value: 1 }, connect: vi.fn(), disconnect: vi.fn() };
    const context = {
      sampleRate: 48_000,
      destination: {},
      audioWorklet: { addModule: vi.fn(async () => {}) },
      createMediaStreamSource: vi.fn(() => source),
      createGain: vi.fn(() => gain),
    };
    const chunks = [];
    const capture = await createPcmInput({
      audioContext: context,
      stream: { getTracks: () => [] },
      onChunk: (chunk) => chunks.push(chunk),
      deps: { createAudioWorkletNode: vi.fn(() => worklet) },
    });

    port.onmessage({ data: new Float32Array(480).fill(0.25).buffer });
    expect(context.audioWorklet.addModule).toHaveBeenCalledWith('/audio-capture.worklet.js');
    expect(base64Pcm16ToFloat32(chunks[0])).toHaveLength(160);
    expect(gain.gain.value).toBe(0);

    capture.stop();
    expect(source.disconnect).toHaveBeenCalledOnce();
    expect(worklet.disconnect).toHaveBeenCalledOnce();
    expect(gain.disconnect).toHaveBeenCalledOnce();
  });

  it('schedules 24 kHz output in order, mirrors it to a meter stream, and clears interruption audio', () => {
    const starts = [];
    const sources = [];
    const monitorTrack = { stop: vi.fn() };
    const monitor = { stream: { getTracks: () => [monitorTrack] }, disconnect: vi.fn() };
    const context = {
      currentTime: 1,
      destination: { id: 'speakers' },
      createMediaStreamDestination: vi.fn(() => monitor),
      createBuffer: vi.fn((_channels, length, rate) => ({
        duration: length / rate,
        copyToChannel: vi.fn(),
      })),
      createBufferSource: vi.fn(() => {
        const source = {
          connect: vi.fn(), disconnect: vi.fn(), stop: vi.fn(),
          start: vi.fn((at) => starts.push(at)),
        };
        sources.push(source);
        return source;
      }),
    };
    const stream = vi.fn();
    const output = createPcmOutput({ audioContext: context, onStream: stream });
    const samples = new Int16Array(240);
    const base64 = pcm16BytesToBase64(new Uint8Array(samples.buffer));

    expect(output.enqueue(base64)).toBe(true);
    expect(output.enqueue(base64)).toBe(true);
    expect(starts).toEqual([1.02, 1.03]);
    expect(stream).toHaveBeenCalledWith(monitor.stream);
    expect(sources[0].connect).toHaveBeenCalledWith(context.destination);
    expect(sources[0].connect).toHaveBeenCalledWith(monitor);

    output.clear();
    expect(sources.every((source) => source.stop.mock.calls.length === 1)).toBe(true);
    output.stop();
    expect(monitorTrack.stop).toHaveBeenCalledOnce();
  });
});
