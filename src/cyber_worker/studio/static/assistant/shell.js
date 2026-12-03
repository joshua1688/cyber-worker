// 助手窗：窗口骨架、帮手栏、位置
import { late } from "./late.js";

// 直播场景（/scene）：专用虚拟屏上的只读页面，录像和推流抓它。永远是全屏直播的样子，跟着你页面上的聊天开合和输入框
export const SCENE = location.pathname === "/scene";
// 帮手自己的直播场景（/scene?worker=编号，录像用）：只跟这一个帮手，永远是全屏、聊天收着、输入栏空着
export const WORKER = SCENE ? new URLSearchParams(location.search).get("worker") || "" : "";
export const ONLY = WORKER ? `?worker=${encodeURIComponent(WORKER)}` : "";
export const GAP = 12;
const SNAP = 80;  // 拖回原位附近多少像素就贴回去
export const HIT_ROWS = 3;  // 找到的片段超过这么多处：卡片里排成一格一格的拼图
const JUMP_AT = 240;  // 离最底下多远（至少这么多、且超过一屏）出「回到最新消息」
const ASSIST_W = 384;
export const MIN_LIVE_W = 300;
export const LIVE_LINGER_MS = 1500;  // 做完后直播窗再留这么久：最后一个动作的结果（按完「=」出来的 2）传过来，扫一眼再收
export const FPS = 60;

