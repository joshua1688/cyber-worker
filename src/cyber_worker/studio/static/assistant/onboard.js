// 教会用户用助手（第一次打开时）：在助手窗里真的做一遍。说句话 → 看它做 → 还能做什么 → 连手机。
// 这里的字要大白话，完全不懂电脑的人也看得懂。每一步都能跳过；换页、刷新接着上次那一步。
import { start } from "./composer.js";
import { active, afterSync, COVER, el, esc, face, me, PHONE, S, SCENE, SHOT, WORKER } from "./core.js";
import { assist, body, input, live } from "./dom.js";
import { drawScene } from "./onboard-scene.js";
import { placeLive } from "./layout.js";
import { drawCode, onPaired } from "./phone-link.js";
import { keepOpen, sync } from "./window.js";

const KEY = "cw.onboard", DONE = "done";
const STEPS = [["say", "chat", "说句话"], ["watch", "play", "看它做"], ["can", "spark", "还能做什么"], ["phone", "phone", "连手机"]];
const HELP_PHONE = "帮我把手机插到电脑上，让你能替我点手机。我不会弄，一步一步教我";
// 一句话：[图标, 说的话, 小字, 只写进输入框不发（要用户自己补东西的）, 直接跑哪个自带的工作流（不经过模型）]
const FIRST = [["play", "打开计算器，算一下 128 × 36", "点一下，看我自己打开、自己按"],
  ["search", "这个周末天气怎么样", "我上网查好，直接告诉你"],
  ["folder", "桌面上都有些什么", "我只看一眼，不会动你的东西"],
  ["star", "打开 GitHub，给本项目点个赞", "觉得有意思就点我一下，要先登录 GitHub", false, "给本项目点个赞"]];
const LAST = [["video", "帮我把这个视频下载下来：", "把视频的网址贴在后面发给我", true],
  ["clock", "每天早上 9 点告诉我天气", "说一次就行，以后天天告诉你"],
  ["phone", "帮我刷 10 分钟抖音，好笑的留给我", "手机要插在电脑上"]];
const CAN = [["screen", "电脑上的事", ["打开微信，看看谁找我"], ["桌面太乱了，看看怎么收拾好"]],
  ["search", "帮你查、帮你挑", ["3000 块以内的手机，帮我挑三个"], ["这个周末去哪儿玩好"]],
  ["video", "下视频、剪视频", ["帮我把这个视频下载下来：", true], ["把这个视频剪短，只留好看的：", true]],
  ["phone", "手机上的事", ["帮我刷 10 分钟抖音，好笑的留给我"], ["看看外卖到哪了"]],
  ["clock", "到点叫你", ["每天早上 9 点告诉我天气"], ["晚上 8 点提醒我交电费"]],
  ["gear", "软件不会用，也问我", ["屏幕太黑了，换成白的"], ["这一页是干什么的"]]];

const SLOW_MS = 8000;  // 想了这么久还没动手：多半是模型刚启动，要先把资料读一遍（一两分钟）
let slowTimer = 0;
let at = "", back = "can", base = null, cast = null, since = 0, codeTimer = 0, linked = "";
const read = () => { try { return localStorage.getItem(KEY) || ""; } catch { return DONE; } };
const save = (v) => { try { localStorage.setItem(KEY, v); } catch { /* 记不住：下次再看一遍 */ } };
export const teaching = () => !!at;

const steps = el(`<div class="ob-steps" hidden></div>`), page = el(`<div class="ob-page" hidden></div>`), foot = el(`<div class="ob-foot" hidden></div>`);
const mask = el(`<div class="ob-mask" hidden></div>`);
const tips = el(`<div class="ob-tips" hidden>${[["mouse", "你忙你的", "它不会动你的鼠标"], ["stop", "不想让它做了", "点左边红色的停止键"], ["chat", "做得不对", "打字告诉它，比如「重来」"]]
  .map(([i, b, t]) => `<div><i>${icon(i)}</i><span><b>${b}</b>${t}</span></div>`).join("")}</div>`);

