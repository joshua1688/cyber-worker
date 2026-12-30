// 连手机：⋯ 菜单里打开。左边二维码（过期自己换新的）、右边怎么连，下面是连过的手机，能移除
import { el, esc, me, PHONE, SCENE } from "./core.js";
import { moreMenu } from "./dom.js";

const STEPS = ["相机扫左边的码，下载 App", "打开 App，点「扫码连接」", "再扫一次左边的码，就连上了"];
let box = null, timer = 0;
export const onPaired = [];  // 有手机连上了：别的地方也要知道的（新手引导）
// 画一个二维码；快过期就叫 again 换新的，开着的窗口里永远是能扫的。返回计时器
export async function drawCode(qr, showing, again) {
  const { data } = await Commands.call("phone.pair");
  if (!showing()) return 0;
  qr.className = "phl-qr";
  qr.innerHTML = `${data.svg}<img src="/static/app-icon.png" alt="">`;
  return setTimeout(again, (data.seconds - 5) * 1000);
}
const $$ = (sel) => box.querySelector(sel);

function build() {
  box = el(`<dialog class="phl" aria-label="连手机">
    <div class="phl-h"><b>连手机</b><button class="icon-btn" type="button" data-ui="close" data-phl-close title="关闭" aria-label="关闭">${icon("x")}</button></div>
    <div class="phl-b"><div class="phl-qr"></div><div class="phl-side"></div></div>
    <div class="phl-list"></div></dialog>`);
  document.body.append(box);
  box.addEventListener("click", (e) => {
    if (e.target.closest("[data-phl-close]") || backdropClick(e, box)) box.close();
    if (e.target.closest("[data-phl-new]")) showCode();
  });
  box.addEventListener("close", () => { clearTimeout(timer); $$(".phl-qr").replaceChildren(); });
  box.addEventListener("cw:command", (e) => { if (e.detail.id === "phone.remove") undoToast(e.detail); });
}
const again = (label) => `<button class="btn sm" type="button" data-ui="view" data-phl-new>${label}</button>`;
async function showCode() {
  clearTimeout(timer);
  const qr = $$(".phl-qr");
  $$(".phl-side").innerHTML = `<h4>用手机也能找${esc(me()?.name || "助手")}聊天、派活</h4><ol>${STEPS.map((s, i) => `<li><i>${i + 1}</i>${s}</li>`).join("")}</ol><small>手机和电脑要连同一个 Wi-Fi。连过一次，以后打开 App 就能聊，不用再扫</small>`;
  try {
    timer = await drawCode(qr, () => box.open, showCode);
  } catch (e) {
    qr.className = "phl-qr off";
    qr.innerHTML = icon("alert");
    $$(".phl-side").innerHTML = `<h4>现在连不了</h4><p>${esc(e.message || String(e))}</p>${again("再试一次")}`;
  }
}
function showLinked(name) {
  clearTimeout(timer);
  $$(".phl-qr").className = "phl-qr ok";
  $$(".phl-qr").innerHTML = icon("check");
  $$(".phl-side").innerHTML = `<h4>${esc(name)} 连上了</h4><p>以后在手机上打开就能聊，不用再扫</p>${again("再连一台")}`;
}
const seen = (at) => {
  const min = Math.floor((Date.now() / 1000 - at) / 60);
  return min < 2 ? "刚刚用过" : min < 60 ? `${min} 分钟前用过` : min < 1440 ? `${Math.floor(min / 60)} 小时前用过` : `${Math.floor(min / 1440)} 天前用过`;
};
async function list() {
  const rows = await api("GET", "/api/phones").catch(() => []);
  $$(".phl-list").innerHTML = rows.length ? `<small>连过的手机</small>${rows.map((p) => `<div class="phl-row"><span class="phl-ico">${icon("phone")}</span><b>${esc(p.name)}</b><em>${seen(p.seen_at)}</em><button class="icon-btn" type="button" data-command="phone.remove" data-args="${esc(JSON.stringify({ id: p.id }))}" title="移除" aria-label="移除 ${esc(p.name)}">${icon("trash")}</button></div>`).join("")}` : "";
}
function openLink() {
  if (!box) build();
  if (!box.open) box.showModal();
  showCode();
  list();
}
if (!SCENE && !PHONE) {
  Commands.on("phone.link", () => { openLink(); return ""; });
  connectEvents((ev) => {
    if (ev.type !== "phone") return;
    if (ev.paired) for (const f of onPaired) f(ev.paired);
    if (!box?.open) return;
    list();
    if (ev.paired) showLinked(ev.paired);
  });
}
