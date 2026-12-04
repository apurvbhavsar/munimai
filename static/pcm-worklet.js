// mic capture @16k, adds fake shop noise when toggle is on
// sends 40ms int16 frames + rms (rms is before noise, used for latency calc)
class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buf = new Float32Array(640);
    this.n = 0;
    this.noise = 0;          // 0..1 noise level
    this.t = 0;
    this.b = [0, 0, 0, 0, 0, 0, 0];
    this.port.onmessage = (e) => { if (e.data && 'noise' in e.data) this.noise = e.data.noise; };
  }
  pink() { // pink noise (paul kellet method)
    const w = Math.random() * 2 - 1, b = this.b;
    b[0] = 0.99886 * b[0] + w * 0.0555179; b[1] = 0.99332 * b[1] + w * 0.0750759;
    b[2] = 0.969 * b[2] + w * 0.153852;    b[3] = 0.8665 * b[3] + w * 0.3104856;
    b[4] = 0.55 * b[4] + w * 0.5329522;    b[5] = -0.7616 * b[5] - w * 0.016898;
    const out = b[0] + b[1] + b[2] + b[3] + b[4] + b[5] + b[6] + w * 0.5362; b[6] = w * 0.115926;
    return out * 0.11;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    let sum = 0;
    for (let i = 0; i < ch.length; i++) {
      const s = ch[i];
      sum += s * s;
      let v = s;
      if (this.noise > 0) {
        this.t++;
        // noise + crowd swell + random utensil clatter
        const swell = 0.6 + 0.4 * Math.sin(this.t / 9000);
        let clatter = 0;
        if (Math.random() < 0.00004) this.clat = 900;
        if (this.clat > 0) { clatter = (Math.random() * 2 - 1) * 0.35 * (this.clat / 900); this.clat--; }
        v = s + this.noise * (this.pink() * 2.2 * swell + clatter);
      }
      this.buf[this.n++] = v;
      if (this.n === this.buf.length) {
        const pcm = new Int16Array(this.buf.length);
        for (let j = 0; j < this.buf.length; j++) {
          const x = Math.max(-1, Math.min(1, this.buf[j]));
          pcm[j] = x < 0 ? x * 0x8000 : x * 0x7fff;
        }
        this.port.postMessage({ pcm: pcm.buffer }, [pcm.buffer]);
        this.n = 0;
      }
    }
    this.port.postMessage({ rms: Math.sqrt(sum / ch.length) });
    return true;
  }
}
registerProcessor('pcm-capture', PcmCapture);
