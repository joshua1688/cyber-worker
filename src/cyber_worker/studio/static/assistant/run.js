// 一件事的状态：后台的新状态来了，更新卡片、问题、回答、各种卡片，做完了收尾
import { readAloud } from "./broadcast.js";
import { formBlock } from "./form.js";
import { aimAt } from "./touch-points.js";
import { citeFold, note } from "./bubbles.js";
import { CAP_CPS, renderCap } from "./caption.js";
import { placeAgents } from "./agent-card.js";
import { memoCard, postCard, settingsCard } from "./cards.js";
import { cardHtml, place } from "./chain.js";
import { shotCard } from "./chat-share.js";
import { publishCard } from "./publish-card.js";
import { choiceBlock, questionsBlock, settleChoice, syncQr } from "./choices.js";
import { active, el, esc, me, S, SCENE } from "./core.js";
import { glideTo, moveCursor, placeCursor } from "./cursor.js";
import { body, fsBar, live } from "./dom.js";
import { opsEffect, typedEffect } from "./effects.js";
import { setChat } from "./fullscreen.js";
import { renderGoal } from "./goal.js";
import { addRun, drawAnswers } from "./history.js";
import { MIN_LIVE_W, room } from "./layout.js";
import { closeStream, hideLive, LIVE_LINGER_MS, wake } from "./live-view.js";
import { touched } from "./older.js";
import { fileRows, filesCard, momentsCard, pickCard, showCard } from "./show.js";
import { stickerAfter } from "./stickers.js";
import { syncTake } from "./takeover.js";
import { heard, speaking } from "./talk.js";
import { keepEnd } from "./scroll.js";
import { editCard, videoCard, videoSummary } from "./video-cards.js";
import { sync } from "./window.js";
import { hunchOf, keepDone, onOther, renderStrip, switchTo, wkBusy, workerRun } from "./workers.js";

const PIECE_FROM = 800;  // 闲聊里写出来的长文（计划、信）：和干活的结果一样排版（bubbles.py 同一个数）
// 全屏时有帮手问你问题：底栏右边的聊天按钮上冒一个气泡提醒，点它推出聊天面板回答
function askedYou(workers) {
  S.wkAsked ||= {};
  for (const w of workers) {
    const was = S.wkAsked[w.id];
    S.wkAsked[w.id] = w.status;
    if (w.status !== "waiting" || was === "waiting" || !S.full || S.chat || !me()) continue;
    const btn = fsBar.querySelector(".fs-chat");
    speaking.then(() => Greet.ack(btn, btn, () => setChat(true), `${w.icon || "✦"} ${w.short || w.title}在等你回答`));
  }
}


