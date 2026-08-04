const INPUT_SAMPLE_RATE = 16_000;
const OUTPUT_SAMPLE_RATE = 24_000;
const CAPTURE_PROCESSOR = 'voice-agent-pcm-capture';
const CAPTURE_WORKLET_URL = '/audio-capture.worklet.js';

function pcm16Bytes(samples) {
  const bytes = new Uint8Array(samples.length * 2);
  const view = new DataView(bytes.buffer);
  for (let index = 0; index < samples.length; index += 1) {
    const sample = Math.max(-1, Math.min(1, samples[index]));
    const value = sample < 0 ? Math.round(sample * 32_768) : Math.round(sample * 32_767);
    view.setInt16(index * 2, value, true);
  }
  return bytes;
}

export function createPcm16Resampler(sourceRate, targetRate = INPUT_SAMPLE_RATE) {
  if (!Number.isFinite(sourceRate) || sourceRate <= 0 || !Number.isFinite(targetRate) || targetRate <= 0) {
    throw new Error('audio sample rates must be positive');
  }
  const step = sourceRate / targetRate;
  let pending = new Float32Array(0);
  let cursor = 0;

  return {
    encode(input) {
      if (!(input instanceof Float32Array) || input.length === 0) return new Uint8Array(0);
      const samples = new Float32Array(pending.length + input.length);
      samples.set(pending);
      samples.set(input, pending.length);
      const output = [];

      while (cursor < samples.length) {
        const left = Math.floor(cursor);
        const fraction = cursor - left;
        if (fraction > 0 && left + 1 >= samples.length) break;
        const right = Math.min(left + 1, samples.length - 1);
        output.push(samples[left] + ((samples[right] - samples[left]) * fraction));
        cursor += step;
      }

      const consumed = Math.min(Math.floor(cursor), samples.length);
      pending = samples.slice(consumed);
      cursor -= consumed;
      return pcm16Bytes(output);
    },
  };
}

export function pcm16BytesToBase64(bytes) {
  if (!(bytes instanceof Uint8Array)) throw new Error('PCM bytes are required');
  let binary = '';
  for (let offset = 0; offset < bytes.length; offset += 8_192) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 8_192));
  }
  return btoa(binary);
}

export function base64Pcm16ToFloat32(value) {
  if (typeof value !== 'string' || value.length === 0) throw new Error('PCM base64 is required');
  const binary = atob(value);
  if (binary.length === 0 || binary.length % 2 !== 0) throw new Error('invalid PCM16 audio');
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  const view = new DataView(bytes.buffer);
  const samples = new Float32Array(bytes.length / 2);
  for (let index = 0; index < samples.length; index += 1) {
    samples[index] = view.getInt16(index * 2, true) / 32_768;
  }
  return samples;
}

function defaultInputDependencies() {
  return {
    createAudioWorkletNode: (context) => new AudioWorkletNode(context, CAPTURE_PROCESSOR),
  };
}

export async function createPcmInput({
  audioContext,
  stream,
  onChunk,
  workletUrl = CAPTURE_WORKLET_URL,
  deps = {},
}) {
  if (!audioContext?.audioWorklet || typeof onChunk !== 'function') throw new Error('audio capture unavailable');
  const dependencies = { ...defaultInputDependencies(), ...deps };
  await audioContext.audioWorklet.addModule(workletUrl);
  const source = audioContext.createMediaStreamSource(stream);
  const worklet = dependencies.createAudioWorkletNode(audioContext);
  const silent = audioContext.createGain();
  const resampler = createPcm16Resampler(audioContext.sampleRate, INPUT_SAMPLE_RATE);
  silent.gain.value = 0;
  source.connect(worklet);
  worklet.connect(silent);
  silent.connect(audioContext.destination);
  worklet.port.onmessage = ({ data }) => {
    const samples = data instanceof Float32Array ? data : new Float32Array(data);
    const bytes = resampler.encode(samples);
    if (bytes.length) onChunk(pcm16BytesToBase64(bytes));
  };
  let stopped = false;
  return {
    stop() {
      if (stopped) return;
      stopped = true;
      worklet.port.onmessage = null;
      source.disconnect();
      worklet.disconnect();
      silent.disconnect();
    },
  };
}

function silentOutput() {
  return { enqueue: () => false, clear: () => {}, stop: () => {} };
}

export function createPcmOutput({ audioContext, onStream = () => {} }) {
  if (!audioContext?.createBufferSource || !audioContext?.createBuffer) return silentOutput();
  const monitor = audioContext.createMediaStreamDestination?.();
  if (monitor?.stream) onStream(monitor.stream);
  const scheduled = new Set();
  let playbackCursor = 0;
  let stopped = false;

  function clear() {
    for (const source of scheduled) {
      try { source.stop(); } catch { /* The source may already have ended. */ }
      source.disconnect?.();
    }
    scheduled.clear();
    playbackCursor = audioContext.currentTime;
  }

  return {
    enqueue(base64) {
      if (stopped) return false;
      const samples = base64Pcm16ToFloat32(base64);
      const buffer = audioContext.createBuffer(1, samples.length, OUTPUT_SAMPLE_RATE);
      buffer.copyToChannel(samples, 0);
      const source = audioContext.createBufferSource();
      source.buffer = buffer;
      source.connect(audioContext.destination);
      if (monitor) source.connect(monitor);
      const startsAt = Math.max(playbackCursor, audioContext.currentTime + 0.02);
      playbackCursor = startsAt + buffer.duration;
      scheduled.add(source);
      source.onended = () => {
        scheduled.delete(source);
        source.disconnect?.();
      };
      source.start(startsAt);
      return true;
    },
    clear,
    stop() {
      if (stopped) return;
      stopped = true;
      clear();
      monitor?.disconnect?.();
      monitor?.stream?.getTracks?.().forEach((track) => track.stop());
    },
  };
}
