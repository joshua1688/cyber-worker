// 导出聊天截图：自己在聊天里勾要留的，画成长图，接着打开分享窗口（直接跟助手说的，后台 commands/chat_export 挑好就画）。电脑、手机同一套
import { imageUrl } from "./blocks.js";
import { dayOf, daysPop, quickRanges, rangeText, sameRange } from "./chat-days.js";
import { partsIn } from "./chat-parts.js";
import { el, esc, PHONE, S } from "./core.js";
import { assist, body } from "./dom.js";
import { redrawChat } from "./history.js";
import { reach } from "./older.js";
import { copyImage, viewImages } from "./viewer.js";

const TICK = 20;  // 勾选圈多大
let ui = null;    // 正在挑：{ on: 选着的编号, busy: 正在画图, days: 聊过的日子, range: 选着的 [从, 到], finding: 正在往前翻, … }

// ---------- 挑 ----------
function drawTicks() {
  if (!ui) return;
  ui.eye.disconnect();  // 自己加的圈不算聊天变了
  body.querySelectorAll(".ex-tick").forEach((n) => n.remove());
  const parts = partsIn(body);
  const tops = parts.map(({ nodes: [n] }) => n.offsetTop + Math.min(n.offsetHeight, 44) / 2 - TICK / 2);  // 先量完再加：几百条时不反复排版
  const ticks = parts.map((p, i) => {
    const on = ui.on.has(p.key);
    p.nodes.forEach((n) => n.classList.toggle("ex-off", !on));
    const t = el(`<button type="button" class="ex-tick${on ? " on" : ""}" data-ui="pick" role="checkbox" aria-checked="${on}" aria-label="${p.key.endsWith(":you") ? "你说的这句" : "助手的回答"}">${icon("check")}</button>`);
    t.dataset.key = p.key;
    t.style.top = `${tops[i]}px`;
    return t;
  });
  body.append(...ticks);
  const n = parts.filter((p) => ui.on.has(p.key)).length;
  ui.head.querySelector("small").textContent = ui.finding ? "正在找那几天…" : `已选 ${n} 条`;
  const all = ui.foot.querySelector("[data-all]"), full = !!parts.length && n === parts.length;
  all.setAttribute("aria-checked", full ? "true" : n ? "mixed" : "false");
  all.firstElementChild.innerHTML = full ? icon("check") : "";
  const quick = quickRanges(), at = ui.pop ? -1 : quick.findIndex(([, r]) => sameRange(r, ui.range)), had = Object.keys(ui.days || {});
  ui.chips.querySelectorAll("[data-quick]").forEach((b, i) => {
    b.classList.toggle("on", i === at);
    b.disabled = !!ui.days && !had.some((d) => d >= quick[i][1][0] && d <= quick[i][1][1]);  // 那几天没聊过
  });
  const day = ui.chips.querySelector("[data-days]");
  day.querySelector("b").textContent = ui.range && at < 0 ? rangeText(ui.range) : "选日期";
  day.classList.toggle("on", !!ui.pop || (!!ui.range && at < 0));
  day.setAttribute("aria-expanded", String(!!ui.pop));
  const go = ui.foot.querySelector("[data-go]");
  go.disabled = !n || !!ui.busy || !!ui.finding;
  go.textContent = ui.busy ? "正在画图…" : "导出";
  ui.eye.observe(body, { childList: true });
}
// 选上这些；还没翻出来的先翻出来
async function choose(keys) {
  const mine = ui, want = new Set(keys);
  const oldest = keys[0]?.replace(/:(you|it)$/, "");
  if (oldest) await reach(() => body.querySelector(`[data-entry="${CSS.escape(oldest)}"]`));
  if (ui !== mine) return;
  ui.on = want;
  drawTicks();
  body.querySelector(".ex-tick.on")?.scrollIntoView({ block: "center", behavior: "smooth" });
}
// ---------- 按日期 ----------
// 勾上这几天的；还没翻出来的先翻出来
async function pickDays(range) {
  const mine = ui, days = Object.keys(ui.days);
  ui.range = range;
  ui.finding = true;
  drawTicks();
  ui.eye.disconnect();  // 一页页往前翻时不用每页重画
  const from = ui.days[days.find((d) => d >= range[0])];
  const got = await reach(() => body.querySelector(`[data-entry="${CSS.escape(from)}"]`));
  if (ui !== mine || ui.range !== range) return;  // 不挑了，或者又选了别的日子
  ui.finding = false;
  if (!got) { ui.range = null; drawTicks(); toast("那几天的聊天没翻出来：再选一次试试", true); return; }
  const parts = partsIn(body).filter((p) => { const day = p.when && dayOf(new Date(p.when * 1000)); return day >= range[0] && day <= range[1]; });
  ui.on = new Set(parts.map((p) => p.key));
  drawTicks();
  const first = parts[0]?.nodes[0], before = first?.previousElementSibling;
  (before?.classList.contains("assist-time") ? before : first)?.scrollIntoView({ block: "start" });  // 连上面那行时间一起露出来
}
// 哪几天聊过；没取到、不挑了返回 false
async function loadDays() {
  const mine = ui;
  try {
    await loadScript("/static/calendar.js");
    mine.days = (await api("GET", "/api/assistant/transcript/days")).days;
  } catch { return false; }
  if (ui === mine) drawTicks();
  return ui === mine;
}
const noDays = () => { if (ui) toast("日期没加载出来，再点一次试试", true); };
async function pickQuick(i) {
  closeDays();
  if (!ui.days && !await loadDays()) return noDays();
  const range = quickRanges()[i][1];
  if (Object.keys(ui.days).some((d) => d >= range[0] && d <= range[1])) await pickDays(range);
}
async function openDays() {
  if (!await loadDays()) return noDays();
  if (ui.pop || ui.busy) return;
  if (!Object.keys(ui.days).length) { toast("还没有能按日期选的聊天", "info"); return; }
  ui.pop = daysPop({ days: ui.days, range: ui.range, pick: pickDays });
  ui.chips.append(ui.pop);
  ui.dropPop = S.pushLayer?.(closeDays);
  drawTicks();
}
function closeDays() {
  if (!ui?.pop) return;
  ui.pop.remove();
  ui.dropPop?.();
  ui.pop = ui.dropPop = null;
  drawTicks();
}
async function go() {
  const keys = partsIn(body).filter((p) => ui.on.has(p.key)).map((p) => p.key), mine = ui;
  if (!keys.length || ui.busy || ui.finding) return;
  closeDays();
  ui.busy = true;
  drawTicks();
  try {
    const { card } = (await Commands.call("chat.export", { keys })).data;
    if (ui === mine) stop();
    body.scrollTop = body.scrollHeight;  // 回到最新：图的卡片在那里
    await share(card);
  } catch (e) {
    toast(e.message, true);
    if (ui === mine) { ui.busy = false; drawTicks(); }
  }
}
function toggle(key) {
  if (ui.busy || ui.finding) return;
  if (ui.on.has(key)) ui.on.delete(key); else ui.on.add(key);
  drawTicks();
}
function onPick(e) {  // 挑的时候点哪条都是勾，不打开里面的链接、图
  if (!ui) return;
  if (ui.pop) { e.preventDefault(); e.stopPropagation(); closeDays(); return; }  // 点旁边：先收起月历
  const node = [...body.children].find((n) => n.contains(e.target));
  const key = node?.dataset.key || partsIn(body).find((p) => p.nodes.includes(node))?.key;
  if (!node || node.classList.contains("assist-older")) return;
  e.preventDefault();
  e.stopPropagation();
  if (key) toggle(key);
}
const onKey = (e) => { if (e.key === "Escape" && ui && !document.querySelector("dialog[open]")) { e.preventDefault(); e.stopImmediatePropagation(); if (ui.pop) closeDays(); else stop(); } };

