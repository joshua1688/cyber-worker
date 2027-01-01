// 片子里「视频画面」用的风景：全部现画，w、h 是画布大小，t 是秒
{
const hash = (n) => { const s = Math.sin(n * 127.1) * 43758.5453; return s - Math.floor(s); };
const smooth = (x) => { const i = Math.floor(x), f = x - i, u = f * f * (3 - 2 * f); return hash(i) * (1 - u) + hash(i + 1) * u; };
const rough = (x) => { let y = 0, a = .55; for (let k = 0; k < 5; k++) { y += a * (1 - Math.abs(2 * smooth(x + k * 17) - 1)); x *= 2.1; a *= .48; } return y; };

function sky(c, w, h, colors) {
  const g = c.createLinearGradient(0, 0, 0, h * .8);
  colors.forEach((v, i) => g.addColorStop(i / (colors.length - 1), v));
  c.fillStyle = g; c.fillRect(0, 0, w, h);
}
function glow(c, x, y, r, color) {
  const g = c.createRadialGradient(x, y, 0, x, y, r);
  g.addColorStop(0, color); g.addColorStop(1, "transparent");
  c.fillStyle = g; c.fillRect(x - r, y - r, 2 * r, 2 * r);
}
function ridge(c, w, h, { base, amp, freq, seed, top, bottom, snow }) {
  const ys = [], n = 220;
  for (let i = 0; i <= n; i++) ys.push(h * (base - amp * rough(seed + freq * i / n)));
  const g = c.createLinearGradient(0, h * (base - amp), 0, h);
  g.addColorStop(0, top); g.addColorStop(1, bottom);
  c.fillStyle = g; c.beginPath(); c.moveTo(0, h);
  ys.forEach((y, i) => c.lineTo(w * i / n, y)); c.lineTo(w, h); c.fill();
  if (!snow) return;
  c.fillStyle = snow; c.beginPath();
  ys.forEach((y, i) => c.lineTo(w * i / n, y));
  for (let i = n; i >= 0; i--) {
    const d = Math.max(0, h * (base - amp * .52) - ys[i]);
    c.lineTo(w * i / n, ys[i] + d * (.42 + .3 * smooth(seed + i * .16) + .12 * smooth(seed + i * .6)));
  }
  c.fill();
}
function stars(c, w, h, t) {
  for (let i = 0; i < 90; i++) {
    c.globalAlpha = .35 + .6 * Math.abs(Math.sin(t * 1.4 + i)); c.fillStyle = "#fff";
    const r = w * (.0008 + .0014 * hash(i + 9));
    c.beginPath(); c.arc(w * hash(i), h * .55 * hash(i + 400), r, 0, 7); c.fill();
  }
  c.globalAlpha = 1;
}
function hiker(c, x, y, s, t, color) {
  const q = Math.sin(t * 6) * .16;
  c.save(); c.translate(x, y - Math.abs(q) * s * .15); c.scale(s, s);
  c.strokeStyle = c.fillStyle = color; c.lineCap = "round"; c.lineJoin = "round";
  c.lineWidth = .1; c.beginPath(); c.moveTo(0, -.45); c.lineTo(q, 0); c.moveTo(0, -.45); c.lineTo(-q, 0); c.stroke();
  c.lineWidth = .17; c.beginPath(); c.moveTo(0, -.47); c.lineTo(.05, -.82); c.stroke();
  c.beginPath(); c.roundRect(-.23, -.88, .21, .4, .07); c.fill();
  c.beginPath(); c.arc(.08, -1.02, .1, 0, 7); c.fill();
  c.lineWidth = .06; c.beginPath(); c.moveTo(.05, -.78); c.lineTo(.27, -.55); c.stroke();
  c.lineWidth = .03; c.beginPath(); c.moveTo(.27, -.66); c.lineTo(.27 + q * .5, 0); c.stroke();
  c.restore();
}
function tent(c, x, y, s) {
  glow(c, x, y - s * .3, s * 1.7, "rgba(255,170,70,.45)");
  const g = c.createLinearGradient(0, y - s, 0, y); g.addColorStop(0, "#ffb347"); g.addColorStop(1, "#e2632b");
  c.fillStyle = g; c.beginPath(); c.moveTo(x - s, y); c.quadraticCurveTo(x - s * .25, y - s * .95, x, y - s); c.quadraticCurveTo(x + s * .25, y - s * .95, x + s, y); c.fill();
  c.fillStyle = "#6b2413"; c.beginPath(); c.moveTo(x - s * .22, y); c.lineTo(x, y - s * .72); c.lineTo(x + s * .22, y); c.fill();
}
function city(c, w, h, t, base, tint) {   // 一排排亮着灯的楼
  for (let row = 0; row < 2; row++) for (let i = 0; i < 15; i++) {
    const bw = w * (.05 + .05 * hash(i + row * 31)), x = w * (i / 14) - bw / 2, bh = h * (.16 + .3 * hash(i * 3 + row * 7)) * (row ? .7 : 1), y = h * base - bh;
    c.fillStyle = tint[row]; c.fillRect(x, y, bw, h - y);
    for (let a = 0; a < 5; a++) for (let b = 0; b < 12; b++) { const q = hash(i * 71 + a * 13 + b * 5 + row); if (q < .55 || y + h * (.02 + b * .032) > h * base) continue; c.globalAlpha = .35 + .5 * q * (q > .97 ? Math.abs(Math.sin(t * 2)) : 1); c.fillStyle = q > .8 ? "#ffd58a" : "#8fb9ff"; c.fillRect(x + bw * (.12 + a * .165), y + h * (.02 + b * .032), bw * .09, h * .014); }
    c.globalAlpha = 1;
  }
}
function person(c, x, y, s, color, coat) {   // 只有背影
  c.fillStyle = color; c.beginPath(); c.arc(x, y - s * .9, s * .1, 0, 7); c.fill();
  c.fillRect(x - s * .04, y - s * .84, s * .08, s * .14);
  c.beginPath(); c.moveTo(x - s * .2, y - s * .62); c.quadraticCurveTo(x, y - s * .86, x + s * .2, y - s * .62); c.lineTo(x + s * (coat ? .27 : .17), y - s * (coat ? .22 : .38)); c.lineTo(x - s * (coat ? .27 : .17), y - s * (coat ? .22 : .38)); c.fill();
  c.fillRect(x - s * .13, y - s * .42, s * .11, s * .42); c.fillRect(x + s * .02, y - s * .42, s * .11, s * .42);
}
function fish(c, x, y, s, color) { c.fillStyle = color; c.beginPath(); c.ellipse(x, y, s, s * .34, 0, 0, 7); c.fill(); c.beginPath(); c.moveTo(x - s * .8, y); c.lineTo(x - s * 1.4, y - s * .4); c.lineTo(x - s * 1.4, y + s * .4); c.fill(); c.fillStyle = "#0b1420"; c.beginPath(); c.arc(x + s * .62, y - s * .06, s * .06, 0, 7); c.fill(); }
function stall(c, w, h, t) {   // 夜里的鱼摊
  const y = h * .7; c.fillStyle = "#1a1412"; c.fillRect(0, h * .9, w, h * .1);
  for (let i = 0; i < 9; i++) { c.fillStyle = i % 2 ? "#b3322b" : "#e9e2d4"; c.beginPath(); c.moveTo(w * (.12 + i * .085), h * .24); c.lineTo(w * (.12 + (i + 1) * .085), h * .24); c.lineTo(w * (.09 + (i + 1) * .09), h * .36); c.arc(w * (.135 + i * .09), h * .36, w * .045, 0, Math.PI); c.fill(); }
  c.fillStyle = "#2a1d17"; c.fillRect(w * .13, h * .36, w * .012, h * .56); c.fillRect(w * .86, h * .36, w * .012, h * .56);
  [.28, .5, .72].forEach((x, i) => { const q = x + .004 * Math.sin(t * 1.3 + i); c.strokeStyle = "#111"; c.lineWidth = w * .002; c.beginPath(); c.moveTo(w * x, h * .3); c.lineTo(w * q, h * .45); c.stroke(); glow(c, w * q, h * .46, h * .3, "rgba(255,190,96,.5)"); c.fillStyle = "#ffe6ae"; c.beginPath(); c.arc(w * q, h * .46, h * .018, 0, 7); c.fill(); });
  person(c, w * .5, h * .98, h * .5, "#0a0f18");
  c.fillStyle = "#39546a"; c.fillRect(w * .12, y, w * .76, h * .05); c.fillStyle = "#dcebf5"; c.fillRect(w * .13, y - h * .012, w * .74, h * .03); c.fillStyle = "#1f3242"; c.fillRect(w * .13, y + h * .05, w * .74, h * .2);
  for (let i = 0; i < 9; i++) if (i !== 4) fish(c, w * (.19 + i * .078), y - h * .02, h * .036, i % 3 ? "#7f9db3" : "#c47a5a");
}
const far = { base: .72, amp: .5, freq: 3.1, seed: 4 }, mid = { base: .86, amp: .36, freq: 4.2, seed: 21 }, near = { base: 1.02, amp: .24, freq: 3, seed: 47 };
const KIND = {
  dawn(c, w, h, t) { sky(c, w, h, ["#0b1836", "#3b4a80", "#d9826a"]); stars(c, w, h, t);
    ridge(c, w, h, { ...far, top: "#5a608f", bottom: "#33406b", snow: "#a9a6c9" }); ridge(c, w, h, { ...mid, top: "#27345c", bottom: "#182445" }); ridge(c, w, h, { ...near, top: "#0f1a33", bottom: "#091124" }); hiker(c, w * .24, h * .9, h * .2, 0, "#050a16"); },
  sun(c, w, h, t) { const up = Math.min(1, t / 5); sky(c, w, h, ["#27478a", "#e88f58", "#ffdc93"]); const x = w * .6, y = h * (.32 - .14 * up);
    glow(c, x, y, h * (.6 + .25 * up), "rgba(255,226,150,.95)"); c.fillStyle = "#fffbe8"; c.beginPath(); c.arc(x, y, h * .065, 0, 7); c.fill();
    ridge(c, w, h, { ...far, top: "#c8735a", bottom: "#7a4a62", snow: "#ffd9a8" }); ridge(c, w, h, { ...mid, top: "#6b3f56", bottom: "#3d2a48" }); ridge(c, w, h, { ...near, top: "#2a1c36", bottom: "#140e20" }); hiker(c, w * .24, h * .9, h * .22, 0, "#120a18"); },
  camp(c, w, h, t) { sky(c, w, h, ["#050b1f", "#142a57", "#2f4a7d"]); stars(c, w, h, t); ridge(c, w, h, { ...far, seed: 9, top: "#33497a", bottom: "#1a2a50", snow: "#8fa6d4" }); ridge(c, w, h, { ...near, top: "#111d38", bottom: "#070d1c" }); tent(c, w * .62, h * .9, h * .2); },
  walk(c, w, h, t) { sky(c, w, h, ["#3f86c9", "#9fd0ee", "#e6f4fb"]); ridge(c, w, h, { ...far, seed: 13, top: "#6f8fb3", bottom: "#a9c3d8", snow: "#ffffff" }); ridge(c, w, h, { ...near, base: 1, seed: 60, top: "#f3f8fd", bottom: "#bcd0e2" }); hiker(c, w * (.25 + .05 * t % .5), h * .92, h * .3, t, "#1c2b3d"); },
  fog(c, w, h) { sky(c, w, h, ["#8b949c", "#a3abb1", "#b5bbc0"]); ridge(c, w, h, { ...mid, seed: 80, top: "#99a2a9", bottom: "#8d969d" }); },
  market(c, w, h, t) { sky(c, w, h, ["#070c1c", "#13203f", "#2a3350"]); city(c, w, h, t, .74, ["#0f1a33", "#0a1226"]); stall(c, w, h, t); },
  boss(c, w, h, t) { sky(c, w, h, ["#0a0f24", "#2c2550", "#a8574f"]); city(c, w, h, t, .9, ["#151b3a", "#0d1228"]); c.fillStyle = "#06080f"; c.fillRect(0, h * .9, w, h * .1); glow(c, w * .34, h * .6, h * .42, "rgba(255,140,90,.3)"); person(c, w * .34, h * .93, h * .56, "#05070d", true); },
  harbor(c, w, h, t) { sky(c, w, h, ["#24457a", "#d98a6a", "#ffd39a"]); c.fillStyle = "#35506e"; c.fillRect(0, h * .62, w, h * .38); for (let i = 0; i < 26; i++) { c.fillStyle = "rgba(255,221,170,.35)"; c.fillRect(w * hash(i + 2), h * (.64 + .34 * hash(i + 60)), w * .07, h * .005); } const y = h * (.68 + .006 * Math.sin(t * 2)); c.fillStyle = "#14202f"; c.beginPath(); c.moveTo(w * .28, y); c.lineTo(w * .74, y); c.lineTo(w * .66, y + h * .09); c.lineTo(w * .35, y + h * .09); c.fill(); c.fillRect(w * .55, y - h * .1, w * .11, h * .1); c.fillRect(w * .44, y - h * .3, w * .012, h * .3); c.beginPath(); c.moveTo(w * .46, y - h * .29); c.lineTo(w * .46, y - h * .04); c.lineTo(w * .31, y - h * .04); c.fill(); },
};
window.paint = (canvas, kind, t) => {
  const c = canvas.getContext("2d"); c.setTransform(1, 0, 0, 1, 0, 0); c.clearRect(0, 0, canvas.width, canvas.height);
  KIND[kind](c, canvas.width, canvas.height, t);
};
}
