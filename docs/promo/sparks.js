// 盖在画面上的光效：粒子、冲击波、流光、光网格、彩纸。全部由时间算出来，同一秒画出来永远一样
{
const canvas = document.getElementById("fx"), c = canvas.getContext("2d"), W = 1280, H = 720;
const hash = (n) => { const s = Math.sin(n * 78.233) * 43758.5453; return s - Math.floor(s); }, clamp = (x) => Math.min(1, Math.max(0, x));
const out = (x) => 1 - (1 - clamp(x)) ** 3;
function dot(x, y, r, color, a) {
  const g = c.createRadialGradient(x, y, 0, x, y, r); g.addColorStop(0, "#fff"); g.addColorStop(.25, color); g.addColorStop(1, "transparent");
  c.globalAlpha = a; c.fillStyle = g; c.fillRect(x - r, y - r, 2 * r, 2 * r); c.globalAlpha = 1;
}
const FX = {
  // 往外炸开的火星：power 是飞多远
  burst(d, { x, y, n = 40, power = 200, colors = ["#2fcd90", "#8dffd0", "#fff"], life = 1, seed = 1 }) {
    if (d > life) return; c.lineCap = "round";
    for (let i = 0; i < n; i++) {
      const a = 6.283 * hash(i + seed), v = power * (.25 + .75 * hash(i * 3 + seed)), end = life * (.5 + .5 * hash(i * 7 + seed)), k = d / end; if (k >= 1) continue;
      const at = (q) => { const s = v * out(q); return [x + Math.cos(a) * s, y + Math.sin(a) * s + 90 * q * q * d]; }, [px, py] = at(k), [qx, qy] = at(Math.max(0, k - .07));
      c.globalAlpha = (1 - k) ** 1.2; c.strokeStyle = colors[i % colors.length]; c.lineWidth = 1 + 3.4 * hash(i * 11 + seed) * (1 - k); c.beginPath(); c.moveTo(qx, qy); c.lineTo(px, py); c.stroke();
      if (i % 3 === 0) dot(px, py, 9 * (1 - k) + 2, colors[i % colors.length], .7 * (1 - k));
    }
    c.globalAlpha = 1;
  },
  ring(d, { x, y, r = 260, color = "#2fcd90", life = .7, width = 9 }) {
    const k = d / life; if (k > 1) return;
    for (let j = 0; j < 2; j++) { const q = clamp(k - j * .16); if (!q) continue; c.globalAlpha = (1 - q) * (j ? .4 : .9); c.strokeStyle = color; c.lineWidth = width * (1 - q) + .5; c.shadowColor = color; c.shadowBlur = 26; c.beginPath(); c.arc(x, y, r * out(q), 0, 7); c.stroke(); }
    c.shadowBlur = 0; c.globalAlpha = 1;
  },
  flash(d, { color = "#2fcd90", life = .35, a = .5 }) { if (d > life) return; c.globalAlpha = a * (1 - d / life) ** 2; c.fillStyle = color; c.fillRect(0, 0, W, H); c.globalAlpha = 1; },
  // 一道细光越飞越快，击中 x2 就停住，后面的光跟着收进去
  beam(d, { x1, x2, y, life, color = "#ffd76a" }) {
    const k = d / life; if (k > 1.3) return; const at = (q) => x1 + (x2 - x1) * clamp(q) ** 1.7, x = at(k), u = at(k - .5) - (k < .5 ? 300 * (1 - k * 2) : 0), g = c.createLinearGradient(u, 0, x, 0);
    g.addColorStop(0, "transparent"); g.addColorStop(.8, color); g.addColorStop(1, "#fff"); c.fillStyle = g; if (x > u) { c.globalAlpha = .35; c.fillRect(u, y - 5, x - u, 10); c.globalAlpha = 1; c.fillRect(u, y - 2, x - u, 4); }
    if (k < 1) { dot(x, y, 66, color, .9); for (let i = 0; i < 14; i++) { const q = hash(i + 3); dot(at(k - .35 * q), y + (hash(i * 5) - .5) * 44 * q, 6 * (1 - q) + 1, color, .8 * (1 - q)); } }
  },
  // 一颗拖尾的彗星从 x1 跑到 x2
  comet(d, { x1, x2, y, life, color }) {
    const k = d / life; if (k > 1.02) return; const x = x1 + (x2 - x1) * window.rush(k), tail = 40 + 300 * k * (1 - k) * 2, g = c.createLinearGradient(x - tail, 0, x, 0); g.addColorStop(0, "transparent"); g.addColorStop(1, color);
    c.fillStyle = g; c.fillRect(Math.max(x1, x - tail), y - 5, x - Math.max(x1, x - tail), 10); dot(x, y, 34, color, 1);
    for (let i = 0; i < 16; i++) { const q = (d * 2.6 + hash(i + y)) % 1; dot(x - q * 130, y + (hash(i * 5 + y) - .5) * 60 * q, 6 * (1 - q) + 1, color, .8 * (1 - q)); }
  },
  confetti(d, { n = 150, life = 3.2, colors }) {
    if (d > life) return;
    for (let i = 0; i < n; i++) { const side = i % 2 ? 1 : -1, v = 300 + 560 * hash(i), up = 500 + 520 * hash(i + 60), x = W / 2 + side * (W / 2 + 20) - side * v * out(d / 1.5), y = H + 10 - up * d * 1.5 + 330 * d * d * (1 + .5 * hash(i + 8)); c.save(); c.translate(x + 16 * Math.sin(d * 5 + i), y); c.rotate(d * 6 * (hash(i + 2) - .5) + i); c.globalAlpha = clamp((life - d) / .6); c.fillStyle = colors[i % colors.length]; c.fillRect(-6, -9 * Math.abs(Math.cos(d * 7 + i)), 12, 18 * Math.abs(Math.cos(d * 7 + i))); c.restore(); }
  },
  // 往眼前跑的光网格，铺在标题下面
  floor(d, { life, a = .5 }) {
    if (d > life) return; const y0 = 500; c.strokeStyle = "#2fcd90"; c.lineWidth = 1.4; const fade = clamp(d / .25) * clamp((life - d) / .25);
    for (let i = 0; i < 14; i++) { const q = ((i + d * 2.2) % 14) / 14, y = y0 + (H - y0) * q ** 2.4; c.globalAlpha = a * fade * q; c.beginPath(); c.moveTo(0, y); c.lineTo(W, y); c.stroke(); }
    for (let i = -16; i <= 16; i++) { const g = c.createLinearGradient(0, y0, 0, H); g.addColorStop(0, "transparent"); g.addColorStop(1, "#2fcd90"); c.strokeStyle = g; c.globalAlpha = a * fade * .8; c.beginPath(); c.moveTo(W / 2 + i * 34, y0); c.lineTo(W / 2 + i * 190, H); c.stroke(); }
    c.globalAlpha = 1;
  },
};
window.rush = (k) => { k = clamp(k); return k < .5 ? 4 * k ** 3 : 1 - (2 - 2 * k) ** 3 / 2; };   // 起步慢、中间猛、收得住
window.sparks = (T, list) => { c.setTransform(1.5, 0, 0, 1.5, 0, 0); c.clearRect(0, 0, W, H); list.forEach(([at, kind, o]) => { if (T >= at) FX[kind](T - at, o); }); };
}