export async function pickChat(keys = null) {
  if (ui) stop();
  if (!body.querySelector("[data-entry], [data-run]")) throw new Error("还没聊过，没有能导出的");
  await redrawChat();  // 照存着的记录画一遍：每条都认得出是哪一条
  const head = el(`<header class="ex-head"><b>导出聊天截图</b><small></small><button type="button" data-ui="close" data-x>取消</button></header>`);
  const foot = el(`<footer class="ex-foot"><button type="button" class="ex-act" data-ui="pick" role="checkbox" data-all><span class="ex-box"></span>全选</button><button type="button" class="btn primary" data-command="chat.export" data-go></button></footer>`);
  const chips = el(`<div class="ex-chips">${quickRanges().map(([t], i) => `<button type="button" data-ui="pick" data-quick="${i}">${t}</button>`).join("")}<button type="button" data-ui="toggle" aria-haspopup="dialog" data-days>${icon("calendar")}<b></b></button></div>`);
  ui = { on: new Set(partsIn(body).map((p) => p.key)), busy: false, head, chips, foot,
    eye: new MutationObserver(() => drawTicks()), size: new ResizeObserver(() => drawTicks()) };
  assist.classList.add("ex-pick");
  assist.querySelector(".assist-head").before(head);
  assist.append(chips, foot);
  head.querySelector("[data-x]").addEventListener("click", stop);
  chips.addEventListener("click", (e) => {
    const b = e.target.closest(".ex-chips > button");
    if (!b || ui.busy) return;
    if (b.dataset.quick) pickQuick(+b.dataset.quick); else if (ui.pop) closeDays(); else openDays();
  });
  loadDays();
  foot.querySelector("[data-all]").addEventListener("click", () => {
    if (ui.busy || ui.finding) return;
    closeDays();
    const all = partsIn(body).map((p) => p.key), full = all.every((k) => ui.on.has(k));
    ui.on = new Set(full ? [] : all);
    ui.range = null;
    drawTicks();
  });
  body.addEventListener("click", onPick, true);
  addEventListener("keydown", onKey, true);
  ui.drop = S.pushLayer?.(stop);  // 手机的返回键
  ui.size.observe(body);
  if (keys) await choose(keys); else { drawTicks(); body.scrollTop = body.scrollHeight; }
}
function stop() {
  if (!ui) return;
  closeDays();
  const old = ui;
  ui = null;
  old.eye.disconnect();
  old.size.disconnect();
  old.drop?.();
  old.head.remove();
  old.chips.remove();
  old.foot.remove();
  body.removeEventListener("click", onPick, true);
  removeEventListener("keydown", onKey, true);
  assist.classList.remove("ex-pick");
  body.querySelectorAll(".ex-tick").forEach((n) => n.remove());
  body.querySelectorAll(".ex-off").forEach((n) => n.classList.remove("ex-off"));
}

