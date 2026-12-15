// The page's one job in script: put the clock's real frames into the screens, and let the visitor steer them.
// Without it every screen still shows a real frame (the posters), every command can be read and every link works;
// the controls that need it (copy, the rows, the faces) are hidden or switched off in the page until it runs.
import { TV, direct, still, motion } from './tv.js';
import { BEATS } from './beats.js';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const status = $('#hero-status');
const say = (text) => { status.textContent = ''; requestAnimationFrame(() => { status.textContent = text; }); };
// Text in which what is typed stands between backticks: those parts are set as code.
const typed = (el, text) => el.replaceChildren(...text.split('`').map((part, i) => (i % 2 ? Object.assign(document.createElement('code'), { textContent: part }) : part)));
const plain = (text) => text.replaceAll('`', '');
// Lines that only hold with the script running (press this, press that) are in the page hidden.
$$('[data-with-script]').forEach((el) => { el.hidden = false; });

// ---------- photographs with a live screen ----------
// The screen's four corners in each photograph, found by tools/prep_still.py; spill is where its light lands on the desk.
const PLATES = {
  wide: { w: 1536, h: 1024, quad: [[845.5, 346.75], [1244.5, 327.75], [1236.92, 690.92], [847.5, 714.08]], spill: [760, 700, 560, 300] },
  tall: { w: 1024, h: 1536, quad: [[370.67, 827.17], [689.42, 817.67], [689.08, 1120.58], [370.42, 1131.5]], spill: [300, 1150, 460, 300] },
  far: { w: 1536, h: 1024, quad: [[705.58, 324.5], [1102.5, 346.33], [1098.08, 727.58], [704.67, 702.25]], spill: [620, 716, 560, 300],
    // a film made from this photograph (Grok image-to-video, tools/prep_film.py): Grok squashed the picture, so its band
    // starts at row 150.85 and is 841.8 rows tall (fitted to the screen's corners, within 4 px)
    film: { src: 'assets/desk/desk-far-film', x: 0, y: 150.85, w: 1536, h: 841.8 } },
};
const kind = (src) => (/desk-tall/.test(src) ? 'tall' : /desk-far/.test(src) ? 'far' : 'wide');

function solve(A, b) { // Gaussian elimination, eight unknowns
  const n = b.length, M = A.map((row, i) => [...row, b[i]]);
  for (let c = 0; c < n; c++) {
    let p = c;
    for (let r = c + 1; r < n; r++) if (Math.abs(M[r][c]) > Math.abs(M[p][c])) p = r;
    [M[c], M[p]] = [M[p], M[c]];
    for (let r = 0; r < n; r++) if (r !== c) { const k = M[r][c] / M[c][c]; for (let j = c; j <= n; j++) M[r][j] -= k * M[c][j]; }
  }
  return M.map((row, i) => row[n] / row[i]);
}
function onto(quad) { // the matrix that lays a 240 x 240 square onto four corners (top left, top right, bottom right, bottom left)
  const src = [[0, 0], [240, 0], [240, 240], [0, 240]], A = [], b = [];
  src.forEach(([x, y], i) => { const [u, v] = quad[i]; A.push([x, y, 1, 0, 0, 0, -u * x, -u * y]); b.push(u); A.push([0, 0, 0, x, y, 1, -v * x, -v * y]); b.push(v); });
  const [a, bb, c, d, e, f, g, h] = solve(A, b);
  return `matrix3d(${a},${d},0,${g},${bb},${e},0,${h},0,0,1,0,${c},${f},0,1)`;
}

