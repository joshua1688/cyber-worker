// 助手窗：回答问题、聊天记录、跟着任务走、直播画面、场景、主动找你
import { late } from "./late.js";
import {
  FOLLOW_MS,
  FPS,
  MIN_LIVE_W,
  ONLY,
  S,
  SCENE,
  WORKER,
  active,
  assist,
  body,
  canvas,
  chip,
  clearSuggest,
  css,
  doing,
  el,
  esc,
  fab,
  fsBar,
  fsCap,
  fsInput,
  fsSend,
  input,
  live,
  me,
  personaLine,
  renderStrip,
  room,
  sendBtn,
  sendReplyProfile,
  showSuggest,
  snap,
  stopBody,
  switchTo,
  syncSend,
  wkBusy,
} from "./shell.js";
import {
  COVER,
  DRAFT_KEY,
  afterSync,
  fsAva,
  goBtn,
  renderCap,
  setChat,
  setFull,
  sync,
  working,
} from "./window.js";
import {
  over,
  placeOver,
} from "./goal.js";
import { youSent, youTyped } from "./you_keys.js";
import {
  CLICK_MS,
  CURSOR,
  CURSOR_MS,
  DRAG_SLOP,
  LABEL_FADE,
  LABEL_MS,
  PRESS_FADE_MS,
  TIP_REST,
  TURN_MIN,
  TYPED_FADE,
  TYPED_MS,
  bubbles,
  cardHtml,
  chainHtml,
  cursorNow,
  drawClick,
  drawDart,
  drawDrag,
  drawHold,
  drawHover,
  fxAlive,
  labelAlive,
  note,
  openStream,
  place,
  resetFx,
  sticker,
  stickerAfter,
  tell,
  typedAlive,
  typedText,
} from "./task.js";
import {
  choiceBlock,
  memoCard,
  settleChoice,
  showMemo,
  youLines,
} from "./cards.js";
import {
  cardOf,
} from "./show.js";

// 前面的部分在调用时才用到的名字：一开始就挂到 late 上（函数声明会提升，和拆之前一样；读到的是活的值）
Object.defineProperties(late, {
  addRun: { get: () => addRun, enumerable: true },
  answersOf: { get: () => answersOf, enumerable: true },
  bubbleSpot: { get: () => bubbleSpot, enumerable: true },
  calmMotion: { get: () => calmMotion, enumerable: true },
  drawAnswers: { get: () => drawAnswers, enumerable: true },
  drawLive: { get: () => drawLive, enumerable: true },
  enterChat: { get: () => enterChat, enumerable: true },
  heard: { get: () => heard, enumerable: true },
  keepOpen: { get: () => keepOpen, enumerable: true },
  leaveChat: { get: () => leaveChat, enumerable: true },
  saveView: { get: () => saveView, enumerable: true },
  speaking: { get: () => speaking, enumerable: true },
  start: { get: () => start, enumerable: true },
  wake: { get: () => wake, enumerable: true },
});

