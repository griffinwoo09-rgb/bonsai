// Draws the ground the page is dug into: every block between the grass and bedrock, with a cave behind each
// element marked data-cave. Click a block to mine it. All textures are generated here.
{
const canvas = document.getElementById('ground'), sky = document.querySelector('.sky');
const T = 16, ABOVE = 15;                       // texture size; rows of air (and trees) above the grass
const g = canvas.getContext('2d');
let cols = 0, rows = 0, B = 32, solid = [], mats = [];

const hash = (a, b, s = 0) => {
  let h = Math.imul(a + 374761, 668265263) ^ Math.imul(b + 1274126, 2147483587) ^ Math.imul(s + 97, 1597334677);
  h = Math.imul(h ^ h >>> 15, 2246822519); h = Math.imul(h ^ h >>> 13, 3266489917);
  return ((h ^ h >>> 16) >>> 0) / 4294967296;
};

// ---- textures: original 16 x 16 pixel art in the style of the game, never its files.  Each block has one tile
// (plain rock and dirt also a mirrored one, so big areas don't look stamped) and a darkened copy for the back wall of caves.
const tex = {};
const put = (px, x, y, c) => { px[(y & 15) * T + (x & 15)] = c; };
const make = (name, px) => {
  tex[name] = [0, 1].map(flip => [1, .34].map(dim => {
    const c = document.createElement('canvas'); c.width = c.height = T;
    const x = c.getContext('2d'), d = x.createImageData(T, T);
    px.forEach((v, i) => {
      const at = flip ? (i & ~15) + 15 - (i & 15) : i;
      d.data.set([(v >> 16) * dim, (v >> 8 & 255) * dim + (dim < 1 ? 5 : 0), (v & 255) * dim + (dim < 1 ? 4 : 0), 255], at * 4);
    });
    x.putImageData(d, 0, 0);
    return c;
  }));
};
// a flat tile broken up by short streaks: [colour, how many, shortest, longest]; tall streaks run downwards
const streaks = (seed, base, runs, tall) => {
  const px = Array(T * T).fill(base);
  runs.forEach(([colour, count, min, max], k) => {
    for (let i = 0; i < count; i++) {
      const x = hash(i, k, seed) * 16 | 0, y = hash(i, k, seed + 1) * 16 | 0, n = min + (hash(i, k, seed + 2) * (max - min + 1) | 0);
      for (let j = 0; j < n; j++) tall ? put(px, x, y + j, colour) : put(px, x + j, y, colour);
    }
  });
  return px;
};
const stone = streaks(11, 0x7e7e7e, [[0x747474, 17, 3, 6], [0x8a8a8a, 13, 2, 5], [0x686868, 8, 2, 4], [0x959595, 3, 1, 3]]);
const slate = streaks(23, 0x505053, [[0x434347, 15, 4, 8], [0x5e5e62, 12, 3, 6], [0x37373b, 9, 3, 6], [0x6e6e73, 5, 2, 4]]);
const dirt = streaks(31, 0x866043, [[0x79553a, 34, 1, 2], [0x966c4a, 24, 1, 2], [0x593d29, 15, 1, 2], [0xb18759, 9, 1, 2], [0x6c6c6c, 3, 1, 2], [0x878787, 2, 1, 1]]);
make('stone', stone);
make('slate', slate);
make('dirt', dirt);
make('bed', streaks(47, 0x565656, [[0x333333, 17, 3, 6], [0x838383, 13, 2, 5], [0x1c1c1c, 12, 2, 5], [0xa3a3a3, 6, 2, 3]]));
make('log', streaks(53, 0x6d5534, [[0x5a4528, 15, 5, 11], [0x7e643d, 9, 4, 9], [0x463520, 8, 3, 8], [0x91754a, 3, 2, 5]], true));

const lawn = dirt.slice(), DROP = [3, 4, 3, 2, 3, 5, 4, 3, 2, 3, 3, 4, 2, 3, 5, 3];
DROP.forEach((deep, x) => {
  for (let y = 0; y <= deep; y++) put(lawn, x, y, y === deep ? 0x4b3524 : y > deep - 2 && hash(x, y, 7) < .6 ? 0x4f7f33
    : [0x6aa84a, 0x5b9640, 0x78b957, 0x67a047][hash(x, y, 8) * 4 | 0]);
});
make('grass', lawn);

// foliage: small lit clumps over dark gaps
const foliage = (seed, gap, dark, mid, lit) => {
  const px = streaks(seed, mid, [[dark, 40, 1, 3], [gap, 30, 1, 3]]);
  for (let i = 0; i < 22; i++) {
    const x = hash(i, 3, seed) * 16 | 0, y = hash(i, 4, seed) * 16 | 0;
    put(px, x, y, lit); put(px, x + 1, y, lit); put(px, x, y + 1, mid); put(px, x + 1, y + 1, dark);
  }
  return px;
};
make('leaf', foliage(61, 0x1c3a14, 0x2f5a20, 0x427a2d, 0x5c9c40));
make('blossom', foliage(67, 0xb0648c, 0xd488ae, 0xeba9c9, 0xfbd3e4));

// ores: gems set into the rock.  o = socket shadow, a = bright, b = body, c = deep, w = glint
const ore = (name, rock, map, colours) => {
  const px = rock.slice();
  map.forEach((row, y) => [...row].forEach((k, x) => { if (k in colours) put(px, x, y, colours[k]); }));
  make(name, px);
};
const GEMS = [
  '                ',
  '   oo      oo   ',
  '  owab    oabo  ',
  '  oabbo  owabbo ',
  '   obco  oabbco ',
  '    oo    obco  ',
  '       oo  oo   ',
  '  oo  oabo      ',
  ' owaboabbo   oo ',
  ' oabbo bco  oab ',
  '  obco oo  owabo',
  '   oo      oabbo',
  '     ooo    bco ',
  '    owabo   oo  ',
  '    oabbco      ',
  '     obco       '];
const LUMPS = [
  '                ',
  '   aab     oo   ',
  '  oabbo   aabo  ',
  '   occ   oabbbo ',
  '          obcco ',
  '     oo    oo   ',
  '    aabb        ',
  '   oabbbo   ab  ',
  '    obcco  oabbo',
  ' ab  oo    obcco',
  'oabbo       oo  ',
  ' occo           ',
  '      oab   aa  ',
  '     oabbbo abbo',
  '      obcco occ ',
  '       oo       '];
const SHARDS = [
  '                ',
  '          o     ',
  '    o    oao    ',
  '   oao   oabo   ',
  '  oawbo   obo   ',
  '  oabbo    o    ',
  '   obco         ',
  '    oo      o   ',
  '           oao  ',
  '     o    oawbo ',
  '    oao   oabbo ',
  '    oabo  oabco ',
  '     obo   oco  ',
  '  o   o     o   ',
  ' oao            ',
  '  o             '];
ore('gem', slate, GEMS, {o: 0x2f3a3d, a: 0x9ff8ee, b: 0x4fe0dc, c: 0x1f9fa5, w: 0xffffff});
ore('gold', slate, LUMPS, {o: 0x3a3426, a: 0xfff28a, b: 0xf8ce3e, c: 0xc98a1c});
ore('coal', stone, LUMPS, {o: 0x5c5c5c, a: 0x454545, b: 0x2e2e2e, c: 0x191919});
ore('copper', stone, LUMPS, {o: 0x5f5a54, a: 0xf0a070, b: 0xcf7248, c: 0x4f9a80});
ore('emerald', stone, SHARDS, {o: 0x4c5a50, a: 0x66f08e, b: 0x1fc95c, c: 0x0c7a35, w: 0xe4ffec});

const pick = (list, n) => list[Math.min(list.length - 1, n * list.length | 0)];
const surface = c => Math.round(1.1 + Math.sin(c * .33 + 1.2) * .8 + Math.sin(c * .13) * .9);   // grass height, in blocks
const at = (c, r) => r * cols + c;

function material(c, r) {
  const depth = r - ABOVE + surface(c);
  if (depth < 0) return '';
  if (r >= rows - 1 - hash(c, r, 8) * 3.2) return 'bed';
  if (!depth) return 'grass';
  if (depth < 4 + hash(c, 0, 4) * 2) return 'dirt';
  const deep = r > rows * .56 + hash(c, r, 5) * 5;
  for (let i = 0; i < 2; i++) {                 // at most one vein in each 7 x 6 patch
    const vx = Math.floor((c + i * 3) / 7), vy = Math.floor(r / 6);
    if (hash(vx, vy, 20 + i) < .42) {
      const x = vx * 7 - i * 3 + 3, y = vy * 6 + 3, d = Math.abs(c - x) + Math.abs(r - y);
      if (d < 2 && hash(c, r, 22) < .75) return deep ? (hash(vx, vy, 23) < .5 ? 'gem' : 'gold')
        : pick(['coal', 'copper', 'emerald'], hash(vx, vy, 24));
    }
  }
  return deep ? 'slate' : 'stone';
}

function plant(c, height, leaf) {
  if (c < 2 || c > cols - 2) return;
  const base = ABOVE - surface(c) - 1;
  for (let y = 0; y < height; y++) { mats[at(c, base - y)] = 'log'; solid[at(c, base - y)] = 1; }
  for (let y = 0; y < 4; y++) for (let x = -2; x <= 2; x++) {        // two wide layers, then two narrow ones
    const wide = y > 1 ? 1 : 2, r = base - height + 1 - y, k = at(c + x, r);
    if (Math.abs(x) > wide || (y === 3 && x && hash(c + x, r, 41) < .5) || r < 0 || c + x < 0 || c + x >= cols) continue;
    if (y || x) { mats[k] = leaf; solid[k] = 1; }
  }
}

const MIRROR = ['stone', 'slate', 'dirt', 'bed'];
const ORES = ['gem', 'gold', 'coal', 'copper', 'emerald'];
function cell(c, r) {
  const k = at(c, r), m = mats[k], x = c * T, y = r * T;
  if (!m) return;
  if (!solid[k] && (r < ABOVE - surface(c) || m === 'leaf' || m === 'blossom' || m === 'log')) { g.clearRect(x, y, T, T); return; }
  g.drawImage(tex[m][MIRROR.includes(m) ? hash(c, r) * 2 | 0 : 0][solid[k] ? 0 : 1], x, y);
  if (solid[k]) {
    const d = Math.max(0, r - ABOVE) / (rows - ABOVE);
    g.fillStyle = `rgba(8,12,20,${d * (ORES.includes(m) ? .08 : .2)})`;   // darker as you go down, but ore keeps its shine
    if (r > ABOVE + 1) g.fillRect(x, y, T, T);
    return;
  }
  // where a cave meets rock, the wall falls into shadow
  g.fillStyle = 'rgba(0,0,0,.42)';
  if (r && solid[at(c, r - 1)]) g.fillRect(x, y, T, 5);
  if (c && solid[at(c - 1, r)]) g.fillRect(x, y, 3, T);
  if (c < cols - 1 && solid[at(c + 1, r)]) g.fillRect(x + T - 3, y, 3, T);
}

function torch(c, r) {
  const x = c * T + 8, y = r * T + 8;
  const glow = g.createRadialGradient(x, y, 4, x, y, T * 7);
  glow.addColorStop(0, 'rgba(255,214,120,.42)'); glow.addColorStop(.35, 'rgba(214,190,96,.14)'); glow.addColorStop(1, 'rgba(160,190,90,0)');
  g.fillStyle = glow; g.fillRect(x - T * 7, y - T * 7, T * 14, T * 14);
  g.fillStyle = '#7a5a34'; g.fillRect(x - 1, y - 1, 2, 9);
  g.fillStyle = '#ffd766'; g.fillRect(x - 1, y - 4, 2, 3);
  g.fillStyle = '#fff3c0'; g.fillRect(x - 1, y - 3, 2, 1);
}

let size = '';
function build() {
  B = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--block'));
  const width = document.documentElement.clientWidth, top = sky.offsetHeight - B * 1.5;
  const next = `${width}x${document.body.offsetHeight}`;
  if (next === size) return;
  size = next;
  cols = Math.ceil(width / B) + 1;
  rows = Math.ceil((document.body.offsetHeight - top) / B) + ABOVE;
  mats = Array.from({length: cols * rows}, (_, k) => material(k % cols, k / cols | 0));
  solid = mats.map(m => m ? 1 : 0);
  plant(cols - 5, 4, 'leaf');
  if (cols > 24) plant(cols - 11, 3, 'blossom');
  if (cols > 36) plant(cols - 18, 4, 'leaf');
  const left = (width - cols * B) / 2, y0 = top - ABOVE * B, torches = [];
  for (const el of document.querySelectorAll('[data-cave]')) {
    const q = el.getBoundingClientRect(), y = q.top + scrollY - y0, pad = +el.dataset.cave || 1;
    const c0 = Math.floor((q.left - left) / B - pad), c1 = Math.ceil((q.right - left) / B + pad);
    const r0 = Math.floor(y / B - pad), r1 = Math.ceil((y + q.height) / B + pad);
    for (let r = r0 - 1; r <= r1; r++) for (let c = c0 - 1; c <= c1; c++) {
      if (c < 0 || c >= cols || r < 0 || r >= rows - 1) continue;
      const edge = r < r0 || r >= r1 || c < c0 || c >= c1;
      if (edge && hash(c >> 1, r >> 1, 60) >= .42) continue;
      solid[at(c, r)] = 0;
      mats[at(c, r)] = {coal: 'stone', copper: 'stone', emerald: 'stone', gem: 'slate', gold: 'slate'}[mats[at(c, r)]] || mats[at(c, r)];
    }
    torches.push([Math.max(1, c0), r0 + 1], [Math.min(cols - 2, c1 - 1), Math.min(r1 - 2, r0 + 5)]);
  }
  canvas.width = cols * T; canvas.height = rows * T;
  canvas.style.cssText = `top:${y0}px;width:${cols * B}px;height:${rows * B}px`;
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) cell(c, r);
  if (cols > 24) for (const [c, r] of torches) if (r < rows - 3 && !solid[at(c, r)]) torch(c, r);
}

