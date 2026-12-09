class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.remaining = this.ratio;
    this.sum = 0;
    this.frame = new ArrayBuffer(1280);
    this.view = new DataView(this.frame);
    this.offset = 0;
    this.finished = false;
    this.port.onmessage = () => {
      this.finished = true;
      if (this.offset) {
        const last = this.frame.slice(0, this.offset);
        this.port.postMessage(last, [last]);
      }
      this.port.postMessage('flushed');
    };
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (this.finished || !channel) return true;
    for (const sample of channel) {
      let duration = 1;
      // Carry fractional input samples between output samples and render blocks.
      while (duration > 1e-8) {
        const weight = Math.min(duration, this.remaining);
        this.sum += sample * weight;
        duration -= weight;
        this.remaining -= weight;
        if (this.remaining > 1e-8) continue;
        const value = Math.max(-1, Math.min(1, this.sum / this.ratio));
        this.view.setInt16(this.offset, value * (value < 0 ? 32768 : 32767), true);
        this.offset += 2;
        this.remaining = this.ratio;
        this.sum = 0;
        if (this.offset === this.frame.byteLength) {
          this.port.postMessage(this.frame, [this.frame]);
          this.frame = new ArrayBuffer(1280);
          this.view = new DataView(this.frame);
          this.offset = 0;
        }
      }
    }
    return true;
  }
}

registerProcessor('pcm-capture', PcmCapture);
