// The printer's screen: a small VNC client that draws on a canvas. Only what
// QEMU needs: no password, raw pixels.

export class Screen {
  constructor(url, changed) {
    this.url = url;
    this.changed = changed;
    this.canvas = document.createElement("canvas");
    this.canvas.width = 480;
    this.canvas.height = 272;
    this.context = this.canvas.getContext("2d");
    this.connect();
  }

  connect() {
    this.data = new Uint8Array(0);
    this.ready = false;
    this.socket = new WebSocket(this.url);
    this.socket.binaryType = "arraybuffer";
    this.socket.onmessage = e => this.receive(new Uint8Array(e.data));
    this.socket.onclose = () => {
      this.ready = false;
      this.clear();
      setTimeout(() => this.connect(), 2000);
    };
    this.steps = this.protocol();
    this.wanted = this.steps.next().value;
  }

  clear() {
    this.context.fillStyle = "#000";
    this.context.fillRect(0, 0, this.canvas.width, this.canvas.height);
    this.changed();
  }

  receive(bytes) {
    const joined = new Uint8Array(this.data.length + bytes.length);
    joined.set(this.data);
    joined.set(bytes, this.data.length);
    this.data = joined;
    while (this.data.length >= this.wanted) {
      const part = this.data.slice(0, this.wanted);
      this.data = this.data.subarray(this.wanted);
      this.wanted = this.steps.next(part).value;
    }
  }

  send(...bytes) {
    this.socket.send(new Uint8Array(bytes));
  }

  // Yields the number of bytes it needs next
  *protocol() {
    const text = yield 12;
    this.socket.send(text); // the same version
    const kinds = yield (yield 1)[0];
    if (!kinds.includes(1)) throw new Error("the screen wants a password");
    this.send(1);
    yield 4;
    this.send(1);
    let head = new DataView((yield 24).buffer);
    this.resize(head.getUint16(0), head.getUint16(2));
    yield head.getUint32(20); // name
    // 32 bit, red first in memory, as ImageData has it
    this.send(0, 0, 0, 0, 32, 24, 0, 1, 0, 255, 0, 255, 0, 255, 0, 8, 16, 0, 0, 0);
    this.send(2, 0, 0, 2, 0, 0, 0, 0, 255, 255, 255, 33); // raw, new size
    this.request(0);
    this.ready = true;
    for (;;) {
      const kind = (yield 1)[0];
      if (kind === 0) {
        const count = new DataView((yield 3).buffer).getUint16(1);
        for (let i = 0; i < count; i++) {
          head = new DataView((yield 12).buffer);
          const [x, y, w, h] = [0, 2, 4, 6].map(o => head.getUint16(o));
          if (head.getInt32(8) === -223) {
            this.resize(w, h);
          } else if (w && h) {
            const pixels = new Uint8ClampedArray((yield w * h * 4).buffer);
            for (let p = 3; p < pixels.length; p += 4) pixels[p] = 255;
            this.context.putImageData(new ImageData(pixels, w, h), x, y);
          }
        }
        this.changed();
        this.request(1);
      } else if (kind === 1) { // colour map, not used
        yield new DataView((yield 5).buffer).getUint16(3) * 6;
      } else if (kind === 3) { // clipboard
        yield new DataView((yield 7).buffer).getUint32(3);
      } // 2: bell
    }
  }

  resize(width, height) {
    if (width === this.canvas.width && height === this.canvas.height) return;
    this.canvas.width = width;
    this.canvas.height = height;
    this.changed(true);
  }

  request(incremental) {
    const { width, height } = this.canvas;
    this.send(3, incremental, 0, 0, 0, 0, width >> 8, width & 255, height >> 8, height & 255);
  }

  touch(down, x, y) {
    if (!this.ready) return;
    x = Math.max(0, Math.min(this.canvas.width - 1, Math.round(x)));
    y = Math.max(0, Math.min(this.canvas.height - 1, Math.round(y)));
    this.send(5, down ? 1 : 0, x >> 8, x & 255, y >> 8, y & 255);
  }
}
