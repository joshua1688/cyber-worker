// 聊天记录：刷新后按说话的先后重画、清空和撤销、闲聊的一来一回
import { bubbles, note } from "./bubbles.js";
import { renderCap } from "./caption.js";
import { actionRow, memoCard, youLines, youNodes } from "./cards.js";
import { cardHtml, chainHtml, place } from "./chain.js";
import { shotCard } from "./chat-share.js";
import { choiceBlock, settleChoice } from "./choices.js";
import { draftCard } from "./draft-card.js";
import { active, el, esc, face, me, S } from "./core.js";
import { body } from "./dom.js";
import { resetFx } from "./effects.js";
import { follow } from "./follow.js";
import { MIN_LIVE_W, room } from "./layout.js";
import { openStream } from "./live-view.js";
import { clearNext, showNext } from "./next-prompt.js";
import { placeShows, tell } from "./run.js";
import { saidHere } from "./scene.js";
import * as older from "./older.js";
import { forgetPage, noteOpen } from "./resume.js";
import { cardOf } from "./show.js";
import { sticker, STICKER_SLOT, stickerAfter } from "./stickers.js";
import { held } from "./takeover.js";
import { mine, speaking, talkFace } from "./talk.js";
import { fresh } from "./voice.js";
import { sync } from "./window.js";
import { renderStrip, switchTo } from "./workers.js";