// The films' frame budget: while a film plays, animation frames are counted in half-second windows; after a half-second
// grace, three windows in a row under 45 frames a second turn every film off for the visit. (On the test machine, with no
// GPU, the hero drops from 56 to 37 frames a second with the film on, half its frames late but the median still on time —
// so the count, not the median gap.) A window holding a gap over 250 ms is a hidden tab or a stall, and is not counted.
const filmBudget = {
  off: false, films: [], running: false,
  watch(v) {
    if (this.off || this.running) return;
    this.running = true;
    const start = performance.now(); let last = start, from = start + 500, frames = 0, stall = false, slow = 0;
    const tick = (now) => {
      const gap = now - last; last = now;
      const playing = this.films.some((f) => !f.paused);
      if (!playing) { this.running = false; return; }
      if (now > from) { frames++; if (gap > 250) stall = true; }
      if (now - from >= 500) {
        if (!stall) slow = frames * 1000 / (now - from) < 45 ? slow + 1 : 0;
        frames = 0; stall = false; from = now;
        if (slow >= 3) { this.stop(); return; }
      }
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  },
  stop() {
    this.off = true; this.running = false;
    for (const f of this.films) { f.pause(); f.classList.remove('is-on'); f.removeAttribute('src'); for (const s of f.querySelectorAll('source')) s.remove(); f.load(); f.style.display = 'none'; }
  },
};

class Plate {
  constructor(el) {
    this.el = el;
    this.img = $('img', el);
    const layer = (tag, name) => { const node = document.createElement(tag); node.className = name; node.hidden = true; node.setAttribute('aria-hidden', 'true'); return node; };
    this.canvas = layer('canvas', 'screen');
    this.gloss = layer('div', 'gloss');
    this.spill = layer('div', 'spill');
    el.append(this.canvas, this.gloss, this.spill);
    this.tv = new TV(this.canvas, { scale: 3, watch: el });
    // the canvas comes up only once a real frame is on it; until then the poster's own screen shows
    this.tv.addEventListener('scene', () => { this.place(); this.canvas.hidden = this.gloss.hidden = this.spill.hidden = false; });
    let n = 0;
    this.tv.addEventListener('frame', () => {
      if (n++ % 5) return;
      const [r, g, b, lit] = this.tv.glow();
      this.spill.style.setProperty('--glow', `${r | 0} ${g | 0} ${b | 0}`);
      this.spill.style.setProperty('--glow-a', (0.1 + Math.min(0.32, lit * 0.9)).toFixed(2));
    });
    new ResizeObserver(() => this.place()).observe(el);
    this.img.addEventListener('load', () => this.place());
  }

  // Works out where object-fit put the photograph, and lays the canvas onto the screen in it.
  place() {
    const img = this.img, P = PLATES[kind(img.currentSrc || img.src)];
    const bw = img.offsetWidth, bh = img.offsetHeight;
    if (!bw || !bh) return;
    const [px, py] = getComputedStyle(img).objectPosition.split(' ').map((value) => parseFloat(value) / 100);
    const s = Math.max(bw / P.w, bh / P.h);
    const ox = img.offsetLeft + (bw - P.w * s) * px, oy = img.offsetTop + (bh - P.h * s) * py;
    this.canvas.style.transform = this.gloss.style.transform = `translate(${ox}px, ${oy}px) scale(${s}) ${onto(P.quad)}`;
    Object.assign(this.spill.style, { left: `${ox + P.spill[0] * s}px`, top: `${oy + P.spill[1] * s}px`, width: `${P.spill[2] * s}px`, height: `${P.spill[3] * s}px` });
    const film = this.filmFor(P);
    if (film) {
      const f = P.film;
      Object.assign(film.style, { display: '', left: `${ox + f.x * s}px`, top: `${oy + f.y * s}px`, width: `${f.w * s}px`, height: `${f.h * s}px` });
    } else if (this.film) this.film.style.display = 'none';
    this.syncFilm?.();
  }

  // The film, where the photograph has one: dust in the lamp light, over the photograph and under the live screen. It is
  // fetched only once the plate is near, plays only while the plate is in view and motion is on, and shows only once it
  // is playing — until then, and with reduced motion or Save-Data, the photograph is what shows. It is a nicety, so it
  // has to pay its way: while it plays the frames are timed, and if the page stops keeping up (filmBudget) every film
  // goes away for the rest of the visit and the photograph stays.
  filmFor(P) {
    if (!P.film || navigator.connection?.saveData || filmBudget.off) return null;
    if (this.film) return this.film;
    const v = document.createElement('video');
    Object.assign(v, { muted: true, defaultMuted: true, loop: true, playsInline: true, preload: 'none', disablePictureInPicture: true });
    v.className = 'film';
    v.setAttribute('aria-hidden', 'true');
    v.setAttribute('playsinline', '');
    for (const [ext, type] of [['webm', 'video/webm; codecs="vp9"'], ['mp4', 'video/mp4']]) {
      const source = document.createElement('source');
      Object.assign(source, { src: `${P.film.src}.${ext}`, type });
      v.append(source);
    }
    v.addEventListener('playing', () => { v.classList.add('is-on'); filmBudget.watch(v); });
    this.el.insertBefore(v, this.canvas);
    this.film = v;
    filmBudget.films.push(v);
    this.syncFilm = () => {
      const want = this.inView && v.style.display !== 'none' && !motion.paused && !still() && !document.hidden && !filmBudget.off;
      if (want && v.paused) v.play().catch(() => {});
      if (!want && !v.paused) v.pause();
    };
    motion.addEventListener('change', this.syncFilm);
    document.addEventListener('visibilitychange', this.syncFilm);
    new IntersectionObserver(([entry]) => { this.inView = entry.isIntersecting; this.syncFilm(); }).observe(this.el);
    return v;
  }
}

// Runs `start` once, when `el` comes near the viewport.
function near(el, start, margin = '600px') {
  const seen = new IntersectionObserver((entries) => {
    if (!entries.some((entry) => entry.isIntersecting)) return;
    seen.disconnect();
    start();
  }, { rootMargin: margin });
  seen.observe(el);
}

const relight = (el) => { el.classList.remove('is-new'); void el.offsetWidth; el.classList.add('is-new'); };

// ---------- hero: the tour ----------
{
  const plate = new Plate($('.hero [data-plate]'));
  const live = $('#hero-live'), word = $('#hero-word'), cause = $('#hero-cause'), steps = $('#hero-steps');
  // the rail over the caption: one mark for each scene of the tour
  const bar = Object.assign(document.createElement('div'), { className: 'live__bar' });
  bar.setAttribute('aria-hidden', 'true');
  const marks = BEATS.map(() => bar.appendChild(document.createElement('i')));
  live.prepend(bar);
  const button = (name, html) => { const b = document.createElement('button'); b.type = 'button'; b.className = name; b.innerHTML = html; steps.append(b); return b; };
  const next = button('steps__next', 'Next<span class="steps__more"> scene</span>'), pause = button('steps__pause', 'Pause');
  next.setAttribute('aria-label', 'Next scene');
  // the tour waits while someone is at the controls: a mouse over them, or keyboard focus on one
  let over = false;
  const held = () => over || (steps.contains(document.activeElement) && document.activeElement.matches(':focus-visible'));
  const tour = direct(plate.tv, BEATS, (beat, i) => {
    if (word.textContent !== beat.word) { word.textContent = beat.word; relight(word); }
    typed(cause, beat.cause);
    live.style.removeProperty('--since');
    marks.forEach((mark, j) => mark.classList.toggle('is-on', i === j));
  }, held);
  const hold = () => {
    const now = held();
    if (now === live.classList.contains('is-held')) return;
    if (!now) live.style.setProperty('--since', `${-(plate.tv.count % plate.tv.frames) * plate.tv.ms}ms`); // the line picks up where the loop is
    live.classList.toggle('is-held', now);
  };
  steps.addEventListener('pointerenter', (event) => { if (event.pointerType === 'mouse') { over = true; hold(); } });
  steps.addEventListener('pointerleave', () => { over = false; hold(); });
  steps.addEventListener('focusin', hold);
  steps.addEventListener('focusout', () => requestAnimationFrame(hold));
  next.addEventListener('click', () => tour.go(tour.at + 1).then((ok) => { if (ok) say(`On the clock: ${BEATS[tour.at].word}. ${plain(BEATS[tour.at].cause)}.`); }));
  pause.addEventListener('click', () => motion.set(!motion.paused));
  steps.hidden = false;
  tour.go(0, { from: plate.tv.poster }); // the poster shows frame 34: start there, so the screen comes alive without a jump

  // the same switch, in reach wherever something else on the page is moving
  const everywhere = $('#motion'), moving = new Set();
  let heroSeen = true;
  const sync = () => {
    pause.textContent = motion.paused ? 'Play' : 'Pause';
    everywhere.firstElementChild.textContent = motion.paused ? 'Play' : 'Pause'; // a phone shows this word alone
    everywhere.setAttribute('aria-label', motion.paused ? 'Play motion' : 'Pause motion');
    everywhere.hidden = heroSeen || still() || !moving.size;
  };
  everywhere.addEventListener('click', () => motion.set(!motion.paused));
  motion.addEventListener('change', sync);
  new IntersectionObserver(([entry]) => { heroSeen = entry.isIntersecting; sync(); }).observe($('.hero'));
  const watch = new IntersectionObserver((entries) => {
    for (const entry of entries) moving[entry.isIntersecting ? 'add' : 'delete'](entry.target);
    sync();
  });
  $$('.scenes__object, #petrow, .faces__desk, #real-clip, .close').forEach((el) => watch.observe(el));
}

// ---------- scenes: the row you are on plays on the clock ----------
{
  const section = $('.scenes'), rows = $$('.row'), big = $('#object-word');
  const plate = new Plate($('[data-plate]', section));
  // A row has one picture or several. Several are either one moment seen again (the hand, the hop, the sign) or two
  // moments that belong together (a pat, a snack): then each picture has its own cause as well as its own word.
  const cast = rows.map((row) => {
    const scenes = row.dataset.scenes.split(' ');
    const count = scenes.length > 1 ? Object.assign(document.createElement('span'), { className: 'row__n' }) : null;
    const spoken = count ? Object.assign(document.createElement('span'), { className: 'sr' }) : null; // the same count, said in words
    if (count) { count.setAttribute('aria-hidden', 'true'); $('.row__say', row).append(count, spoken); }
    return { scenes, words: row.dataset.words.split('|'), causes: row.dataset.causes?.split('|'), notes: row.dataset.notes?.split('|'), cause: $('.row__cause', row), word: $('.row__word', row), count, spoken };
  });
  const label = (item, n) => { // what the row says for its picture n: the cause, the word, and which picture of how many
    item.word.textContent = item.words[n];
    if (item.causes) typed(item.cause, item.causes[n]);
    if (item.count) { item.count.textContent = `${n + 1}/${item.scenes.length}`; item.spoken.textContent = ` Picture ${n + 1} of ${item.scenes.length}.`; }
  };
  cast.forEach((item) => label(item, 0));
  let active = 0, variant = 0, started = false;
  const play = (from = 0) => {
    const item = cast[active], n = variant;
    plate.tv.show(item.scenes[n], { from }).then((ok) => {
      if (!ok || cast[active] !== item || variant !== n) return;
      if (big.textContent !== item.words[n]) { big.textContent = item.words[n]; relight(big); }
      label(item, n);
    });
  };
  const activate = (i) => {
    if (i === active || i < 0) return;
    label(cast[active], 0);
    active = i; variant = 0;
    rows.forEach((row, j) => row.setAttribute('aria-pressed', String(i === j)));
    if (started) play();
  };
  const step = () => { // on to the row's next picture, if it has one
    const n = cast[active].scenes.length;
    if (n < 2 || !started) return;
    variant = (variant + 1) % n;
    play();
  };
  // with motion on they take turns by themselves, once the clock is in the window (a reader who arrives finds each row at its
  // first picture); a loop that ends on the picture just left (its successor still loading) is not a turn
  let arrived = false;
  plate.tv.addEventListener('loop', (event) => { if (arrived && event.detail.name === cast[active].scenes[variant]) step(); });
  // a row picked by hand stays on the clock, even when reaching it scrolled another row across the line;
  // picked again, it shows its next picture (the only way to see it with motion off)
  let held = 0;
  const pick = (i) => {
    held = performance.now() + 800;
    if (i !== active) return activate(i);
    step();
    const item = cast[active], what = (item.causes ?? item.notes)?.[variant]?.replaceAll('`', ''), stop = (text) => (/[.!?]$/.test(text) ? text : `${text}.`);
    if (started && item.count) say(`Picture ${variant + 1} of ${item.scenes.length}: ${stop(item.words[variant])}${what ? ` ${stop(what)}` : ''}`); // two pictures can share a cause and a word
  };
  rows.forEach((row, i) => { row.disabled = false; row.addEventListener('click', () => pick(i)); });
  // Scrolling, the row crossing a line a little above the middle of the window is the one on the clock (on a narrow
  // window that is the row just under the pinned clock). Going through the rows by keyboard scrolls the page too:
  // then nothing changes until a row is pressed.
  const byKeys = () => document.activeElement?.matches?.('.row:focus-visible');
  const watcher = new IntersectionObserver((entries) => {
    if (performance.now() < held || byKeys()) return;
    for (const entry of entries) if (entry.isIntersecting) activate(rows.indexOf(entry.target));
  }, { rootMargin: '-44% 0px -55% 0px' });
  rows.forEach((row) => watcher.observe(row));
  near(section, () => { started = true; play(active === 0 ? plate.tv.poster : 0); });
  const here = new IntersectionObserver(([entry]) => {
    if (!entry.isIntersecting) return;
    here.disconnect();
    arrived = true;
    if (started && plate.tv.name) play(plate.tv.frame); // one whole loop of this picture from here, then its next
  }, { threshold: 0.6 });
  here.observe($('.scenes__object', section));
}

// ---------- how: each parcel slides out to its place once, when the diagram is first seen ----------
{
  const wire = $('#wire');
  if (!still() && getComputedStyle($('.wire__sends', wire)).position === 'absolute') { // on a narrow screen the parcels sit in the list
    wire.classList.add('wire--armed');
    const seen = new IntersectionObserver((entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return;
      seen.disconnect();
      wire.classList.add('is-seen');
    }, { threshold: 0.25 });
    seen.observe(wire);
  }
}

// ---------- pets: they take turns ----------
{
  const row = $('#petrow');
  const pets = $$('.pet__screen', row).map((el) => {
    const canvas = document.createElement('canvas');
    canvas.hidden = true;
    canvas.setAttribute('aria-hidden', 'true');
    el.append(canvas);
    const sharp = () => Math.min(4, Math.max(1, Math.ceil((devicePixelRatio || 1) * el.clientWidth / 240)));
    const tv = new TV(canvas, { scale: sharp(), watch: el });
    tv.addEventListener('scene', () => { canvas.hidden = false; });
    new ResizeObserver(() => tv.resize(sharp())).observe(el);
    return { tv, scene: el.dataset.pet, poster: $('img', el).src };
  });
  let turn = -1, busy = false, ready = false;
  const pass = () => { // the next pet in view plays one loop, from its poster frame back to it
    if (!ready || busy || still()) return;
    for (let step = 1; step <= pets.length; step++) {
      const i = (turn + step) % pets.length, pet = pets[i];
      if (!pet.tv.seen) continue;
      busy = true; turn = i;
      pet.tv.show(pet.scene, { from: pet.tv.poster }).then((ok) => { if (!ok && turn === i) busy = false; }); // not loaded: the next one to come into view tries again
      return;
    }
  };
  pets.forEach((pet, i) => {
    pet.tv.addEventListener('loop', () => { pet.tv.halt(); busy = false; pass(); });
    pet.tv.addEventListener('seen', pass);
    pet.tv.addEventListener('unseen', () => { // scrolled away in the middle of its turn: back to its poster, and on to the next
      if (!busy || turn !== i) return;
      pet.tv.halt();
      pet.tv.picture(pet.poster);
      busy = false;
      pass();
    });
  });
  // every screen gets its poster on the canvas first; only then does the first pet move
  near(row, () => { Promise.all(pets.map((pet) => pet.tv.picture(pet.poster))).then(() => { ready = true; pass(); }); });
}

// ---------- faces: the one you press goes on the desk ----------
{
  const section = $('.faces'), plate = new Plate($('[data-plate]', section)), now = $('#face-name');
  const buttons = $$('#facelist button');
  const put = (id) => {
    if (id === 'arcade') return plate.tv.show('clawd-rest', { from: plate.tv.poster }); // Arcade moves: this is Clawd at rest
    if (id === 'space') return plate.tv.show('face-space', { frames: 100, ms: 100 }); // Space is animated too: 100 pictures, ten a second
    return plate.tv.picture(`assets/tv/face-${id}.png`);
  };
  buttons.forEach((b) => { b.disabled = false; });
  buttons.forEach((b) => b.addEventListener('click', () => {
    put(b.dataset.face).then((ok) => {
      if (!ok) return;
      buttons.forEach((other) => other.setAttribute('aria-pressed', String(other === b)));
      now.textContent = $('span', b).textContent;
    });
  }));
  // on a phone the faces sit in a strip that scrolls sideways: the one in focus is brought fully into it
  buttons.forEach((b) => b.addEventListener('focus', () => b.scrollIntoView({ block: 'nearest', inline: 'nearest' })));
  near(section, () => put('arcade'));
}

// ---------- the real clip: plays in view, with its own switch ----------
{
  const clip = $('#real-clip'), caption = clip.parentElement.querySelector('figcaption');
  const toggle = document.createElement('button');
  toggle.type = 'button';
  caption.append(toggle);
  clip.removeAttribute('controls');
  // It plays while it is in view, unless motion is off or paused. A press on its own switch decides for it from then on.
  let inView = false, choice = null;
  const label = () => { toggle.textContent = clip.paused ? 'Play the film' : 'Pause the film'; }; // what the film is really doing, not what was asked of it
  const sync = () => {
    const want = inView && !motion.paused && (choice ?? !still());
    if (want && clip.paused) clip.play().catch(() => {});
    if (!want && !clip.paused) clip.pause();
  };
  toggle.addEventListener('click', () => {
    choice = clip.paused;
    if (choice && motion.paused) motion.set(false);
    sync();
  });
  clip.addEventListener('play', label);
  clip.addEventListener('pause', label);
  motion.addEventListener('change', sync);
  matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change', () => { choice = null; sync(); }); // the setting changed: it decides again
  new IntersectionObserver(([entry]) => { inView = entry.isIntersecting; sync(); }, { threshold: 0.5 }).observe(clip);
  label();
  sync();
}

// ---------- the last frame ----------
{
  const plate = new Plate($('.close [data-plate]'));
  near($('.close'), () => plate.tv.show(plate.el.dataset.scene, { from: plate.tv.poster }));
}

// ---------- copy a command ----------
$$('[data-copy]').forEach((b) => { b.hidden = false; });
$$('[data-copy]').forEach((b) => b.addEventListener('click', async () => {
  let copied = true;
  try { await navigator.clipboard.writeText(b.dataset.copy); } catch {
    copied = false; // no clipboard here: select the command so it can be copied by hand
    const range = document.createRange();
    range.selectNodeContents(b.previousElementSibling);
    getSelection().removeAllRanges();
    getSelection().addRange(range);
  }
  b.dataset.state = copied ? 'copied' : 'failed';
  b.textContent = copied ? 'Copied' : 'Selected';
  say(copied ? 'Copied to the clipboard.' : 'Could not reach the clipboard. The command is selected: copy it by hand.');
  clearTimeout(b.timer);
  b.timer = setTimeout(() => { delete b.dataset.state; b.textContent = 'Copy'; }, 1600);
}));
