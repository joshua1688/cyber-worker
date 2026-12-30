// 按住说话时的液体球（metaballs）：一个身子加几股液体，用平滑并集融成一团，逐像素光线步进。
// 每股液体带弹簧：声音来了涌出去，会过冲、晃几下再缩回来；长度有上限，越接近越伸不动
const LOBES = 4;
const REACH = 1.05, REACH_MAX = .62;       // 声音推多远、最远到哪
const STIFF = 190, DAMP = 15;              // 弹簧的硬度和阻尼
const CORE = .56, GIVE = .2, PULL = .5;    // 身子多大、伸出去时让出多少、整团跟着声音拉长多少
const SIZE = 640, SIZE_MIN = 240, SLOW_MS = 24;  // 画布边长；一帧比 SLOW_MS 慢就缩小画布
const SKINS = {  // 底色、主光、边光、透光
  black: [.01, .014, .016, .2, 1, .68, .1, .5, .95, 0],
  red: [.05, .006, .01, 1, .32, .28, .9, .12, .3, .1],
};
const VERTEX = "#version 300 es\nin vec2 p; out vec2 q; void main() { q = p; gl_Position = vec4(p, 0, 1); }";
const FRAGMENT = `#version 300 es
precision highp float;
in vec2 q; out vec4 o;
uniform vec4 A[${LOBES}], B[${LOBES}]; uniform float t, core, clear, px; uniform vec3 base, key, rim, axis;
const float melt = .115;   // 融得多黏
float map(vec3 p) {
  float w = .035 * (sin(p.x * 4. + t * 1.7) + sin(p.y * 4.6 - t * 1.4) + sin(p.z * 3.8 + t * 1.1));
  float s = length(axis), g = s > .001 ? dot(p, axis) / s : 0.; vec3 side = p - (s > .001 ? axis / s * g : vec3(0));
  float twist = .22 * s * sin(g * 5. + t * 2.3);                  // 拉长的身子还会扭
  float d = (length(vec2(g / (1. + s * 1.5), length(side + twist * vec3(.6, -.5, .6)) * (1. + s * .75))) - core - w) / (1. + s * .75);
  // 指数平滑并集：处处光滑。每股是一串圆球，不用截断的圆柱，不然接口处法线会跳，反光里就是一道折痕
  float sum = exp(-d / melt);
  for (int i = 0; i < ${LOBES}; i++) {
    vec3 e = A[i].xyz, b = B[i].xyz; float on = smoothstep(.1, .42, A[i].w), k = .35 + .65 * on; if (on <= 0.) continue;  // 缩回去的不占体积
    sum += on * (exp((.2 * k - length(p - e * .4 - b * .24)) / melt) + exp((.16 * k - length(p - e * .72 - b * .2)) / melt) + exp((.17 * k - length(p - e)) / melt));
  }
  return -melt * log(sum);
}
float box(vec3 r, vec3 d, float a, float b) { return smoothstep(a, b, dot(r, normalize(d))); }
void main() {
  if (dot(q, q) > .72) { o = vec4(0); return; }                  // 液体到不了的地方不用算
  vec3 ro = vec3(0, 0, 5.2), rd = normalize(vec3(q * 1.42, -5.2)); float z = 3.6, near = 9., nz = z; bool hit = false;
  for (int i = 0; i < 52; i++) {
    float d = map(ro + rd * z);
    if (d < near) { near = d; nz = z; }
    if (d < .002) { hit = true; break; }
    z += d * .85; if (z > 6.8) break;
  }
  float a = hit ? 1. : 1. - smoothstep(0., px * 1.6, near); if (a <= 0.) { o = vec4(0); return; }
  vec3 p = ro + rd * (hit ? z : nz); vec2 e = vec2(.006, -.006);
  vec3 n = normalize(e.xyy * map(p + e.xyy) + e.yyx * map(p + e.yyx) + e.yxy * map(p + e.yxy) + e.xxx * map(p + e.xxx));
  vec3 r = reflect(rd, n); float f = pow(1. - max(0., dot(n, -rd)), 2.6);
  vec3 c = base * (.5 + .6 * max(0., n.y));
  c += clear * key * (.12 + .45 * pow(max(0., -n.y * .7 + .3), 2.) + .25 * smoothstep(.3, 1.1, length(p)));
  c += box(r, vec3(-.45, .95, .5), .84, .95) + .5 * box(r, vec3(.55, .8, .6), .95, .985);                  // 顶上两盏柔光灯
  c += key * (.75 * box(r, vec3(.95, .15, -.2), .45, .95) + .4 * box(r, vec3(.1, -1., .25), .62, 1.));
  c += rim * .75 * box(r, vec3(-.9, -.4, -.2), .45, .95);
  vec3 film = .5 + .5 * cos(6.283 * (vec3(.0, .33, .62) + f * .9 + n.y * .25 + t * .04));                  // 薄膜干涉：边上一圈流动的彩光
  c += f * mix(mix(rim, key, .5 + .5 * n.x), film, .35) * 1.05;
  o = vec4(pow(c, vec3(.88)), 1.) * a;
}`;