// 你回答它的问题（在这一页点的、打的，还是别处回的：聊天软件、另一个标签页）：聊天里是「你的回答」，思考链从这里接一张新卡片
function answersOf(d) { return (d?.talk || []).filter((t) => t.answer); }
function answerTurn(run, text, at = run.data.steps.length, secrets = null) {
  body.querySelector(".assist-empty")?.remove();
  const yous = youLines({ shown: text, secrets });
  const card = el(`<div class="assist-card"></div>`);
  run.card.innerHTML = chainHtml({ ...run.data, status: "done", steps: run.data.steps.slice(run.base || 0, at) });
  run.base = at;
  for (const you of yous) you.dataset.run = run.id;
  card.dataset.run = run.id;
  if (run.tail?.isConnected) run.tail.after(...yous, card); else body.append(...yous, card);
  run.card = card;
  run.tail = card;
  card.addEventListener("click", (e) => {  // 回答以后接的新卡片也要能展开（原来只有第一张绑了）
    if (!e.target.closest("[data-toggle]") || run.card !== card) return;
    run.open = !run.open;
    card.innerHTML = cardHtml(run);
  });
  card.innerHTML = cardHtml(run);
  body.scrollTop = body.scrollHeight;
}
// 后台记着的回答里，这一页还没画的（不是在这一页回的）：照记录补上
function drawAnswers(run, d) {
  const got = answersOf(d);
  for (let i = run.answered || 0; i < got.length; i++) answerTurn(run, got[i].shown || got[i].you, Math.min(got[i].at ?? d.steps.length, d.steps.length), got[i].secrets);
  run.answered = Math.max(run.answered || 0, got.length);
}
// 这次启动以来做完的一件事：你说的话、它问你的和你答的、收起的卡片、它的回答，照原样直接显示
function pastRun(d) {
  body.querySelector(".assist-empty")?.remove();
  if (d.text) {
    const you = el(`<div class="assist-you"></div>`);
    you.textContent = d.text;
    body.append(you);
  }
  if (d.hunch) note(d.hunch, "", null, true);
  for (const t of answersOf(d)) {
    if (t.q) note(t.q);
    body.append(...youLines(t));
  }
  const card = el(`<div class="assist-card"></div>`);
  body.append(card);
  const run = cardOf(card, d);
  run.hunchShown = !!d.hunch;
  return run;  // 结果由 restore 在它真正做完的位置放（tell）
}
// 聊天记录在后台留到程序重启：打开、刷新、换页都照着重画，和模型记得的一致
S.restoring = false;  // 重画聊天记录时（不打字、不响）
async function restore() {
  let items = [];
  try { items = (await (await fetch("/api/assistant/transcript")).json()).items || []; } catch { return; }
  S.restoring = true;
  // 问题和卡片按开始的先后放；结果等到它做完的那个时间点再放（几件同时干，先做完的结果排前面，和当时看到的一样）
  const pending = [];
  const flush = (until) => {
    pending.sort((a, b) => a.end - b.end);
    while (pending.length && (until === undefined || pending[0].end <= until)) {
      const { run, d } = pending.shift();
      run.tail = body.lastElementChild;
      tell(run, d);
    }
  };
  for (const e of items) {
    flush(e.at);
    if (e.kind === "active") body.append(el(`<div class="assist-slot" data-slot="${esc(e.id)}"></div>`));  // 还在干的：先占位
    else if (e.kind === "reach") note(e.text, "", null, true);
    else if (e.kind === "memo") body.append(memoCard(e.changes || []));
    else if (e.kind === "chat") {  // 帮手在干活时助手自己回的一句
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = e.you;
      body.querySelector(".assist-empty")?.remove();
      body.append(you);
      if (e.options?.length) {  // 后面还有话：这道已经答过了，直接是一问一答的文字
        const b = choiceBlock(e.text, e.options);
        body.append(b);
        if (e !== items[items.length - 1]) settleChoice(b);
      }
      else if (e.text) note(e.text, "", null, true, e.sticker);
      else stickerAfter(e.sticker, null, null, true);
    } else pending.push({ run: pastRun(e.run), d: e.run, end: e.end ?? e.at ?? 0 });
  }
  flush();
  S.restoring = false;
  body.scrollTop = body.scrollHeight;
}
function addRun(id, text, data = null, look = true) {
  if (S.runs[id]) {  // 已经有这件事的卡片（状态推送和发消息的回复谁先到不一定）：不再加一份
    if (look && S.run !== S.runs[id]) switchTo(S.runs[id]);
    return;
  }
  body.querySelector(".assist-empty")?.remove();
  let resumed = false;
  const card = el(`<div class="assist-card"></div>`);
  // 排着队的那几句一起轮到了（后台合成一句交给它）：去掉「排队中」，卡片接在最后一句下面
  const all = S.queue.map((q) => q.text).join("\n");
  const one = S.queue.findIndex((q) => q.text === text);  // 视频的队：一个一个轮到，不一定排在最前
  const waited = S.queue.length && text === all ? S.queue.splice(0) : one >= 0 ? S.queue.splice(one, 1) : null;
  if (waited) {
    waited.forEach((q) => q.tag.remove());
    waited[waited.length - 1].you.after(card);
  } else {
    const you = el(`<div class="assist-you"></div>`);
    you.textContent = text;
    const held = body.querySelector(`[data-slot="${CSS.escape(id)}"]`);  // 刷新、换页前就在干的：放回它原来的位置
    resumed = !!held;
    const slot = held || [...body.querySelectorAll(".assist-spot")].find((x) => x.dataset.text === text);  // 你说这句时占好的位置
    if (slot) slot.replaceWith(you, card); else body.append(you, card);
  }
  const keptLive = S.liveOpen && !!S.run?.data?.kept;  // 上一件留着虚拟显示器：直播窗不收，接着看
  const run = cardOf(card, data || { id, text, status: "running", steps: [], sec: 0 });
  run.opsSeen = data ? null : 0;  // 中途接上的（刷新、别的帮手）：已经做过的操作不补放声音
  run.resumed = resumed;  // 之前就在干的：它已经问过的那句直接摆出来，不重新打一遍
  run.joined = !!data;  // 中途接上的（全屏窗口、刷新）：光标直接停在最后的位置，不重播
  S.runs[id] = run;
  card.dataset.run = id;
  const mine = card.previousElementSibling;  // 你说的那句（排过队的是最后一句）：和卡片一起算这件事的
  if (mine?.classList.contains("assist-you")) mine.dataset.run = id;
  if (!look) { body.scrollTop = body.scrollHeight; renderStrip(); return; }  // 只添一张卡片，接着看现在这个
  S.run = run;
  resetFx();
  S.cursor = null;
  S.label = null;
  S.typed = null;
  if (!S.full && !keptLive) { S.image?.close?.(); S.image = null; }  // 接着看同一块屏（全屏、留着的）：旧画面留到新的一帧到，不黑一下
  body.scrollTop = body.scrollHeight;
  // 新任务先不开直播窗：真开了虚拟屏才出现（onState），只是聊天不开。全屏着、留着的就一直开着。
  // 换页、刷新时接手的任务虚拟屏早就开着了（onState 等不到「刚开出来」那一刻）：照你上次的选择直接开
  S.liveOpen = S.full || keptLive || (!!data?.live && !data.quiet && !S.liveClosedByUser && room() >= MIN_LIVE_W);
  openStream();
  sync();
  renderCap();
}
// 你在干活时插的话：从发送键上方冒出来（尖角对着发送键），念完收走（不进聊天记录）。收走了才 resolve：它这时才开口
let speaking = Promise.resolve();
function mine(text) {
  document.querySelectorAll(".assist-mine").forEach((n) => n.remove());
  const b = el(`<div class="greet-bubble assist-mine" role="status"></div>`);
  b.textContent = text;
  document.body.append(b);
  const bar = S.full && !S.chat;  // 全屏时冒在底下那个输入框上方
  const box = (bar ? fsBar : assist.querySelector(".assist-form")).getBoundingClientRect();
  const send = (bar ? fsSend : sendBtn).getBoundingClientRect();
  const cx = send.left + send.width / 2, w = b.offsetWidth;
  // 气泡多大就多大，只挪尖角：尖角靠右下对着发送键，气泡往左长；气泡窄时尖角往中间收，不出边框
  const size = 6, half = size / 2;  // 小尖角：一个字的气泡也不显得尖角太宽
  const tip = Math.min(22, (w - size) / 2);  // 尖角左边离气泡右边多远
  const left = Math.min(Math.max(16, cx + tip + half - w), innerWidth - 16 - w);
  b.style.left = `${left}px`;
  b.style.bottom = `${innerHeight - box.top + 10}px`;
  b.style.setProperty("--tip-size", `${size}px`);
  b.style.setProperty("--tip", `${Math.min(Math.max(8, left + w - cx - half), w - 8 - size)}px`);
  const show = Math.min(3000, Math.max(1500, [...text].length * 120));  // 一个字约 0.12 秒，念得完
  speaking = new Promise((done) => setTimeout(() => {
    b.classList.add("greet-bye");
    setTimeout(() => { b.remove(); done(); }, 340);
  }, show));
  return speaking;
}
// 干活时它回话从哪个头像冒、点气泡做什么。全屏、聊天窗收着：右下角头像藏起来了，冒在底栏左边的头像上，点它推出聊天窗
// 全屏推出了聊天窗：回的话聊天记录里就有，不再从右上角的头像冒气泡
function talkFace() {
  if (S.full) return S.chat ? [null, null] : [fsAva, () => setChat(true)];
  return S.open ? [assist.querySelector(".assist-me"), () => {}] : [fab.querySelector(".assist-face"), (spot) => enterChat(spot)];
}
// 总管直接回你的一来一回（帮手在干活时说的闲话）：你这句和回的那句进聊天框；全屏、聊天窗收着时回的那句从头像冒出来
// put：你这句放哪（发送时占的那个位置；录像页接在最后）
const append = (...nodes) => { body.querySelector(".assist-empty")?.remove(); body.append(...nodes); };
function chatTurn(text, answer, options, sticker, put = append) {
  const you = el(`<div class="assist-you"></div>`);
  you.textContent = text;
  put(you);
  const after = { id: "", tail: you };  // 回答紧跟在你这句后面（后面已经有别的了也一样）
  if (options?.length) { place(choiceBlock(answer, options), after); body.scrollTop = body.scrollHeight; }
  else if (answer) note(answer, "", after, true, sticker);
  else stickerAfter(sticker, after, null, true);
  if (S.full && !S.chat) {
    const [face, open] = talkFace();
    const parts = spoken(answer, sticker);
    if (face) speaking.then(() => Greet.ack(face, face, open, answer, parts));
  }
}
// 全屏时从头像冒的回话：和聊天框里一样分成几条（一条一个气泡，接着说），[表情包] 那个位置放图，没写位置的图放最后
const STICKER_SLOT = "[表情包]";  // 和 engine/humanize.STICKER_MARK 一样
function spoken(text, stk) {
  const src = stk?.src || "", alt = stk?.alt || "";  // alt：图上的字，停多久要算上读它
  const parts = bubbles(text || "", Infinity).map((t) => (t === STICKER_SLOT ? (src ? { img: src, alt } : null)
    : { text: t.replace(/^>.*(\n|$)/, "").trim() })).filter((p) => p && (p.img || p.text));
  if (src && !(text || "").includes(STICKER_SLOT)) parts.push({ img: src, alt });
  return parts.length ? parts : null;
}
// 录像的场景页：你看着这个帮手时说的闲话和总管的回话（记在这件事的 chats 上），照你屏幕上的样子出现；刚打开时已有的不再补
function sceneChats(run, d) {
  const got = d.chats || [];
  const fresh = run.chatted === undefined;
  const from = fresh ? got.length : run.chatted;
  run.chatted = got.length;
  if (fresh || S.sceneMine === false) return;  // 没人报过在看哪个（页面在后台、刚重启）：照样放
  for (const c of got.slice(from)) {
    if (!saidHere(c.you) && S.full && !S.chat) mine(c.you);
    chatTurn(c.you, c.text, c.options, c.sticker);
  }
}
// 模型读到插的话、想好下一步了：头像点一下头，把它回的那句冒在头顶（没回就说「收到」）
function heard(run, d) {
  // 录像、直播用的场景页：你插的话是在你那一页发送时自己冒的，这里只能从记录里看到，照样冒出来，回的话排在它后面。
  // 刚打开时已经回完（或想完不回）的：你的话和它的回话都不再冒；还没回的照样先冒你的话，
  // 不然录像开始前说的那句没了，只剩它的回话，像它自己冒出来的
  if (SCENE) {
    sceneChats(run, d);
    const fresh = !run.mined;
    run.mined ||= new Set();
    run.bubbled ||= new Set();
    (d.talk || []).forEach((t, i) => {
      if (run.mined.has(i)) return;
      run.mined.add(i);
      if (t.answer) { saidHere(t.you); saidHere(t.shown); return; }  // 回答它的问题：发出时已经冒过，这里只把记号用掉
      if (fresh && (t.reply || t.settled)) { run.bubbled.add(i); return; }
      if (!saidHere(t.you) && !saidHere(t.shown)) mine(t.shown || t.you).then(ponder);
    });
  }
  // 排着队的那句被当成了回答（它想完接着问了个问题）：不再是「排队中」
  (d.talk || []).filter((t) => t.answer).forEach((t) => {
    const at = S.queue.findIndex((q) => q.text === t.you);
    if (at >= 0) { S.queue.splice(at, 1)[0].tag.remove(); run.answered = (run.answered || 0) + 1; }
  });
  let settled = false, replied = false;
  // 这一页头一回看到这件事（刚开的全屏窗口、刷新过）：之前已经回过的话别处冒过了，不再冒；
  // 这一页被盖住、看不见时回的：只记下看过，不冒（不然回到这页时又冒一遍）
  const first = !run.talkSeen;
  run.talkSeen = true;
  const unseen = quietPage();
  (d.talk || []).forEach((t, i) => {
    run.bubbled ||= new Set();
    if (!SCENE && (first || unseen) && (t.reply || t.settled)) { run.bubbled.add(i); return; }
    if (run.bubbled.has(i) || !t.heard || t.answer) return;
    if (!t.reply && !t.settled && active(d)) return;  // 还在想怎么回：后台想完会标 settled
    run.bubbled.add(i);
    settled = true;
    if (!t.reply || !active(d) || !me()) return;  // 没回这句、活干完了（回答在聊天框的结果里）：不冒「收到」这种空话
    replied = true;
    const who = wkBusy().length >= 2 ? S.workers.find((w) => (w.run?.id || (w.focus && S.run?.id)) === run.id)?.icon : "";
    speaking.then(() => {  // 你的话还没说完，它不抢话
      const [face, open] = talkFace();
      const parts = spoken(t.reply, t.sticker);
      if (parts && who && parts[0].text) parts[0] = { text: `${who} ${parts[0].text}` };  // 几个帮手在干：开头是哪个帮手
      if (face) Greet.ack(face, face, open, who ? `${who} ${t.reply}` : t.reply, parts);
    });
  });
  // 你又说了、它还没想完的：「思考中」留着；回完上一句还有没想完的，等回的那句念完再冒「思考中」
  const pending = active(d) && (d.talk || []).some((t) => !t.answer && !t.settled && !t.reply);
  if (replied && pending) {
    const said = (d.talk || []).filter((t) => t.reply).pop()?.reply || "";
    speaking.then(() => setTimeout(ponder, Greet.speakMs(spoken(said, null) || [{ text: said }])));
  } else if ((settled || !active(d)) && !replied && !pending) speaking.then(() => Greet.unthink());  // 想完了没回话：收掉
}
const quietPage = () => document.hidden || !!S.covered;  // 这一页现在没人看得到
// 头像上的「思考中」：和窗口里那行一样，字一个个跳、亮光扫过、三个点闪
function ponder() {
  const [face, open] = talkFace();
  if (!S.full || !face || !S.run || !active(S.run.data)) return;
  const now = performance.now() / 1000, ago = (period) => `${-(now % period).toFixed(3)}s`;
  Greet.think(face, open, `<span class="assist-wave" style="--hop-at:${ago(1.2)};--sweep-at:${ago(1.8)}">${
    [..."思考中"].map((c, i) => `<i style="--i:${i}">${c}</i>`).join("")}<span class="assist-dots">${
    [3, 4, 5].map((i) => `<b style="--i:${i}"></b>`).join("")}</span></span>`);
}
async function start(text, flow = "") {
  S.spokeAt = performance.now();  // 你又说话了：还没出来的表情包就不发了
  let r;
  clearSuggest();
  // 发出去这一刻它是不是在等你回答：回答要进聊天框。不能等后台回话再看——那时它多半已经接着干活了，会被当成插话
  const answering = !!S.run && S.run.data?.status === "waiting";
  const answered = answering ? S.run : null;
  if (answered) answered.answered = (answered.answered || 0) + 1;
  // 它在干活时你说的（插话、闲话）：一发出去你的话就冒，收走后头像上「思考中」，想好了在原处换成回话；录像页同时照着演
  const early = !answering && !!S.run && active(S.run.data);
  if (early) { mine(text).then(ponder); said(text); }
  else if (answering) said(text);  // 回答它的问题：录像页照样冒你的话、响一声回车（不报的话清空输入框会被当成一个个删字）
  heardYou();
  S.sending = true;  // 发出去到显示之间，别让「跟上」抢先显示一遍
  setTimeout(() => { S.sending = false; }, FOLLOW_MS);
  // 按下发送就在聊天末尾占个位置：几句话同时在等后台判断，谁的回复先到都放回各自的位置，顺序跟你说话的先后一样
  const spot = el(`<div class="assist-spot" hidden></div>`);
  spot.dataset.text = text;
  if (!answering) body.append(spot);
  const put = (...nodes) => { body.querySelector(".assist-empty")?.remove(); if (spot.isConnected) spot.replaceWith(...nodes); else body.append(...nodes); };
  try {
    r = await fetch("/api/assistant/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, flow, persona: personaLine(), grit: Growth.load()?.grit ?? null }) });
  } catch (e) { spot.remove(); if (answered) answered.answered--; note("连不上工作室。确认它还开着，再试一次。", "stopped"); return; }
  const j = await r.json().catch(() => ({}));
  if (answered && r.ok && !j.steered) answered.answered--;  // 没当成回答（另开了一件事、排队了）：不算
  if (r.ok && S.full && !S.chat && !j.steered && !early) mine(text);
  if (early && !j.steered && !j.answer && !j.sticker) speaking.then(() => Greet.unthink());  // 没回话（另派了、排队了）：「思考中」收掉  // 全屏时聊天窗收着：你说的话从输入框上方冒出来（插话本来就冒）
  if (!r.ok) {
    if (answered) answered.answered--;
    const you = el(`<div class="assist-you"></div>`);
    you.textContent = text;
    put(you);
    // 404：页面是新的，后端还在跑旧代码（后端不会自动更新）
    note(r.status === 404 ? "工作室还在运行旧版本。关掉它，再运行一次 uv run cyber-worker studio。" : j.detail || "没有开始，再试一次。", "stopped");
    return;
  }
  if (j.answer || j.sticker) {  // 帮手在干活时，助手自己回了一句（闲聊、常识，或者问你交给谁）：照聊天那样进聊天框
    chatTurn(text, j.answer, j.options, j.sticker, put);
    if (j.suggest) showSuggest(j.suggest);
    return;
  }
  if (j.queued) {  // 它还在想怎么回上一句：这句照常进聊天记录，标「排队中」，回完上一句接着回它
    const you = el(`<div class="assist-you"></div>`);
    you.textContent = text;
    const tag = el(`<div class="assist-queued">排队中</div>`);
    put(you, tag);
    S.queue.push({ text: j.as || text, you, tag, video: !!j.place });
    body.scrollTop = body.scrollHeight;
    return;
  }
  if (j.steered) spot.remove();  // 插话、回答它的问题：不占这个位置
  if (j.steered && S.run && !answering) {  // 干活时插话：不进聊天记录、不切断思考链，用气泡对话
    if (!early) mine(text).then(ponder);  // 不先回「等一下」：你的话收走后头像上「思考中」，想好了在原处换成回的那句（heard）
    return;
  }
  if (j.steered && S.run) {  // 回答它问的问题：它没在干活，照常进聊天框
    answerTurn(answered || S.run, j.shown || text);
    return;
  }
  if (j.dispatched && S.run && active(S.run.data)) { addRun(j.id, text, null, false); return; }  // 另派的帮手：画面不换，点帮手栏才换
  addRun(j.id, text);
}
assist.querySelector("form").addEventListener("submit", (e) => {
  e.preventDefault();
  if (SCENE) return;
  const text = input.value.trim();
  if (!text) {
    if (sendBtn.dataset.kind === "stop") { sendBtn.disabled = true; fetch("/api/assistant/stop", { method: "POST", headers: { "Content-Type": "application/json" }, body: stopBody() }).catch(() => {}); }
    return;
  }
  input.value = "";
  syncSend();
  start(text);
});
body.addEventListener("click", (e) => {
  // 点例子就直接发：点名项目自带的流程，照存好的步骤做（判断着做），不经过模型
  if (e.target.closest("[data-example]")) start("打开 GitHub，给本项目点个赞", "给本项目点个赞");
});
// 刷新页面时任务还在跑：接着看
// 任务不管从哪发起（别的页面、定时、命令），开着的这一页都跟上：对话、直播、音效、特效都在这里
const follow = () => fetch(`/api/assistant/state${ONLY}`).then((r) => r.json()).then(({ run }) => {
  if (active(run) && !S.sending && S.run?.id !== run.id) { S.open = true; S.openedAt = Date.now(); addRun(run.id, run.text, run); }
  else if (run?.kept && !active(run) && !S.run && !S.ws) {  // 刷新、换页时虚拟显示器还留着：直播窗接着放
    // 只为接着放画面：聊天记录里已经画过它的回答和结果，不再补画一遍（不然「你的回答」和卡片会重复）
    S.run = { id: run.id, data: run, card: document.createElement("div"), answered: answersOf(run).length, told: true, opsSeen: null, hunchShown: true };
    S.liveOpen = !S.liveClosedByUser && room() >= MIN_LIVE_W;
    openStream();
    sync();
  }
}).catch(() => { /* 连不上时等你发指令再说 */ });
if (!SCENE) sendReplyProfile();
window.addEventListener("cw:persona", () => { if (!SCENE) sendReplyProfile(); });  // 助手改了人格：说话方式跟着换  // 人格设定改过（人格页改完换页、刷新）就送一次，自动拟回复照新的来
(WORKER ? Promise.resolve() : restore()).finally(follow);
if (!SCENE) connectEvents((ev) => { if (ev.type === "memo") showMemo(ev.changes); });  // 记忆改了：马上说  // 帮手自己的场景不放聊天记录
setInterval(() => { if (!document.hidden && !active(S.run?.data)) follow(); }, FOLLOW_MS);

// ---------- 直播画面：真实画面，上面只叠当前动作（光标、波纹、目标框、标签）。
// 不画步骤序号和连线：页面一变，标在旧位置上的序号就指错了；序号在右边的规划链和保存好的流程里看 ----------
function drawLive() {
  if (!S.liveOpen) return;
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height;
  if (!W || !H) return;
  ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, H);
  const img = S.image;
  if (!img) {
    over.hidden = true;
    ctx.fillStyle = "#fff"; ctx.font = `${14 * (W / 600)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const d = S.run?.data;
    const say = !active(d) ? "开始干活后这里显示操作"
      : d.live || doing(d) && d.steps?.some((x) => x.at) ? "正在准备虚拟屏…" : "这个帮手在后台干活，没有画面";
    ctx.fillText(say, W / 2, H / 2);
    return;
  }
  // 不变形：按比例放进窗口。比例只差一点点（取整造成的）就铺满，免得边上露出一条细黑边
  const fit = Math.min(W / img.width, H / img.height), fill = Math.max(W / img.width, H / img.height);
  const k = fill / fit < 1.03 ? fill : fit;
  const iw = img.width * k, ih = img.height * k, ox = (W - iw) / 2, oy = (H - ih) / 2;
  ctx.imageSmoothingQuality = "high";  // 放大到全屏时字边更清楚
  ctx.drawImage(img, ox, oy, iw, ih);
  placeOver(ox, oy, iw, ih);
  const d = S.run?.data;
  if (!d) return;
  const X = (v) => ox + v * iw, Y = (v) => oy + v * ih;
  const dpr = devicePixelRatio || 1;
  const running = active(d);
  const cur = d.steps[d.steps.length - 1];
  const now = performance.now();
  const pos = S.cursor ? cursorNow(now) : null;
  if (d.status === "failed" && cur?.at) {  // 停在出错的这一步
    ctx.strokeStyle = css("--danger"); ctx.lineWidth = 2 * dpr;
    ctx.beginPath(); ctx.arc(X(cur.at[0]), Y(cur.at[1]), 14 * dpr, 0, 7); ctx.stroke();
  }
  S.hovers = S.hovers.filter((h) => now - h.t < h.ms + 300);
  for (const h of S.hovers) drawHover(ctx, X(h.x), Y(h.y), now - h.t, Math.min(1, (now - h.t) / 150, (h.t + h.ms + 300 - now) / 300), dpr);
  S.ripples = S.ripples.filter((r) => now - r.t < (r.double ? 600 : CLICK_MS));
  for (const r of S.ripples) drawClick(ctx, X(r.x), Y(r.y), (now - r.t) / (r.double ? 600 : CLICK_MS), dpr, r.color, r.double);
  // 按住不放（和执行时屏幕上的一样）：原地是长按（进度弧一秒一圈），挪开了就是拖动（起点一个点，沿光标走过的路画线，光标处一个圈）；松手后淡出
  const press = (p, a) => {
    const pts = p.path.map(([x, y]) => [X(x), Y(y)]);
    p.dragged ||= pts.some(([x, y]) => Math.hypot(x - pts[0][0], y - pts[0][1]) > DRAG_SLOP * dpr);
    if (p.dragged) drawDrag(ctx, pts, a, dpr, p.color);
    else drawHold(ctx, pts[0][0], pts[0][1], ((p.released ?? now) - p.t) / 1000, a, dpr, p.color);
  };
  if (S.press) {
    const last = S.press.path[S.press.path.length - 1];
    if (pos && Math.hypot(pos.x - last[0], pos.y - last[1]) > 0.0005) S.press.path.push([pos.x, pos.y]);
    press(S.press, 1);
  }
  S.presses = S.presses.filter((p) => now - p.released < PRESS_FADE_MS);
  for (const p of S.presses) press(p, 1 - (now - p.released) / PRESS_FADE_MS);
  if (running && pos && S.cursor.keys) {  // 绿色光标
    const c = S.cursor, px = X(pos.x), py = Y(pos.y);
    const sp = c.last ? Math.hypot(px - c.last[0], py - c.last[1]) : 0;  // 这一帧挪了多少（画布像素）
    // 朝向只跟够大的挪动转（TURN_MIN）：看着补的那一两个像素、往回拉一下不让它掉头
    if (!c.turnFrom) c.turnFrom = [px, py];
    if (pos.still < 0 && Math.hypot(px - c.turnFrom[0], py - c.turnFrom[1]) > TURN_MIN * dpr) {
      c.dir = Math.atan2(py - c.turnFrom[1], px - c.turnFrom[0]);
      c.turnFrom = [px, py];
    }
    c.last = [px, py];
    const w = Math.min(1, sp / (6 * dpr)), dir = c.dir ?? TIP_REST;
    let ox2 = 0, oy2 = 0, tilt = 0;
    if (pos.still >= 0 && pos.still < 0.4) { const o = 6 * dpr * Math.exp(-pos.still / 0.1) * Math.sin(pos.still * Math.PI * 2 / 0.26); ox2 = Math.cos(dir) * o; oy2 = Math.sin(dir) * o; }  // 冲过一点点再弹回（只是样子，按的是目标）
    if (pos.still > 0.3) { const fa = Math.min(1, (pos.still - 0.3) / 0.6), ang = (pos.still - 0.3) / 4 * Math.PI * 2; ox2 = Math.sin(ang) * 2 * dpr * fa; oy2 = -Math.sin(ang * 2) * 1.5 * dpr * fa; tilt = Math.sin(ang) * 0.03 * fa; }  // 停着轻轻浮
    ctx.save(); ctx.globalAlpha = Math.min(1, (now - c.born) / 200);
    drawDart(ctx, px + ox2, py + oy2, dir - TIP_REST + Math.sin(now / 1000 * 8) * 0.07 * w + tilt, dpr);
    ctx.restore();
  } else if (running && pos) {  // 光标：系统的箭头图案，大小固定，不跟窗口放大
    ctx.save();
    ctx.globalAlpha = Math.min(1, (now - S.cursor.born) / 200);
    const px = X(pos.x), py = Y(pos.y);
    if (CURSOR.img) {
      const w = CURSOR.w * dpr, h = CURSOR.h * dpr;
      ctx.drawImage(CURSOR.img, px - CURSOR.hx * w, py - CURSOR.hy * h, w, h);
    } else {
      ctx.translate(px, py); ctx.scale(dpr, dpr);
      ctx.fillStyle = "#000"; ctx.strokeStyle = "#fff"; ctx.lineWidth = 1; ctx.lineJoin = "round";
      ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(0, 16); ctx.lineTo(4, 12.5); ctx.lineTo(7, 19); ctx.lineTo(9.5, 18); ctx.lineTo(6.5, 11.5); ctx.lineTo(11.5, 11.5); ctx.closePath(); ctx.fill(); ctx.stroke();
    }
    ctx.restore();
  }
  const pill = (text, cx, cy, alpha, accent) => {  // 和操作效果的标签同一个样子（accent：左边一个彩色小圆点）
    const v = dpr, dot = accent ? 14 * v : 0;
    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.font = `${13 * v}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const tw = ctx.measureText(text).width + 24 * v + dot;
    const lx = cx ?? ox + iw / 2, ly = cy ?? oy + ih - 24 * v;
    ctx.fillStyle = "rgba(24,24,27,.88)"; ctx.strokeStyle = "rgba(255,255,255,.24)"; ctx.lineWidth = v;
    ctx.beginPath(); ctx.roundRect(lx - tw / 2, ly - 13 * v, tw, 26 * v, 13 * v); ctx.fill(); ctx.stroke();
    if (accent) { ctx.fillStyle = accent; ctx.beginPath(); ctx.arc(lx - tw / 2 + 16 * v, ly, 4 * v, 0, 7); ctx.fill(); }
    ctx.fillStyle = "#fff"; ctx.fillText(text, lx + dot / 2, ly);
    ctx.restore();
    return tw;
  };
  // 标签放在光标右下方（第一行鼠标的，第二行键盘的），出不了画面
  const beside = (text, x, y, row, accent) => {
    ctx.font = `${13 * dpr}px sans-serif`;
    const half = (ctx.measureText(text).width + 24 * dpr + (accent ? 14 * dpr : 0)) / 2, gap = 6 * dpr;
    return [Math.min(Math.max(X(x) + 20 * dpr + half, ox + half + gap), ox + iw - half - gap),
      Math.min(Y(y) + (14 + row * 30) * dpr, oy + ih - 19 * dpr)];
  };
  S.tags = S.tags.filter((g) => now < g.until + 300);
  for (const g of S.tags) {
    if (!g.text) continue;
    const [cx, cy] = beside(g.text, g.x, g.y, g.row, g.accent);
    pill(g.text, cx, cy, Math.max(0, Math.min(1, (now - g.t) / 100 + 0.2, (g.until + 300 - now) / 300)), g.accent);
  }
  const typing = running && typedAlive(now);
  if (running && labelAlive(now) && !typing && !S.full) pill(S.label.text, null, null, Math.min(1, (now - S.label.t) / 180, (S.label.t + LABEL_MS + LABEL_FADE - now) / LABEL_FADE));  // 步骤名放底部居中，不挡操作；换字时淡入，停一会儿淡出（全屏时在字幕里，不画）
  if (typing) {  // 打字的标签在鼠标右下方，和真实执行一样；没有鼠标位置就放底部。全屏（录像场景总是全屏）也画
    const text = typedText(S.typed.text);
    const [cx, cy] = pos ? beside(text, pos.x, pos.y, 1) : [null, null];
    pill(text, cx, cy, Math.min(1, (now - S.typed.t) / 100 + 0.2, (S.typed.last + TYPED_MS + TYPED_FADE - now) / TYPED_FADE));
  }
}
// 限帧：只在开着、在干活、页面在前台时才动
let raf = 0, nextAt = 0;
function frame(t) {
  raf = 0;
  const n = performance.now();  // 平时有新画面才重画，只有动画进行时才逐帧
  const moving = S.ripples.length || (S.cursor && n - S.cursor.t < CURSOR_MS) || (S.cursor?.keys && active(S.run?.data)) || labelAlive(n) || typedAlive(n) || fxAlive(n);  // 绿色光标停着也轻轻浮
  if (!S.liveOpen || document.hidden || !moving) { drawLive(); return; }
  if (t >= nextAt) { nextAt = t + 1000 / FPS - 4; drawLive(); }
  raf = requestAnimationFrame(frame);
}
function wake() { if (!raf) raf = requestAnimationFrame(frame); }
document.addEventListener("visibilitychange", () => { if (!document.hidden) wake(); });