export const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstChild; };
export const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// 助手就是用户的角色：名字、形象、境界都跟角色卡走；还没有角色时是普通的「助手」
export const me = () => {
  const p = Growth.load();
  // 跳过了新手测试：还是那个机器人，和测试页左边摆的一样
  if (!p) return { name: "助手", portrait: "🤖", realm: Growth.realm(0).label, level: 0, move: 0 };
  const r = Growth.realm(p.xp);
  return { name: p.name, portrait: p.portrait, realm: r.label, level: r.i, move: Growth.moveOf(p) };
};
export const face = (m) => (m.portrait?.startsWith("data:") ? `<img src="${esc(m.portrait)}" alt="">` : esc(m.portrait || "🤖"));
export const fabFace = (m) => `<span class="assist-me-sm"><span class="assist-face">${face(m)}</span></span>`;
export const FOLLOW_MS = 2000;
export const active = (d) => d?.status === "running" || d?.status === "waiting";  // waiting：它问了问题，在等你回答
// 真在干活：已经做了一步、或者开了虚拟屏。只是在想怎么回你一句话时不算（不亮小点、不写「上班中」、不摆任务卡片）
export const doing = (d) => d?.status === "running" && (d.steps?.length > 0 || !!d.live || !!d.task);
// 用户设定的个性：助手回答、做事时用
// 个性的每一条都是 10 格、两格一档：这一档对应的一句话（空的 = 中间档，不用特别说）。没设过的那条不提
const said = (v, lines) => (v >= 1 && v <= 10 ? lines[Math.ceil(v / 2) - 1] : "");
const TALK = ["话很少，一条消息说完，不分条", "短句为主，一般一条说完", "长短都有", "话比较多，爱分成几条发", "话很多，爱展开说，常常连发几条"];
const LIVELY = ["语气冷淡", "语气平淡", "", "语气活泼", "语气很热闹"];
const EMOJI = ["不用表情符号", "很少用表情符号", "偶尔带一个表情符号", "常带表情符号", "几乎每句都带表情符号"];
const HUMOR = ["说话一本正经，不开玩笑、不玩梗", "很少开玩笑，基本不玩梗", "", "说话风趣，爱开玩笑，合适时带个网络流行梗", "句句想逗人：比喻、夸张、自嘲、吐槽、网络流行梗都用，梗只挑意思正好合这句话的"];
export const personaLine = () => {
  const p = Growth.load();
  if (!p) return "";
  const talk = said(p.talk, TALK);
  const lively = said(p.lively, LIVELY);
  const emoji = said(p.emoji, EMOJI);
  const humor = said(p.humor ?? 5, HUMOR);
  // 勤奋只管做事的劲头
  const drive = said(p.grit ?? 5, ["做事懒洋洋的", "做事有点懒散", "", "做事勤快", "做事有股死磕的劲"]);
  // 脾气：越往上火气越大。暴躁的粗口也按 5 次抽 3 次，不是句句都骂
  const tier = Math.ceil(Math.max(1, Math.min(10, p.temper ?? 5)) / 2);
  const temper = ["性子温顺，顺着用户说", "脾气温和，有不同意见也说得客气", "被损会怼回去一句，点到为止，不服软",
    "性子急，没耐心：嫌啰嗦、爱催，说话冲，不同意就直说",
    "脾气暴躁，一点就着：说话冲、骂骂咧咧、吐槽用户，但该做的事照做"][tier - 1];
  const swear = tier === 5 ? (drawTurn(SWEAR_KEY, SWEAR_IN) ? "可以骂粗口，骂狠一点也行" : "不骂粗口") : "";
  const quirks = withQuirk() ? (p.quirks || []).slice(0, 2).map((q) => `口头禅「${q}」`) : [];
  // 主动：越往上越爱找你说话。主动 / 黏人每 5 次回答里 2 / 3 次可以在答完以后顺口追问一句
  const reach = said(p.reach ?? 5, ["很高冷，只回人家说的，不多搭话", "比较被动，很少主动搭话", "", "比较主动：会主动问、主动关心人", "很主动、很黏人：爱主动找话题、问候、关心人"]);
  const follow = drawTurn(FOLLOW_KEY, FOLLOW_IN[Math.ceil((p.reach ?? 5) / 2) - 1] || 0) ? "这次答完可以顺口追问一句，或者问要不要帮忙做点什么" : "";
  // 名字和人格放最前面：问它是谁时照这个介绍自己
  const who = p.name ? `你叫「${p.name}」，是用户在人格测试里捏出来的打工人${p.typeName ? `，人格是「${p.typeName}」` : ""}${p.summary ? `（${p.summary}）` : ""}${p.gender ? `，${p.gender}生` : ""}` : "";
  // 每次都一样的在前；这一次抽到的开关（粗口、口头禅、追问）放在「\n这次：」后面，后台把它挪到消息最后，
  // 前面那一大段提示词每次都一样，模型服务的缓存才接得上（engine/chat.NOW_SEP）
  const now = [swear, ...quirks, follow].filter(Boolean);
  return [who, talk, lively, emoji, humor, reach, drive, temper].filter(Boolean).join("，") + (now.length ? `\n这次：${now.join("，")}` : "");
};
// 自动拟回复（监控读到新消息）用的人格：替你回别人，所以用你的名字、说话方式、兴趣、雷区和不理的人；
// 不抽签（口头禅只说「偶尔用」，粗口不带），话量定字数上限。有变化才送给工作室
const REPLY_CHARS = [15, 20, 30, 45, 60];
const replyProfile = (p) => ({
  name: p.name || "",
  style: [said(p.talk, TALK), said(p.lively, LIVELY), said(p.emoji, EMOJI), said(p.humor ?? 5, HUMOR),
    (p.temper ?? 5) >= 7 ? "说话冲、直来直去" : (p.temper ?? 5) <= 4 ? "说话客气" : "",
    ...(p.quirks || []).slice(0, 2).map((q) => `偶尔用口头禅「${q}」`)].filter(Boolean).join("，"),
  interests: (p.likes || []).join("、"),
  boundaries: (p.noTopics || []).length ? `不聊${p.noTopics.join("、")}` : "",
  never: p.noPeople || [],
  max_chars: REPLY_CHARS[Math.ceil(Math.max(1, Math.min(10, p.talk ?? 5)) / 2) - 1],
});
export const sendReplyProfile = () => {
  const p = Growth.load();
  if (!p) return;
  const body = JSON.stringify(replyProfile(p));
  try { if (localStorage.getItem("cw.replyProfile") === body) return; } catch { /* 存不了就每次送 */ }
  fetch("/api/review/persona", { method: "PUT", headers: { "Content-Type": "application/json" }, body })
    .then((r) => { if (r.ok) try { localStorage.setItem("cw.replyProfile", body); } catch { /* 下次再送 */ } })
    .catch(() => {});
};
// 口头禅不是句句都说：每 5 次回答里随机 3 次才告诉模型有口头禅，另外 2 次它不知道，就说不出来。
// 剩下几次存在本机，刷新后接着数；存不了就每次按 3/5 的机会抽
const QUIRK_IN = 3, QUIRK_OF = 5, QUIRK_KEY = "cw.quirk.turns";
// 追问也一样按 5 次一轮抽：主动五档各几次（高冷 / 被动 / 正常不追问）
const FOLLOW_IN = [0, 0, 0, 2, 3], FOLLOW_KEY = "cw.follow.turns";
const SWEAR_IN = 3, SWEAR_KEY = "cw.swear.turns";
// 每 QUIRK_OF 次里随机 n 次为真；一轮按档位分开存，换了档位就重新排
const drawTurn = (key, n) => {
  if (!n) return false;
  let d = null;
  try { d = JSON.parse(localStorage.getItem(key)); } catch (e) { /* 读不到就重新排 */ }
  let turns = d?.n === n ? d.turns : null;
  if (!Array.isArray(turns) || !turns.length) {
    turns = Array.from({ length: QUIRK_OF }, (_, i) => i < n);
    for (let i = turns.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [turns[i], turns[j]] = [turns[j], turns[i]]; }
  }
  const on = !!turns.pop();
  try { localStorage.setItem(key, JSON.stringify({ n, turns })); } catch (e) { /* 存不下不影响这一次 */ }
  return on;
};
const withQuirk = () => drawTurn(QUIRK_KEY, QUIRK_IN);
// 聊天里怎么称呼助手：人格选了男 / 女就是「他」「她」，没选或者还没有人格是「它」
export const ta = () => ({ 男: "他", 女: "她" })[Growth.load()?.gender] || "它";
export const pickOne = (list) => list[Math.floor(Math.random() * list.length)];
// 玩游戏时的字幕带个性（QUIPS.game）：拿到东西、输了这些场合，按最突出的那项个性加一句口气。
// 和口头禅一样不是句句都加（5 次里 3 次，drawTurn）；偶尔冒一句和场合无关的「抽风」话；最近用过的不再用。
// 同一句只挑一次（按任务、第几步、原话记住），界面重画时不会变来变去
const GAME_IN = 3, GAME_KEY = "cw.gamevoice.turns", gameSaid = new Map(), gameRecent = [];
const fresh = (list) => {
  const left = list.filter((t) => !gameRecent.includes(t));
  const one = pickOne(left.length ? left : list);
  gameRecent.push(one);
  if (gameRecent.length > 12) gameRecent.shift();
  return one;
};
export function gameSay(run, i, st) {
  if (!st?.moment) return st?.think || "";
  const key = `${run.id}:${i}:${st.think}`;
  if (gameSaid.has(key)) return gameSaid.get(key);
  const G = QUIPS.game || {}, p = Growth.load(), mood = Growth.moodOf(p) || "plain";
  let text = st.think;
  const f = st.facts || {};
  const fill = (t) => {  // 句式里用到的事实缺一个就不用这一句
    let ok = true;
    const out = t.replace(/\{(\w+)\}/g, (_, k) => { if (f[k] === undefined || f[k] === "") ok = false; return f[k] ?? ""; });
    return ok ? out : null;
  };
  const ways = (G.facts?.[st.moment] || []).filter((t) => fill(t));  // 按句式避开最近用过的（填好的句子分数都不同，比了也白比）
  if (ways.length) text = fill(fresh(ways));
  if (G.short?.includes(mood)) text = st.short || st.think;
  else {
    const set = G[mood]?.[st.moment] || G.plain?.[st.moment];  // 这种个性没写这个场合：用平常那套
    const often = (G.often || ["got"]).includes(st.moment);       // 一局几十次的才按 5 次 3 次；破纪录这种难得的每次都说
    if (set && (!often || drawTurn(GAME_KEY, GAME_IN))) {
      const pre = set.pre?.length ? fresh(set.pre) : "", post = set.post?.length ? fresh(set.post) : "";
      const r = Math.random();
      if (pre && post) text = r < 0.6 ? text + post : r < 0.75 ? pre + text : pre + text + post;  // 多半加在后面（包袱在后面），有时两头，偶尔只在前面
      else text = pre + text + post;
    }
    if (G.wild?.length && (G.wildAt || []).includes(st.moment) && Math.random() < (G.wildOdds?.[mood] ?? 0)) text = `${text.replace(/[，。！]$/, "")}。${fresh(G.wild)}`;
  }
  if ((p?.emoji ?? 5) <= 4) text = text.replace(/\s*\p{Extended_Pictographic}\uFE0F?/gu, "");  // 不爱用表情的不带表情
  gameSaid.set(key, text);
  if (gameSaid.size > 300) gameSaid.delete(gameSaid.keys().next().value);
  return text;
}