canvas.addEventListener('click', e => {
  const c = e.offsetX / B | 0, r = e.offsetY / B | 0, k = at(c, r);
  if (!solid[k] || mats[k] === 'bed') return;
  const chip = tex[mats[k]][0][0].getContext('2d').getImageData(0, 0, T, T).data;
  solid[k] = 0;
  for (const [x, y] of [[c, r], [c - 1, r], [c + 1, r], [c, r + 1]]) if (x >= 0 && x < cols && y < rows) cell(x, y);
  if (matchMedia('(prefers-reduced-motion:reduce)').matches) return;
  for (let i = 0; i < 9; i++) {
    const p = document.createElement('i'), j = (Math.random() * 256 | 0) * 4;
    p.className = 'crumb';
    p.style.cssText = `left:${e.pageX - 4}px;top:${e.pageY - 4}px;background:rgb(${chip[j]},${chip[j + 1]},${chip[j + 2]})`;
    document.body.append(p);
    const x = (Math.random() - .5) * 90;
    p.animate([{transform: 'none'}, {transform: `translate(${x * .6}px,${-20 - Math.random() * 30}px)`, offset: .35, easing: 'ease-in'},
      {transform: `translate(${x}px,110px)`, opacity: 0}], 520 + Math.random() * 200).onfinish = () => p.remove();
  }
});

let timer;
new ResizeObserver(() => { clearTimeout(timer); timer = setTimeout(build, size ? 120 : 0); }).observe(document.body);
document.fonts.ready.then(build);

// ---- depth gauge: sea level at the grass, -64 at bedrock, as in the game
const out = document.querySelector('.depth output'), links = [...document.querySelectorAll('.depth a')];
const marks = links.map(a => document.querySelector(a.hash));
const gauge = () => {
  const end = document.body.offsetHeight - innerHeight, y = Math.min(1, scrollY / end);
  out.textContent = `Y ${Math.round(64 - 128 * y)}`;
  let now = 0;
  marks.forEach((m, i) => { if (m.offsetTop < scrollY + innerHeight * .5) now = i; });
  links.forEach((a, i) => i === now ? a.setAttribute('aria-current', 'true') : a.removeAttribute('aria-current'));
};
addEventListener('scroll', gauge, {passive: true});
gauge();
}