document.body.append(snap, live, chip, assist, fab, fsCap, fsBar);
// 换页时窗口开着就接着开着（同一个标签页里；不放动画，像没离开过）
const OPEN_KEY = "cw.assist.open", VIEW_KEY = "cw.live.view";
// 直播窗：并排还是居中、你有没有点「收起」。换页、刷新都照你上次选的（关掉这个标签页才忘）
function saveView() {
  try { sessionStorage.setItem(VIEW_KEY, JSON.stringify({ small: !!S.small, closed: !!S.liveClosedByUser })); } catch { /* 隐私模式：换页回到默认 */ }
}
try {
  const v = JSON.parse(sessionStorage.getItem(VIEW_KEY) || "null");
  if (v) {
    S.small = !!v.small;
    S.liveClosedByUser = !!v.closed;
    live.querySelectorAll("[data-size]").forEach((x) => x.classList.toggle("on", x.dataset.size === (S.small ? "side" : "center")));
  }
} catch { /* 读不到就用默认 */ }
const keepOpen = (on) => { try { sessionStorage.setItem(OPEN_KEY, on ? "1" : ""); } catch { /* 隐私模式：换页就收起 */ } };
try { if (sessionStorage.getItem(OPEN_KEY)) { S.open = true; S.openedAt = Date.now(); } } catch { /* 同上 */ }
sync();
// ---------- 直播场景：你看到的样子（全屏没有、聊天开没开、输入框里的字）报给后台，场景页照着显示 ----------
const view = { sent: "", timer: 0, said: null };
const composing = new Set();  // 正在用输入法选字的输入框
for (const box of [input, fsInput]) {
  box.addEventListener("compositionstart", () => composing.add(box));
  box.addEventListener("compositionend", () => composing.delete(box));
}
// 它在干活时你刚发出去的一句：录像页当场冒你的气泡、接着「思考中」，不等它想好回话
function said(text) {
  view.said = { n: (view.said?.n || 0) + 1, text };
  reportView();
}
// 录像页：这句发出时已经冒过了（后来的插话记录、闲话回话里不再冒一次）
const saidHere = (text) => !!text && !!S.sceneSaid?.delete(text);
function reportView() {
  // 后台标签页、没在用的另一个窗口、被全屏窗口盖住的这一页都不报：以你正在用的那一页为准（全屏窗口自己会报）
  if (SCENE || S.covered || (!COVER && (document.hidden || !document.hasFocus()))) return;
  clearTimeout(view.timer);
  view.timer = setTimeout(() => {
    // 直播画面一律是全屏的样子：只有你在全屏里拉出了聊天窗，直播里才拉出来；不在全屏时打的字显示在底下的输入栏
    // 帮手录像的场景另外看 worker：只有你正看着的那个帮手的录像照你此刻的样子
    const box = S.full && !S.chat ? fsInput : input;
    if (composing.has(box)) return;  // 正在选字：等选完（compositionend 会再报）
    const v = JSON.stringify({ full: !!S.full, chat: !!S.full && !!S.chat, draft: box.value,
      worker: S.run?.data?.worker || "", said: view.said });
    if (v === view.sent) return;
    view.sent = v;
    fetch("/api/assistant/view", { method: "POST", headers: { "Content-Type": "application/json" }, body: v }).catch(() => {});
  }, 100);
}
if (!SCENE) {
  // 拼音还没选字时不报（有的输入法先把拼音放进框里）：选完字再报，录像里不出现拼音、不多响一串
  for (const box of [input, fsInput]) {
    box.addEventListener("input", (e) => { if (!e.isComposing) reportView(); });
    box.addEventListener("compositionend", reportView);
  }
  document.addEventListener("visibilitychange", () => { view.sent = ""; reportView(); });
  addEventListener("focus", () => { view.sent = ""; reportView(); });  // 换回这一页：马上照它的样子报一次
  afterSync.push(reportView);  // 聊天窗开合、全屏进出都经过 sync
  try {  // 角色、主题这些存在浏览器里：场景页（网页视图，不共用存储）开的时候带上
    const storage = {};
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k.startsWith("cw.")) storage[k] = localStorage.getItem(k);
    }
    fetch("/api/assistant/view", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ storage }) }).catch(() => {});
  } catch { /* 读不到：场景页用默认 */ }
} else {
  const applyView = (v) => {
    if (!v) return;
    S.sceneMine = !WORKER || !v.worker || v.worker === WORKER;  // 你没在看别的帮手（推流的场景一直跟着你）：不知道在看哪个就当是这个
    let sent = false;
    if (S.saidN === undefined) S.saidN = v.said?.n ?? 0;  // 刚打开：记下已经发过的，不补（你这件事里的第一句照样当场冒）
    else if (v.said && v.said.n !== S.saidN) {  // 你刚发出一句：照你屏幕上的样子冒出来
      S.saidN = v.said.n;
      if (S.sceneMine && S.run && active(S.run.data)) {
        const text = v.said.text, box = S.chat ? input : fsInput;
        (S.sceneSaid ||= new Set()).add(text);
        sent = true;
        youSent(box, text, () => { box.value = ""; syncSend(); mine(text).then(ponder); });  // 没打完的字先打完，再回车冒你的话
      }
    }
    if (WORKER) {  // 帮手录像：你正看着这个帮手时照你的样子（聊天拉没拉出、打的字）；看着别的帮手时收着、空着
      const mine = S.sceneMine;
      v = { chat: mine && !!v.chat, draft: mine ? v.draft || "" : "" };
    }
    if (S.chat !== !!v.chat) setChat(!!v.chat);
    const box = S.chat ? input : fsInput;  // 聊天窗开着：字在聊天窗的输入框里；收着：在底下那条输入栏
    const other = box === input ? fsInput : input;  // 收起的那个输入框不留旧字
    if (typeof v.draft === "string" && (box.value !== v.draft || other.value)) {
      other.value = "";
      if (!sent) youTyped(box, v.draft, syncSend);  // 发出去的那一下：输入框由 youSent 打完字再清空  // 打字照助手打字那样：一个字一个字出来，标签逐字变长
    }
  };
  input.readOnly = fsInput.readOnly = true;
  goBtn.hidden = true;
  setFull(true);
  fetch("/api/assistant/view").then((r) => r.json()).then(applyView).catch(() => {});
  connectEvents((ev) => { if (ev.type === "scene_view") applyView(ev); });
}
if (COVER) {
  setFull(true);
  try { fsInput.value = localStorage.getItem(DRAFT_KEY) || ""; localStorage.removeItem(DRAFT_KEY); } catch { /* 没有就算了 */ }
  syncSend();
}

