// 吃经验：做成一件事，这件事「做完」那一行先冒出「+N 修为」（动画放完就淡掉，平时不占地方），经验珠从那儿飞到助手头像，头像一口吃掉，外圈金色进度环先亮出要涨的一截、再慢慢填实，
// 头上飘「+N 修为」；那一行不在眼前就从头像旁边冒出来；窗口关着就飞到右下角的头像。涨满了头顶跳 LEVEL UP，接着放全屏突破（growth.js 等填满再放）
import { S } from "./core.js";
import { assist, body, fab } from "./dom.js";
import { sync } from "./window.js";

const FLY_MS = 700, HOLD_MS = 500;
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

const inView = (el) => {  // 在聊天里看得见，没被滚出去
  const r = el.getBoundingClientRect(), box = body.getBoundingClientRect(), y = r.top + r.height / 2;
  return y > box.top && y < box.bottom;
};

// 这件事「做完」那一行后面临时放「+N 修为」，第一次用这个程序做成的标「首次」
function chipOn(points, first, run) {
  if (!run) return null;
  const rows = [...body.querySelectorAll(`[data-run="${CSS.escape(run)}"] .assist-toggle`)].filter((r) => shown(r) && r.querySelector(".tick"));
  const row = rows.at(-1);
  if (!row || !inView(row)) return null;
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

// 从哪飞、飞到哪：窗口开着 = 这件事做完那一行的「+N 修为」（看不见就从头像右下方冒出来）→ 窗口头上的头像；关着 = 头像左上方冒出来 → 右下角头像
function ends(points, first, run) {
  if (S.open && shown(assist)) {
    const me = assist.querySelector(".assist-me");
    if (shown(me)) {
      const chip = chipOn(points, first, run), [x, y] = centre(me);
      return [chip ? centre(chip) : [x + 110, y + 100], me, chip];
    }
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

// 头像外圈：先亮出这次要涨的一段，再照时间表（Growth.releasePill 给的）慢慢填实；线头是圆的
function ring(target, from, to, up, fill, done) {
  const [x, y, w] = centre(target), size = w + 18, r = size / 2 - 2.5;
  const a = from.levelPct, b = up ? 100 : Math.min(100, Math.max(to.levelPct, a + MIN_GAIN));
  const arc = (cls, pct) => `<circle class="${cls}" cx="${size / 2}" cy="${size / 2}" r="${r}" pathLength="100" stroke-dasharray="${pct} 200"/>`;
  const n = add("xp-ring", `<svg width="${size}" height="${size}">${arc("track", 100)}${arc("ghost", b)}${arc("now", a)}</svg>`);
  Object.assign(n.style, { left: `${x - size / 2}px`, top: `${y - size / 2}px` });
  n.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 150 });
  const now = n.querySelector(".now"), began = performance.now();
  const step = (at) => {
    const t = at - began;
    now.setAttribute("stroke-dasharray", `${a + (b - a) * Growth.fillAt(t, fill)} 200`);
    if (t < fill.wait + fill.ms) { requestAnimationFrame(step); return; }
    done();
    setTimeout(() => {
      n.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 400 }).onfinish = () => n.remove();
    }, HOLD_MS);
  };
  requestAnimationFrame(step);
}

function float(target, html, cls = "xp-plus", lift = 0) {
  const [x, y, w] = centre(target);
  const n = add(cls, html);
  const half = n.offsetWidth / 2 + 12;  // 右下角的头像上面放不下整行字：往里挪，不被屏幕边切掉
  n.style.left = `${Math.max(half, Math.min(innerWidth - half, x))}px`;
  const talk = document.querySelector(".greet-bubble")?.getBoundingClientRect();  // 头像正说着话：飘在气泡上面
  n.style.top = `${Math.min(y - w / 2 - 6 - lift, talk?.height ? talk.top + 4 : Infinity)}px`;
  n.animate([{ transform: "translate(-50%, -100%)", opacity: 0 }, { transform: "translate(-50%, -130%)", opacity: 1, offset: 0.2 },
    { transform: "translate(-50%, -190%)", opacity: 1, offset: 0.75 }, { transform: "translate(-50%, -220%)", opacity: 0 }],
  { duration: 1100, easing: "ease-out" }).onfinish = () => n.remove();
}

window.addEventListener("cw:xp", (e) => {
  const { points, first, run, from, to } = e.detail;
  const got = points && ends(points, first, run);
  if (!got) { Growth.releasePill(); return; }
  const [start, target, chip] = got;
  const up = to.i > from.i;
  setTimeout(() => fly(start, centre(target), () => {
    target.animate([{ transform: "scale(1)" }, { transform: "scale(1.22)" }, { transform: "scale(1)" }], { duration: 320, easing: "ease-out" });
    const onStage = document.querySelector(".pn-stage");  // 人格主页：「+N 修为」飘在角色头上（persona/gain.js），这里就不再飘一次
    ring(target, from, to, up, Growth.releasePill(), () => {
      sync();  // 头上的境界字跟着变
      chipOff(chip);
      if (up) float(target, `LEVEL UP<small>${from.name} → ${to.name}</small>`, "xp-up", 40);
    });
    if (!onStage) float(target, `+${points} 修为`);
  }), chip ? 250 : 0);  // 先让「+N 修为」冒出来看一眼，珠子再飞
});
