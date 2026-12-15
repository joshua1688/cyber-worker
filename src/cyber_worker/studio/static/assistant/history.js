// 聊天记录：刷新后按说话的先后重画、清空和撤销、闲聊的一来一回
import { bubbles, note } from "./bubbles.js";
import { renderCap } from "./caption.js";
import { memoCard, youLines, youNodes } from "./cards.js";
import { cardHtml, chainHtml, place } from "./chain.js";
import { choiceBlock, settleChoice } from "./choices.js";
import { el, esc, face, me, S } from "./core.js";
import { body } from "./dom.js";
import { resetFx } from "./effects.js";
import { MIN_LIVE_W, room } from "./layout.js";
import { openStream } from "./live-view.js";
import { tell } from "./run.js";
import { saidHere } from "./scene.js";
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
export async function restore() {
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
// 清空聊天记录：能撤销，所以点一下就清；清完底下留「撤销」几秒
const UNDO_MS = 8000;
export function wipeChat(undo) {
  clearTimeout(S.undoTimer);
  const line = me() ? QUIPS.assistant.idle : "说一句话，让它帮你做事";
  body.innerHTML = `<div class="assist-empty"><span data-empty-line>${esc(line)}</span><button class="assist-example" type="button" data-ui="input" data-example>比如：打开 GitHub，给本项目点个赞</button></div>`;
  if (!undo) return;
  body.append(el(`<div class="assist-undo">聊天记录已清空<button type="button" data-command="chat.clear_undo">撤销</button></div>`));
  S.undoTimer = setTimeout(() => body.querySelector(".assist-undo")?.remove(), UNDO_MS);
}
export function redrawChat() {  // 撤销以后照后台的记录重画（这一页点的和别的页推来的只画一次）
  clearTimeout(S.undoTimer);
  S.redrawing ||= (async () => { body.innerHTML = ""; await restore(); if (!body.children.length) wipeChat(false); })()
    .finally(() => { S.redrawing = null; });
  return S.redrawing;
}
Commands.on("chat.clear", async () => { await Commands.server("chat.clear"); wipeChat(true); return ""; });
Commands.on("chat.clear_undo", async () => { await Commands.server("chat.clear_undo"); await redrawChat(); return ""; });
export function addRun(id, text, data = null, look = true) {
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
    const you = youNodes(text, data?.source);
    you.forEach((n) => { n.dataset.run = id; });
    const held = body.querySelector(`[data-slot="${CSS.escape(id)}"]`);  // 刷新、换页前就在干的：放回它原来的位置
    resumed = !!held;
    const slot = held || [...body.querySelectorAll(".assist-spot")].find((x) => x.dataset.text === text);  // 你说这句时占好的位置
    if (slot) slot.replaceWith(...you, card); else body.append(...you, card);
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
// 总管直接回你的一来一回（帮手在干活时说的闲话）：你这句和回的那句进聊天框；全屏、聊天窗收着时回的那句从头像冒出来
// put：你这句放哪（发送时占的那个位置；录像页接在最后）
const append = (...nodes) => { body.querySelector(".assist-empty")?.remove(); body.append(...nodes); };
export function chatTurn(text, answer, options, sticker, put = append) {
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
