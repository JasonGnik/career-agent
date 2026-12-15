// A 16 kHz AudioContext handles resampling. Transfer 40 ms mono frames.
class Microphone extends AudioWorkletProcessor {
  frame = new Int16Array(640);
  offset = 0;

  process(inputs) {
    const channel = inputs[0][0];
    if (!channel) return true;
    for (const sample of channel) {
      this.frame[this.offset++] = Math.max(-32768, Math.min(32767, sample * 32768));
      if (this.offset === this.frame.length) {
        this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
        this.frame = new Int16Array(640);
        this.offset = 0;
      }
    }
    return true;
  }
}
registerProcessor('call-microphone', Microphone);
