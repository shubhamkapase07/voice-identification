/*
 * Microphone recorder that produces 16 kHz mono 16-bit WAV entirely in the
 * browser. Going through the Web Audio API rather than MediaRecorder means the
 * server never has to decode webm/opus, so ffmpeg is not a dependency.
 */
const TARGET_RATE = 16000;

export class Recorder {
  constructor({ onLevel } = {}) {
    this.onLevel = onLevel || (() => {});
    this.chunks = [];
    this.recording = false;
    this.ctx = null;
    this.stream = null;
    this.node = null;
    this.source = null;
  }

  async start() {
    if (this.recording) return;
    this.chunks = [];

    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        // Leave gain to the OS: AGC pumping mid-utterance distorts the voice
        // signature we are trying to measure.
        autoGainControl: false,
      },
    });

    // Ask the browser to resample to 16 kHz for us; its resampler is better
    // than anything reasonable to hand-write here.
    try {
      this.ctx = new AudioContext({ sampleRate: TARGET_RATE });
    } catch (e) {
      this.ctx = new AudioContext();
    }
    if (this.ctx.state === 'suspended') await this.ctx.resume();

    this.source = this.ctx.createMediaStreamSource(this.stream);
    this.recording = true;

    const handleFrame = (frame) => {
      if (!this.recording) return;
      this.chunks.push(frame);
      let peak = 0;
      for (let i = 0; i < frame.length; i++) {
        const v = Math.abs(frame[i]);
        if (v > peak) peak = v;
      }
      this.onLevel(peak);
    };

    try {
      await this.ctx.audioWorklet.addModule('/js/pcm-worklet.js');
      this.node = new AudioWorkletNode(this.ctx, 'pcm-collector', {
        numberOfInputs: 1,
        numberOfOutputs: 1,
        outputChannelCount: [1],
      });
      this.node.port.onmessage = (e) => handleFrame(e.data);
      this.source.connect(this.node);
      // Worklets only pull input while connected downstream; a muted gain node
      // keeps it running without echoing the mic to the speakers.
      const sink = this.ctx.createGain();
      sink.gain.value = 0;
      this.node.connect(sink).connect(this.ctx.destination);
    } catch (e) {
      // Older Safari: fall back to the deprecated ScriptProcessor.
      this.node = this.ctx.createScriptProcessor(4096, 1, 1);
      this.node.onaudioprocess = (ev) =>
        handleFrame(new Float32Array(ev.inputBuffer.getChannelData(0)));
      this.source.connect(this.node);
      this.node.connect(this.ctx.destination);
    }
  }

  /** Stops capture and returns the recording as a WAV Blob. */
  async stop() {
    if (!this.recording) return null;
    this.recording = false;

    const rate = this.ctx ? this.ctx.sampleRate : TARGET_RATE;
    try {
      if (this.node) this.node.disconnect();
      if (this.source) this.source.disconnect();
    } catch (e) { /* already torn down */ }
    if (this.stream) this.stream.getTracks().forEach((t) => t.stop());
    if (this.ctx) await this.ctx.close();
    this.ctx = this.node = this.source = this.stream = null;
    this.onLevel(0);

    let pcm = flatten(this.chunks);
    this.chunks = [];
    if (!pcm.length) return null;
    if (Math.abs(rate - TARGET_RATE) > 1) pcm = downsample(pcm, rate, TARGET_RATE);
    return encodeWav(pcm, TARGET_RATE);
  }

  get seconds() {
    const rate = this.ctx ? this.ctx.sampleRate : TARGET_RATE;
    return this.chunks.reduce((n, c) => n + c.length, 0) / rate;
  }
}

function flatten(chunks) {
  const total = chunks.reduce((n, c) => n + c.length, 0);
  const out = new Float32Array(total);
  let off = 0;
  for (const c of chunks) { out.set(c, off); off += c.length; }
  return out;
}

/** Box-filter decimation: averaging across the window low-passes as it goes,
 *  which avoids the aliasing that naive sample-dropping would introduce. */
function downsample(input, fromRate, toRate) {
  if (toRate >= fromRate) return input;
  const ratio = fromRate / toRate;
  const outLen = Math.floor(input.length / ratio);
  const out = new Float32Array(outLen);
  for (let i = 0; i < outLen; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(Math.floor((i + 1) * ratio), input.length);
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    out[i] = end > start ? sum / (end - start) : 0;
  }
  return out;
}

function encodeWav(samples, rate) {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const str = (off, s) => { for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i)); };

  str(0, 'RIFF');
  view.setUint32(4, 36 + samples.length * 2, true);
  str(8, 'WAVE');
  str(12, 'fmt ');
  view.setUint32(16, 16, true);      // PCM chunk size
  view.setUint16(20, 1, true);       // format: PCM
  view.setUint16(22, 1, true);       // mono
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true);       // block align
  view.setUint16(34, 16, true);      // bits per sample
  str(36, 'data');
  view.setUint32(40, samples.length * 2, true);

  let off = 44;
  for (let i = 0; i < samples.length; i++, off += 2) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(off, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([view], { type: 'audio/wav' });
}
