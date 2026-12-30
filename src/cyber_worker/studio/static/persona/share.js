// 人格页：晒图（1080×1440）：按境界画舞台，存下来或复制
"use strict";

function shareData() {
  if (S.wiz) {
    const c = characterOf(S.wiz), rep = S.wiz.report;
    return { name: c.name, portrait: c.portrait, type: rep.type, summary: rep.summary, verdict: rep.verdict, marks: rep.marks };
  }
  const p = Growth.load();
  const type = p.typeName || titleOf(p).split(" · ")[0];
  const summary = p.summary || (p.type && QUIPS.types[p.type]?.[1]) || "";
  const level = Growth.realm(p.xp).i;
  return { name: p.name, portrait: p.portrait, type, summary, verdict: QUIPS.shareCard.verdicts[level], marks: p.reportMarks || [], level };
}
function wrapText(ctx, text, width) {
  const lines = [];
  let line = "";
  for (const ch of text) {
    if (ctx.measureText(line + ch).width > width) { lines.push(line); line = ch; } else line += ch;
  }
  if (line) lines.push(line);
  return lines;
}

// 项目主页的二维码：每行一个十六进制数，一位一格（由测试按仓库地址核对）
const REPO_QR = "1fcd847f 105dd541 175b765d 1753b85d 174c835d 104ac141 1fd5557f 106300 1059face 1a2a26b6 15fab410 1b261288 573561 4b8b373 dd6a59c 123e3235 cf9eeac 1d1d3277 1edfa219 17294540 1373dff7 102918 1fc6b75c 104e2711 1741f7fa 1743bb8d 1747b7fe 104e246d 1fd0ce74".split(" ").map((r) => parseInt(r, 16));
// 样子和「连手机」的码一样（qr_svg.py）：白底圆角、圆点、圆角定位框，中间放应用图标
function drawQr(g, icon, x, y, size) {
  const n = REPO_QR.length, EYE = 7, half = Math.round(n * 0.1) + 0.5, ink = "#101113";
  const box = (left, top, w, r) => { g.beginPath(); g.roundRect(left, top, w, w, r); };
  g.save();
  g.fillStyle = "#fff"; box(x, y, size, size * 0.073); g.fill();
  const pad = size * 0.09, cell = (size - pad * 2) / n;
  g.translate(x + pad, y + pad);
  g.scale(cell, cell);  // 往下一格是 1
  g.fillStyle = g.strokeStyle = ink;
  g.beginPath();
  REPO_QR.forEach((row, cy) => {
    for (let cx = 0; cx < n; cx++) {
      const eye = ((cx < EYE || cx >= n - EYE) && cy < EYE) || (cx < EYE && cy >= n - EYE);
      const mid = Math.abs(cx + 0.5 - n / 2) < half && Math.abs(cy + 0.5 - n / 2) < half;
      if (eye || mid || !(row >> (n - 1 - cx) & 1)) continue;
      g.moveTo(cx + 0.97, cy + 0.5);
      g.arc(cx + 0.5, cy + 0.5, 0.47, 0, Math.PI * 2);
    }
  });
  g.fill();
  g.lineWidth = 1;
  [[0, 0], [n - EYE, 0], [0, n - EYE]].forEach(([ex, ey]) => {
    box(ex + 0.5, ey + 0.5, 6, 1.8); g.stroke();
    box(ex + 2, ey + 2, 3, 0.9); g.fill();
  });
  const w = n * 0.193, at = (n - w) / 2;
  box(at, at, w, w * 0.265); g.clip();
  g.drawImage(icon, at, at, w, w);
  g.restore();
}
// 晒图的画面，每个境界照人设页的舞台画，只有头像不变灰（晒图要好看，人设页的炼气才是灰的）：炼气素净；筑基绿光；金丹一道、元婴两道金环；化神金圈，光芒在圈里；飞升长光和翅膀
// 晒图 1080×1440（3:4）：小红书竖图的标准比例，朋友圈、微博也不变形。下面的坐标都按 750×1000 写，画的时候放大
const SHARE_PX = 1080, SHARE_W = 750, SHARE_H = 1000;
const SHARE_X = 375, SHARE_Y = 270;
function shareGlow(g, x, y, rx, ry, rgb, alpha) {
  g.save();
  g.translate(x, y);
  g.scale(1, ry / rx);
  const r = g.createRadialGradient(0, 0, 0, 0, 0, rx);
  r.addColorStop(0, `rgba(${rgb},${alpha})`);
  r.addColorStop(1, `rgba(${rgb},0)`);
  g.fillStyle = r;
  g.fillRect(-rx, -rx, rx * 2, rx * 2);
  g.restore();
}
function shareOrbit(g, rx, ry, color) {
  g.save();
  g.lineWidth = 2.5;
  g.strokeStyle = color;
  g.shadowBlur = 14;
  g.shadowColor = color;
  g.beginPath();
  g.ellipse(SHARE_X, SHARE_Y + 6, rx, ry, 0, 0, Math.PI * 2);
  g.stroke();
  g.restore();
}
// 光芒从头像往外射，在标题之前淡完：单独画一层再盖上去，不然会漏到下面的字上
function shareRays(g, rgb, alpha) {
  const R = 470, n = 24;
  const o = document.createElement("canvas");
  o.width = g.canvas.width;
  o.height = g.canvas.height;
  const k = o.getContext("2d");
  const zoom = SHARE_PX / SHARE_W;
  k.scale(zoom, zoom);
  const wedge = (r, t, w) => {
    k.beginPath();
    k.moveTo(0, 0);
    k.lineTo(r * Math.cos(t - w), r * Math.sin(t - w));
    k.lineTo(r * Math.cos(t + w), r * Math.sin(t + w));
    k.closePath();
    k.fill();
  };
  k.translate(SHARE_X, SHARE_Y);
  const body = k.createRadialGradient(0, 0, 150, 0, 0, R);
  body.addColorStop(0, `rgba(${rgb},${alpha})`);
  body.addColorStop(0.55, `rgba(${rgb},${alpha * 0.55})`);
  body.addColorStop(1, `rgba(${rgb},0)`);
  k.fillStyle = body;
  for (let i = 0; i < n; i += 2) wedge(R, i / n * Math.PI * 2, Math.PI / n);
  k.setTransform(zoom, 0, 0, zoom, 0, 0);
  k.globalCompositeOperation = "destination-in";
  const mask = k.createLinearGradient(0, 400, 0, 500);
  mask.addColorStop(0, "#000");
  mask.addColorStop(1, "transparent");
  k.fillStyle = mask;
  k.fillRect(0, 0, SHARE_W, SHARE_H);
  g.drawImage(o, 0, 0, SHARE_W, SHARE_H);
}
function shareWing(g, side) {
  g.save();
  g.translate(SHARE_X + side * 57, SHARE_Y + 6);
  g.scale(side * 5.2, 5.2);
  g.shadowBlur = 14;
  g.shadowColor = "rgba(150,180,255,.7)";
  [[40, 35, 6], [26, 33, 6.5], [11, 29, 6.5], [-5, 24, 6], [-22, 17, 5]].forEach(([a, l, r]) => {
    g.save();
    g.rotate(-a * Math.PI / 180);
    const f = g.createLinearGradient(0, 0, l, 0);
    f.addColorStop(0, "#fff");
    f.addColorStop(0.7, "#e6f0ff");
    f.addColorStop(1, "#c4bcff");
    g.fillStyle = f;
    g.beginPath();
    g.ellipse(l / 2, 0, l / 2, r, 0, 0, Math.PI * 2);
    g.fill();
    g.restore();
  });
  g.restore();
}
function shareStage(g, level, light) {
  const gold = light ? "#c9920f" : "#e8b64c";
  const violet = light ? "170,130,255" : "150,100,255", blue = light ? "110,180,255" : "70,130,240", green = light ? "47,201,142" : "52,211,153";
  if (level >= 2) shareGlow(g, 90, 60, 430, 300, violet, [0, 0, 0.28, 0.5, 0.5, 0.6][level]);
  if (level >= 3) shareGlow(g, 690, 160, 400, 280, blue, [0, 0, 0, 0.42, 0.2, 0.5][level]);
  if (level === 1) shareGlow(g, SHARE_X, 280, 310, 230, green, 0.3);
  if (level >= 1 && level <= 3) shareGlow(g, SHARE_X, 400, 156, 31, green, level === 1 ? 0.55 : 0.4);
  if (level === 2) shareOrbit(g, 185, 44, gold);
  if (level === 3) { shareOrbit(g, 262, 70, gold); shareOrbit(g, 189, 46, gold); }
  if (level === 4) {  // 和人设页一样：光芒都在金圈里面
    const r = 170, step = 20, wide = 8;  // 和舞台一样：每 20 度一道，每道 8 度
    g.save();
    g.beginPath();
    g.arc(SHARE_X, SHARE_Y, r, 0, Math.PI * 2);
    g.clip();
    g.fillStyle = light ? "rgba(214,150,20,.5)" : "rgba(232,182,76,.5)";
    for (let d = 0; d < 360; d += step) {
      const t = d * Math.PI / 180, w = wide / 2 * Math.PI / 180;
      g.beginPath();
      g.moveTo(SHARE_X, SHARE_Y);
      g.lineTo(SHARE_X + r * Math.cos(t - w), SHARE_Y + r * Math.sin(t - w));
      g.lineTo(SHARE_X + r * Math.cos(t + w), SHARE_Y + r * Math.sin(t + w));
      g.closePath();
      g.fill();
    }
    g.restore();
    g.save();
    g.lineWidth = 6;
    g.strokeStyle = gold;
    g.shadowBlur = 40;
    g.shadowColor = gold;
    g.beginPath();
    g.arc(SHARE_X, SHARE_Y, r, 0, Math.PI * 2);
    g.stroke();
    g.restore();
  }
  if (level === 5) {
    shareRays(g, light ? "165,125,245" : "255,235,170", light ? 0.36 : 0.34);
    shareWing(g, -1);
    shareWing(g, 1);
  }
}
// 深色、浅色都适配。d.level：人设页的晒图，跟境界变；新手测试结束那张没有 level，内容始终是最初的样子
async function drawShare(d) {
  const level = d.level ?? null, light = document.documentElement.dataset.theme === "light";
  const ink = light ? "33,29,22" : "255,255,255";
  const W = SHARE_W, H = SHARE_H, gold = light ? "#a97b12" : "#e8b64c", font = '"PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
  const c = document.createElement("canvas");
  c.width = SHARE_PX; c.height = SHARE_PX * H / W;
  const g = c.getContext("2d");
  g.scale(SHARE_PX / W, SHARE_PX / W);
  const bg = g.createLinearGradient(0, 0, W * 0.4, H);
  bg.addColorStop(0, light ? "#fff4d9" : "#2c1f4d"); bg.addColorStop(0.72, light ? "#f8f6f1" : "#0d0e10");
  g.fillStyle = bg; g.fillRect(0, 0, W, H);
  const glow = g.createRadialGradient(W / 2, SHARE_Y + 10, 20, W / 2, SHARE_Y + 10, 310);
  glow.addColorStop(0, `rgba(232,182,76,${level === null ? 0.38 : [0, 0, 0.26, 0.3, 0.4, 0.4][level]})`); glow.addColorStop(1, "rgba(232,182,76,0)");
  g.fillStyle = glow; g.fillRect(0, 0, W, 660);
  if (level !== null) shareStage(g, level, light);
  g.textBaseline = "alphabetic";
  g.fillStyle = `rgba(${ink},.8)`; g.font = `30px ${font}`; g.textAlign = "left";
  const logo = new Image();
  logo.src = "/static/logo.png";
  await logo.decode();
  g.drawImage(logo, 54, 35, 42, 42);
  g.fillText("赛博打工人", 106, 66);
  g.textAlign = "center";
  if (d.portrait?.startsWith("data:")) {
    const img = await new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = no; i.src = d.portrait; });
    g.save(); g.beginPath(); g.arc(W / 2, SHARE_Y, 138, 0, Math.PI * 2); g.clip();
    const s = Math.max(276 / img.width, 276 / img.height);
    g.drawImage(img, W / 2 - img.width * s / 2, SHARE_Y - img.height * s / 2, img.width * s, img.height * s);
    g.restore();
  } else {
    g.font = `210px "Apple Color Emoji", "Segoe UI Emoji", "Noto Color Emoji", ${font}`;
    g.fillStyle = "#fff"; g.fillText(d.portrait || "🤖", W / 2, SHARE_Y + 74);
  }
  g.fillStyle = gold; g.font = `bold 78px ${font}`;
  let size = 78;
  while (g.measureText(d.type).width > W - 90 && size > 40) { size -= 4; g.font = `bold ${size}px ${font}`; }
  g.fillText(d.type, W / 2, 520);
  g.fillStyle = `rgb(${ink})`; g.font = `33px ${font}`;
  let y = 586;
  wrapText(g, d.summary, W - 120).slice(0, 3).forEach((t) => { g.fillText(t, W / 2, y); y += 44; });
  if (d.verdict) {
    g.fillStyle = gold; g.font = `29px ${font}`;
    y += 2;
    wrapText(g, d.verdict, W - 120).slice(0, 2).forEach((t) => { g.fillText(t, W / 2, y); y += 38; });
  }
  y = Math.max(y + 16, 690);
  d.marks.slice(0, 3).forEach(([name, n]) => {
    g.textAlign = "left"; g.fillStyle = `rgba(${ink},.85)`; g.font = `31px ${font}`; g.fillText(name, 70, y);
    g.textAlign = "right"; g.font = `33px ${font}`;
    g.fillStyle = `rgba(${ink},.22)`; g.fillText("★★★★★", W - 70, y);
    const full = g.measureText("★★★★★").width, part = full * n / 5;
    g.save(); g.beginPath(); g.rect(W - 70 - full, y - 40, part, 56); g.clip();
    g.fillStyle = gold; g.fillText("★★★★★", W - 70, y); g.restore();
    y += 44;
  });
  g.textAlign = "left"; g.fillStyle = `rgb(${ink})`; g.font = `bold ${level === null ? 36 : 34}px ${font}`; g.fillText(level === null ? "快来领取你的赛博牛马" : QUIPS.shareCard.lines[level], 70, H - 92);
  g.fillStyle = `rgba(${ink},.65)`; g.font = `27px ${font}`; g.fillText(level === null ? "扫码看看你是哪种牛马" : QUIPS.shareCard.invite, 70, H - 48);
  const appIcon = new Image();
  appIcon.src = "/static/app-icon.png";
  await appIcon.decode();
  drawQr(g, appIcon, W - 70 - 150, H - 184, 150);
  return c;
}
async function openShare() {
  try {
    S.shareCanvas = await drawShare(shareData());
    S.shareUrl = S.shareCanvas.toDataURL("image/png");
  } catch (e) {
    toast("分享图没做出来：换一张形象再试试", true);
    return;
  }
  const d = shareData();
  await ShareDialog.open({ kind: "image", pic: S.shareUrl,
    source: async () => ({ kind: "image", id: await keepShare(), about: `晒自己测出来的人格卡：我是「${d.type}」${d.summary ? `，${d.summary}` : ""}` }),
    alt: `<button type="button" data-command="persona.share_copy">${icon("copy")}复制图片</button>
      <button type="button" data-command="persona.share_save">${icon("download")}保存到电脑</button>` });
}
// 这张图放进图片库：助手去平台上传的就是它
async function keepShare() {
  const blob = await new Promise((ok) => S.shareCanvas.toBlob(ok, "image/png"));
  const res = await fetch(`/api/assistant/attach?name=${encodeURIComponent("分享图.png")}`, { method: "POST", body: blob });
  const got = await res.json().catch(() => ({}));
  if (!res.ok || !got.image) throw new Error(got.detail || "图没存好，再点一次");
  return got.image;
}
function saveShare() {
  const a = document.createElement("a");
  a.href = S.shareUrl;
  a.download = `赛博打工人-${shareData().type}.png`;
  a.click();
  toast("图片保存好了", "info");
}
async function copyShare() {
  try {
    const blob = await new Promise((ok) => S.shareCanvas.toBlob(ok, "image/png"));
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    toast("图片已复制，快去分享吧", "info");
  } catch (e) {
    toast("这个浏览器不让复制图片：点「保存到电脑」吧", true);
  }
}
Commands.on("persona.share", () => { openShare(); return ""; });
// 分享图：没打开就先生成再存 / 复制（助手说「把角色卡存下来」）
const withShare = (fn) => async () => { if (!document.querySelector(".share-dialog")) await openShare(); await fn(); return ""; };
Commands.on("persona.share_save", withShare(saveShare));
Commands.on("persona.share_copy", withShare(copyShare));
