// The prune demo: a real world as one box per 2 x 2 blocks, drawn by the graphics card.
// world-color holds the block colours; world-height holds the height (red) and what Bonsai would delete (green).
{
const root = document.getElementById('try'), stage = root.querySelector('.stage'), canvas = stage.querySelector('canvas');
const button = document.getElementById('prune'), said = document.getElementById('said');
const chunks = document.getElementById('chunks'), size = document.getElementById('size');
const calm = matchMedia('(prefers-reduced-motion:reduce)').matches;
const gl = canvas.getContext('webgl2', {alpha: true, antialias: true, powerPreference: 'high-performance'});

// Everything arrives as plain vertex attributes: Direct3D, which browsers use on Windows, refuses some of the
// shorter ways to write this (gl_VertexID with texture lookups).
const VERT = `#version 300 es
precision highp float;
layout(location=0) in vec3 corner;   // x, y, z of a unit box: y is 1 at the top
layout(location=1) in float face;    // 0 top, 1 side facing x, 2 side facing z
layout(location=2) in vec4 spot;     // block x, block z, height, 1 when Bonsai would delete it
layout(location=3) in vec3 paint;
layout(location=4) in float luck;
uniform float width, time, angle; uniform vec2 fit; uniform float lift;
out vec3 tint; out float below; out float doomed; out float lit; out float upper;
void main(){
  tint = paint; doomed = step(.5, spot.w); upper = 1. - min(face, 1.);
  float far = length(floor(spot.xy / 16.) - 19.5) / 27.;
  // the outermost chunks go first; each one eases in, then falls
  float t = clamp((time - ((1. - far) * .5 + luck * .16)) / .34, 0., 1.) * doomed;
  float s = sin(angle), c = cos(angle);
  vec2 way = vec2(s < 0. ? -1. : 1., c < 0. ? -1. : 1.);
  vec3 p = corner; vec2 n = vec2(0.);
  if (face > 1.5) { p.z = way.y * .5 + .5; n = vec2(0., way.y); }
  else if (face > .5) { p.x = way.x * .5 + .5; n = vec2(way.x, 0.); }
  float foot = 26. - luck * 20.;
  float y = mix(foot, spot.z, p.y);
  below = spot.z - y;
  y -= t * t * t * 520. + t * 6.;
  vec2 w = spot.xy + p.xz * width - 320.;
  vec2 turned = vec2(c * w.x - s * w.y, s * w.x + c * w.y), facing = vec2(c * n.x - s * n.y, s * n.x + c * n.y);
  lit = mix(.5 + .36 * max(0., dot(facing, vec2(-.6, .8))), 1., upper);
  float gone = step(1., t);                         // a fallen chunk moves out of view
  gl_Position = vec4(turned.x * fit.x + gone * 9., ((y - 78.) * .84 - turned.y * .54) * fit.y + lift, -(turned.y * .84 + y * .54) / 1400., 1.);
}`;
const FRAG = `#version 300 es
precision highp float;
in vec3 tint; in float below; in float doomed; in float lit; in float upper; out vec4 result;
void main(){
  vec3 rock = below > 6. ? vec3(.47, .485, .485) - .02 * mod(floor(below / 3.), 2.) : vec3(.5, .36, .25);
  vec3 c = below < 1.6 || upper > .5 ? tint : rock;
  c = mix(c, vec3(.93, .27, .2), doomed * (upper > .5 ? .62 : .34));
  c *= lit * (1. - .55 * smoothstep(30., 110., below));
  result = vec4(c, 1.);
}`;

const TOTAL = 9750, GONE = 9091, MB = 82, FREED = 71.8;
let time = 0, goal = 0, angle = .72, spin = 0, seen = false, queued = false, last = 0, slow = 0, uniforms, scale = 1;
const coarse = matchMedia('(pointer:coarse)').matches;
const skip = coarse || innerWidth < 860 ? 2 : 1;

const ask = () => { if (!queued && (seen || !uniforms)) { queued = true; requestAnimationFrame(frame); } };

function frame(now) {
  queued = false;
  const gap = Math.min(50, now - last || 16); last = now;
  const moving = time !== goal || Math.abs(spin) > .0002;
  if (time !== goal) {
    const step = calm ? 1 : gap / (goal ? 2900 : 1900);
    time = goal ? Math.min(1, time + step) : Math.max(0, time - step);
    if (!calm) angle += gap * .00012;
  }
  angle += spin; spin *= Math.pow(.93, gap / 16);
  if (uniforms) draw();
  const done = time * time * (3 - 2 * time);
  chunks.textContent = Math.round(TOTAL - GONE * done).toLocaleString('en');
  size.textContent = `${(MB - FREED * done).toFixed(1)} MB`;
  if (moving) {
    // a slow graphics card gets a softer picture rather than a stuttering one
    slow = gap > 26 ? slow + 1 : Math.max(0, slow - 1);
    if (slow > 14 && scale > .5) { scale *= .7; slow = 0; }
    ask();
  } else last = 0;
}

function draw() {
  const w = stage.clientWidth, shown = stage.clientHeight, h = canvas.clientHeight, d = Math.min(2, devicePixelRatio || 1) * scale;
  if (canvas.width !== Math.round(w * d) || canvas.height !== Math.round(h * d)) { canvas.width = Math.round(w * d); canvas.height = Math.round(h * d); }
  gl.viewport(0, 0, canvas.width, canvas.height);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  const zoom = Math.min(w / 940, shown / 700), count = (320 / skip) ** 2;
  gl.uniform1f(uniforms.width, 2 * skip);
  gl.uniform1f(uniforms.time, time); gl.uniform1f(uniforms.angle, angle);
  gl.uniform2f(uniforms.fit, 2 * zoom / w, 2 * zoom / h);
  gl.uniform1f(uniforms.lift, (h - shown) / h);   // the picture runs on below the stage so nothing is cut off mid-fall
  gl.drawArraysInstanced(gl.TRIANGLES, 0, 18, count);
}

function start(images) {
  const program = gl.createProgram();
  for (const [kind, text] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, FRAG]]) {
    const s = gl.createShader(kind);
    gl.shaderSource(s, text); gl.compileShader(s); gl.attachShader(program, s);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return;
  gl.useProgram(program);
  const found = Object.fromEntries(['width', 'time', 'angle', 'fit', 'lift'].map(n => [n, gl.getUniformLocation(program, n)]));

  const [colour, relief] = images.map(image => {
    const c = document.createElement('canvas'); c.width = c.height = 320;
    const x = c.getContext('2d', {willReadFrequently: true}); x.drawImage(image, 0, 0);
    return x.getImageData(0, 0, 320, 320).data;
  });
  const luck = Array.from({length: 1600}, (_, i) => { const n = Math.sin(i * 127.1 + 11.7) * 43758.5453; return n - Math.floor(n); });
  const side = 320 / skip, spots = new Float32Array(side * side * 8);
  for (let z = 0, i = 0; z < 320; z += skip) for (let x = 0; x < 320; x += skip, i += 8) {
    const k = (z * 320 + x) * 4;
    spots.set([x * 2, z * 2, relief[k], relief[k + 1] / 255, colour[k] / 255, colour[k + 1] / 255, colour[k + 2] / 255,
      luck[(z >> 3) * 40 + (x >> 3)]], i);
  }
  const quad = [[0, 0], [1, 0], [0, 1], [0, 1], [1, 0], [1, 1]];
  const box = new Float32Array([0, 1, 2].flatMap(f => quad.flatMap(([a, b]) => f === 0 ? [a, 1, b, f] : f === 1 ? [0, b, a, f] : [a, b, 0, f])));
  const feed = (data, stride, parts, each) => {
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    for (const [where, length, from] of parts) {
      gl.enableVertexAttribArray(where);
      gl.vertexAttribPointer(where, length, gl.FLOAT, false, stride * 4, from * 4);
      gl.vertexAttribDivisor(where, each);
    }
  };
  feed(box, 4, [[0, 3, 0], [1, 1, 3]], 0);
  feed(spots, 8, [[2, 4, 0], [3, 3, 4], [4, 1, 7]], 1);
  gl.enable(gl.DEPTH_TEST); gl.clearColor(0, 0, 0, 0);
  uniforms = found;
  root.classList.add('gl');
  said.textContent = 'Drag the world to turn it.';
  ask();
}