// 你回答它的问题（在这一页点的、打的，还是别处回的：聊天软件、另一个标签页）：聊天里是「你的回答」，思考链从这里接一张新卡片
export function answersOf(d) { return (d?.talk || []).filter((t) => t.answer); }
export function answerTurn(run, text, at = run.data.steps.length, secrets = null) {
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
    noteOpen(run.id, run.open);
    card.innerHTML = cardHtml(run);
  });
  card.innerHTML = cardHtml(run);
  body.scrollTop = body.scrollHeight;
}
// 后台记着的回答里，这一页还没画的（不是在这一页回的）：照记录补上
export function drawAnswers(run, d) {
  const got = answersOf(d);
  for (let i = run.answered || 0; i < got.length; i++) answerTurn(run, got[i].shown || got[i].you, Math.min(got[i].at ?? d.steps.length, d.steps.length), got[i].secrets);
  run.answered = Math.max(run.answered || 0, got.length);
}
// 这次启动以来做完的一件事：你说的话、它问你的和你答的、收起的卡片、它的回答，照原样直接显示
function pastRun(d) {
  body.querySelector(".assist-empty")?.remove();
  if (d.text) body.append(...youNodes(d.text, d.source));
  if (d.hunch) note(d.hunch, "", null, true);
  const early = { id: d.id };  // 问之前就给你看的卡片：摆在那个问题前面
  for (const [i, t] of answersOf(d).entries()) {
    early.tail = null;
    placeShows(early, d, i);
    if (t.q) note(t.q);
    body.append(...youLines(t));
  }
  const card = el(`<div class="assist-card"></div>`);
  card.dataset.run = d.id;
  body.append(card);
  const run = cardOf(card, d);
  run.hunchShown = !!d.hunch;
  run.showShown = early.showShown;
  return run;  // 结果由 restore 接着放（tell）
}
// 画一条记录，放在最后。latest：整个聊天里最新的那条（它问的还没答，按钮留着能点）
export function draw(e, latest) {
  if (e.kind === "active") body.append(el(`<div class="assist-slot" data-slot="${esc(e.id)}"></div>`));  // 还在干的：先占位
  else if (e.kind === "reach") { note(e.text, "", null, true); body.append(...actionRow(e.action)); }
  else if (e.kind === "chat_shot") body.append(shotCard(e.card));
  else if (e.kind === "memo") body.append(memoCard(e.changes || []));
  else if (e.kind === "draft") {  // 拟好的回复：样子是它现在的（发了、不回了都照实）
    if (e.text) note(e.text, "", null, true);
    body.append(draftCard(e.card));
  }
  else if (e.kind === "aside") {  // 它顺口问的一道（要不要留一条经验）：答过的画成一问一答
    const b = choiceBlock(e.text, e.options || []);
    body.append(b);
    if (e.picked != null) settleChoice(b);
  }
  else if (e.kind === "chat") {  // 帮手在干活时助手自己回的一句
    body.querySelector(".assist-empty")?.remove();
    body.append(...youNodes(e.you, e.source));
    if (e.options?.length) {  // 后面还有话：这道已经答过了，直接是一问一答的文字
      const b = choiceBlock(e.text, e.options);
      body.append(b);
      if (!latest) settleChoice(b);
    }
    else if (e.text) note(e.text, "", null, true, e.sticker);
    else stickerAfter(e.sticker, null, null, true);
  } else tell(pastRun(e.run), e.run);  // 每件事的结果紧跟着它自己（和当时 place 放的一样）
}
// 打开、刷新、换页：先画最近的一页，更早的往上翻时再取（older.js）
S.restoring = false;  // 重画聊天记录时（不打字、不响）
export async function restore() {
  let page;
  try {
    const r = await fetch("/api/assistant/transcript");
    if (!r.ok) return;
    page = await r.json();
  } catch { return; } finally { body.classList.add("loaded"); }
  S.restoring = true;
  try { older.start(page); } finally { S.restoring = false; }
  showNext(page.next || null);  // 刚才摆着的线索还没用：接着摆
  body.scrollTop = body.scrollHeight;
  return page;
}
// 清空聊天记录：能撤销，所以点一下就清；清完底下留「撤销」几秒
const UNDO_MS = 8000;
export function wipeChat(undo) {
  clearTimeout(S.undoTimer);
  older.reset();
  forgetCards();
  const line = me() ? QUIPS.assistant.idle : "说一句话，让它帮你做事";
  body.innerHTML = `<div class="assist-empty"><span data-empty-line>${esc(line)}</span><button class="assist-example" type="button" data-ui="input" data-example>比如：打开 GitHub，给本项目点个赞</button></div>`;
  if (undo) undoBar();
}
function undoBar() {
  clearTimeout(S.undoTimer);
  body.querySelector(".assist-undo")?.remove();
  body.append(el(`<div class="assist-undo">聊天记录已清空<button type="button" data-command="chat.clear_undo">撤销</button></div>`));
  S.undoTimer = setTimeout(() => body.querySelector(".assist-undo")?.remove(), UNDO_MS);
}
// 整个聊天要重画：以前那些卡片都不在了，忘掉，不然重画时当成已经画过、跳过去（清空再撤销会少掉这一页打开以后做的事）
function forgetCards() {
  forgetPage();
  S.runs = {};
  S.queue = [];
  if (active(S.run?.data)) S.run = null;  // 还在做的那件：重画完马上重新接上（follow）
}
export function redrawChat() {  // 撤销以后照后台的记录重画（这一页点的和别的页推来的只画一次）
  clearTimeout(S.undoTimer);
  S.redrawing ||= (async () => { older.reset(); forgetCards(); body.innerHTML = ""; await restore(); if (!body.children.length) wipeChat(false); await follow(); })()
    .finally(() => { S.redrawing = null; });
  return S.redrawing;
}
// 清空以后照后台剩下的记录画（等它打字时你又说了新的，那一句还在），底下放「撤销」
export async function chatCleared() {
  wipeChat(false);
  await redrawChat();
  undoBar();
}
// 排着队的一句：标「排队中」，轮到时 addRun 认出它、把卡片接在下面。as：轮到时那件事的文字
export function addQueued(text, as, video, put = append) {
  const yous = youNodes(text), you = yous[yous.length - 1];
  const tag = el(`<div class="assist-queued">排队中</div>`);
  put(...yous, tag);
  S.queue.push({ text: as || text, you, tag, video, nodes: [...yous, tag] });
}
// 这一页自己点的：后台推来的同一件事不再画一遍
const OWN_MS = 3000;
let clearedAt = 0, restoredAt = 0;
export const clearedHere = () => Date.now() - clearedAt < OWN_MS;
export const restoredHere = () => Date.now() - restoredAt < OWN_MS;
Commands.on("chat.clear", async () => {
  clearedAt = Date.now();
  try { await Commands.server("chat.clear"); } catch (e) { clearedAt = 0; throw e; }
  wipeChat(true);
  return "";
});
Commands.on("chat.clear_undo", async () => {
  restoredAt = Date.now();
  try { await Commands.server("chat.clear_undo"); } catch (e) { restoredAt = 0; throw e; }
  await redrawChat();
  return "";
});
export function addRun(id, text, data = null, look = true) {
  if (S.runs[id]) {  // 已经有这件事的卡片（状态推送和发消息的回复谁先到不一定）：不再加一份
    if (look && S.run !== S.runs[id]) switchTo(S.runs[id]);
    return;
  }
  body.querySelector(".assist-empty")?.remove();
  clearNext();  // 又有新的事了（别的页面、手机上说的也算）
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
    const you = youNodes(text, data?.source);
    you.forEach((n) => { n.dataset.run = id; });
    const held = body.querySelector(`[data-slot="${CSS.escape(id)}"]`);  // 刷新、换页前就在干的：放回它原来的位置
    resumed = !!held;
    const slot = held || [...body.querySelectorAll(".assist-spot")].find((x) => x.dataset.text === text);  // 你说这句时占好的位置
    if (slot) slot.replaceWith(...you, card); else { if (!data || look) older.stampNow(); body.append(...you, card); }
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
  if (resumed) {  // 换页、刷新前它问过、你答过的：照原来的先后画回来，步骤从那里断开
    S.restoring = true;
    try {
      for (const [i, t] of answersOf(data).entries()) {
        placeShows(run, data, i);
        if (t.q) note(t.q, "", run);
        answerTurn(run, t.shown || t.you, Math.min(t.at ?? data.steps.length, data.steps.length), t.secrets);
      }
    } finally { S.restoring = false; }
  }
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
// 总管直接回你的一来一回（帮手在干活时说的闲话）：你这句和回的那句进聊天框；全屏、聊天窗收着时回的那句从头像冒出来
// put：你这句放哪（发送时占的那个位置；录像页接在最后）
const append = (...nodes) => { body.querySelector(".assist-empty")?.remove(); body.append(...nodes); };
export function chatTurn(text, answer, options, sticker, put = append) {
  const yous = youNodes(text), you = yous[yous.length - 1];
  put(...yous);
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
export function spoken(text, stk) {
  const src = stk?.src || "", alt = stk?.alt || "";  // alt：图上的字，停多久要算上读它
  const parts = bubbles(text || "", Infinity).map((t) => (t === STICKER_SLOT ? (src ? { img: src, alt } : null)
    : { text: t.replace(/^>.*(\n|$)/, "").trim() })).filter((p) => p && (p.img || p.text));
  if (src && !(text || "").includes(STICKER_SLOT)) parts.push({ img: src, alt });
  return parts.length ? parts : null;
}
// 录像的场景页：你看着这个帮手时说的闲话和总管的回话（记在这件事的 chats 上），照你屏幕上的样子出现；刚打开时已有的不再补
export function sceneChats(run, d) {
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