// 页面上的按钮叫助手（Assistant.open("提示语")），或者链接带 ?assistant=提示语：打开助手，提示语放进输入框
function openWith(hint) {
  S.open = true;
  S.openedAt = Date.now();
  keepOpen(true);
  sync();
  input.placeholder = hint || input.placeholder;
  input.focus();
}
// 页面上的入口替你跟助手说一句（视频页 ⋯「自动剪辑」）：打开助手窗，照你自己打字发出去一样
function sayFor(text) {
  openWith();
  start(text);
}
window.Assistant = { open: openWith, say: sayFor, sticker };
Commands.on("assistant.open", ({ hint } = {}) => { openWith(hint); return ""; });
const params = new URLSearchParams(location.search);
if (params.has("assistant")) {
  openWith(params.get("assistant"));
  params.delete("assistant");
  history.replaceState(null, "", location.pathname + (params.size ? `?${params}` : ""));
}
// 打开：气泡或头像展开成聊天窗，头像划一道弧线飞进标题栏。收起时倒着来。
const ZOOM_MS = 620;
// 没有气泡时（单击头像）也从气泡的位置和大小展开：从小圆圈放大是另一种感觉
const bubbleSpot = () => {
  const width = 190, height = 56, right = innerWidth - 84, bottom = innerHeight - 20;
  return { right, bottom, width, height, left: right - width, top: bottom - height };
};
const calmMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
let stopEntering = null;
const centre = (r) => [r.left + r.width / 2, r.top + r.height / 2];
const centred = (r) => [r.left + r.width / 2 - 27, r.top + r.height / 2 - 27];
const growFrom = (rect) => {
  const box = assist.getBoundingClientRect();
  assist.style.transformOrigin = "100% 100%";
  return [{ opacity: 0, transform: `translate(${rect.right - box.right}px, ${rect.bottom - box.bottom}px) scale(${rect.width / box.width}, ${rect.height / box.height})` }, { opacity: 1, transform: "none" }];
};
function flyFace(html, from, to, { lift, ms, ease, scale }, done) {
  const fly = el(`<div class="assist-fly">${html}</div>`);
  document.body.append(fly);
  const dx = to[0] - from[0], dy = to[1] - from[1];
  const frames = Array.from({ length: 21 }, (_, i) => {
    const u = i / 20, s = Math.sin(Math.PI * u);
    return { left: `${from[0] + dx * u}px`, top: `${from[1] + dy * u - lift * s}px`, transform: `rotate(${-20 * s}deg) scale(${scale[0] + (scale[1] - scale[0]) * u + .2 * s})` };
  });
  fly.animate(frames, { duration: ms, easing: ease }).onfinish = () => { done(); fly.remove(); };
}
// tier：干活时被来回点到第几档（Greet.poke），落座以后做小动作、冒气泡；0 = 不说话
function enterChat(from, tier = 0) {
  const face = fab.querySelector(".assist-face");
  const start = face?.getBoundingClientRect();  // 放招放到一半点的：从它这会儿在的地方飞
  Greet.stop();  // 放招放到一半点的：招式先收掉，再按这个境界的动作飞进去
  const html = face?.innerHTML;
  S.open = true;
  S.openedAt = Date.now();
  keepOpen(true);
  sync();
  input.focus();
  const seatNow = () => assist.querySelector(".assist-me");
  if (calmMotion()) { Greet.tease(tier, seatNow(), null, () => {}); return; }
  assist.getAnimations().forEach((x) => x.cancel());  // 窗口自带的淡入会把它往下挪 8px：先关掉，不然量到的座位是偏的
  const seat = assist.querySelector(".assist-me");
  const spot = seat?.getBoundingClientRect();  // 窗口开始缩放之前量：量晚了头像会飞错地方
  assist.animate(growFrom(from), { duration: ZOOM_MS, easing: "cubic-bezier(.2, 1.1, .3, 1)" });
  if (!face || !seat) return;
  seat.style.visibility = "hidden";
  const size = seat.querySelector("img") ? 56 / 48 : 50 / 30;  // 落座时正好是座位上的大小
  stopEntering = Greet.enter(me()?.move ?? 0, html, centre(start), centre(spot), size, assist.querySelector(".assist-head"), () => {
    stopEntering = null;
    seat.style.visibility = "";
    if (S.open) Greet.tease(tier, seatNow(), seatNow(), () => {});  // 落座（招式自带落地回弹）放完才开始
  });
}
// 收起：窗口和头像同时开始、同时结束，用同一条曲线，头像落进圆圈的那一刻圆圈才出现
const OUT_MS = 420, OUT_EASE = "cubic-bezier(.45, 0, .75, .6)";
let closing = false;
function leaveChat() {
  if (S.full) { setChat(false); return; }
  const finish = () => { S.open = false; keepOpen(false); sync(); fab.focus(); };
  if (closing) return;
  const tier = Greet.poke(working());
  const faceNow = () => fab.querySelector(".assist-face");
  const tease = () => { if (!S.open) Greet.tease(tier, faceNow(), faceNow(), (spot) => enterChat(spot)); };
  stopEntering?.();  // 还没飞到就关：直接落座，再一起收回去
  if (calmMotion()) { finish(); tease(); return; }
  closing = true;
  fab.hidden = false;
  const home = fab.getBoundingClientRect();  // 按钮这时候藏着，先亮一下才量得到
  fab.hidden = true;
  const small = growFrom(home)[0].transform;  // 和头像一起收进圆圈
  const out = { duration: OUT_MS, fill: "forwards" };
  const shrink = assist.animate([{ transform: "none" }, { transform: small }], { ...out, easing: OUT_EASE });
  const fade = assist.animate({ opacity: [1, 1, 0], offset: [0, .6, 1] }, out);
  const seat = assist.querySelector(".assist-me");
  const end = () => {
    finish();
    closing = false;
    shrink.cancel();
    fade.cancel();
    if (seat) seat.style.visibility = "";
    const land = faceNow()?.animate([{ transform: "scale(1.15, .85)" }, { transform: "scale(.96, 1.05)" }, { transform: "none" }], { duration: 260 });
    if (land) land.onfinish = tease; else tease();  // 落回压扁放完才开始
  };
  if (seat && fab.classList.contains("is-me")) {  // 圆圈里有头像（干活时也是）：头像飞回圆圈
    const start = centred(seat.getBoundingClientRect());
    flyFace(seat.innerHTML, start, centred(home), { lift: 40, ms: OUT_MS, ease: OUT_EASE, scale: [seat.querySelector("img") ? 56 / 48 : 50 / 30, 1] }, end);
    seat.style.visibility = "hidden";
  } else shrink.onfinish = end;
}
// ---------- 主动找你说话：个性里「主动」那一格定多勤（高冷 / 被动 / 正常 / 主动 / 黏人）。
// 只在作息的在线时间、页面开着、手上没活、你有一阵没说话时；它说了你没回，就不再说 ----------
const REACH_DAY = [0, 1, 1, 2, 4];          // 每天最多几次
const REACH_GAP_H = [0, 24, 6, 3, 1.5];     // 两次至少隔几小时
const REACH_QUIET_MS = 20 * 60 * 1000;      // 你这么久没跟它说话才开口
const REACH_TICK = 60 * 1000, REACH_CHANCE = 1 / 15;  // 每分钟看一次，合适时也按机会开口，不卡整点
const REACH_KEY = "cw.reach";               // {day, n, at, waiting, morning, night}，存不了就只在这一页里算
let saidAt = Date.now(), reachMem = {}, reaching = false;
const reachLog = () => { try { return JSON.parse(localStorage.getItem(REACH_KEY)) || {}; } catch { return reachMem; } };
const reachSave = (r) => { reachMem = r; try { localStorage.setItem(REACH_KEY, JSON.stringify(r)); } catch { /* 隐私模式 */ } };
function heardYou() {
  saidAt = Date.now();
  const r = reachLog();
  if (r.waiting) reachSave({ ...r, waiting: false });
}
// 这时候该不该开口、为什么开口（morning 早上问候 / night 深夜关心 / care 随口关心）；不该就是 null
function reachWhy(p, now) {
  const weekend = now.getDay() === 0 || now.getDay() === 6;
  const hours = (weekend ? p.rest : p.work) || [], h = now.getHours();
  if (!hours.includes(h)) return null;
  const tier = Math.ceil(Math.max(1, Math.min(10, p.reach ?? 5)) / 2) - 1;
  const r = reachLog(), today = now.toDateString();
  const n = r.day === today ? r.n || 0 : 0;
  if (!REACH_DAY[tier] || r.waiting || n >= REACH_DAY[tier]) return null;
  if (r.at && now - r.at < REACH_GAP_H[tier] * 3600e3) return null;
  const first = Math.min(...hours);
  if (h < 11 && h <= first + 1 && r.morning !== today) return "morning";
  if ((h >= 23 || h < 4) && tier >= 2 && r.night !== today) return "night";
  return tier >= 3 ? "care" : null;  // 被动只问早，正常问早和晚，主动、黏人随时关心
}
async function reachOut() {
  if (SCENE) return;
  const p = Growth.load();
  if (!p || reaching || document.hidden || S.queue.length || input.value.trim()) return;
  if ((S.run && active(S.run.data)) || Date.now() - saidAt < REACH_QUIET_MS) return;
  const now = new Date(), why = reachWhy(p, now);
  if (!why || Math.random() > REACH_CHANCE) return;
  reaching = true;
  let text = null;
  try {
    const r = await fetch("/api/assistant/reach", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ why, persona: personaLine() }) });
    text = r.ok ? (await r.json()).text : null;
  } catch { /* 连不上就不说 */ }
  reaching = false;
  if (!text || (S.run && active(S.run.data)) || Date.now() - saidAt < REACH_QUIET_MS) return;  // 问模型的时候你开口了：不插嘴
  const r = reachLog(), today = now.toDateString();
  reachSave({ ...r, day: today, n: (r.day === today ? r.n || 0 : 0) + 1, at: +now, waiting: true, [why === "care" ? "care" : why]: today });
  note(text, "", null, true);
  if (!S.open) {  // 窗口收着：头像点个头冒个气泡，点气泡打开聊天
    const face = fab.querySelector(".assist-face");
    if (face) Greet.ack(face, face, (spot) => enterChat(spot), bubbles(text)[0]);
  }
}
setInterval(reachOut, REACH_TICK);

// 进页面打个招呼。等第一次状态同步：正在干活就不打扰。第一次来有新手引导，等它结束
const greet = () => {
  const m = me();
  if (!S.open && !(S.run && active(S.run.data))) Greet.play(fab, m ? m.move : 0, enterChat);
};
if (location.pathname.startsWith("/apps")) {  // 进门打招呼只在应用页：每个页面都招呼就烦了
  addEventListener("cw:tour-end", () => setTimeout(greet, 300));
  if (Tour.seen("cw.tour.apps")) setTimeout(greet, 700);
}