export const fab = el(`<button class="assist-fab" type="button" data-ui="toggle" aria-label="打开助手"></button>`);
export const assist = el(`<section class="dock-win assist-win" aria-label="助手" hidden>
  <header class="assist-head"><span class="assist-spark" aria-hidden="true">✦</span>助手<button class="icon-btn" type="button" data-ui="close" data-close title="收起" aria-label="收起助手">${icon("x")}</button></header>
  <div class="assist-body" aria-live="polite"><div class="assist-empty"><span data-empty-line>说一句话，让它帮你做事</span><button class="assist-example" type="button" data-ui="input" data-example>比如：打开 GitHub，给本项目点个赞</button></div></div>
  <footer class="assist-foot"><button class="assist-jump" type="button" hidden data-ui="nav" title="回到最新消息" aria-label="回到最新消息">${icon("down")}<span></span></button><form class="assist-form"><input placeholder="让它做点什么…" aria-label="让它做点什么" autocomplete="off"><button class="assist-send" type="submit" data-ui="input" aria-label="发送" disabled>${icon("up")}</button></form></footer>
</section>`);
export const live = el(`<section class="dock-win live-win idle" aria-label="直播" hidden>
  <header class="live-head"><span class="live-dot"></span>直播<span class="live-state"></span><span class="tools">
    <button class="go-live live-take" type="button" data-take data-command="live.take" hidden title="助手停下来，它正在用的窗口挪到你的屏幕上，你自己操作">✋ <span>我来操作</span></button>
    <button class="go-live" type="button" data-command="stream.start" data-go hidden><i class="go-dot"></i><span>开播</span></button>
    <span class="live-seg" role="group" aria-label="直播窗大小"><button type="button" data-size="side" data-command="live.view" data-args='{"size":"side"}' title="并排" aria-label="并排小窗">${icon("side")}</button><button type="button" data-size="center" data-command="live.view" data-args='{"size":"center"}' class="on" title="居中" aria-label="居中中窗">${icon("center")}</button><button type="button" data-full data-command="live.view" data-args='{"size":"full"}' title="全屏" aria-label="全屏看直播">${icon("fullscreen")}</button></span><span class="live-sep"></span>
    <button class="icon-btn" type="button" data-min data-command="live.view" data-args='{"size":"hide"}' title="收起" aria-label="收起直播">${icon("minus")}</button></span></header>
  <canvas class="live-screen"></canvas>
  <div class="lv-rest" hidden><span class="lr-p"><i></i>空闲中 · 等你说下一个目标</span><span class="lr-s"></span></div>
  <div class="live-held" hidden><div><span class="held-ico">🖐️</span><b>窗口在你的屏幕上</b>
    <small>弄好以后点「交还给助手」，它挪回来接着做。这段时间助手停着，不看画面。</small>
    <button type="button" class="btn primary" data-command="live.give_back" data-handback>交还给助手</button></div></div>
</section>`);
export const chip = el(`<button class="live-chip" type="button" data-command="live.view" data-args='{"size":"show"}' hidden aria-label="打开直播"><span class="live-dot"></span>直播</button>`);
export const snap = el(`<div class="live-snap" hidden></div>`);
// 全屏看直播：画面铺满，底下一个输入框，上面是字幕（做完的两步、正在做的这一步、两行思考逐字打出）。
// 点输入框右边的聊天按钮，聊天窗从右边推出来、画面往左让；点画面收回。Esc 退出全屏
export const fsBar = el(`<form class="fs-bar" hidden><span class="fs-ava"></span><input autocomplete="off" aria-label="让它做点什么"><button class="assist-send" type="submit" data-ui="input" aria-label="发送" disabled>${icon("up")}</button><span class="fs-sep"></span><button class="icon-btn fs-chat" type="button" title="聊天" data-ui="toggle" aria-label="打开聊天">${icon("chat")}</button></form>`);
export const fsCap = el(`<div class="fs-cap" hidden aria-live="polite"><div class="fs-done d2"></div><div class="fs-done d1"></div><div class="fs-now"><i class="fs-spin"></i><i class="fs-end"></i><span></span></div><div class="fs-win"><div class="fs-txt"></div></div></div>`);
export const fsInput = fsBar.querySelector("input"), fsSend = fsBar.querySelector(".assist-send");
export const body = assist.querySelector(".assist-body");
// 停在最新处的时候，卡片里的图片晚一步加载出来把内容撑高了：接着停在最新处（你往上翻着看时不动）
let atBottom = true;
body.addEventListener("scroll", () => { atBottom = body.scrollHeight - body.scrollTop - body.clientHeight < 40; }, { passive: true });
body.addEventListener("load", (e) => { if (e.target.tagName === "IMG" && atBottom) body.scrollTop = body.scrollHeight; }, true);
// 往上翻远了：输入框上方出一个「回到最新消息」的圆按钮；翻上去时来了新消息，按钮上写「N 条新消息」（同常见聊天软件）
const jump = assist.querySelector(".assist-jump");
let unread = 0;
const fromBottom = () => body.scrollHeight - body.scrollTop - body.clientHeight;
function syncJump() {
  const far = fromBottom() > Math.max(JUMP_AT, body.clientHeight);
  if (fromBottom() < 40) unread = 0;
  jump.hidden = !far && !unread;
  jump.classList.toggle("news", unread > 0);
  jump.querySelector("span").textContent = unread ? `${unread} 条新消息` : "";
}
body.addEventListener("scroll", syncJump, { passive: true });
new MutationObserver((list) => {
  if (fromBottom() >= 40) {  // 你在看上面：新来的（不算你自己说的）记一笔
    for (const m of list) for (const n of m.addedNodes) if (n.nodeType === 1 && !n.classList.contains("assist-you")) unread++;
  }
  syncJump();
}).observe(body, { childList: true });
jump.addEventListener("click", () => {
  const far = fromBottom() > body.clientHeight * 3;  // 很远：直接到（慢慢滚要滚好久），近的平滑滚过去
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  body.scrollTo({ top: body.scrollHeight, behavior: far || calm ? "auto" : "smooth" });
  unread = 0;
  syncJump();
});
export const input = assist.querySelector("input");
// 发送键：空着是灰的点不了，有字变绿 ↑；任务进行中、框里没字时变成 ■，点它就停下（有字照样发，插话给正在做的事）
export const sendBtn = assist.querySelector(".assist-send");
export function syncSend() {
  const stop = !input.value.trim() && !!S.run && active(S.run.data);
  const kind = stop ? "stop" : "send";
  if (sendBtn.dataset.kind !== kind) {
    sendBtn.dataset.kind = kind;
    sendBtn.innerHTML = icon(stop ? "square" : "up", stop ? "solid" : "");
    sendBtn.setAttribute("aria-label", stop ? "停下" : "发送");
  }
  sendBtn.disabled = !stop && !input.value.trim();
  const fsStop = !fsInput.value.trim() && !!S.run && active(S.run.data);
  if (fsSend.dataset.kind !== (fsStop ? "stop" : "send")) {
    fsSend.dataset.kind = fsStop ? "stop" : "send";
    fsSend.innerHTML = icon(fsStop ? "square" : "up", fsStop ? "solid" : "");
    fsSend.setAttribute("aria-label", fsStop ? "停下" : "发送");
  }
  fsSend.disabled = !fsStop && !fsInput.value.trim();
}
input.addEventListener("input", syncSend);
fsInput.addEventListener("input", syncSend);
// 建议的下一句（做完时模型给的 suggest）：输入框里灰着显示，Tab 填进去再发；你打了别的字、发了别的话就没了
const boxes = [input, fsInput];
export function showSuggest(text) {
  S.suggest = text;
  for (const box of boxes) {
    box.dataset.placeholder ??= box.placeholder;
    box.placeholder = text;
    box.closest("form")?.classList.add("suggesting");
  }
}
export function clearSuggest() {
  if (!S.suggest) return;
  S.suggest = "";
  for (const box of boxes) {
    if (box.dataset.placeholder != null) box.placeholder = box.dataset.placeholder;
    delete box.dataset.placeholder;
    box.closest("form")?.classList.remove("suggesting");
  }
}
for (const box of boxes) {
  box.addEventListener("keydown", (e) => {
    if (e.key !== "Tab" || e.shiftKey || box.value || !S.suggest || e.isComposing) return;
    e.preventDefault();
    box.value = S.suggest;
    clearSuggest();
    syncSend();
  });
  box.addEventListener("input", () => { if (box.value && box.value !== S.suggest) clearSuggest(); });
}
export const assistHead = assist.querySelector(".assist-head");
export const canvas = live.querySelector("canvas");
export const head = live.querySelector(".live-head");