const say = (text, draft, flow) => `data-ob-say="${esc(text)}"${draft ? " data-ob-draft" : ""}${flow ? ` data-ob-flow="${esc(flow)}"` : ""}`;
const row = ([ic, text, small, draft, flow], i) => `<button type="button" data-ui="input" class="ob-row${i ? "" : " main"}" ${say(text, draft, flow)}><i>${icon(ic)}</i><span>${esc(text)}<small>${small}</small></span></button>`;
const next = (label, to, main = true) => `<button type="button" class="btn${main ? " primary" : ""} ob-next" data-ui="tour" data-ob-go="${to}">${label}</button>`;
const PAGES = {
  say: () => `<div class="ob-hello"><i>${icon("chat")}</i><b>想做什么，打字告诉我</b><span>就像给朋友发微信，怎么说都行。我来动手，你看着就好</span></div>
    ${FIRST.map(row).join("")}<p class="ob-hint">点上面随便一句试试，也可以在下面自己打字</p>`,
  can: () => `<p class="ob-say">就这么简单！下面这些事，你也可以叫我做：</p>
    <div class="ob-can">${CAN.map(([ic, name, ...rows]) => `<div><b><i>${icon(ic)}</i>${name}</b>${rows.map(([t, d]) => `<button type="button" data-ui="input" ${say(t, d)}>${esc(t.replace(/：$/, ""))}</button>`).join("")}</div>`).join("")}</div>
    <p class="ob-hint">想试哪句点哪句。记不住也没事，想到什么就打什么</p>${next("下一步：连手机", "phone")}`,
  phone: () => `<p class="ob-say">最后一步，把手机连上。这样你躺在床上，也能拿手机叫我做事。</p>
    <div class="ob-phone"><div class="main"><b>拿手机叫我做事</b><div class="phl-qr"></div><ol><li>手机相机对着它，装上 App</li><li>打开 App，点「扫码连接」</li><li>再扫一次，就好了</li></ol><small>手机和电脑要连同一个 Wi-Fi</small></div>
      <div><b>让我替你点手机</b><div class="ob-cable">${icon("screen")}<u></u>${icon("phone")}</div><ol><li>用充电线把手机插到电脑上</li><li>点「带我弄」，我一步步教你</li><li>手机上弹出来问，就点「允许」</li></ol><button type="button" data-ui="input" class="btn sm" ${say(HELP_PHONE)}>带我弄</button><small>安卓手机、平板可以</small></div></div>
    <p class="ob-hint">现在不想弄？以后打字说「连手机」就行</p>${next("先不连", "end", false)}`,
  end: () => `${linked ? `<p class="ob-say">${esc(linked)} 连上了！以后在手机上打字，我也看得到。</p>` : ""}
    <div class="ob-hello"><i>${icon("check")}</i><b>好了，你已经会用了</b><span>有事就打字叫我。不知道说什么，先点这几句</span></div>
    ${LAST.map((x) => row(x, 1)).join("")}${newcomer() ? next("下一步：给我起个名字", "close") : next("开始用", "close")}`,
};

function drawSteps() {
  const n = at === "end" ? STEPS.length : STEPS.findIndex(([id]) => id === at);
  // 一条小路：走过的打勾、连线变实，助手的头像停在现在这一步
  steps.innerHTML = `<ol>${STEPS.map(([id, ic, name], i) => `<li class="${i < n ? "ok" : i === n ? "now" : ""}"${i === n ? ' aria-current="step"' : ""}><i>${i < n ? icon("check") : i === n ? `<span class="ob-face">${face(me())}</span>` : icon(ic)}</i>${name}</li>`).join("")}</ol>
    ${at === "end" ? "" : `<button type="button" data-ui="tour" data-ob-go="close">跳过</button>`}`;
}
function go(to) {
  if (to === "close") return finish();
  clearTimeout(codeTimer);
  at = to;
  save(to === "watch" ? back : to);  // 看它做的时候刷新：回到接下来那一步
  base = S.run?.id ?? null;
  drawSteps();
  page.innerHTML = PAGES[to]?.() || "";
  page.scrollTop = 0;
  if (to === "phone") showCode();
  if (!S.open) { S.open = true; S.openedAt = Date.now(); keepOpen(true); }
  sync();
}
async function showCode() {
  const qr = page.querySelector(".phl-qr");
  try {
    codeTimer = await drawCode(qr, () => at === "phone" && qr.isConnected, showCode);
  } catch (e) {
    qr.className = "phl-qr off";
    qr.innerHTML = icon("alert");
    page.querySelector(".ob-phone small").textContent = e.message || "现在连不了，以后再试也行";
  }
}
onPaired.push((name) => { if (at === "phone") { linked = name; go("end"); } });

// 还没捏过角色、也没说过「以后再说」：教完接着去捏
const newcomer = () => { try { return !Growth.load() && !localStorage.getItem("cw.persona.skip"); } catch { return false; } };
function finish(leave = true) {
  clearTimeout(codeTimer);
  at = "";
  save(DONE);
  sync();
  if (leave && newcomer()) location.href = "/init";
}
export function teach() {
  linked = "";
  S.full = false;
  go("say");
}

