// 手机上的助手（/m）：顶栏、侧边菜单、加号菜单、干活时的卡片和直播大图；聊天本身和电脑上是同一套。
// 样子照定稿（安卓 App 设计板），样式在 css/phone.css
import { secOf } from "../chain.js";
import { clearSuggest } from "../composer.js";
import { active, afterSync, doing, el, esc, face, headParts, me, PHONE, S } from "../core.js";
import { assist, body, canvas, fsBar, fsInput, fsSend, input, live, sendBtn } from "../dom.js";
import { setFull } from "../fullscreen.js";
import { placeOver } from "../goal.js";
import { openStream } from "../live-view.js";
import { keepEnd } from "../scroll.js";
import { sync } from "../window.js";
import { openVideos, phoneMoved, phoneVideos, playHere, videoCount, going } from "./videos.js";
import { phoneViewer, savePics } from "./viewer.js";
import { dropHint, setupHints } from "./hints.js";
import { sendWith, upload } from "../attach.js";
import { dim, lookArrived, lookRow, pickLook, setupLook, syncLook } from "./look.js";
import { leaveLive, listenLive } from "./live-audio.js";
import { drawSpeaker, speaker } from "./speaker.js";
import { computer, computerShort, pushLayer, shell } from "./shell.js";

// ---------- 顶栏 ----------
const menuBtn = el(`<button class="ph-menu" type="button" data-ui="toggle" aria-label="菜单">${icon("menu")}</button>`);
const pill = el(`<button class="ph-pill" type="button" data-ui="view"></button>`);
let online = true;
function drawPill() {
  const d = S.run?.data, on = !!d && ((active(d) && !!d.live) || !!d.taken);  // 你在操作时也留着：交还的按钮在里面
  const want = on ? `<i></i>直播` : online ? `${icon("wifi")}${esc(computerShort())}` : `${icon("wifi")}没连上`;
  pill.className = `ph-pill${on ? " on" : online ? "" : " off"}`;
  if (pill.dataset.html !== want) { pill.dataset.html = want; pill.innerHTML = want; }
  pill.setAttribute("aria-label", on ? "看直播" : `连着 ${computer()}`);
}
pill.addEventListener("click", () => (pill.classList.contains("on") ? openLive() : openDrawer()));

// ---------- 侧边菜单 ----------
const drawer = el(`<div class="ph-drawer" hidden><aside aria-label="菜单"></aside></div>`);
let dropDrawer = null;
async function openDrawer() {
  input.blur();
  const m = me();
  const row = (key, ic, name, more = "", on = false) => `<button type="button" class="${on ? "on" : ""}" data-ui="nav" data-go="${key}">${icon(ic)}<b>${name}</b><small>${more}</small></button>`;
  const draw = () => {
    const g = going();
    drawer.firstChild.innerHTML = `<header><span class="ph-face">${face(m)}</span><div><b>${esc(m.name)}</b><span class="assist-realm">${esc(m.realm)}</span></div></header>
      <nav>${row("chat", "chat", "聊天", "", true)}${row("export", "image", "导出聊天截图")}${row("videos", "video", "视频", videoCount() ? `${videoCount()} 个` : "")}${
  g.n ? row("videos", "download", "下载中", `${g.n} 个${g.pct == null ? "" : ` · ${g.pct}%`}`) : ""}${row("settings", "gear", "设置")}</nav>
      <footer><span class="ph-wifi">${icon("wifi")}</span><div><b>${online ? "已连上" : "没连上"} ${esc(computer())}</b><small>${online ? "同一个 Wi-Fi" : "正在接着连"}</small></div>${
  shell ? `<button type="button" data-ui="nav" data-go="rescan">换一台</button>` : ""}</footer>`;
  };
  draw();
  drawer.hidden = false;
  dropDrawer = pushLayer(closeDrawer);
  await videoCount(true);
  if (!drawer.hidden) draw();
}
function closeDrawer() {
  drawer.hidden = true;
  dropDrawer?.();
}
drawer.addEventListener("click", (e) => {
  const go = e.target.closest("[data-go]")?.dataset.go;
  if (!go && e.target !== drawer) return;
  closeDrawer();
  if (go === "videos") openVideos();
  else if (go === "export") Commands.run("chat.select").catch((e) => toast(e.message, true));
  else if (go === "settings") openSettings();
  else if (go === "rescan") shell.rescan();
});
menuBtn.addEventListener("click", openDrawer);