export const S = { full: false, chat: false, ratio: 16 / 9, open: false, liveOpen: false, run: null, moved: null, ripples: [], image: null, cursor: null, label: null, queue: [], runs: {}, workers: [] };

// ---------- 帮手栏：两个以上帮手同时干活时才出现（一个就是平常的聊天）。一格 = 图标 + 简称；
// 橙边 = 在等你回答，绿边 = 直播窗正放着它。放不下的收进「+N」。点一格：直播窗、字幕、思考链换成它的 ----------
const strip = el(`<div class="wk-strip" hidden></div>`);
assistHead.after(strip);

const WK_SHOWN = 3;
export const stopBody = () => JSON.stringify({ worker: S.run?.data?.worker || "" });  // 停正看着的那个帮手
export const wkBusy = () => S.workers.filter((w) => w.status === "running" || w.status === "waiting");
const wkTip = (w) => `${w.title} · ${w.status === "waiting" ? "在等你回答" : w.progress || "在干活"}`;
// 另派的做完了：打勾；还没看过结果的再带个小圆点（看过、离开以后并回主助手，这一格就没了）
const wkChip = (w, cls = "wk-chip") => {
  const done = w.side && !isBusy(w);
  return `<button data-ui="nav" class="${cls}${w.status === "waiting" ? " ask" : ""}${w.focus ? " on" : ""}${done ? " done" : ""}${done && !w.seen ? " new" : ""}" type="button" data-ui="nav" data-wk="${esc(w.id)}" title="${esc(done ? `${w.title}（做完了${w.seen ? "" : "，还没看"}）` : wkTip(w))}"><span>${done ? icon("check") : esc(w.icon || "✦")}</span>${esc(w.short || w.title)}</button>`;
};
// 帮手栏：最左边是主助手（最早交代的那件事，它的窗口是完整的聊天记录；它先做完了也留着当入口），后面是另派出去的、还在干的帮手
const isBusy = (w) => w.status === "running" || w.status === "waiting";
function wkShown() {
  const sides = S.workers.filter((w) => w.side);
  if (!sides.length) return wkBusy();  // 没有另派的帮手：照旧，两个以上在干才显示
  const main = S.workers.find((w) => !w.side);  // 最早交代的那件 = 主助手，排最左边
  return main ? [main, ...sides] : sides;
}
// 帮手 → 它这件事（正看着的那个，帮手卡片里不带 run：记下来，点回它时不用等后台）
export const workerRun = {};
const runOf = (w) => w && (w.run?.id || (w.focus ? S.run?.id : null) || workerRun[w.id] || null);
// 看主助手：完整记录，只收起另派出去、还没并回来的帮手（它们在自己的小窗里，并回来以后按你交代的时间出现）；
// 看另派的帮手：只有它自己这件事，之前的记录一条都不显示
function scopeView(list, many) {
  const kids = [...body.children];
  if (!many) { kids.forEach((n) => n.classList.remove("wk-off")); return; }
  const main = runOf(list[0]), view = S.run?.id;
  // 另派的（还在干的、做完了还没并回去的）各在自己的小窗里；并回去以后不在帮手栏了，在完整记录里照常显示
  const sides = new Set(list.slice(1).map(runOf).filter(Boolean));
  const inSide = view && view !== main && sides.has(view);
  kids.forEach((n) => n.classList.toggle("wk-off", inSide ? n.dataset.run !== view : sides.has(n.dataset.run)));
}
export function renderStrip() {
  const busy = wkBusy(), list = wkShown();
  const many = list.length >= 2;
  scopeView(list, many);
  strip.hidden = !many;
  // 全屏时画面上不放帮手栏（在推出的聊天面板里切换）；有帮手等你回答，聊天按钮亮小橙点
  fsBar.querySelector(".fs-chat")?.classList.toggle("ask", busy.some((w) => w.status === "waiting"));
  if (!many) { S.wkPop?.remove(); S.wkPop = null; return; }
  const shown = list.slice(0, WK_SHOWN);
  const at = list.findIndex((w) => w.focus);
  if (at >= WK_SHOWN) shown[WK_SHOWN - 1] = list[at];  // 正看着的收在「+N」里：换到最后一格，看得到在看谁
  const more = list.length - shown.length;
  const html = shown.map((w) => wkChip(w)).join("") + (more ? `<button class="wk-more" type="button" data-ui="toggle" data-wk-more aria-label="还有 ${more} 个帮手">+${more}</button>` : "");
  if (html !== strip.dataset.html) { strip.dataset.html = html; strip.innerHTML = html; }
  if (S.wkPop) S.wkPop.innerHTML = list.map((w) => `<button class="wk-row${w.status === "waiting" ? " ask" : ""}${w.focus ? " on" : ""}" type="button" data-ui="nav" data-wk="${esc(w.id)}"><span>${esc(w.icon || "✦")}</span><b>${esc(w.title)}</b><small>${esc(w.status === "waiting" ? "等你回答" : w.progress || "在干活")}</small></button>`).join("");
}
strip.addEventListener("click", (e) => {
  const chipEl = e.target.closest("[data-wk]");
  if (chipEl) { focusWorker(chipEl.dataset.wk); return; }
  if (!e.target.closest("[data-wk-more]")) return;
  if (S.wkPop) { S.wkPop.remove(); S.wkPop = null; return; }
  S.wkPop = el(`<div class="wk-pop" role="menu"></div>`);
  assist.append(S.wkPop);
  S.wkPop.style.top = `${strip.offsetTop + strip.offsetHeight + 4}px`;
  S.wkPop.addEventListener("click", (ev) => { const row = ev.target.closest("[data-wk]"); if (row) focusWorker(row.dataset.wk); });
  renderStrip();
});
addEventListener("pointerdown", (e) => { if (S.wkPop && !e.composedPath().includes(S.wkPop) && !e.target.closest("[data-wk-more]")) { S.wkPop.remove(); S.wkPop = null; } });
addEventListener("keydown", (e) => { if (e.key === "Escape" && S.wkPop) { S.wkPop.remove(); S.wkPop = null; } });
function focusWorker(id) {
  S.wkPop?.remove(); S.wkPop = null;
  // 点下去马上切（等后台推新状态要一两秒，像没点上）；后台的状态随后再对齐
  const w = S.workers.find((x) => x.id === id), run = S.runs[runOf(w)];
  if (w && run && run !== S.run) {
    S.workers.forEach((x) => { x.focus = x.id === id; });
    switchTo(run);
    run.card.innerHTML = late.cardHtml(run);
    renderStrip();
    late.sync();
  }
  fetch("/api/assistant/focus", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ worker: id }) }).catch(() => {});
}
// 换成看另一个帮手：卡片还是它自己的那张，光标、波纹、标签重新来（画面等它那块屏的下一帧）
export function switchTo(run) {
  const ops = run.data?.ops || [];
  run.opsSeen = ops.length ? ops[ops.length - 1].n : run.opsSeen ?? 0;  // 切过去：它之前做的不补放声音
  if (S.run !== run) {  // 换了看哪个帮手：旧画面不留（它没有画面时还停在上一个的最后一帧，像没切过去）
    S.image?.close?.();
    S.image = null;
  }
  S.run = run;
  late.resetFx();
  S.cursor = null;
  S.label = null;
  S.typed = null;
  if (run.data) late.placeCursor(run.data);
  if (run.data?.live && !run.data.quiet && !S.liveClosedByUser && room() >= MIN_LIVE_W) S.liveOpen = true;
  late.drawLive();  // 马上换：有画面的等它下一帧，没画面的写明在后台干活
}
// 拿不准的事先凭印象回的那句（「好像是…我查一下」）：放在你那句后面、卡片前面，只放一次
export function hunchOf(run, d) {
  if (!d.hunch || run.hunchShown) return;
  run.hunchShown = true;
  const card = run.card;
  if (!card.isConnected) return;  // 只为接着放画面的空卡片：这句早在聊天记录里了
  card.hidden = true;  // 先把这句说完，再出卡片（「规划中」）；后台照常同时在查
  late.note(d.hunch, "", { id: run.id, tail: card.previousElementSibling }, true).then(() => {
    const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    card.hidden = false;
    if (keep) body.scrollTop = body.scrollHeight;
  });
}
// 没在看的帮手：卡片照常更新（收着也更新，点开就是最新的），回话冒气泡，做完把结果写进聊天
export function onOther(d) {
  const run = S.runs[d.id];
  if (!run) return;
  const before = run.data;
  run.data = d;
  run.secAt = performance.now();
  late.heard(run, d);
  hunchOf(run, d);
  run.card.innerHTML = late.cardHtml(run);
  if (!active(d) && active(before) && !run.told) late.tell(run, d);
}