// 点一句：发出去，或者写进输入框等用户补上网址
function pick(text, draft, flow) {
  if (draft) {
    if (at === "end") finish(false);
    input.value = text;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.focus();
    return;
  }
  if (at === "end") finish(false); else watch();  // 正派活呢：先不带去捏角色
  start(text, flow);
}
function watch() {
  if (at === "say" || at === "can") back = "can"; else if (at === "phone") back = "phone";
  cast = null;
  const was = base;
  since = Date.now();
  clearTimeout(slowTimer);
  slowTimer = setTimeout(() => { if (at === "watch") layout(); }, SLOW_MS + 100);
  go("watch");
  base = was;
}

// 正在做的这件事到哪了：底下那条字和按钮跟着变
function drawFoot(d) {
  const fresh = S.run && S.run.id !== base ? d : null;
  const idle = !fresh || (active(fresh) && !fresh.steps?.length && fresh.status !== "waiting");
  const kind = idle ? (Date.now() - since > SLOW_MS ? "slow" : "wait") : active(fresh) ? (fresh.status === "waiting" ? "ask" : "doing") : fresh.status === "done" ? "done" : "bad";
  const to = back === "phone" ? "接着连手机" : "下一步：还能做什么";
  const html = { wait: `<span>我在想，马上开始</span>${next("先看下一步", back, false)}`,
    slow: `<span>第一次用要先准备一下，可能要一两分钟，以后就快了。别关，好了我就开始</span>${next("先看下一步", back, false)}`,
    doing: `<span>我在做了，等一下就好</span>${next("先看下一步", back, false)}`,
    ask: `<span>我在问你，点一个，或者打字回我</span>${next("先看下一步", back, false)}`,
    done: `<span>做好了，看上面</span>${next(to, back)}`,
    bad: `<span>这次没做成，没关系，换一句再试</span>${next("换一句", back === "phone" ? "phone" : "say", false)}${next(to, back)}` }[kind];
  if (foot.dataset.kind !== kind + back) { foot.dataset.kind = kind + back; foot.innerHTML = html; }
}
// 每次状态变了都会来：摆好窗口的样子
function layout() {
  const on = !!at, d = S.run?.data, watching = at === "watch";
  if (on && !watching && S.run && S.run.id !== base && active(d)) return watch();  // 自己打字、说话发出去的，也去看它做
  const side = watching && S.liveOpen && S.run?.id !== base;
  S.stayLive = side;  // 做完了画面也留着，等用户点下一步
  S.backdrop = side ? backdrop : null;
  document.body.classList.toggle("teaching", on);
  assist.classList.toggle("ob", on);
  assist.classList.toggle("ob-paged", on && !watching);
  assist.classList.toggle("ob-side", side);
  live.classList.toggle("ob-live", side);
  mask.hidden = steps.hidden = !on;
  page.hidden = !on || watching;
  foot.hidden = !watching;
  tips.hidden = !side;
  if (on && !watching && S.liveOpen) { S.liveOpen = false; live.hidden = true; }
  if (watching) drawFoot(d);
  if (side) {
    const now = active(d);
    live.dataset.ob = now ? "它正在做" : "做完了";
    const name = now ? d.steps?.[d.steps.length - 1]?.name || "" : "";
    live.dataset.cap = name.includes("工作流") ? "" : name;  // 新手听不懂这个词
    if (d.window) cast = d.window;
    placeLive();
  }
}
const backdrop = (ctx, W, H, img) => drawScene(ctx, W, H, img, cast);

if (!SCENE && !PHONE && !SHOT && !WORKER && !COVER) {
  document.body.append(mask, tips);
  assist.querySelector(".assist-head").after(steps);
  body.after(page, foot);
  afterSync.push(layout);
  assist.addEventListener("click", (e) => {
    if (!at) return;
    const to = e.target.closest("[data-ob-go]"), said = e.target.closest("[data-ob-say]");
    if (to) go(to.dataset.obGo);
    else if (said) pick(said.dataset.obSay, "obDraft" in said.dataset, said.dataset.obFlow);
  });
  assist.querySelector("[data-close]").addEventListener("click", () => { if (at) finish(); }, true);  // 点 × 也是跳过
  Commands.on("assistant.teach", () => { teach(); return ""; });
}
// 第一次来的人自动开始；老用户（看过别的引导、有修为）不打扰。上次没走完的接着走
export function teachNewcomer() {
  const was = read();
  if (was === DONE || S.open && S.run && active(S.run.data)) return;
  if (PAGES[was]) { go(was); return; }
  let old = (Growth.load()?.xp || 0) > 0;
  try { old ||= Object.keys(localStorage).some((k) => k.startsWith("cw.tour.")); } catch { old = true; }
  if (old) save(DONE); else teach();
}
