// 「清日常」那一格的游戏画面：原创的二次元冒险游戏，五项日常各有一个场景。playGame(画布, u) 画出第 u 秒的样子，全部现画
{
const TAU = Math.PI * 2, clamp = (x) => Math.min(1, Math.max(0, x)), part = (t, a, b) => clamp((t - a) / (b - a)), soft = (x) => { x = clamp(x); return x * x * (3 - 2 * x); }, out = (x) => 1 - (1 - clamp(x)) ** 3, hash = (n) => { const s = Math.sin(n * 91.7) * 9301.3; return s - Math.floor(s); };
const START = [0, 2.143, 4.286, 7.5, 9.643], HIT = 1.4, FIGHT = START[2] + .2, OPEN = .95, W = 820, H = 538, GROUND = 432;   // START：五个场景的起点；HIT 从 FIGHT 数起，OPEN 从最后一个场景数起
let c;
const fill = (color, draw) => { c.fillStyle = color; c.beginPath(); draw(); c.fill(); }, line = (color, width, draw) => { c.strokeStyle = color; c.lineWidth = width; c.lineCap = c.lineJoin = "round"; c.beginPath(); draw(); c.stroke(); };
const shape = (d, color, edge) => { const p = new Path2D(d); c.fillStyle = color; c.fill(p); if (edge) { c.strokeStyle = edge; c.lineWidth = 2; c.lineJoin = "round"; c.stroke(p); } };
const oval = (x, y, a, b, color) => fill(color, () => c.ellipse(x, y, a, b, 0, 0, TAU)), at = (x, y, draw, turn = 0, sx = 1, sy = sx) => { c.save(); c.translate(x, y); c.rotate(turn); c.scale(sx, sy); draw(); c.restore(); };
function words(s, x, y, size, color, edge = "#2b2350", width = 6) { c.font = `800 ${size}px -apple-system,"PingFang SC",sans-serif`; c.textAlign = "center"; c.lineJoin = "round"; c.strokeStyle = edge; c.lineWidth = width; c.strokeText(s, x, y); c.fillStyle = color; c.fillText(s, x, y); }

function world(u) {
  let g = c.createLinearGradient(0, 0, 0, GROUND); [[0, "#3f8fe8"], [.6, "#9bd7fb"], [1, "#e9f8ff"]].forEach(([k, v]) => g.addColorStop(k, v)); c.fillStyle = g; c.fillRect(0, 0, W, H);
  [[120, 150, 1.1], [430, 92, .8], [700, 170, 1.2]].forEach(([x, y, s]) => at(x + u * 7 * s, y, () => { c.globalAlpha = .85; [[0, 0, 46, 20], [-34, 8, 34, 14], [38, 7, 40, 15], [8, -14, 28, 19]].forEach((o) => oval(...o, "#fff")); }, 0, s));
  shape("M0 380L90 268L170 340L270 236L380 350L470 280L570 356L690 246L820 350V460H0Z", "#9db8ec"); shape("M0 400L120 330L260 390L400 320L540 392L700 326L820 386V460H0Z", "#7fa6dd");
  at(585, 176 + 5 * Math.sin(u * 1.6), () => { shape("M-78 0Q-50 46 -14 74Q0 92 12 72Q50 44 78 0Z", "#8a7a9c"); shape("M-84 2Q-60 -16 0 -14Q60 -16 84 2Q40 14 0 12Q-44 14 -84 2Z", "#7fd07a"); shape("M-34 -12V-52H-22V-70L-15 -88L-8 -70V-52H8V-84L17 -108L26 -84V-12Z", "#f3f0ff"); shape("M-24 -70L-15 -92L-6 -70ZM6 -84L17 -112L28 -84Z", "#5a7be0"); });   // 天上的浮岛和城堡
  shape(`M0 ${GROUND - 26}Q200 ${GROUND - 62} 420 ${GROUND - 24}T820 ${GROUND - 34}V538H0Z`, "#7ed37a"); shape(`M0 ${GROUND}Q260 ${GROUND - 30} 500 ${GROUND + 2}T820 ${GROUND - 6}V538H0Z`, "#55b86a");
  for (let i = 0; i < 46; i++) { const x = W * hash(i), y = GROUND + 18 + 90 * hash(i + 60), s = Math.sin(u * 2.4 + i) * 3; line("#3f9d58", 2.5, () => { c.moveTo(x, y); c.quadraticCurveTo(x + s, y - 8, x + s * 1.6, y - 15); }); if (i % 4 === 0) oval(x + s * 1.6, y - 17, 4, 4, ["#fff", "#ffd1e8", "#fff2a8"][i % 3]); }
}
function girl(x, y, u, cheer) {   // cheer：不拿剑，从 0 垂着手到 1 举手欢呼； 银紫双马尾、蓝白短斗篷；swing 从 0 到 1 是一刀劈下去
  const swing = soft(part(u, 1.18, HIT)), back = soft(part(u, 1.75, 2.1)), k = swing * (1 - back), wave = Math.sin(u * 4), hop = 3 * Math.sin(u * 5) * (1 - k), hair = "#d9d0ff", shade = "#aa9cec", rim = "#5d4fa3";
  oval(x + 96 * k, y + 4, 50, 11, "#1f5a3a66");
  at(x + 96 * k, y - Math.abs(hop) - 46 * Math.sin(Math.PI * swing) * (1 - back), () => {
    const drift = -18 * k + 6 * wave;
    [[-1, 0], [1, 10]].forEach(([, o]) => shape(`M${-22 + o} -152C${-66 + o + drift} -150 ${-84 + drift} -104 ${-70 + drift * 1.5} -52C${-62 + drift} -70 ${-46 + drift} -84 ${-30 + o} -116Z`, o ? hair : shade, rim));
    shape(`M-22 -98C${-52 + drift} -76 ${-58 + drift * 1.3} -44 ${-50 + drift * 1.3} -26L8 -42L12 -98Z`, "#3c63d8", "#27418f");
    [[-11, -6 * k], [11, 16 * k]].forEach(([p, s]) => { line("#ffe3d3", 13, () => { c.moveTo(p, -44); c.lineTo(p + s, -16); }); line("#fff", 14, () => { c.moveTo(p + s * .6, -26); c.lineTo(p + s, -14); }); shape(`M${p + s - 9} -16H${p + s + 9}L${p + s + 15} 0H${p + s - 9}Z`, "#34458f"); });
    shape("M-19 -100H19L31 -40Q0 -28 -31 -40Z", "#fff", "#6d7fc4"); shape("M-29 -50L-31 -40Q0 -28 31 -40L29 -50Q0 -38 -29 -50Z", "#5a86f2"); shape("M-19 -100H19L12 -78H-12Z", "#5a86f2"); shape("M0 -86L-12 -94V-78ZM0 -86L12 -94V-78Z", "#ff7fae");
    if (cheer !== undefined) [-1, 1].forEach((d) => { const a = 4 * Math.sin(u * 7 + d) * cheer + 52 * (1 - cheer); line("#fff", 13, () => { c.moveTo(d * 15, -90); c.lineTo(d * 31, -104 + a * .7); }); line("#ffe3d3", 11, () => { c.moveTo(d * 31, -104 + a * .7); c.lineTo(d * 41, -122 + a); }); });
    else at(17, -90, () => {   // 握剑的手和剑
      line("#fff", 13, () => { c.moveTo(0, 0); c.lineTo(20, 4); }); line("#ffe3d3", 11, () => { c.moveTo(20, 4); c.lineTo(34, 2); }); c.translate(36, 2); c.rotate(-1.15 + 1.9 * k + .06 * wave);
      line("#ffd76a", 7, () => { c.moveTo(-8, 0); c.lineTo(8, 0); }); line("#ffd76a", 7, () => { c.moveTo(9, -13); c.lineTo(9, 13); }); shape("M12 -7L98 -5L114 0L98 5L12 7Z", "#e8fbff", "#4aa6d8"); line("#7fe0ff", 3, () => { c.moveTo(16, 0); c.lineTo(98, 0); });
    }, .1 + .5 * k);
    at(2, -132, () => {   // 头
      oval(0, 0, 37, 36, shade); oval(3, 6, 31, 29, "#ffeadd"); [-9, 19].forEach((e) => { const shut = u % 2.6 > 2.5; if (shut) line(rim, 3, () => c.arc(e, 9, 6, .2, 2.9)); else { oval(e, 8, 6.6, 9.4, "#4a3a9c"); oval(e, 11, 5, 5.5, "#8f7bff"); oval(e - 2, 4, 2.6, 3.4, "#fff"); } line(rim, 3.2, () => { c.moveTo(e - 8, 1); c.quadraticCurveTo(e, -5, e + 8, 1); }); });
      oval(-15, 19, 5.5, 3, "#ff9fb0aa"); oval(26, 19, 5, 3, "#ff9fb0aa"); if (k > .2) oval(6, 24, 5, 5.5, "#d9566e"); else line("#c25a6c", 2.4, () => c.arc(6, 20, 5, .3, 2.8));
      shape("M-38 6C-42 -30 -18 -46 6 -44C32 -42 44 -20 38 8C36 -4 31 -12 25 -16C26 -8 24 -3 20 1C19 -8 14 -15 8 -18C7 -8 1 -1 -7 3C-7 -4 -9 -9 -13 -12C-17 -3 -25 0 -28 4C-28 12 -31 18 -34 21Q-38 14 -38 6Z", hair, rim); line("#f6f2ff", 4, () => c.arc(2, -8, 27, -2.2, -1.2));
      line(hair, 4, () => { c.moveTo(4, -43); c.quadraticCurveTo(14, -62, 24 + 2 * wave, -52); }); [[-29, -25], [31, -25]].forEach(([a, b]) => { shape(`M${a} ${b}L${a - 13} ${b - 10}V${b + 9}ZM${a} ${b}L${a + 13} ${b - 10}V${b + 9}Z`, "#ff7fae", "#b84a7a"); });
    }, .05 * wave - .06 * k);
  }, .08 * k);
}
function slime(x, y, s, color, dark, u, i) {
  const gone = part(u, HIT + .04, HIT + .3); if (gone >= 1) return; const b = Math.sin(u * 6 + i * 2) * .07, hurt = u >= HIT;
  oval(x, y + 3, 46 * s, 9 * s, "#1f5a3a55"); c.globalAlpha = 1 - gone;
  at(x + 40 * gone, y, () => { shape("M-46 0C-52 -34 -26 -60 0 -72C26 -60 52 -34 46 0Q0 10 -46 0Z", hurt ? "#fff" : color, dark); if (hurt) return; c.globalAlpha = .45; oval(-18, -38, 8, 13, "#fff"); c.globalAlpha = 1; [-16, 8].forEach((e) => { oval(e, -24, 5, 7.5, "#23304d"); oval(e - 1.5, -27, 1.8, 2.4, "#fff"); line("#23304d", 3.5, () => { c.moveTo(e - 7, e < 0 ? -39 : -34); c.lineTo(e + 7, e < 0 ? -34 : -39); }); }); line("#23304d", 3, () => c.arc(-4, -8, 6, Math.PI + .3, TAU - .3)); }, 0, s * (1 + b + .4 * gone), s * (1 - b));
  c.globalAlpha = 1;
}
function chest(x, y, u, size) {
  const open = out(part(u, OPEN, OPEN + .2)), shake = u > OPEN - .3 && u < OPEN ? 3 * Math.sin(u * 90) : 0;
  oval(x, y + 4, 56 * size, 10 * size, "#1f5a3a66");
  at(x + shake, y, () => {
    if (open) { const g = c.createLinearGradient(0, -40, 0, -200); g.addColorStop(0, "#fff3b0ee"); g.addColorStop(1, "#ffd76a00"); c.globalAlpha = open * (.75 + .15 * Math.sin(u * 12)); c.fillStyle = g; c.beginPath(); c.moveTo(-40, -38); c.lineTo(-100, -200); c.lineTo(100, -200); c.lineTo(40, -38); c.fill(); c.globalAlpha = 1; }
    at(0, -38 - 14 * open, () => shape("M-46 0V-10Q-44 -34 0 -34T46 -10V0Z", "#c9743a", "#6b3518"), -.28 * open);
    shape("M-46 -38H46V0H-46Z", "#a95a2b", "#6b3518"); shape("M-46 -38H46V-29H-46ZM-34 -38H-25V0H-34ZM25 -38H34V0H25Z", "#ffd76a"); oval(0, -26, 9, 10, "#fff2b8"); oval(0, -26, 4, 5, "#a95a2b");
  }, 0, size);
}
const gem = (x, y, s) => at(x, y, () => { shape("M-12 -8L-6 -15H6L12 -8L0 13Z", "#6fd3ff", "#2a78c8"); shape("M-5 -8H5L0 13Z", "#d5f4ff"); }, 0, s);

const box = (x, y, w, h, r, color, edge) => { fill(color, () => c.roundRect(x, y, w, h, r)); if (edge) line(edge, 3, () => c.roundRect(x, y, w, h, r)); };
const wash = (stops) => { const g = c.createLinearGradient(0, 0, 0, H); stops.forEach(([k, v]) => g.addColorStop(k, v)); c.fillStyle = g; c.fillRect(-20, -20, W + 40, H + 40); };
const tick = (x, y, s, color) => line(color, 5 * s, () => { c.moveTo(x - 9 * s, y); c.lineTo(x - 2 * s, y + 8 * s); c.lineTo(x + 11 * s, y - 8 * s); });
const press = (d, x, y, w, word, color = "#ffb02e") => { const k = 1 - .1 * Math.sin(Math.PI * part(d, 0, .22)); at(x, y, () => { box(-w / 2, -26, w, 52, 26, d > 0 ? "#8b97ad" : color, "#fff"); words(word, 0, 9, 25, "#fff", "#5a3a10", 4); }, 0, k); };

function signIn(u) {   // 七日签到：前六天盖过了，今天这格盖上大章
  world(u); girl(216, 474, u + 10, out(part(u, 1.1, 1.3))); box(310, 84, 486, 412, 26, "#fffaf0f2", "#f0b64c"); words("七日签到", 553, 134, 36, "#ff8a3d", "#fff", 8);
  for (let i = 0; i < 6; i++) { const x = 334 + i % 3 * 98, y = 162 + Math.floor(i / 3) * 158; box(x, y, 88, 146, 14, "#e6efe2"); words(`第 ${i + 1} 天`, x + 44, y + 32, 20, "#7b8b80", "#e6efe2", 2); gem(x + 44, y + 68, 1.2); tick(x + 44, y + 114, 1.3, "#35b57c"); }
  box(634, 162, 138, 304, 18, "#fff0bd", "#ffb02e"); words("第 7 天", 703, 204, 30, "#e0701c", "#fff", 5); [[703, 262, 2.6], [676, 318, 1.7], [730, 318, 1.7]].forEach((x) => gem(...x)); words("+60", 703, 368, 34, "#2f86d6", "#fff", 6);
  const k = part(u, .95, 1.1); if (k > 0) at(703, 421, () => { c.globalAlpha = k; line("#e5433d", 6, () => c.roundRect(-62, -32, 124, 64, 12)); words("已签到", 0, 12, 33, "#e5433d", "#fff0bd", 5); c.globalAlpha = 1; }, -.16, 2.4 - 1.4 * out(k));
}
function supper(u) {   // 酒馆里吃一碗，体力回满
  wash([[0, "#6b3f2a"], [1, "#a8683d"]]); for (let i = 0; i < 9; i++) line("#5a3322", 3, () => { c.moveTo(i * 104, 0); c.lineTo(i * 104, 400); });
  box(596, 116, 150, 130, 14, "#27366e", "#4a2a1c"); [[630, 150], [672, 188], [716, 146], [650, 220]].forEach(([x, y]) => oval(x, y, 2.5, 2.5, "#fff")); line("#4a2a1c", 6, () => { c.moveTo(671, 116); c.lineTo(671, 246); });
  const glow = c.createRadialGradient(440, 110, 8, 440, 110, 260); glow.addColorStop(0, "#ffd98acc"); glow.addColorStop(1, "#ffd98a00"); c.fillStyle = glow; c.fillRect(0, 0, W, H); line("#3b2116", 4, () => { c.moveTo(440, 0); c.lineTo(440, 78); }); shape("M418 104Q440 60 462 104Z", "#ffcf5c", "#7a4a1c");
  girl(300, 452, u + 10, out(part(u, 1.1, 1.3))); fill("#7a4526", () => c.rect(-20, 424, W + 40, 130)); fill("#94572f", () => c.rect(-20, 412, W + 40, 20));
  at(560, 420, () => { const left = 1 - part(u, .85, 1.5); oval(0, 4, 104, 10, "#4a281855"); shape("M-92 -66H92Q84 -6 40 0H-40Q-84 -6 -92 -66Z", "#f4f0ff", "#8b7bc4"); shape("M-88 -48H88L85 -36H-85Z", "#ff7f6a"); oval(0, -66, 92, 20, "#d9d0f2"); if (left > 0) { c.globalAlpha = left; oval(0, -67, 80, 15, "#f2a33c"); [[-38, -72, "#fff"], [8, -76, "#e8583f"], [44, -70, "#7ccf5a"]].forEach(([x, y, k]) => oval(x, y, 17, 10, k)); oval(-38, -73, 7, 5, "#ffc62e"); c.globalAlpha = 1; } for (let i = 0; i < 3; i++) { const q = (u * .7 + i / 3) % 1; c.globalAlpha = .5 * Math.sin(Math.PI * q); line("#fff", 7, () => { const x = -40 + i * 40, y = -92 - 60 * q; c.moveTo(x, y); c.quadraticCurveTo(x + 14, y - 14, x, y - 28); }); c.globalAlpha = 1; } });
  const full = soft(part(u, .85, 1.45)); box(426, 284, 270, 34, 17, "#2b1a14d9", "#fff"); box(431, 289, 26 + 234 * full, 24, 12, full > .99 ? "#4fe08f" : "#ffc62e"); words(`体力 ${Math.round(20 + 140 * full)} / 160`, 561, 310, 22, "#fff", "#4a2a1c", 5);
  if (u > 1.4) { const k = out(part(u, 1.4, 1.6)); at(562, 262, () => words("满血复活", 0, 0, 40, "#8dffb8", "#1d6b45", 8), -.06, 1.6 - .6 * k); }
  press(u - .8, 668, 480, 150, u > .8 ? "吃饱了" : "开饭");
}
function cave() {
  wash([[0, "#1b1440"], [.7, "#4a2f86"], [1, "#2a1d56"]]); shape("M0 0H820V60L770 130L720 66L650 160L590 58L500 110L430 40L340 120L270 50L180 140L110 60L50 150L0 80Z", "#120d2e"); shape("M0 400L60 300L130 380L220 270L330 400L480 310L600 400L720 280L820 390V470H0Z", "#33216a");
  fill("#3d2b78", () => c.rect(-20, GROUND - 30, W + 40, 150)); fill("#4d3892", () => c.rect(-20, GROUND - 30, W + 40, 10)); [[330, 340, 1], [770, 330, 1.2], [300, 372, .6]].forEach(([x, y, s]) => at(x, y, () => { shape("M-16 60L-22 0L-10 -34L2 0V60Z", "#7fe0ff", "#3f8fd0"); shape("M0 60L4 10L16 -14L26 14L20 60Z", "#c79bff", "#7a52c8"); }, 0, s));
}
function dungeon(d) {
  const u = d - (FIGHT - START[2]), jolt = u > HIT && u < HIT + .25 ? 7 * (1 - (u - HIT) / .25) : 0; c.save(); c.translate(jolt * Math.sin(u * 95), jolt * Math.cos(u * 83));
  cave(); [[590, 170], [360, 180]].forEach(([x, y], i) => { const f = 1 + .12 * Math.sin(d * 17 + i * 2), g = c.createRadialGradient(x, y, 4, x, y, 120); g.addColorStop(0, "#ffb347aa"); g.addColorStop(1, "#ffb34700"); c.fillStyle = g; c.fillRect(x - 120, y - 120, 240, 240); line("#6b4a2c", 9, () => { c.moveTo(x, y + 14); c.lineTo(x, y + 60); }); at(x, y + 14, () => { shape("M-15 0Q-20 -22 0 -46Q20 -22 15 0Z", "#ff9a3c"); shape("M-8 0Q-10 -12 0 -26Q10 -12 8 0Z", "#fff0a0"); }, 0, f); });
  c.translate(-48, 0); slime(556, GROUND - 8, .8, "#ffb45e", "#b5682a", u, 1); slime(700, GROUND - 2, .85, "#ff8fb4", "#b04a74", u, 2); slime(632, GROUND + 26, 1.5, "#58d6c4", "#1f8a86", u, 0); girl(392, GROUND + 30, u);
  const s = u - 1.24; if (s > 0 && s < .42) { const k = s / .42; c.globalAlpha = 1 - k; at(560, 356, () => { for (let i = 0; i < 3; i++) { const a = -1.9 + 3.1 * out(k * 1.8), r = 128 - i * 15; line(["#fff", "#aef0ff", "#5fc8ff"][i], 20 * (1 - k) + 2, () => c.arc(0, 0, r, a - 1.7, a)); } }, .1); c.globalAlpha = 1; }   // 刀光
  const h = u - HIT; if (h > 0 && h < .9) { for (let i = 0; i < 34; i++) { const a = TAU * hash(i), v = 60 + 190 * hash(i + 50), k = out(h / .8); c.globalAlpha = 1 - h / .9; oval(632 + Math.cos(a) * v * k, 372 + Math.sin(a) * v * k + 80 * h * h, 7 * (1 - k) + 2, 7 * (1 - k) + 2, ["#58d6c4", "#fff", "#ffd76a"][i % 3]); } c.globalAlpha = 1; }
  [["暴击 9527", 632, 268, 46, "#ffd76a", 0], ["2333", 748, 214, 30, "#fff", .07], ["6666", 728, 322, 30, "#fff", .12]].forEach(([w, x, y, z, color, wait]) => { const e = h - wait; if (e < 0 || e > .8) return; c.globalAlpha = part(.8 - e, 0, .2); at(x, y - 44 * out(e / .8), () => words(w, 0, 0, z, color, "#c2413a", 7), 0, 1.7 - .7 * out(e / .16)); c.globalAlpha = 1; });
  c.restore();
  if (h < .5) { words("史莱姆王", 470, 38, 19, "#fff", "#23304d", 5); box(330, 48, 280, 13, 7, "#0d0a20cc"); box(332, 50, Math.max(9, 276 * (1 - out(h / .25))), 9, 5, "#ff5d6c"); }
  if (h > .85) at(560, 236, () => words("副本通关", 0, 0, 62, "#ffd76a", "#7a3d10", 11), 0, 1.7 - .7 * out((h - .85) / .2));
  [["普", 760, 470, 34, "#ffffff"], ["技", 680, 492, 27, "#7fe0ff"], ["爆", 742, 392, 27, "#ffb45e"]].forEach(([w, x, y, r, color], i) => { const down = i === 1 && u > 1.15 ? 1 - .16 * Math.sin(Math.PI * part(u, 1.15, 1.35)) : 1; at(x, y, () => { fill("#16223cb0", () => c.arc(0, 0, r, 0, TAU)); line(color, 3, () => c.arc(0, 0, r, 0, TAU)); words(w, 0, r * .3, r * .85, color, "#16223c", 3); if (i === 1 && u > 1.15) line("#ffffff", 5, () => c.arc(0, 0, r, -Math.PI / 2, -Math.PI / 2 + TAU * part(u, 1.15, 3))); }, 0, down); });
}
function mail(u) {   // 傍晚的邮箱：点一下，三封信依次拆开领走
  wash([[0, "#6a5acd"], [.5, "#f39ac0"], [1, "#ffd9a8"]]); oval(690, 330, 70, 70, "#fff1c4"); shape("M0 420L140 330L300 410L470 320L640 410L820 340V538H0Z", "#9a6cb8"); shape("M0 460Q240 410 480 460T820 450V538H0Z", "#6f4f9c"); girl(216, 474, u + 10, out(part(u, 1.1, 1.3)));
  box(310, 84, 486, 412, 26, "#fffaf0f2", "#c98be0"); words("邮箱", 553, 134, 36, "#9a5ad0", "#fff", 8);
  ["维护补偿", "好友送的礼物", "周末福利"].forEach((w, i) => { const y = 156 + i * 86, k = out(part(u, 1 + i * .17, 1.25 + i * .17)); box(334, y, 438, 74, 16, k > .5 ? "#e6efe2" : "#fff", "#e4d3ee"); at(382, y + 40, () => { shape("M-30 -20H30V20H-30Z", "#ffe3a8", "#c98a3c"); if (k > 0) { shape(`M-22 ${-14 - 20 * k}H22V6H-22Z`, "#fff", "#b9a7c9"); shape("M-30 -20L0 6L30 -20V20H-30Z", "#ffd37a", "#c98a3c"); } else { shape("M-30 -20L0 6L30 -20Z", "#ffd37a", "#c98a3c"); oval(0, 3, 6, 6, "#e5433d"); } }); c.font = '800 24px -apple-system,"PingFang SC",sans-serif'; c.textAlign = "left"; c.fillStyle = "#4b3a5c"; c.fillText(w, 428, y + 47); if (k > .5) { tick(738, y + 38, 1.3, "#35b57c"); } else gem(738, y + 38, 1.4); });
  press(u - .85, 553, 454, 200, u > .85 ? "全收下了" : "一键领取", "#b06be0");
}
function bounty(u) {   // 活跃度涨满，开大宝箱
  world(u + 6); girl(330, GROUND + 40, u + 10, out(part(u, OPEN, OPEN + .2))); const full = soft(part(u, .15, .75)); box(330, 84, 440, 34, 17, "#16223cd9", "#fff"); box(335, 89, 24 + 406 * full, 24, 12, "#ffc62e"); words(`活跃度 ${Math.round(100 * full)} / 100`, 550, 110, 22, "#fff", "#5a3a10", 5); chest(590, GROUND + 50, u, 1.9);
  for (let i = 0; i < 18; i++) { const k = part(u, OPEN + .05 + i * .035, OPEN + .75 + i * .035); if (k <= 0 || k >= 1) continue; const e = k * k, x = 590 + (hash(i) - .5) * 260 * Math.sin(Math.PI * k), y = 390 - 110 * Math.sin(Math.PI * k); gem(x + (692 - x) * e, y + (39 - y) * e, 1.6 - .6 * e); }
  if (u > OPEN + .35) at(565, 196, () => words("奖励全领", 0, 0, 58, "#ffd76a", "#7a3d10", 11), 0, 1.7 - .7 * out((u - OPEN - .35) / .2));
}
const SCENES = [signIn, supper, dungeon, mail, bounty];

window.GAME = { START, HIT: FIGHT + HIT, OPEN: START[4] + OPEN, DONE: [1.1, START[1] + 1.45, FIGHT + HIT + .05, START[3] + 1.4, START[4] + OPEN + .05] };   // DONE：五项任务各在第几秒打上勾
window.playGame = (canvas, u) => {
  c = canvas.getContext("2d"); c.setTransform(canvas.width / W, 0, 0, canvas.height / H, 0, 0); const n = Math.max(0, START.findLastIndex((s) => u >= s)), slide = n ? out((u - START[n]) / .28) : 1;
  if (slide < 1) { c.save(); c.translate(-W * .3 * slide, 0); SCENES[n - 1](START[n] - START[n - 1]); c.restore(); }   // 下一个场景从右边推进来
  c.save(); c.beginPath(); c.rect(W * (1 - slide), 0, W, H); c.clip(); c.translate(W * (1 - slide), 0); SCENES[n](u - START[n]); c.restore();
  box(668, 18, 134, 40, 20, "#16223cd9"); gem(692, 39, .95);
};
}