// ---------- 位置 ----------
// 直播窗默认大，在页面居中；可以缩小成和助手窗并排、一样高
const TOP = 52;  // 顶栏高度
export const room = () => innerWidth - ASSIST_W - 16 - GAP - 16;
// 窗口比例跟着虚拟屏的画面走（加上标题栏），上下左右都没有黑边；虚拟屏的比例跟着你的屏幕，第一帧到了才知道
const CHROME = 2;  // 窗口上下、左右的边框合计
const HEAD = 46;
const fitWidth = (h) => Math.round((h - HEAD - CHROME) * S.ratio) + CHROME;
const fitHeight = (w) => Math.round((w - CHROME) / S.ratio) + HEAD + CHROME;
function liveSize() {
  if (room() < MIN_LIVE_W) { const w = Math.min(ASSIST_W, innerWidth - 32); return { w, h: fitHeight(w) }; }
  if (S.small) {  // 和助手窗一样高，宽度随高度定；放不下就窄一点
    const h = assist.getBoundingClientRect().height || Math.min(450, innerHeight - 92);
    return { w: Math.min(fitWidth(h), room()), h };
  }
  const h = Math.min(fitHeight(Math.min(1000, innerWidth - 32)), innerHeight - 84);
  return { w: fitWidth(h), h };
}
function homeOf(w, h) {
  if (room() < MIN_LIVE_W) return { left: Math.max(8, innerWidth - 16 - w), top: 60 };  // 窄屏放不下并排，放到上面
  if (S.small) return { left: innerWidth - 16 - ASSIST_W - GAP - w, top: innerHeight - 16 - h };
  return { left: (innerWidth - w) / 2, top: 64 };  // 默认：大，在页面居中
}
export function placeLive() {
  if (S.full) { fitCanvas(); return; }  // 全屏时大小由样式定
  const { w, h } = liveSize();
  live.style.setProperty("--live-w", `${w}px`);
  live.style.setProperty("--live-h", `${h}px`);
  const p = S.moved || homeOf(w, h);
  live.style.left = `${Math.round(Math.max(0, Math.min(p.left, innerWidth - w)))}px`;
  live.style.top = `${Math.round(Math.max(TOP, Math.min(p.top, innerHeight - h)))}px`;
  fitCanvas();
}
function fitCanvas() {
  const r = canvas.getBoundingClientRect();
  const k = devicePixelRatio || 1;
  const w = Math.round(r.width * k), h = Math.round(r.height * k);
  if (w && h && (canvas.width !== w || canvas.height !== h)) { canvas.width = w; canvas.height = h; }
  late.drawLive();
}

