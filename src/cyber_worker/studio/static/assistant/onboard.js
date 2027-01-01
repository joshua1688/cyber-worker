// 教会用户用助手（第一次打开时）：在助手窗里真的做一遍。说句话 → 看它做 → 还能做什么 → 连手机。
// 还没接模型的人前面多一步「接上大脑」（onboard-brain.js），不然第一句就做不成。
// 这里的字要大白话，完全不懂电脑的人也看得懂。每一步都能跳过；换页、刷新接着上次那一步。
import { start } from "./composer.js";
import { active, afterSync, COVER, el, esc, face, me, PHONE, S, SCENE, SHOT, WORKER } from "./core.js";
import { assist, body, closeBtn, input, live } from "./dom.js";
import { brainless, drawBrain, lacksModel } from "./onboard-brain.js";
import { placeLive } from "./layout.js";
import { drawCode, onPaired } from "./phone-link.js";
import { keepOpen, sync } from "./window.js";

const KEY = "cw.onboard", DONE = "done";
const STEPS = [["say", "chat", "说句话"], ["watch", "play", "看它做"], ["can", "spark", "还能做什么"], ["phone", "phone", "连手机"]];
const BRAIN = ["brain", "brain", "接上大脑"];
const HELP_PHONE = "帮我把手机插到电脑上，让你能替我点手机。我不会弄，一步一步教我";
// 一句话：[图标, 说的话, 小字, 只写进输入框不发（要用户自己补东西的）]
// 一步只试一件事：先打个招呼看它回不回话，再看它动手做一件
const HELLO = ["chat", "你好", "点一下，看我回不回你"];
// 只做一件马上能看到它动手的事；SHOW_RUN 写 [工作流名, 变量] 就照现成的工作流做
const SHOW = ["play", "打开计算器，算一下 128 × 36", "点一下，看我自己打开、自己按"];
const SHOW_RUN = [];
const LAST = [["video", "帮我把这个视频下载下来：", "把视频的网址贴在后面发给我", true],
  ["clock", "每天早上 9 点告诉我天气", "说一次就行，以后天天告诉你"],
  ["phone", "帮我刷 10 分钟抖音，好笑的留给我", "手机要插在电脑上"]];
// 只给看、不能点：点了就开始干活，有的要好几分钟，引导就断在半路
const CAN = [["screen", "电脑上的事", "桌面太乱了，看看怎么收拾好"], ["search", "帮你查、帮你挑", "3000 块以内的手机，帮我挑三个"],
  ["video", "下视频、剪视频", "把这个视频下载下来"], ["phone", "手机上的事", "看看外卖到哪了"],
  ["clock", "到点叫你", "晚上 8 点提醒我交电费"], ["gear", "软件不会用", "屏幕太黑了，换成白的"]];

const SLOW_MS = 8000;  // 想了这么久还没动手：多半是模型刚启动，要先把资料读一遍（一两分钟）
let slowTimer = 0;
// at 在哪一步：say 打招呼 → talk 等它回话 → show 挑一件事 → watch 看它做 → can → phone → end。from：没做成时回哪一步重说
const PART = { talk: "say", show: "watch" };  // 这两步算在顶上哪一格
let at = "", back = "can", from = "say", base = null, since = 0, codeTimer = 0, linked = "", path = STEPS;
const read = () => { try { return localStorage.getItem(KEY) || ""; } catch { return DONE; } };
const save = (v) => { try { localStorage.setItem(KEY, v); } catch { /* 记不住：下次再看一遍 */ } };
export const teaching = () => !!at;

const steps = el(`<div class="ob-steps" hidden></div>`), page = el(`<div class="ob-page" hidden></div>`), foot = el(`<div class="ob-foot" hidden></div>`);
const closeLabel = closeBtn.getAttribute("aria-label");
const mask = el(`<div class="ob-mask" hidden></div>`);