export function onState(d) {
  // 服务器一件事都没有（工作室重启过）：页面上还在做的那件已经没了，收尾说一声，不然一直转圈
  if (!d && active(S.run?.data)) d = { ...S.run.data, status: "failed", error: "工作室重启了，这件事没做完", hint: "要的话再说一遍" };
  if (d?.workers) {
    askedYou(d.workers);
    keepDone(d.workers);
    S.workers = d.workers;
    for (const w of d.workers) if (w.run?.id) workerRun[w.id] = w.run.id;
    if (d.worker) workerRun[d.worker] = d.id;
    for (const w of d.workers) if (w.run && active(w.run) && !S.runs[w.run.id] && S.run) addRun(w.run.id, w.run.text, w.run, false);  // 刷新后没在看的帮手：卡片也接上
    for (const w of d.workers) if (w.run && S.runs[w.run.id]) S.runs[w.run.id].icon = w.icon;  // 做完收起时那一行用它的图标
    for (const w of d.workers) if (w.run) onOther(w.run);  // 没在看的帮手（也包括刚才还在看的那个）
  }
  if (d && S.run && S.run.id !== d.id) {
    if (S.runs[d.id]) switchTo(S.runs[d.id]);  // 正看着的帮手换了
    else if (active(d) && !d.prev && !S.sending) { addRun(d.id, d.text, d); return; }  // 别处派的、正看着的帮手：跟上
  }
  let run = S.run;
  if (d && run && run.id !== d.id && d.prev?.id === run.id) {  // 上一句做完、马上接着做排着队的下一句：先把上一句收尾，再跟上新的
    onState(d.prev);
    if (active(d)) addRun(d.id, d.text, d);
    return;
  }
  if (!d || !run || run.id !== d.id) return;
  const before = run.data;
  // 虚拟屏开了才出现。太窄放不下，就只留「直播」小按钮，不盖住助手窗
  // 不用人看着的事（下载这类）：不自动弹，想看点「直播」
  if (d.live && !d.quiet && !before?.live && !S.liveClosedByUser && room() >= MIN_LIVE_W) S.liveOpen = true;
  const last = d.steps[d.steps.length - 1];
  if (run.joined) {  // 中途接上的：停在最后一个有位置的步骤上，不从头游
    placeCursor(d);
    run.joined = false;
  }
  // 这一步有了位置：光标移过去；按钮类再放波纹和音效
  S.stepKey = `${d.steps.length}|${last?.at}`;
  // 按着挪的时候光标跟真实位置，不回到这一步的位置；拖动那一步只跟真实的手走（预定路线跑在手前面，会被往回拉）
  if (last?.touch || last?.at) aimAt(last.touch, last.at);  // 触屏的画面在哪：光标进去变成手指的触点（滚动的步骤没有 at）
  if (last?.at && S.hand !== S.stepKey && !last.drag) {
    if (last.glide?.length) glideTo(last.glide, `${d.steps.length}|${last.glide[0]}|${last.glide[last.glide.length - 1]}`);
    else moveCursor(last.at[0], last.at[1]);
  }
  // 波纹、长按、拖动这些特效按每一个真实操作画（opsEffect），不按步骤：连着点时两次更新之间按了好几下也一下不漏
  typedEffect(d.steps, before);
  opsEffect(run, d);
  if (last && last.name !== S.label?.text) S.label = { text: last.name, t: performance.now() };
  run.data = d;
  syncTake(d);
  run.secAt = performance.now();  // 后台只在有新进度时才报秒数：两次之间页面自己往上数
  heard(run, d);
  hunchOf(run, d);
  const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  run.card.innerHTML = cardHtml(run);
  if (keep) body.scrollTop = body.scrollHeight;
  placeAgents(run, d);
  placePosts(run, d);  // 写好的评论 / 帖子：先摆出来，下面再问发不发
  if (d.status === "waiting") placeShows(run, d);  // 问你之前给你看的：也先摆出来，不能没看到内容就让你点
  if (d.status === "waiting" && run.asked !== d.note) {
    run.asked = d.note;
    const was = S.restoring;
    S.restoring ||= !!run.resumed;  // 换页回来：问过的那句早就打出来过了，直接摆上
    if (d.questions?.length) { run.askBlock = questionsBlock(d.note, d.questions); place(run.askBlock, run); body.scrollTop = body.scrollHeight; }
    else if (d.fields?.length) { run.askBlock = formBlock(d.note, d.options, d.fields); place(run.askBlock, run); body.scrollTop = body.scrollHeight; }
    else if (d.options?.length || d.qr) { run.askBlock = choiceBlock(d.note, d.options || [], d.qr); place(run.askBlock, run); body.scrollTop = body.scrollHeight; }
    else note(d.note, "", run);
    S.restoring = was;
  }
  run.resumed = false;
  if (run.askBlock && d.qr) syncQr(run.askBlock, d.qr);  // 换了新码、扫好了：图和那句话跟着换
  if (run.askBlock && d.status !== "waiting") {  // 答过了（点的、打字回的都算）：按钮收起来，标出选的哪项
    settleChoice(run.askBlock);
    run.askBlock = null;
  }
  drawAnswers(run, d);
  if (d.status === "running") run.asked = null;
  for (const c of d.cards || []) {  // 网页里有好几个视频：挑选卡片（和视频页弹窗里的是同一项）
    if (c.kind !== "pick") continue;
    const open = (run.pickOpen ||= {})[c.id];
    if (c.picked && open?.isConnected) { open.replaceWith(pickCard(c, true)); delete run.pickOpen[c.id]; }  // 打字挑的：也收起来
    if ((run.pickShown ||= new Set()).has(c.id)) continue;
    run.pickShown.add(c.id);
    const card = pickCard(c, !!c.picked);
    if (!c.picked) run.pickOpen[c.id] = card;
    place(card, run);
    body.scrollTop = body.scrollHeight;
  }
  for (const c of d.cards || []) {  // 下载的文件：第一行出现就放进聊天，之后每次更新进度
    if (c.kind !== "files" || !fileRows(c).length) continue;
    if (run.filesCard) run.filesCard.update(c);
    else if (!run.told) { run.filesCard = filesCard(c); place(run.filesCard, run); body.scrollTop = body.scrollHeight; }  // 已经收尾的（刷新后只为接着放画面的那个）：聊天记录里画过了
  }
  if (!active(d) && before?.status !== d.status && !run.told) {
    tell(run, d);
    if (d.status === "stopped") {  // 你点了停下：排着队的那几句也不做了
      for (const q of S.queue.splice(0)) { q.tag.textContent = "已停下，没回"; }
    }
    // 虚拟显示器留着（设置里保留）：直播窗和画面都留着。不留：收完最后一帧再收起直播窗
    // 别的帮手还在干：通道留着（状态更新也走它，关了帮手栏、别的帮手的进展都不再动），只收起直播窗
    if (!d.kept) setTimeout(() => { if (S.run === run) { if (!wkBusy().length) closeStream(); hideLive(run); } }, LIVE_LINGER_MS);
  }
  sync();
  renderStrip();
  renderCap();
  readAloud(run, d);
  renderGoal();
  renderRest();
  wake();
}
// 直播窗常驻：做完了、虚拟显示器留着，直播窗不收，等最后的字幕打完换成「空闲中」（画面调暗，写上一个目标）。
// 新的一件事开始就撤掉。场景页（录像、直播推流用的）不显示：录像结尾不录到变暗的画面
const REST_AFTER_MS = 2500, REST_MAX_MS = 20000;
const REST_WORD = { done: "已完成", failed: "没做成", stopped: "已停下" };
function renderRest() {
  const d = S.run?.data;
  const resting = !SCENE && !!d && !active(d) && !!d.kept;
  if (!resting) { clearTimeout(S.restTimer); S.restTimer = 0; S.restOf = null; setRest(null); return; }
  if (S.restOf === d.id) return;
  S.restOf = d.id;
  const typing = Math.min(REST_MAX_MS, [...(d.note || "")].length / CAP_CPS * 1000);
  clearTimeout(S.restTimer);
  S.restTimer = setTimeout(() => { if (S.run?.data?.id === d.id && !active(S.run.data)) setRest(S.run.data); }, typing + REST_AFTER_MS);
}
function setRest(d) {
  live.classList.toggle("rest", !!d);
  live.querySelector(".lv-rest").hidden = !d;
  live.querySelector(".live-state").textContent = d ? "· 空闲中" : "";
  if (!d) return;
  const goal = d.objective || "", word = REST_WORD[d.status] || "已完成";
  live.querySelector(".lr-s").innerHTML = goal ? `上一个：${esc(goal)} · <b class="${d.status === "done" ? "ok" : ""}">${word}</b>` : "";
}
// 给你看的卡片没有编号，只会往后加：记摆到第几张
// before：只摆第几次回答之前就摆出来过的（回看时照原来的先后）
export function placeShows(run, d, before = Infinity) {
  (d.cards || []).forEach((c, i) => {
    if (c.kind !== "show" || (before < Infinity && !(c.asked <= before)) || (run.showShown ||= new Set()).has(i)) return;
    run.showShown.add(i);
    place(showCard(c), run);
  });
}
function placePosts(run, d) {
  for (const c of d.cards || []) {
    if (c.kind !== "post" || (run.postShown ||= new Set()).has(c.id)) continue;
    run.postShown.add(c.id);
    place(c.direct ? publishCard(c) : postCard(c), run);  // 直接让发的：不用你点，只看发到哪一步
  }
}
// 工作流常在交差以后才存好：有了编号就在回答下面放链接，只放一次
function linkWorkflow(run, d) {
  if (run.linked || !d.workflow_id) return;
  run.linked = true;
  place(el(`<a class="assist-link" href="/?workflow=${encodeURIComponent(d.workflow_id)}">打开工作流 ›</a>`), run);
  keepEnd();
}
// 一件事做完了：把回答（或停下、出错的说明）写在它的卡片后面；做成了工作流再给个链接
export function tell(run, d) {
  run.told = true;
  if (!S.restoring) touched();
  // 自动剪辑的结果卡片：放在回答前面（回答一两句说剪了什么，卡片是细节）
  (d.cards || []).forEach((c) => { if (c.kind === "edit" && !(run.editShown ||= new Set()).has(c.id)) { run.editShown.add(c.id); place(editCard(c), run); } });
  placeAgents(run, d);  // 回看旧任务：派出去的活和改了什么
  placePosts(run, d);  // 回看旧任务：写好的那条也摆上
  if (d.status === "done") {
    if (d.note || !d.sticker) {
      const typed = note(d.note || "做完了。", "", run, d.task || (d.note || "").length > PIECE_FROM ? "all" : true, d.sticker);
      const last = run.tail;  // 回答的最后一条气泡：「N 个来源」收在它里面
      if (d.cites?.length) Promise.resolve(typed).then(() => citeFold(d.cites, run, last));
    } else stickerAfter(d.sticker, run, null, true);
    placeShows(run, d);
    (d.cards || []).forEach((c) => {
      if (c.kind === "pick" && !(run.pickShown ||= new Set()).has(c.id)) place(pickCard(c, true), run);  // 回看旧任务：只看
      if (c.kind === "moments" && c.hits?.length) place(momentsCard(c), run);
      if (c.kind === "chat_shot") place(shotCard(c), run);
      if (c.kind === "files" && !run.filesCard && fileRows(c).length) place(run.filesCard = filesCard(c), run);  // 回看旧任务
      if (c.kind === "files") S.phoneVideos?.(c, run);  // 手机：下好的视频各一张卡片
      if (c.kind !== "video") return;
      place(videoCard(c), run);
      const sum = videoSummary(c);
      if (sum) place(sum, run);
    });
    linkWorkflow(run, d);
  }
  else if (d.status === "stopped" && d.note) note(d.note, "stopped", run);
  else if (d.status === "failed") note(`${d.error}${d.hint ? `${/[。！？]$/.test(d.error) ? "" : "。"}${d.hint}` : ""}`, "stopped", run);
  // 回答放好了再接上（马上放：重画聊天记录时推迟放会跑到所有记录的最后面）：
  // 记忆更新；改了软件里的东西跟「设置改了」卡片（停下、出错了也照样列出已经改了的）
  (run.memos || []).splice(0).forEach((c) => place(memoCard(c), run));
  (d.cards || []).forEach((c) => { if (c.kind === "settings") place(settingsCard(c), run); });
}