// ---------- 画好的图：聊天里一张卡片，点「分享」打开分享窗口 ----------
let loading = null;
const dialog = () => window.ShareDialog || typeof ShareDialog !== "undefined" ? Promise.resolve() : loading ||= new Promise((ok, bad) => {
  const s = Object.assign(document.createElement("script"), { src: "/static/share.js" });
  s.onload = ok;
  s.onerror = () => { loading = null; bad(new Error("分享窗口没打开，再点一次")); };
  document.head.append(s);
});
const files = (c) => c.pics.map((p) => p.image);
async function share(c) {
  await dialog();
  const [id, ...more] = files(c);
  const dlg = await ShareDialog.open({ kind: "image", pics: c.pics.map(imageUrl), source: { kind: "image", id, more, keys: c.keys, about: "分享我和 AI 助手的一段聊天截图" },
    alt: `${noCopy(c) ? "" : `<button type="button" data-ui="copy" data-shot="copy">${icon("copy")}${many(c) ? `复制 ${c.pics.length} 张` : "复制图片"}</button>`}<button type="button" data-command="chat.shot_save" data-toast data-shot="save">${icon("download")}${PHONE ? "存到手机" : "保存到电脑"}${many(c) ? `（${c.pics.length} 张）` : ""}</button>` });
  dlg?.addEventListener("click", (e) => { if (e.target.closest("[data-shot=copy]")) copy(c); });
}
const many = (c) => c.pics.length > 1;
const noCopy = (c) => PHONE && (!!window.CwShell || many(c));  // App 里的网页不让往剪贴板放图；手机网页一次只能放一张
// 网页一次只能复制一张：几张的由电脑上的程序一起放进剪贴板
const copy = (c) => (many(c) ? Commands.server("chat.shot_copy", { files: files(c) }).then(() => toast(`${c.pics.length} 张都复制了`), (e) => toast(e.message, true))
  : copyImage(imageUrl(c.pics[0]), "这个浏览器不让复制图片：点「保存」吧"));
let last = null;  // 保存哪一份：窗口里、卡片上点的那份

export function shotCard(c) {
  last = c;
  const n = el(`<div class="assist-shot"><h5>${icon("image")}聊天截图<small>${c.count} 条${c.pics.length > 1 ? ` · ${c.pics.length} 张` : ""}</small><button type="button" data-command="chat.select">重新挑</button></h5>
    <button type="button" class="pic" data-ui="view" aria-label="看大图"><img src="${esc(imageUrl(c.pics[0]))}" alt="聊天截图"></button>
    <div class="acts"><button type="button" data-ui="view" data-a="share">${icon("send")}分享</button>${noCopy(c) ? "" : `<button type="button" data-ui="copy" data-a="copy">${icon("copy")}复制</button>`}<button type="button" data-command="chat.shot_save" data-toast>${icon("download")}${many(c) ? `保存 ${c.pics.length} 张` : "保存"}</button></div></div>`);
  n.shot = c;
  n.querySelector(".pic").addEventListener("click", () => viewImages({ title: "聊天截图", pics: c.pics }, "one", 0));
  n.querySelector(".acts").addEventListener("click", (e) => {
    const a = e.target.closest("[data-a]")?.dataset.a;
    if (a === "share") share(c).catch((err) => toast(err.message, true));
    else if (a === "copy") copy(c);
  });
  return n;
}
const cardAt = (from) => from?.closest?.(".assist-shot")?.shot || last;

Commands.on("chat.select", async (args, from) => {
  if (!S.open && !PHONE) window.Assistant?.open?.();
  await pickChat(args.keys || (from?.closest?.(".assist-shot") ? cardAt(from).keys : null));
  return "";
});
Commands.on("chat.export", async (args, from) => {
  if (from?.closest?.(".ex-foot")) { await go(); return ""; }
  return Commands.server("chat.export", args);
});
Commands.on("chat.shot_save", async (args, from) => {
  const c = cardAt(from);
  if (PHONE && c) { S.savePics({ title: "聊天截图", pics: c.pics }); return ""; }
  return Commands.server("chat.shot_save", c && from ? { files: files(c) } : args);
});