function program(gl) {
  const pr = gl.createProgram();
  for (const [kind, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
    const shader = gl.createShader(kind);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(pr, shader);
  }
  gl.linkProgram(pr);
  if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) return null;
  gl.useProgram(pr);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const at = gl.getAttribLocation(pr, "p");
  gl.enableVertexAttribArray(at);
  gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);
  return pr;
}

// 画在 canvas 上；画不了（没有 WebGL2）返回 null。listen(0–1) 给当前音量，state："on" | "cancel" | "read"
export function liquid(canvas, onLoud) {
  const gl = canvas.getContext("webgl2", { alpha: true, premultipliedAlpha: true, antialias: false }), pr = gl && program(gl);
  if (!pr) return null;
  const at = Object.fromEntries(["A", "B", "t", "core", "clear", "px", "base", "key", "rim", "axis"].map((n) => [n, gl.getUniformLocation(pr, n)]));
  const A = new Float32Array(LOBES * 4), B = new Float32Array(LOBES * 4), long = new Float32Array(LOBES), speed = new Float32Array(LOBES);
  const skin = [...SKINS.black];
  let frame = 0, last = 0, level = 0, loud = 0, spin = 0, state = "on", slow = 0;
  canvas.width = canvas.height = SIZE;

  function step(t, dt) {
    const want = state === "on" ? level : state === "cancel" ? level * .25 : 0;
    loud += (want - loud) * Math.min(1, (want > loud ? 18 : 8) * dt);
    if (state === "read") spin += 2.5 * dt;
    SKINS[state === "cancel" ? "red" : "black"].forEach((v, i) => { skin[i] += (v - skin[i]) * Math.min(1, 14 * dt); });
    for (let i = 0; i < LOBES; i++) {  // 每股各有各的节奏，轮流涌出来；没声音也轻轻动
      const turn = Math.max(0, Math.sin(t * (1.5 + (i * 5 % 12) * .22) + i * 2.4)) ** 3;
      const goal = .16 + .12 * Math.sin(t * 1.1 + i * 2.3) + loud * (.02 + .95 * turn);
      speed[i] += ((goal - long[i]) * STIFF - speed[i] * DAMP) * dt;
      long[i] += speed[i] * dt;
    }
  }

  function draw(t) {
    let sum = 0;
    for (let i = 0; i < LOBES; i++) {  // 方向一直在慢慢游，不会总在同一个地方冒出来
      const y = Math.max(-.97, Math.min(.97, 1 - (i + .5) * 2 / LOBES + .22 * Math.sin(t * .53 + i * 2.1))), w = Math.sqrt(1 - y * y);
      const a = i * 2.39996 + t * .22 + spin + .5 * Math.sin(t * .41 + i * 1.7), L = Math.max(0, long[i]);
      const n = .1 + REACH_MAX * Math.tanh(L * REACH / REACH_MAX), bend = .34 * L;
      sum += L;
      A.set([Math.cos(a) * w * n, y * n, Math.sin(a) * w * .8 * n, L], i * 4);
      B.set([bend * Math.sin(t * 2.1 + i), bend * Math.cos(t * 1.8 + i * 1.3), bend * Math.sin(t * 1.5 + i * .7), 0], i * 4);
    }
    const pull = PULL * Math.min(1, .25 + loud * 1.1), q = t * .9, e = Math.sin(t * .63) * .9;
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.uniform4fv(at.A, A);
    gl.uniform4fv(at.B, B);
    gl.uniform1f(at.t, t);
    gl.uniform1f(at.core, CORE - Math.min(GIVE, sum / LOBES * GIVE * 3.2));
    gl.uniform1f(at.px, 2.84 / canvas.width);
    gl.uniform3f(at.axis, Math.cos(q) * Math.cos(e) * pull, Math.sin(e) * pull, Math.sin(q) * Math.cos(e) * pull * .6);
    gl.uniform3fv(at.base, skin.slice(0, 3));
    gl.uniform3fv(at.key, skin.slice(3, 6));
    gl.uniform3fv(at.rim, skin.slice(6, 9));
    gl.uniform1f(at.clear, skin[9]);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  function tick(ms) {
    const gap = last ? ms - last : 16;
    last = ms;
    slow = gap > SLOW_MS ? slow + 1 : Math.max(0, slow - 1);
    if (slow > 12 && canvas.width > SIZE_MIN) { canvas.width = canvas.height = Math.max(SIZE_MIN, canvas.width * .75 | 0); slow = 0; }
    step(ms / 1000, Math.min(.033, gap / 1000));
    draw(ms / 1000);
    onLoud?.(loud);
    frame = requestAnimationFrame(tick);
  }

  return {
    listen(v) { level = v; },
    set state(v) { state = v; if (v === "read") level = 0; },
    get lost() { return gl.isContextLost(); },  // 切到后台太久，系统可能把显卡资源收走
    start() { if (!frame) { last = level = loud = slow = 0; SKINS.black.forEach((v, i) => { skin[i] = v; }); frame = requestAnimationFrame(tick); } },
    stop() { cancelAnimationFrame(frame); frame = 0; },
  };
}