// ---------- 设置 ----------
function openSettings() {
  const page = el(`<section class="ph-page"><header><button type="button" data-ui="close" data-x aria-label="返回">${icon("back")}</button><b>设置</b></header>
    <div class="ph-scroll">${lookRow()}<div class="ph-set"><div><b>连着的电脑</b><small>${esc(computer())}</small></div>${shell ? `<button type="button" data-ui="nav" data-scan>换一台</button>` : ""}</div>${shell?.notices ? `
    <div class="ph-set"><div><b>有事提醒我</b><small>做完了、有事问你时，手机弹通知</small></div><label class="switch"><input type="checkbox" data-ui="toggle" data-notices aria-label="有事提醒我"${shell.notices() ? " checked" : ""}><span></span></label></div>` : ""}
    <div class="ph-set"><div><b>聊天记录</b><small>电脑上的也一起清</small></div><button type="button" class="bad" data-command="chat.clear">清空</button></div></div></section>`);
  const drop = pushLayer(() => page.remove());
  page.addEventListener("click", (e) => {
    const look = e.target.closest("[data-look]");
    if (look) pickLook(look.dataset.look);
    else if (e.target.closest("[data-scan]")) shell.rescan();
    else if (!e.target.closest("[data-x], [data-command]")) return;
    if (e.target.closest("[data-x]")) { drop(); page.remove(); }
  });
  page.querySelector("[data-notices]")?.addEventListener("change", (e) => shell.setNotices(e.target.checked));
  window.cwNotices = (on) => { const box = page.querySelector("[data-notices]"); if (box) box.checked = on; };  // 系统里没让弹通知：开关弹回去
  page.addEventListener("cw:command", () => { drop(); page.remove(); });  // 清好了：回到聊天，那里能撤销
  document.body.append(page);
}

// ---------- 加号菜单 ----------
const plus = el(`<button class="ph-plus" type="button" data-ui="toggle" aria-label="更多" aria-expanded="false">${icon("plus")}</button>`);
const item = (key, ic, name, note) => `<button type="button" data-ui="open" data-add="${key}"><i>${icon(ic)}</i><span><b>${name}</b><small>${note}</small></span></button>`;
const sheet = el(`<div class="ph-sheet" hidden></div>`);
let dropSheet = null;
function showSheet(on) {
  if (on === !sheet.hidden) return;
  if (on) {
    input.blur();
    dropHint();
    shell?.askPhotos?.();  // 第一次点加号：问一句能不能看相册（刚截的图才提示得出来）
    sheet.innerHTML = item("live", "screen", "看直播", `看助手在 ${esc(computerShort())} 上正在操作的画面`) + item("album", "image", "相册", "发图片、视频给助手")
      + item("camera", "camera", "拍照", "拍一张发过去") + item("file", "page", "文件", "发手机里的文件");
    dropSheet = pushLayer(() => showSheet(false));
  } else dropSheet?.();
  sheet.hidden = !on;
  plus.setAttribute("aria-expanded", String(on));
}
plus.addEventListener("click", () => showSheet(sheet.hidden));
const PICK = { album: { accept: "image/*,video/*", multiple: true }, camera: { accept: "image/*", capture: "environment" }, file: { multiple: true } };
sheet.addEventListener("click", (e) => {
  const key = e.target.closest("[data-add]")?.dataset.add;
  if (!key) return;
  showSheet(false);
  if (key === "live") return openLive();
  const pick = document.createElement("input");
  pick.type = "file";
  for (const [k, v] of Object.entries(PICK[key])) pick.setAttribute(k, v === true ? "" : v);
  pick.addEventListener("change", () => sendFiles([...pick.files]));
  pick.click();
});
document.addEventListener("click", (e) => { if (!sheet.hidden && clickedOutside(e, ".ph-sheet, .ph-plus")) showSheet(false); });