button.addEventListener('click', () => {
  goal = goal ? 0 : 1;
  root.classList.toggle('pruned', !!goal);          // without 3D, two still pictures swap instead
  button.textContent = goal ? 'Restore it' : 'Prune this world';
  said.textContent = goal ? '71.8 MB freed. The land people used is still there.' : 'Restored. The unused land is red again.';
  ask();
});

button.hidden = false;

let grab = null;
stage.addEventListener('pointerdown', e => { grab = e.clientX; spin = 0; stage.setPointerCapture(e.pointerId); });
stage.addEventListener('pointermove', e => {
  if (grab === null) return;
  spin = (grab - e.clientX) * -.005; angle += spin; grab = e.clientX; ask();
});
for (const kind of ['pointerup', 'pointercancel']) stage.addEventListener(kind, () => { grab = null; if (calm) spin = 0; ask(); });
stage.addEventListener('keydown', e => {
  const turn = {ArrowLeft: -.2, ArrowRight: .2}[e.key];
  if (turn) { e.preventDefault(); angle += turn; ask(); }
});
canvas.addEventListener('webglcontextlost', () => { uniforms = null; root.classList.remove('gl'); });
new ResizeObserver(ask).observe(stage);

if (gl) {
  let loading = false;
  new IntersectionObserver(([entry]) => {
    seen = entry.isIntersecting;
    if (seen && !loading) {
      loading = true;
      Promise.all(['img/world-color.png', 'img/world-height.png'].map(src => {
        const image = new Image(); image.src = src; return image.decode().then(() => image);
      })).then(start, () => {});
    }
    ask();
  }, {rootMargin: '600px'}).observe(stage);
}
}