const say = (text, draft) => `data-ob-say="${esc(text)}"${draft ? " data-ob-draft" : ""}`;
const row = ([ic, text, small, draft], i) => `<button type="button" data-ui="input" class="ob-row${i ? "" : " main"}" ${say(text, draft)}><i>${icon(ic)}</i><span>${esc(text)}<small>${small}</small></span></button>`;
const next = (label, to, main = true) => `<button type="button" class="btn${main ? " primary" : ""} ob-next" data-ui="tour" data-ob-go="${to}">${label}</button>`;
const bar = (label, to, main) => `<div class="ob-bar">${next(label, to, main)}</div>`;  // 页面最下面那个
const PAGES = {
  brain: () => "",  // onboard-brain.js 自己画
  say: () => `<div class="ob-hello"><i>${icon("chat")}</i><b>先跟我打个招呼</b><span>就像给朋友发微信，怎么说都行</span></div>
    ${row(HELLO, 0)}<p class="ob-hint">也可以在下面自己打字</p>`,
  show: () => `<div class="ob-hello"><i>${icon("play")}</i><b>再让我动手做一件</b><span>我来操作电脑，你看着就好</span></div>
    ${row(SHOW, 0)}<p class="ob-hint">想让我做别的，在下面打字就行</p>`,
  can: () => `<p class="ob-say">就这么简单！以后这些事，都可以打字叫我做：</p>
    <div class="ob-can">${CAN.map(([ic, name, t]) => `<div><b><i>${icon(ic)}</i>${name}</b><p>「${esc(t)}」</p></div>`).join("")}</div>
    ${bar("下一步", "phone")}`,
  phone: () => `<p class="ob-say">最后一步，连上手机，躺着也能叫我做事。</p>
    <div class="ob-phone"><div class="main"><b>拿手机叫我做事</b><div class="phl-qr"></div><ol><li>手机相机对着它，装上 App</li><li>打开 App，点「扫码连接」</li><li>再扫一次，就好了</li></ol><small>手机和电脑要连同一个 Wi-Fi</small></div>
      <div><b>让我替你点手机（安卓）</b><div class="ob-cable">${icon("screen")}<u></u>${icon("phone")}</div><ol><li>用充电线把手机插到电脑上</li><li>点「带我弄」，我一步步教你</li><li>手机上弹出来问，就点「允许」</li></ol><button type="button" data-ui="input" class="btn sm" ${say(HELP_PHONE)}>带我弄</button></div></div>
    ${bar("先不连，以后再说", "end", false)}`,
  end: () => `${linked ? `<p class="ob-say">${esc(linked)} 连上了！以后在手机上打字，我也看得到。</p>` : ""}
    <div class="ob-hello"><i>${icon("check")}</i><b>好了，你已经会用了</b><span>${newcomer() ? "最后给我起个名字、挑个性格吧" : "有事就打字叫我。不知道说什么，先点这几句"}</span></div>
    ${newcomer() ? "" : LAST.map((x) => row(x, 1)).join("")}${bar(newcomer() ? "下一步" : "开始用", "close")}`,  // 还要做人格测试的只留一条路：点了例子就走开，测试便错过了
};

function drawSteps() {
  const n = at === "end" ? path.length : path.findIndex(([id]) => id === (PART[at] || at));
  // 一条小路：走过的打勾、连线变实，助手的头像停在现在这一步
  steps.innerHTML = `<ol>${path.map(([id, ic, name], i) => `<li class="${i < n ? "ok" : i === n ? "now" : ""}"${i === n ? ' aria-current="step"' : ""}><i>${i < n ? icon("check") : i === n ? `<span class="ob-face">${face(me())}</span>` : icon(ic)}</i>${name}</li>`).join("")}</ol>`;
}
function go(to) {
  if (to === "close") return finish();
  clearTimeout(codeTimer);
  at = to;
  save(to === "watch" || to === "talk" ? back : to);  // 看它做的时候刷新：回到接下来那一步
  base = S.run?.id ?? null;
  drawSteps();
  page.innerHTML = PAGES[to]?.() || "";
  page.scrollTop = 0;
  page.classList.toggle("ob-one", to === "say" || to === "show" || to === "end" && newcomer());  // 只有一件事：摆在正中
  if (to === "phone") showCode();
  if (to === "brain") drawBrain(page, () => go("say"));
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
  if (!leave || !newcomer()) return;
  S.open = false;  // 捏角色那一页题目铺满整页：助手先收起来，不挡着
  keepOpen(false);
  sync();
  location.href = "/init";
}
async function begin(to = "say") {
  const lacks = await lacksModel();
  path = lacks ? [BRAIN, ...STEPS] : STEPS;
  go(lacks ? "brain" : to === "brain" ? "say" : to);
}
export function teach() {
  linked = "";
  S.full = false;
  begin();
}

// 点一句：发出去，或者写进输入框等用户补上网址
function pick(text, draft) {
  if (draft) {
    if (at === "end") finish(false);
    input.value = text;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.focus();
    return;
  }
  if (at === "end") finish(false); else watch();  // 正派活呢：先不带去捏角色
  start(text, ...(text === SHOW[1] ? SHOW_RUN : []));
}
const looking = () => at === "watch" || at === "talk";  // 露出聊天：等它回话、看它做
function watch() {
  const first = at === "say" || at === "brain";
  from = at === "brain" ? "say" : at;
  back = first ? "show" : at === "phone" || at === "end" ? at : "can";
  const was = base;
  since = Date.now();
  clearTimeout(slowTimer);
  slowTimer = setTimeout(() => { if (looking()) layout(); }, SLOW_MS + 100);
  go(first ? "talk" : "watch");
  base = was;
}