// 一个个传，传完和框里的字一起发出去
async function sendFiles(files) {
  if (!files.length) return;
  const row = el(`<div class="ph-up"><span></span><i></i></div>`);
  assist.querySelector(".assist-foot").prepend(row);
  const got = [];
  try {
    for (const [k, f] of files.entries()) {
      const step = (p) => {
        row.firstChild.textContent = `正在传${files.length > 1 ? `第 ${k + 1} 个，共 ${files.length} 个` : ""} · ${Math.round(p * 100)}%`;
        row.style.setProperty("--p", `${Math.round(p * 100)}%`);
      };
      step(0);
      got.push(await upload(f, step));
    }
  } catch (e) {
    toast(e.message, true);
  }
  row.remove();
  if (got.length) sendWith(got);
}

// ---------- 直播大图 ----------
const liveBack = el(`<button class="ph-live-back" type="button" data-ui="close" aria-label="回到聊天">${icon("back")}</button>`);
let dropLive = null;
function openLive() {
  if (!S.ws) openStream();
  listenLive();
  dropLive = pushLayer(() => setFull(false));
  setFull(true);
  placeTurn();
}
// 先竖着看，点画面右下角的旋转按钮横过来铺满；返回先回到竖着看，再回聊天
const canTurn = !!(shell?.turn || (document.documentElement.requestFullscreen && screen.orientation?.lock));  // iPhone 的浏览器不让网页转屏：不放这个按钮
const turnBtn = el(`<button class="ph-turn" type="button" data-ui="view" aria-label="横过来看" hidden>${icon("rotate")}</button>`);
let dropTurn = null;
function turnLive() {
  if (dropTurn) return;
  dropTurn = pushLayer(turnBack);
  if (shell) shell.turn(true);
  else document.documentElement.requestFullscreen().then(() => screen.orientation.lock("landscape")).catch(turnBack);
}
function turnBack() {
  if (!dropTurn) return;
  dropTurn();
  dropTurn = null;
  wakeTurn();
  if (shell) shell.turn(false);
  else if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
}
const TURN_IDLE_MS = 3000;  // 这么久没碰屏幕，旋转按钮就淡出，不挡画面
let turnIdle = 0;
function wakeTurn() {
  turnBtn.classList.remove("idle");
  clearTimeout(turnIdle);
  turnIdle = setTimeout(() => turnBtn.classList.add("idle"), TURN_IDLE_MS);
}
// 点画面：旋转按钮淡出着就先叫出来，否则收起、露出字幕和按钮
function tapPicture() {
  const faded = turnBtn.classList.contains("idle") && getComputedStyle(turnBtn).display !== "none";
  if (!faded) document.body.classList.toggle("ph-clean");
  wakeTurn();
}
function placeTurn() {  // 跟着画面的右下角：画面居中、和手机一样宽
  const hide = !canTurn || !S.full || !S.image;
  if (turnBtn.hidden && !hide) wakeTurn();
  turnBtn.hidden = hide;
  turnBtn.style.setProperty("--ar", S.ratio);
}
turnBtn.addEventListener("click", turnLive);
document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement) turnBack(); });
S.pushLayer = pushLayer;  // 聊天里弹的菜单也归返回键管
liveBack.addEventListener("click", () => (dropTurn ? turnBack() : setFull(false)));

