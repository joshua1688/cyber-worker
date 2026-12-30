// 录音线程：把声音原样交出来，每攒够一小段（约 1/15 秒）给一次
registerProcessor("mic", class extends AudioWorkletProcessor {
  constructor() {
    super();
    this.parts = [];
    this.n = 0;
    this.port.onmessage = () => { this.over = true; };  // 说完了：这一个不再要
  }
  process([input]) {
    if (this.over) return false;
    const one = input[0];
    if (!one) return true;
    this.parts.push(one.slice());
    this.n += one.length;
    if (this.n >= sampleRate / 15) {
      const all = new Float32Array(this.n);
      let at = 0;
      for (const p of this.parts) { all.set(p, at); at += p.length; }
      this.port.postMessage(all, [all.buffer]);
      this.parts = [];
      this.n = 0;
    }
    return true;
  }
});
