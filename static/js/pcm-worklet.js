// Forwards raw mono PCM frames from the audio thread to the main thread.
class PCMCollector extends AudioWorkletProcessor {
  process(inputs) {
    const input = inputs[0];
    if (input && input[0]) {
      // The buffer is reused by the engine, so post a copy.
      this.port.postMessage(new Float32Array(input[0]));
    }
    return true;
  }
}
registerProcessor('pcm-collector', PCMCollector);
