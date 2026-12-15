// Plays the clock's own pictures.
// A sheet is a strip of 240 x 240 pictures, ten a row, drawn by TokenTV's own renderer from sample data
// (tools/render_frames.py). Nothing here invents a frame: the page shows what the clock shows.

export const SIZE = 240;
const COLS = 10;
const KEEP = 3; // sheets kept ready at once: each is 2400 x 1440 when decoded
const sheets = new Map();
const tvs = new Set();
const reduce = matchMedia('(prefers-reduced-motion: reduce)');

// A picture is handed over already decoded, off the main thread, so the first draw of a sheet does not hold up a frame.
async function load(url) {
  if ('createImageBitmap' in window) {
    try {
      const response = await fetch(url);
      if (response.ok) return await createImageBitmap(await response.blob());
    } catch { /* no fetch here, or a format this browser will not make a bitmap of: the plain way below */ }
  }
  const img = new Image();
  img.src = url;
  await img.decode(); // rejects when the picture is missing or broken
  return img;
}

function sheet(url) {
  let hit = sheets.get(url);
  if (hit) sheets.delete(url);
  else {
    hit = load(url);
    hit.catch(() => sheets.delete(url)); // a failed load may be tried again
  }
  sheets.set(url, hit);
  while (sheets.size > KEEP) sheets.delete(sheets.keys().next().value);
  return hit;
}

export const still = () => reduce.matches;

// One switch for everything that moves on the page.
export const motion = Object.assign(new EventTarget(), {
  paused: false,
  set(paused) {
    this.paused = paused;
    document.documentElement.classList.toggle('is-paused', paused);
    tvs.forEach((tv) => tv.run());
    this.dispatchEvent(new Event('change'));
  },
});

document.addEventListener('visibilitychange', () => tvs.forEach((tv) => tv.run()));
reduce.addEventListener('change', () => {
  tvs.forEach((tv) => { if (tv.img) { tv.start = tv.poster; tv.count = 0; tv.draw(); } tv.run(); });
  motion.dispatchEvent(new Event('change'));
});

export class TV extends EventTarget {
  // scale: whole-number oversampling, so a tilted or shrunk screen is drawn big and smoothed down by the browser.
  // watch: the element whose being in view decides whether this screen runs (the canvas itself may still be hidden).
  constructor(canvas, { base = 'assets/tv/', scale = 1, poster = 34, watch = canvas } = {}) {
    super();
    Object.assign(this, { canvas, base, poster, name: null, img: null, one: null, frames: 60, ms: 70, start: 0, count: 0, loops: 0, seen: false, asleep: false, raf: 0, last: 0, want: null });
    this.ctx = canvas.getContext('2d', { alpha: false });
    this.resize(scale);
    this.tick = this.tick.bind(this);
    tvs.add(this);
    new IntersectionObserver(([entry]) => {
      this.seen = entry.isIntersecting;
      if (this.seen) this.wake(); else { this.rest(); this.dispatchEvent(new Event('unseen')); }
    }, { rootMargin: '160px' }).observe(watch);
  }

  get frame() { return (this.start + this.count) % this.frames; }

  resize(scale) {
    if (scale === this.scale) return;
    this.scale = scale;
    this.canvas.width = this.canvas.height = SIZE * scale;
    this.ctx.imageSmoothingEnabled = false;
    this.draw();
  }

  preload(name) { return sheet(`${this.base}${name}.webp`).catch(() => null); }

  // An animated scene. `from` is the frame to start on: a full loop later the 'loop' event fires on that same frame.
  async show(name, { frames = 60, ms = 70, from = 0 } = {}) {
    this.want = name;
    let img;
    try { img = await sheet(`${this.base}${name}.webp`); } catch { return false; }
    if (this.want !== name) return false; // a later call won
    Object.assign(this, { name, img, one: null, frames, ms, start: still() ? this.poster % frames : from % frames, count: 0, loops: 0, asleep: false });
    this.draw();
    this.dispatchEvent(new CustomEvent('scene', { detail: { name } }));
    if (!this.seen) this.rest();
    this.run();
    return true;
  }

  // One still picture of 240 x 240.
  async picture(url) {
    this.want = url;
    let img;
    try { img = await load(url); } catch { return false; }
    if (this.want !== url) return false;
    Object.assign(this, { name: null, img: null, one: img, asleep: false });
    this.run();
    this.draw();
    this.dispatchEvent(new CustomEvent('scene', { detail: { name: url } }));
    return true;
  }

