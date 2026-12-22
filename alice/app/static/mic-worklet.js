/* The microphone's sound as 16-bit PCM pieces, taken on the browser's audio thread: a page that is busy drawing loses
   none of it. The context has the sample rate that is wanted, so the browser does the resampling. Each piece comes with
   its loudest sample, for the level the page shows. The same shape as the recorder in Google's Live API web console. */
const PIECE = 1024;  // 64 ms at 16 kHz

class MicPieces extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buf = new Int16Array(PIECE);
    this.n = 0;
    this.top = 0;
    this.port.onmessage = () => { this.pass(); this.port.postMessage({ end: true }); };  // the last, shorter piece
  }

  pass() {
    if (!this.n) return;
    const pcm = this.buf.slice(0, this.n).buffer;
    this.port.postMessage({ pcm, loudest: this.top }, [pcm]);
    this.n = this.top = 0;
  }

  process(inputs) {
    const mono = inputs[0] && inputs[0][0];
    for (let i = 0; mono && i < mono.length; i++) {
      const v = Math.max(-1, Math.min(1, mono[i]));
      this.top = Math.max(this.top, Math.abs(v));
      this.buf[this.n++] = v * 32767;
      if (this.n === PIECE) this.pass();
    }
    return true;
  }
}
registerProcessor("mic-pieces", MicPieces);
