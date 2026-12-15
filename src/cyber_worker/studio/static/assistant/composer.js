// 输入框：发送键、灰色的建议下一句（Tab 填上）、把你的话发出去
import { note } from "./bubbles.js";
import { active, el, S, SCENE } from "./core.js";
import { assist, body, fsInput, fsSend, input, sendBtn } from "./dom.js";
import { tag } from "./effects.js";
import { FOLLOW_MS } from "./follow.js";
import { addRun, answerTurn, chatTurn } from "./history.js";
import { heardYou } from "./reach.js";
import { youSaid } from "./scene.js";
import { mine, ponder, speaking } from "./talk.js";
import { personaLine } from "./voice.js";
import { stopBody } from "./workers.js";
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
export async function start(text, flow = "") {
  S.spokeAt = performance.now();  // 你又说话了：还没出来的表情包就不发了
  let r;
  clearSuggest();
  // 发出去这一刻它是不是在等你回答：回答要进聊天框。不能等后台回话再看——那时它多半已经接着干活了，会被当成插话
  const answering = !!S.run && S.run.data?.status === "waiting";
  const answered = answering ? S.run : null;
  if (answered) answered.answered = (answered.answered || 0) + 1;
  // 它在干活时你说的（插话、闲话）：一发出去你的话就冒，收走后头像上「思考中」，想好了在原处换成回话；录像页同时照着演
  const early = !answering && !!S.run && active(S.run.data);
  if (early) { mine(text).then(ponder); youSaid(text); }
  else if (answering) youSaid(text);  // 回答它的问题：录像页照样冒你的话、响一声回车（不报的话清空输入框会被当成一个个删字）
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
