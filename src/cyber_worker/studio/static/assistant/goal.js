// 直播画面上的目标卡片和标注：要做什么、进度、等你、重试，找到的地方圈出来
import { note } from "./bubbles.js";
import { toYou } from "./chain.js";
import { active, el, esc, S, SCENE } from "./core.js";
import { canvas, live } from "./dom.js";
import { fresh } from "./voice.js";
import { calmMotion } from "./window.js";

// ---------- 任务卡片（objective tracker）和画面标注（callout） ----------
// 都画在直播画面自己的坐标里：按 1920 宽的录像画面排好，整层跟着画面等比缩放。
// 录像（场景页）和你看的直播窗不管多大都是同一份、一模一样
const OV_W = 1920;  // 排版用的画面宽度（高按画面比例）
const CARD = { x: 28, y: 48, w: 340, gap: 16 };  // 卡片在左上角（菜单栏下面）
const MARK_MS = 15000, MARK_FADE = 400, MOMENT_MS = 1600;  // 游戏高光只闪一下  // 一条标注最多留多久（平时后台按读完要几秒收掉，这里只是保险）、淡出多久
const NOTE_W = 250;  // 便签宽
const WATERMARK = { w: 380, h: 120 };  // 录像右上角的水印：便签、卡片不压它
const CAP_TOP = 0.76;  // 底部字幕大约从这里往下（画面高的比例）
const TARGET_IC = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2.4"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1" fill="currentColor"/></svg>`;
// 清单前的小圈：外圈和里面的勾 / 点画在同一张图里，缩放、落在半个像素上也一起动，不会错开（录像里曾偏 1 像素）
const partMark = (st) => `<svg class="gl-m" viewBox="0 0 16 16" aria-hidden="true">${
  st === "ok" ? `<circle cx="8" cy="8" r="8" class="f"/><path d="M4.6 8.3l2.3 2.3 4.6-4.9" class="c"/>`
  : `<circle cx="8" cy="8" r="7.25" class="r"/>${st === "now" ? `<circle cx="8" cy="8" r="3.5" class="f"/>` : ""}`}</svg>`;
const CHECK_IC = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="3"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>`;
const CROSS_IC = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="3"><path d="M6 6l12 12M18 6L6 18"/></svg>`;
const STOP_IC = `<svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>`;
export const over = el(`<div class="lv-over" aria-hidden="true" hidden><div class="lv-stage"><img class="lv-wm" alt="" hidden><div class="lv-marks"></div><div class="ga" hidden></div></div></div>`);
live.append(over);
const stage = over.querySelector(".lv-stage"), goalCard = over.querySelector(".ga"), marksLayer = over.querySelector(".lv-marks");
export const G = { run: "", n: -1, text: "", side: "", got: 0, sec: 0, ended: false, timer: 0, upd: 0, shown: new Map(), notes: [] };
const ovH = () => Math.round(OV_W / (S.ratio || 16 / 9));
// 画面画在画布的哪一块（画布像素）→ 标注层放到同一块上、按比例缩放。
// 标注层只有一份，跟着正在画的那块画布走：直播窗，或手机聊天里任务卡片的小画面
export function placeOver(ox, oy, iw, ih, on = canvas) {
  const k = on.width / (on.getBoundingClientRect().width || 1) || 1;
  const key = [ox, oy, iw, ih, on.offsetLeft, on.offsetTop, k].map((v) => Math.round(v)).join(",");
  if (over.parentElement !== on.parentElement) { on.after(over); over.dataset.at = ""; }
  over.hidden = false;
  if (over.dataset.at === key) return;
  over.dataset.at = key;
  Object.assign(over.style, { left: `${on.offsetLeft + ox / k}px`, top: `${on.offsetTop + oy / k}px`, width: `${iw / k}px`, height: `${ih / k}px` });
  stage.style.height = `${ovH()}px`;
  stage.style.transform = `scale(${iw / k / OV_W})`;
  placeWatermark();
}
// 右上角的水印：和录像里同一张图、同一个位置、同样的透明度（录像的场景页不画，录像由后台加，免得叠两层）
const wm = over.querySelector(".lv-wm");
function placeWatermark() {
  if (SCENE) return;
  const h = ovH();
  if (wm.dataset.h === String(h)) return;
  wm.dataset.h = String(h);
  api("GET", `/api/assistant/watermark?w=${OV_W}&h=${h}`).then((m) => {
    if (wm.dataset.h !== String(h)) return;
    Object.assign(wm.style, { left: `${m.x}px`, top: `${m.y}px`, opacity: m.opacity });
    wm.src = m.src;
    wm.hidden = false;
  }).catch(() => { /* 没有水印不影响看 */ });
}
const clock = (t) => { const m = Math.floor(t / 60), x = Math.floor(t % 60); return `${m}:${String(x).padStart(2, "0")}`; };
function tickGoal() {
  const t = G.ended ? G.sec : G.sec + (performance.now() - G.got) / 1000;
  const el2 = goalCard.querySelector(".ga-t");
  if (el2) el2.textContent = clock(t);
}
const hit = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
const winRect = (d) => d?.window ? { x: d.window[0] * OV_W, y: d.window[1] * ovH(), w: d.window[2] * OV_W, h: d.window[3] * ovH() } : null;
// 卡片放哪：总在左上角（菜单栏下面），压住窗口左边一点没关系（设计图就是这样）。
// 只有程序窗口把左上角整个盖住（铺满屏幕，左上角那一块就是程序自己的内容，比如游戏的分数）才缩成一行胶囊
function placeCard(d) {
  const win = winRect(d);
  const covered = !!win && win.x <= CARD.x + 8 && win.y <= CARD.y + 8;
  goalCard.classList.toggle("pill", covered);
  goalCard.style.left = `${CARD.x}px`;
  goalCard.style.top = `${CARD.y}px`;
  return { x: CARD.x, y: CARD.y, w: goalCard.offsetWidth || CARD.w, h: goalCard.offsetHeight || 120 };
}
export function renderGoal() {
  const d = S.run?.data;
  const show = !!d && !!d.task && !!d.objective;
  goalCard.hidden = !show;
  if (!show) { clearInterval(G.timer); G.timer = 0; renderMarks(null); return; }
  const status = d.status;
  const ended = !active(d), waiting = status === "waiting";
  const st = ended ? ({ failed: "failed", stopped: "stopped" }[status] || "done") : waiting ? "wait" : "";
  const label = { done: "已完成", failed: "没做成", stopped: "已停下", wait: "等你回答" }[st] || "任务目标";
  const ic = { done: CHECK_IC, failed: CROSS_IC, stopped: STOP_IC }[st] || TARGET_IC;
  const fresh = G.run !== d.id;
  const updated = !fresh && d.objective_n > G.n && G.n >= 1 && G.text && G.text !== d.objective && !calmMotion();
  const old = G.text;
  G.run = d.id; G.n = d.objective_n; G.text = d.objective;
  G.sec = d.sec || 0; G.got = performance.now(); G.ended = ended;
  const p = d.progress;
  const bump = !!p?.side && p.side !== G.side && !fresh && !calmMotion();
  G.side = p?.side || "";
  // 最多四行：标题、目标、再加两样，挤的时候 等你回答 > 进度 > 在重试
  // 等你回答：只放它问的那一句（回答里常先列一大段，问题在最后）
  const asked = (d.note || "").split(/\n+/).map((x) => x.trim()).filter(Boolean);
  const question = waiting ? toYou(asked.reverse().find((x) => /[？?]$/.test(x)) || asked[0] || "") : "";
  // 同一个地方换了做法再试：标题旁写「第 N 次尝试」，刚换的那一下亮一下（原样再来一遍不算，有进展就收起）
  const sg = d.strategy || {};
  const switched = !!sg.n && G.strat?.run === d.id && sg.n > G.strat.n && !calmMotion();
  G.strat = { run: d.id, n: sg.n || 0 };
  if (switched) G.flashTill = performance.now() + 1600;  // 速度每半秒一更新会重画：亮的这一下按时间留着，不被打断
  const flash = performance.now() < (G.flashTill || 0);
  const retry = !ended && !waiting && sg.n > 1 && !(question && p)
    ? `<span class="gr${flash ? " new" : ""}"${sg.name ? ` title="${esc(sg.name)}"` : ""}>第 ${sg.n} 次尝试</span>` : "";
  const parts = (d.parts || []).length ? `<ul class="gl">${d.parts.map((x, i, all) => {
    const now = !x.done && all.findIndex((y) => !y.done) === i && !ended;
    return `<li class="${x.done ? "ok" : now ? "now" : ""}">${partMark(x.done ? "ok" : now ? "now" : "")}${esc(x.text)}</li>`;
  }).join("")}</ul>` : "";
  const bar = p && p.pct != null ? `<div class="gp-bar"><i style="width:${Math.max(0, Math.min(100, ended && st === "done" ? 100 : p.pct))}%"></i></div>` : "";
  // 最底下一行：用的哪个模型，靠右只显示正在进行的那一个速度：读提示时转圈 + prefill，出字时绿点 + decode；
  // 两样都没在进行（等画面、动手、做完）只有一个「—」
  const m = d.model?.name ? d.model : null, sp = d.speed || {};
  const reading = !ended && sp.state === "read", writing = !ended && sp.state === "out";
  const num = (v) => (v == null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(1)}k` : `${Math.round(v)}`);
  const part = (mark, key, v) => `<span class="gm-v">${mark}<span class="gm-k">${key}</span><b>${num(v)}</b></span><span class="gm-u">tok/s</span>`;
  const speed = reading ? part(`<span class="gm-spin"></span>`, "prefill", sp.pre)
    : writing ? part(`<span class="gm-dot"></span>`, "decode", sp.tps) : `<b class="gm-none">—</b>`;
  const model = m ? `<span class="gm-n">${m.icon ? `<span class="gm-i"><img src="/static/providers/${esc(m.icon)}.svg" alt=""></span>` : ""}${esc(m.name)}</span>`
    + `<span class="gm-s${reading || writing ? "" : " idle"}">${speed}</span>` : "";
  const prog = p ? `<div class="gp"><div class="gp-row"><span>${esc(p.main || "")}</span>${p.eta && !ended ? `<span class="gp-e">${esc(p.eta)}</span>` : ""}${p.side ? `<span class="gp-f${bump ? " bump" : ""}">${esc(p.side)}</span>` : ""}</div>${bar}</div>` : "";
  // 骨架建一次，之后只改变了的那几处：整张重画会让「目标更新」的动画从头再播（旧目标又冒出来，闪一下）
  if (fresh || !goalCard.querySelector(".ga-h")) {
    goalCard.innerHTML = `<div class="ga-h"><span class="ga-i"></span><span class="ga-l"><span class="l1"></span><span class="l2">目标更新</span></span><span class="ga-r"></span><span class="ga-t"></span></div><div class="ga-goal"></div><div class="ga-rest"></div><div class="gm"></div>`;
  }
  const set = (sel, html) => { const n = goalCard.querySelector(sel); if (n.innerHTML !== html) n.innerHTML = html; };
  set(".ga-i", ic);
  set(".l1", esc(label));
  set(".ga-r", retry);
  if (updated) {
    set(".ga-goal", `<div class="ga-swap"><div class="ga-g o">${esc(old)}</div><div class="ga-g n">${esc(d.objective)}</div></div>`);
    clearTimeout(G.upd);
    G.upd = setTimeout(() => { G.upd = 0; goalCard.classList.remove("upd"); set(".ga-goal", `<div class="ga-g">${esc(G.text)}</div>`); }, 2200);
  } else if (!G.upd) set(".ga-goal", `<div class="ga-g">${esc(d.objective)}</div>`);
  set(".ga-rest", parts + prog + (question ? `<div class="ga-q">${esc(question)}</div>` : ""));
  set(".gm", model);
  goalCard.querySelector(".gm").hidden = !model;
  goalCard.className = `ga${st ? ` ${st}` : ""}${updated || G.upd ? " upd" : ""}`;
  tickGoal();
  if (!ended && !G.timer) G.timer = setInterval(tickGoal, 1000);
  if (ended) { clearInterval(G.timer); G.timer = 0; }
  G.card = placeCard(d);
  renderMarks(d);
}
// 画面标注：后台给的这一批同时放（同一屏里挑中的几条），后台换下一批或清掉（画面动了）就淡出
function renderMarks(d) {
  const marks = d && active(d) ? d.marks || [] : [];
  const ids = new Set(marks.map((m) => m.id));
  for (const [id, cur] of G.shown || new Map()) if (!ids.has(id)) dropMark(id);
  G.shown ||= new Map();
  if (!G.gone || G.goneOf !== d?.id) { G.gone = new Set(); G.goneOf = d?.id; }  // 自己到时间收掉的：后台还没换下一批也不再放一遍（编号每件事从头数）
  const fresh = marks.filter((m) => !G.shown.has(m.id) && !G.gone.has(m.id));
  if (!fresh.length) return;
  G.notes = [...G.shown.values()].map((x) => x.note).filter(Boolean);
  for (const m of fresh) G.shown.set(m.id, showMark(m, d));
}
function dropMark(id, timeUp = false) {
  if (timeUp) G.gone.add(id);
  const cur = G.shown.get(id);
  G.shown.delete(id);
  if (!cur) return;
  clearTimeout(cur.timer);
  cur.node.classList.add("out");
  setTimeout(() => cur.node.remove(), calmMotion() ? 0 : MARK_FADE);
}
// 便签放哪：先在程序窗口外面（桌面空地），再是那句旁边、上面、下面；不压卡片、水印、底部字幕。都放不下就贴在那句上方
function noteSpot(box, nh, d) {
  const W = OV_W, H = ovH(), win = winRect(d), cy = box.y + box.h / 2;
  const keepOut = [G.card, { x: W - WATERMARK.w, y: 0, w: WATERMARK.w, h: WATERMARK.h }, { x: W / 2 - 360, y: H * CAP_TOP, w: 720, h: H }, box, ...(G.notes || [])].filter(Boolean);
  const at = (x, y) => ({ x, y: Math.max(12, Math.min(H - nh - 12, y)), w: NOTE_W, h: nh });
  const tries = [];
  if (win) for (const dy of [0, 1, -1, 2, -2, 3, -3]) tries.push(at(win.x + win.w + 28, cy - nh / 2 + dy * (nh + 12)), at(win.x - 28 - NOTE_W, cy - nh / 2 + dy * (nh + 12)));
  tries.push(at(box.x + box.w + 28, cy - nh / 2), at(box.x - 28 - NOTE_W, cy - nh / 2),
    at(box.x + box.w - NOTE_W, box.y - nh - 18), at(box.x + box.w - NOTE_W, box.y + box.h + 18));
  const fits = (r) => r.x >= 12 && r.x + r.w <= W - 12 && !keepOut.some((k) => hit(r, k));
  return tries.find(fits) || at(Math.max(12, Math.min(W - NOTE_W - 12, box.x)), box.y - nh - 12);
}
function showMark(m, d) {
  const W = OV_W, H = ovH();
  const box = { x: m.box[0] * W, y: m.box[1] * H, w: m.box[2] * W, h: m.box[3] * H };
  if (m.kind === "moment") {  // 游戏高光：那里闪一圈 + 上方一句，不连线
    const side = Math.max(box.w, box.h);
    const node = el(`<div class="lv-mark"><div class="mo-ring" style="left:${box.x}px;top:${box.y}px;width:${side}px;height:${side}px"></div>`
      + (m.text ? `<div class="mo-say" style="left:${box.x + side / 2}px;top:${Math.max(40, box.y - 10)}px">${esc(m.text)}</div>` : "") + "</div>");
    marksLayer.append(node);
    return { node, note: null, timer: setTimeout(() => dropMark(m.id, true), MOMENT_MS) };
  }
  const node = el(`<div class="lv-mark${m.kind === "box" ? " box" : ""}"></div>`);
  const pad = m.kind === "box" ? 6 : 3;
  // 关键句按行涂：每一行一条荧光（一句话常折成好几行）；拿不到行的就是整块绿框
  const rows = m.kind === "box" || !(m.lines || []).length ? [m.box] : m.lines;
  for (const r of rows) {
    const b = { x: r[0] * W, y: r[1] * H, w: r[2] * W, h: r[3] * H };
    node.append(el(`<div class="${m.kind === "box" ? "hb" : "hp"}" style="left:${b.x - pad}px;top:${b.y - pad}px;width:${b.w + pad * 2}px;height:${b.h + pad * 2}px"></div>`));
  }
  const note = el(`<div class="hp-note"><div class="hp-k">${CHECK_IC}${m.n ? `第 ${m.n} 条` : "找到"}</div>${m.text ? `<div class="hp-v">${esc(m.text)}</div>` : ""}</div>`);
  marksLayer.append(node);
  node.append(note);
  const nh = note.offsetHeight || 70;
  const spot = noteSpot(box, nh, d);
  Object.assign(note.style, { left: `${Math.round(spot.x)}px`, top: `${Math.round(spot.y)}px` });
  // 虚线：从那句靠便签的一边，连到便签靠那句的一边
  const right = spot.x >= box.x + box.w, left = spot.x + NOTE_W <= box.x;
  const sx = right ? box.x + box.w + pad : left ? box.x - pad : box.x + box.w / 2;
  const sy = right || left ? box.y + box.h / 2 : spot.y > box.y ? box.y + box.h + pad : box.y - pad;
  const ex = right ? spot.x : left ? spot.x + NOTE_W : Math.max(spot.x + 20, Math.min(spot.x + NOTE_W - 20, sx));
  const ey = right || left ? spot.y + nh / 2 : spot.y > box.y ? spot.y : spot.y + nh;
  const mx = (sx + ex) / 2;
  node.append(el(`<svg class="hp-line" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}"><path d="M${sx} ${sy} C${mx} ${sy} ${mx} ${ey} ${ex} ${ey}" fill="none" stroke="var(--accent)" stroke-width="2.5" stroke-dasharray="5 5"/><circle cx="${sx}" cy="${sy}" r="5" fill="var(--accent)"/></svg>`));
  G.notes.push({ x: spot.x, y: spot.y, w: NOTE_W, h: nh });
  return { node, note: { x: spot.x, y: spot.y, w: NOTE_W, h: nh }, timer: setTimeout(() => dropMark(m.id, true), MARK_MS) };
}
