// 在人格主页时涨修为：经验珠打到头像后，角色运功（光圈往里收、身后亮起光柱、浮起来），落地时修为条把要涨的那一段慢慢填实。
// 时间表是 Growth 给的 fill：wait 毫秒后开始填，填 ms 毫秒；顶栏、头像外圈、音效照的是同一份。
"use strict";

const GAIN_LAND = 1050;  // 角色落地的时刻：落地一震，紧接着开始填
const CENTRE_Y = 150, FLOOR_Y = 254;  // 角色中心和地面，舞台 520 高时（css/persona.css 的 .pn-hero、.pn-floor）

const within = (t) => Math.max(0, Math.min(1, t));
const easeOut = (t) => 1 - (1 - t) ** 3;

// 光圈、往上飘的灵气、落地的一圈波纹
function drawGain(stage, big) {
  const canvas = document.createElement("canvas");
  canvas.className = "pn-gain";
  stage.append(canvas);
  const w = stage.clientWidth, h = stage.clientHeight, dpr = Math.min(2, devicePixelRatio || 1);
  canvas.width = w * dpr;
  canvas.height = h * dpr;
  const g = canvas.getContext("2d"), x = w / 2;
  g.scale(dpr, dpr);
  const drop = (stage.querySelector(".pn-hero")?.offsetTop ?? CENTRE_Y) - CENTRE_Y;  // 舞台变高时角色往下挪了多少
  g.translate(0, drop);
  const light = document.documentElement.dataset.theme === "light";
  const [gold, glow] = light ? ["224,150,18", "255,190,60"] : ["245,190,80", "255,240,190"];
  const ring = (y, r, alpha, width, flat = 1) => {
    g.strokeStyle = `rgba(${gold},${alpha})`;
    g.lineWidth = width;
    g.beginPath();
    g.ellipse(x, y, r, r * flat, 0, 0, Math.PI * 2);
    g.stroke();
  };
  const spark = (sx, sy, r, alpha, jade) => {
    const size = r * 2.6, fill = g.createRadialGradient(sx, sy, 0, sx, sy, size);
    fill.addColorStop(0, `rgba(${jade ? "90,225,170" : glow},${alpha})`);
    fill.addColorStop(0.3, `rgba(${jade ? "47,201,142" : gold},${alpha * 0.8})`);
    fill.addColorStop(1, `rgba(${jade ? "47,201,142" : gold},0)`);
    g.fillStyle = fill;
    g.beginPath();
    g.arc(sx, sy, size, 0, Math.PI * 2);
    g.fill();
  };
  const sparks = Array.from({ length: big ? 30 : 18 }, () => ({ dx: (Math.random() - 0.5) * 170, at: 150 + Math.random() * 650, r: 1.6 + Math.random() * 2.4, jade: Math.random() < 0.3 }));
  const began = performance.now();
  const step = (now) => {
    const t = now - began;
    g.clearRect(0, -drop, w, h);
    for (let i = 0; i < 4; i++) {
      const u = within((t - i * 210) / 520);
      if (u > 0 && u < 1) ring(CENTRE_Y, 190 * (1 - u) + 46, 0.75 * Math.sin(Math.PI * u), 1.5 + u * 2);
    }
    for (const s of sparks) {
      const u = within((t - s.at) / 560);
      if (u > 0 && u < 1) spark(x + s.dx * (1 - u * 0.5), FLOOR_Y - u * 200, s.r, Math.sin(Math.PI * u), s.jade);
    }
    const u = within((t - GAIN_LAND) / 650);
    if (u > 0) ring(FLOOR_Y, 60 + 220 * easeOut(u), 0.8 * (1 - u), 4 * (1 - u) + 1, 0.2);
    if (u < 1 && canvas.isConnected) requestAnimationFrame(step);
    else canvas.remove();
  };
  requestAnimationFrame(step);
}