// ---------- 干活时的卡片：目标、计时、直播小画面，底下接着一步步做的 ----------
const job = el(`<section class="ph-job"><header>目标<small></small></header><b></b><button type="button" data-ui="view" hidden><canvas></canvas><span><i></i>直播 · 点击放大</span></button></section>`);
const small = job.querySelector("canvas"), smallBox = job.querySelector("button");
smallBox.addEventListener("click", openLive);
let asked = false;
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
function drawJob() {
  const run = S.run, d = run?.data;
  if (!d || !active(d) || !(doing(d) || d.steps?.length) || !run.card?.isConnected || run.card.matches(".wk-folded, .wk-off")) { job.remove(); return; }  // 几个帮手一起干时收成一行，点进去才有这张卡片
  job.dataset.run = run.id;
  if (run.card.previousElementSibling !== job) { run.card.before(job); keepEnd(); }
  if (!asked) { asked = true; shell?.askNotices?.(); }  // 第一次派了活：问一句能不能弹通知，做完了好告诉你
  job.querySelector("small").textContent = clock(secOf(run));
  const goal = job.querySelector("b"), words = d.objective || "正在想怎么做";
  if (goal.textContent !== words) goal.textContent = words;
  const img = d.live ? S.image : null;
  smallBox.hidden = !img;
  if (!img || S.full) return;
  const w = Math.min(960, img.width), h = Math.round(w * img.height / img.width);
  if (small.width !== w || small.height !== h) { small.width = w; small.height = h; }
  small.getContext("2d").drawImage(img, 0, 0, w, h);
  placeOver(0, 0, w, h, small);  // 任务卡片和水印：和大图同一份，跟着缩小
}

// ---------- 输入框 ----------
function hintInput() {
  const want = S.run && active(S.run.data) ? "插一句话…" : `跟${me().name}说点什么…`;
  for (const box of [input, fsInput]) {
    if (S.suggest) box.dataset.placeholder = want;
    else if (box.placeholder !== want) box.placeholder = want;
  }
}

if (PHONE) {
  S.hinted = true;  // 输入框里的提示字这里管
  S.playHere = playHere;
  S.viewHere = phoneViewer;
  S.savePics = savePics;
  S.phoneVideos = phoneVideos;
  S.phoneMoved = phoneMoved;
  headParts.before.push(menuBtn);
  headParts.after.push(pill);
  document.body.append(drawer);
  live.append(liveBack, speaker, turnBtn);
  const form = assist.querySelector(".assist-form");
  form.prepend(plus);
  form.before(sheet);
  fsBar.querySelectorAll(".fs-sep, .fs-chat").forEach((n) => n.remove());  // 左上角已经有返回
  // 灰着的建议：点一下填进去，再点发送（聊天里的输入框、看直播时底下那个都行）
  for (const box of [input, fsInput]) {
    box.addEventListener("click", () => {
      if (!S.suggest || box.value) return;
      box.value = S.suggest;
      clearSuggest();
      box.dispatchEvent(new Event("input"));
      hintInput();
    });
  }
  canvas.addEventListener("click", tapPicture);
  live.addEventListener("pointerdown", (e) => { if (e.target !== canvas) wakeTurn(); });  // 点画面的由 tapPicture 管
  afterSync.push(() => {
    if (!S.full && dropLive) { turnBack(); leaveLive(); dropLive(); dropLive = null; document.body.classList.remove("ph-clean"); }
    dim(S.full || !!S.viewing);
    drawPill();
    drawJob();
    hintInput();
  });
  setInterval(() => { drawJob(); drawPill(); placeTurn(); }, 500);
  const lost = Events.lost;
  Events.lost = () => { online = false; drawPill(); lost(); };
  connectEvents((ev) => { if (ev.type === "settings") { lookArrived(ev.theme); drawSpeaker(ev); Settings.applyRemote(ev); } }, () => { online = true; drawPill(); syncLook(); });
  videoCount(true);
  const grown = new ResizeObserver(keepEnd);
  grown.observe(body);
  grown.observe(job);
  let due = 0;  // 步骤一条条加长：停在最新处的跟着往下
  new MutationObserver(() => { due ||= requestAnimationFrame(() => { due = 0; keepEnd(); }); }).observe(body, { childList: true, subtree: true });
  setupLook();
  setupHints(sendFiles);
  sync();
  shell?.ready?.();
}