// 正在做的这件事到哪了：底下那条字和按钮跟着变
function drawFoot(d) {
  const fresh = S.run && S.run.id !== base ? d : null;
  const idle = !fresh || (active(fresh) && !fresh.steps?.length && fresh.status !== "waiting");
  const kind = idle ? (Date.now() - since > SLOW_MS ? "slow" : "wait") : active(fresh) ? (fresh.status === "waiting" ? "ask" : "doing") : fresh.status === "done" ? "done" : brainless() ? "brain" : "bad";
  const html = { wait: `<span>我在想，马上开始</span>${next("先看下一步", back, false)}`,
    slow: `<span>第一次用要先准备一下，可能要一两分钟，以后就快了。别关，好了我就开始</span>${next("先看下一步", back, false)}`,
    doing: `<span>我在做了，不会动你的鼠标。做得不对就打字告诉我</span>${next("先看下一步", back, false)}`,
    ask: `<span>我在问你，点一个，或者打字回我</span>${next("先看下一步", back, false)}`,
    done: `<span>${at === "talk" ? "回你了，说明接通了" : "做好了，看上面"}</span>${next("下一步", back)}`,
    brain: `<span>我还没接上大脑，接好就能做了</span>${next("接上大脑", "brain")}`,
    bad: `<span>这次没做成，没关系，换一句再试</span>${next("换一句", from, false)}${next("下一步", back)}` }[kind];
  if (foot.dataset.kind !== kind + from + back) { foot.dataset.kind = kind + from + back; foot.innerHTML = html; }
}
// 每次状态变了都会来：摆好窗口的样子
function layout() {
  const on = !!at, d = S.run?.data, watching = looking();
  if (on && !watching && S.run && S.run.id !== base && (active(d) || at === "brain")) return watch();  // 自己打字、说话发出去的，也去看它做
  const side = watching && S.liveOpen && S.run?.id !== base;
  S.stayLive = side;  // 做完了画面也留着，等用户点下一步
  document.body.classList.toggle("teaching", on);
  assist.classList.toggle("ob", on);
  assist.classList.toggle("ob-paged", on && !watching);
  const skips = on && at !== "end";
  assist.classList.toggle("ob-skips", skips);
  closeBtn.setAttribute("aria-label", skips ? "跳过引导" : closeLabel);
  assist.classList.toggle("ob-mute", at === "brain");  // 还没接模型，说了也做不成：输入框到「说句话」再出来
  assist.classList.toggle("ob-side", side);
  live.classList.toggle("ob-live", side);
  mask.hidden = steps.hidden = !on;
  page.hidden = !on || watching;
  foot.hidden = !watching;
  if (on && !watching && S.liveOpen) { S.liveOpen = false; live.hidden = true; }
  if (watching) drawFoot(d);
  if (side) {
    const now = active(d);
    const name = now ? d.steps?.[d.steps.length - 1]?.name || "" : "";
    live.dataset.cap = name.includes("工作流") ? "" : name;  // 新手听不懂这个词
    placeLive();
  }
}

if (!SCENE && !PHONE && !SHOT && !WORKER && !COVER) {
  document.body.append(mask);
  assist.querySelector(".assist-head").after(steps);
  closeBtn.append(el(`<span class="ob-skip">跳过</span>`));  // 引导时 × 写成「跳过」：本来就是一回事
  body.after(page, foot);
  afterSync.push(layout);
  assist.addEventListener("click", (e) => {
    if (!at) return;
    const to = e.target.closest("[data-ob-go]"), said = e.target.closest("[data-ob-say]");
    if (to) go(to.dataset.obGo);
    else if (said) pick(said.dataset.obSay, "obDraft" in said.dataset);
  });
  closeBtn.addEventListener("click", () => { if (at) finish(); }, true);  // 点 × 也是跳过
  Commands.on("assistant.teach", () => { teach(); return ""; });
}
// 第一次来的人自动开始；老用户（看过别的引导、有修为）不打扰。上次没走完的接着走
export function teachNewcomer() {
  const was = read();
  if (was === DONE || S.open && S.run && active(S.run.data)) return;
  if (PAGES[was]) { begin(was); return; }
  let old = (Growth.load()?.xp || 0) > 0;
  try { old ||= Object.keys(localStorage).some((k) => k.startsWith("cw.tour.")); } catch { old = true; }
  if (old) save(DONE); else teach();
}