function cultivate(stage, points) {
  const big = points > 50;
  const glow = (cls, frames, duration) => {
    const n = document.createElement("div");
    n.className = cls;
    stage.append(n);
    n.animate(frames, { duration, delay: 150, easing: "ease-in-out" }).onfinish = () => n.remove();
  };
  glow("pn-beam", [{ opacity: 0, transform: "scale(.35,.9)" }, { opacity: 0.85, transform: "none", offset: 0.5 }, { opacity: 0.95, transform: "scale(1.04,1)", offset: 0.72 }, { opacity: 0, transform: "scale(1.25,1.02)" }], 1500);
  glow("pn-pool", [{ opacity: 0, transform: "scale(.4)" }, { opacity: 0.9, transform: "scale(.9)", offset: 0.45 }, { opacity: 1, transform: "none", offset: 0.62 }, { opacity: 0, transform: "scale(1.35)" }], 1800);
  drawGain(stage, big);
  const hero = stage.querySelector(".pn-hero"), at = "translateX(-50%) translateY(-50%)";
  hero.animate([{ transform: at }, { transform: `${at} translateY(-20px)`, offset: 0.75, easing: "cubic-bezier(.6,0,1,1)" }, { transform: `${at} translateY(8px) scale(1.08,.92)`, offset: 0.88 }, { transform: at }], { duration: 1250, easing: "ease-out" });
  hero.animate([{ filter: "brightness(1)" }, { filter: "brightness(1.2)", offset: 0.75 }, { filter: "brightness(1)" }], { duration: 1250, composite: "add" });
  const plus = document.createElement("div");
  plus.className = "pn-gain-plus";
  plus.textContent = `+${Math.round(points)} 修为`;
  stage.append(plus);
  const up = (y, scale = 1) => `translate(-50%, ${y}px) scale(${scale})`;
  plus.animate([{ transform: up(0, 0.6), opacity: 0 }, { transform: up(-8, 1.12), opacity: 1, offset: 0.14 }, { transform: up(-12), opacity: 1, offset: 0.7 }, { transform: up(-26), opacity: 0 }],
    { duration: 1300, delay: GAIN_LAND, easing: "ease-out", fill: "backwards" }).onfinish = () => plus.remove();
}

function xpLanded({ from, to, fill }) {
  const stage = MAIN.querySelector(".pn-stage"), box = stage?.querySelector(".pn-xp"), p = Growth.load();
  if (!box || !p || S.wiz) return;
  const a = Growth.realm(from), up = Growth.realm(to).i > a.i, target = up ? 100 : Growth.realm(to).levelPct;
  const bar = box.querySelector(".pn-track b"), top = box.querySelector(".pn-xp-top"), left = box.querySelector("small"), tag = stage.querySelector(".pn-who .pn-realm");
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches) cultivate(stage, to - from);
  const ghost = document.createElement("i");
  ghost.style.width = `${target}%`;
  bar.before(ghost);
  ghost.animate([{ opacity: 0 }, { opacity: 1, offset: 0.35 }, { opacity: 0.55, offset: 0.65 }, { opacity: 1 }], { duration: 650 });
  bar.style.transition = "none";
  box.animate([{ filter: "none" }, { filter: "drop-shadow(0 0 10px var(--gold))", offset: 0.3 }, { filter: "none" }], { duration: fill.ms + 400, delay: fill.wait, easing: "ease-out" });
  const began = performance.now();
  const step = (now) => {
    if (!bar.isConnected) return;  // 中途整页重画过：画出来的已经是涨完的
    const t = now - began, part = Growth.fillAt(t, fill), xp = from + (to - from) * part, r = up ? a : Growth.realm(xp);
    bar.style.width = `${a.levelPct + (target - a.levelPct) * part}%`;
    top.querySelector("span").innerHTML = xpTop(r, Math.min(xp, r.next ?? xp), to - xp);
    if (left) left.textContent = xpLeft(p, r, Math.min(xp, r.next ?? xp));
    if (top.querySelector("b").textContent !== r.label) {  // 初期 → 中期 这种也跟着变
      for (const el of [top.querySelector("b"), tag]) {
        el.textContent = r.label;
        el.animate([{ transform: "scale(1)" }, { transform: "scale(1.3)" }, { transform: "scale(1)" }], { duration: 450 });
      }
    }
    if (t < fill.wait + fill.ms) { requestAnimationFrame(step); return; }
    ghost.remove();
    bar.style.transition = "";
    const badge = MAIN.querySelector(".pn-badge"), today = Growth.todayGain(p);  // 「今天 +N」跟着变
    if (badge && today) { badge.querySelector("b")?.remove(); badge.insertAdjacentHTML("afterbegin", `<b>今天 +${today}</b>`); }
    if (up || S.logOpen) render();  // 突破了：换成新境界的样子（全屏突破随后放）；最近修炼开着：把新的一条放进去
  };
  requestAnimationFrame(step);
}
