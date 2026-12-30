// 「看它做」的画面：把助手正在用的那个窗口取出来，放在画好的风景前面。光标、波纹照旧画在窗口上（live-view.js）
const SHARE = 0.8;    // 窗口最多占画面的几成
const RADIUS = 10;    // 窗口圆角（1920 宽的画面上）
const SKY = [[0, "#16324f"], [0.45, "#3f7f8c"], [0.72, "#f0b98a"], [1, "#f6d3a8"]];
// 三层山：上边、下边的颜色，和山脊的曲线（800 × 500 的画布）
const HILLS = [["#5f8f95", "#a9a894", "M0 330C70 300 110 262 170 270C230 278 260 318 330 306C400 294 430 246 500 262C570 278 640 330 700 318C745 308 780 290 800 284V500H0Z", 262],
  ["#2f6a70", "#5b8a7e", "M0 384C80 352 150 338 230 364C310 390 370 396 450 368C530 340 600 346 670 372C730 394 770 388 800 376V500H0Z", 340],
  ["#17464c", "#0c2a30", "M0 436C110 402 210 418 310 436C420 456 520 420 620 424C700 428 760 446 800 440V500H0Z", 402]];
let kept = null;

// 风景只画一次，大小变了才重画
function landscape(W, H) {
  if (kept?.width === W && kept.height === H) return kept;
  kept = Object.assign(document.createElement("canvas"), { width: W, height: H });
  const c = kept.getContext("2d"), k = Math.max(W / 800, H / 500);
  c.translate((W - 800 * k) / 2, (H - 500 * k) / 2);
  c.scale(k, k);
  const fill = (stops, from, to) => { const g = c.createLinearGradient(0, from, 0, to); for (const [p, v] of stops) g.addColorStop(p, v); return g; };
  c.fillStyle = fill(SKY, 0, 500);
  c.fillRect(0, 0, 800, 500);
  const sun = c.createRadialGradient(610, 300, 0, 610, 300, 190);
  sun.addColorStop(0, "rgba(255,243,214,1)"); sun.addColorStop(0.25, "rgba(255,226,173,.75)"); sun.addColorStop(1, "rgba(255,212,154,0)");
  c.fillStyle = sun;
  c.fillRect(0, 0, 800, 500);
  c.fillStyle = "#fff6e2";
  c.beginPath(); c.arc(610, 300, 26, 0, 7); c.fill();
  for (const [top, low, path, y] of HILLS) { c.fillStyle = fill([[0, top], [1, low]], y, 500); c.fill(new Path2D(path)); }
  return kept;
}

// cast：窗口在画面里的左、上、宽、高（0–1）。返回整张画面摆在哪，光标、波纹照它算位置；还不知道窗口在哪 = null，照平时放整块屏幕
export function drawScene(ctx, W, H, img, cast) {
  if (!cast) return null;
  ctx.drawImage(landscape(W, H), 0, 0);
  const [x, y, w, h] = cast;
  const k = Math.min(W * SHARE / (w * img.width), H * SHARE / (h * img.height));
  const iw = img.width * k, ih = img.height * k, ox = W / 2 - (x + w / 2) * iw, oy = H * 0.47 - (y + h / 2) * ih;
  const r = RADIUS * iw / 1920, box = [ox + x * iw, oy + y * ih, w * iw, h * ih];
  ctx.save();
  ctx.shadowColor = "rgba(4,20,26,.6)"; ctx.shadowBlur = H * 0.09; ctx.shadowOffsetY = H * 0.035;
  ctx.fillStyle = "#1b1d21";
  ctx.beginPath(); ctx.roundRect(...box, r); ctx.fill();
  ctx.restore();
  ctx.save();
  ctx.beginPath(); ctx.roundRect(...box, r); ctx.clip();
  ctx.drawImage(img, ox, oy, iw, ih);
  ctx.restore();
  return { ox, oy, iw, ih };
}