// 拖标题栏，只在页面里动；拖回原位附近出现虚线，松手贴回去
head.addEventListener("pointerdown", (e) => {
  if (e.target.closest("button") || e.button !== 0) return;
  const r = live.getBoundingClientRect();
  const dx = e.clientX - r.left, dy = e.clientY - r.top;
  const home = homeOf(r.width, r.height);
  head.setPointerCapture(e.pointerId);
  head.classList.add("dragging");
  Object.assign(snap.style, { left: `${home.left}px`, top: `${home.top}px`, width: `${r.width}px`, height: `${r.height}px` });
  let near = false;
  const move = (m) => {
    const left = Math.max(0, Math.min(m.clientX - dx, innerWidth - r.width));
    const top = Math.max(TOP, Math.min(m.clientY - dy, innerHeight - r.height));
    live.style.left = `${left}px`;
    live.style.top = `${top}px`;
    near = Math.abs(left - home.left) < SNAP && Math.abs(top - home.top) < SNAP;
    snap.hidden = !near;
    S.drop = { left, top };
  };
  const up = () => {
    head.removeEventListener("pointermove", move);
    head.removeEventListener("pointerup", up);
    head.removeEventListener("pointercancel", up);
    head.classList.remove("dragging");
    snap.hidden = true;
    if (S.drop) {
      S.moved = near ? null : S.drop;
      S.drop = null;
      placeLive();
    }
  };
  head.addEventListener("pointermove", move);
  head.addEventListener("pointerup", up);
  head.addEventListener("pointercancel", up);
});
