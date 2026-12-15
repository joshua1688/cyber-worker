// 吃经验：做成一件事，做完那一行先冒出「+N 修为」（动画放完就淡掉，平时不占地方），经验珠从那儿飞到助手头像，头像一口吃掉，外圈金色进度环涨一截，
// 头上飘「+N 修为」；窗口关着就飞到右下角的头像。涨满了头顶跳 LEVEL UP，接着放全屏突破（growth.js 等动画放完再放）
import { S } from "./core.js";
import { assist, fab } from "./dom.js";
import { sync } from "./window.js";

const FLY_MS = 700, RING_MS = 500, HOLD_MS = 500;
const MIN_GAIN = 3;  // 环上至少涨这么多（百分比），不然一件小事只涨一两度，看不出来；动画完环就淡掉，顶栏是真实数值

const add = (cls, html = "") => {
  const n = document.createElement("div");
  n.className = cls;
  n.innerHTML = html;
  document.body.append(n);
  return n;
};
const centre = (el) => {
  const r = el.getBoundingClientRect();
  return [r.left + r.width / 2, r.top + r.height / 2, r.width];
};
const shown = (el) => el && el.getClientRects().length && el.getBoundingClientRect().height > 0;

// 做完那一行（最后一个 ✓）后面临时放「+N 修为」，第一次用这个程序做成的标「首次」
function chipOn(points, first) {
  const rows = [...assist.querySelectorAll(".assist-toggle")].filter((r) => shown(r) && r.querySelector(".tick"));
  const row = rows.at(-1);
  if (!row) return null;
  const chip = document.createElement("span");
  chip.className = "xp-chip";
  chip.innerHTML = `+${points} 修为${first ? "<em>首次</em>" : ""}`;
  const tail = row.querySelector("small");  // 「展开」那一截：放在它前面，紧跟着「用时 N 秒」
  if (tail) tail.before(chip);
  else row.append(chip);
  chip.animate([{ opacity: 0, transform: "scale(.8)" }, { opacity: 1, transform: "scale(1)" }], { duration: 200, easing: "ease-out" });
  return chip;
}
const chipOff = (chip) => chip && (chip.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 300 }).onfinish = () => chip.remove());

// 从哪飞、飞到哪：窗口开着 = 做完那一行的「+N 修为」→ 窗口头上的头像；关着 = 头像左上方冒出来 → 右下角头像
function ends(points, first) {
  if (S.open && shown(assist)) {
    const me = assist.querySelector(".assist-me");
    const chip = me && chipOn(points, first);
    if (chip) return [centre(chip), me, chip];
  }
  const face = fab.querySelector(".assist-face") || fab;
  if (!shown(face)) return null;
  const [x, y] = centre(face);
  return [[x - 140, y - 160], face, null];
}

function fly(from, to, done) {
  const orb = add("xp-orb");
  const mx = (from[0] + to[0]) / 2 - 40, my = Math.min(from[1], to[1]) - 50;  // 往上拱一点的弧线
  const at = (t) => [(1 - t) ** 2 * from[0] + 2 * (1 - t) * t * mx + t * t * to[0], (1 - t) ** 2 * from[1] + 2 * (1 - t) * t * my + t * t * to[1]];
  const frames = Array.from({ length: 13 }, (_, k) => {
    const t = k / 12, [x, y] = at(t);
    return { transform: `translate(${x}px, ${y}px) translate(-50%, -50%) scale(${1 - 0.35 * t})`, opacity: k === 12 ? 0.6 : 1 };
  });
  orb.animate(frames, { duration: FLY_MS, easing: "cubic-bezier(.45,0,.75,1)" }).onfinish = () => { orb.remove(); done(); };
}

function ring(target, from, to, up) {
  const [x, y, w] = centre(target), size = w + 18;
  const r = add("xp-ring");
  Object.assign(r.style, { left: `${x - size / 2}px`, top: `${y - size / 2}px`, width: `${size}px`, height: `${size}px` });
  const a = from.levelPct, b = up ? 100 : Math.min(100, Math.max(to.levelPct, a + MIN_GAIN));
  r.style.setProperty("--p", `${a}%`);
  r.style.setProperty("--q", `${a}%`);
  Growth.releasePill();  // 环一涨，顶栏和人格主页的修为条同时跟着涨（同样的时长）
  const began = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - began) / RING_MS), q = a + (b - a) * (1 - (1 - t) ** 3);
    r.style.setProperty("--q", `${q}%`);
    if (t < 1) requestAnimationFrame(step);
    else setTimeout(() => {
      r.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 400 }).onfinish = () => r.remove();
    }, HOLD_MS);
  };
  requestAnimationFrame(step);
}

function float(target, html, cls = "xp-plus", lift = 0) {
  const [x, y, w] = centre(target);
  const n = add(cls, html);
  n.style.left = `${x}px`;
  n.style.top = `${y - w / 2 - 6 - lift}px`;
  n.animate([{ transform: "translate(-50%, -100%)", opacity: 0 }, { transform: "translate(-50%, -130%)", opacity: 1, offset: 0.2 },
    { transform: "translate(-50%, -190%)", opacity: 1, offset: 0.75 }, { transform: "translate(-50%, -220%)", opacity: 0 }],
  { duration: 1100, easing: "ease-out" }).onfinish = () => n.remove();
}

window.addEventListener("cw:xp", (e) => {
  const { points, first, from, to } = e.detail;
  const got = points && ends(points, first);
  if (!got) { Growth.releasePill(); return; }
  const [start, target, chip] = got;
  setTimeout(() => chipOff(chip), FLY_MS + RING_MS + HOLD_MS + 400);  // 头上的字飘完，这一行也收回去
  const up = to.i > from.i;
  setTimeout(() => fly(start, centre(target), () => {
    target.animate([{ transform: "scale(1)" }, { transform: "scale(1.22)" }, { transform: "scale(1)" }], { duration: 320, easing: "ease-out" });
    ring(target, from, to, up);
    sync();  // 头上的境界字跟着变
    float(target, `+${points} 修为`);
    if (up) setTimeout(() => float(target, `LEVEL UP<small>${from.name} → ${to.name}</small>`, "xp-up", 40), 250);
  }), chip ? 250 : 0);  // 先让「+N 修为」冒出来看一眼，珠子再飞
});