  draw() {
    const side = SIZE * this.scale;
    if (this.one) this.ctx.drawImage(this.one, 0, 0, SIZE, SIZE, 0, 0, side, side);
    else if (this.img) {
      const f = this.frame;
      this.ctx.drawImage(this.img, (f % COLS) * SIZE, Math.floor(f / COLS) * SIZE, SIZE, SIZE, 0, 0, side, side);
    } else return;
    this.dispatchEvent(new Event('frame'));
  }

  // Out of view: stop, and let go of the decoded sheet. The canvas keeps its last picture.
  rest() {
    cancelAnimationFrame(this.raf);
    this.raf = 0;
    if (this.img) { this.img = null; this.asleep = true; }
  }

  // Stop for good on the picture now showing (used after one full loop, which ends on the frame it began with).
  halt() {
    cancelAnimationFrame(this.raf);
    if (this.img) { // keep that one picture, so the canvas can be redrawn at another size
      const f = this.frame, last = Object.assign(document.createElement('canvas'), { width: SIZE, height: SIZE });
      last.getContext('2d').drawImage(this.img, (f % COLS) * SIZE, Math.floor(f / COLS) * SIZE, SIZE, SIZE, 0, 0, SIZE, SIZE);
      this.one = last;
    }
    Object.assign(this, { raf: 0, img: null, name: null, want: null, asleep: false });
  }

  wake() {
    this.dispatchEvent(new Event('seen'));
    if (!this.asleep || !this.name) return this.run();
    const name = this.name;
    sheet(`${this.base}${name}.webp`).then((img) => {
      if (this.name !== name || this.img) return;
      this.img = img;
      this.asleep = false;
      this.draw();
      this.run();
    }, () => {});
  }

  run() {
    cancelAnimationFrame(this.raf);
    this.raf = 0;
    if (!this.img || !this.seen || document.hidden || still() || motion.paused) return;
    this.last = performance.now();
    this.raf = requestAnimationFrame(this.tick);
  }

  tick(now) {
    this.raf = requestAnimationFrame(this.tick);
    const due = Math.floor((now - this.last) / this.ms);
    if (due < 1) return;
    this.last += due * this.ms;
    const before = Math.floor(this.count / this.frames);
    this.count += Math.min(due, 3);
    const looped = Math.floor(this.count / this.frames) > before;
    if (looped) this.count -= this.count % this.frames; // land on the starting frame
    this.draw();
    if (looped) {
      this.loops += 1;
      this.dispatchEvent(new CustomEvent('loop', { detail: { name: this.name, loops: this.loops } }));
    }
  }

  // The colour the screen throws on the desk: the mean of its lit pixels, read from an 8 x 8 copy.
  glow() {
    this.probe ??= Object.assign(document.createElement('canvas'), { width: 8, height: 8 }).getContext('2d', { willReadFrequently: true });
    this.probe.drawImage(this.canvas, 0, 0, SIZE * this.scale, 150 * this.scale, 0, 0, 8, 8); // the scene, not the readout under it
    const data = this.probe.getImageData(0, 0, 8, 8).data;
    let r = 0, g = 0, b = 0, n = 0;
    for (let i = 0; i < data.length; i += 4) {
      if (Math.max(data[i], data[i + 1], data[i + 2]) < 40) continue;
      r += data[i]; g += data[i + 1]; b += data[i + 2]; n += 1;
    }
    return n ? [r / n, g / n, b / n, n / 64] : [0, 0, 0, 0];
  }
}

// Plays a list of beats in order, one loop each, waiting on a beat for as long as held() says so.
// A beat is { scene } plus whatever the page shows with it.
// The page hears of a beat only once its pictures are really on the screen.
export function direct(tv, beats, onbeat, held = () => false) {
  let at = -1;
  const go = (index, { from = 0 } = {}) => {
    const next = ((index % beats.length) + beats.length) % beats.length, beat = beats[next];
    return tv.show(beat.scene, { from }).then((ok) => {
      if (!ok) return false;
      at = next;
      onbeat?.(beat, at);
      tv.preload(beats[(at + 1) % beats.length].scene);
      return true;
    });
  };
  tv.addEventListener('loop', (event) => {
    const beat = beats[at];
    if (beat && event.detail.name === beat.scene && !held()) go(at + 1); // held: the same scene goes round again. With motion off nothing loops: a still stays until someone picks another
  });
  return { go, next: () => go(at + 1), get at() { return at; } };
}
