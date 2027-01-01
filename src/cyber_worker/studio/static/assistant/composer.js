// 输入框：发送键、灰色的建议下一句（Tab 填上）、把你的话发出去
import { note } from "./bubbles.js";
import { wordsOf, youNodes } from "./cards.js";
import { sendAttached } from "./attach.js";
import { active, el, PHONE, S, SCENE } from "./core.js";
import { assist, body, fsInput, fsSend, input, sendBtn } from "./dom.js";
import { tag } from "./effects.js";
import { FOLLOW_MS } from "./follow.js";
import { addQueued, addRun, answerTurn, chatTurn } from "./history.js";
import { stampNow, saw } from "./older.js";
import { clearNext } from "./next-prompt.js";
import { heardYou } from "./reach.js";
import { withQuote } from "./reply.js";
import { youSaid } from "./scene.js";
import { mine, ponder, speaking } from "./talk.js";
import { personaLine } from "./voice.js";
import { closeSub } from "./work-dock.js";
import { stopBody } from "./workers.js";
const KEY = { mic: ["mic", "按住说话"], send: ["up", "发送"] };
// 没打字时是话筒（按住说话），打了字是发送。停止单独一个键，干活时才出来，排在左边：干活时也能接着说
const stopKeys = [sendBtn, fsSend].map((key) => {
  const stop = el(`<button class="assist-send assist-stop" type="button" data-ui="input" title="停下" aria-label="停下" hidden>${icon("square", "solid")}</button>`);
  stop.addEventListener("click", () => stopNow(stop));
  key.before(stop);
  return stop;
});
function syncKey(btn, box) {
  const empty = !box.value.trim() && !(box === input && S.attached);
  const kind = empty && S.canTalk ? "mic" : "send";
  if (btn.dataset.kind !== kind) {
    btn.dataset.kind = kind;
    btn.innerHTML = icon(KEY[kind][0]);
    btn.setAttribute("aria-label", KEY[kind][1]);
    if (!PHONE) btn.title = KEY[kind][1];
  }
  btn.disabled = kind === "send" && empty;
}
export function syncSend() {
  syncKey(sendBtn, input);
  syncKey(fsSend, fsInput);
  const busy = !!S.run && active(S.run.data);
  for (const b of stopKeys) { b.hidden = !busy; if (!busy) b.disabled = false; }
}
function stopNow(btn) {
  btn.disabled = true;
  fetch("/api/assistant/stop", { method: "POST", headers: { "Content-Type": "application/json" }, body: stopBody() }).catch(() => { btn.disabled = false; });
}
input.addEventListener("input", syncSend);
fsInput.addEventListener("input", syncSend);
// 建议的下一句（next-prompt.js 送来）：输入框里灰着显示，Tab 填进去再发；你打了别的字、发了别的话就没了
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
export async function start(text, workflow = "", inputs = {}) {
  S.posting = (S.posting || 0) + 1;  // 这一页正在发：等画好了再对聊天记录，不然自己说的会画两遍
  try { await send(text, workflow, inputs); } finally { S.posting--; }
}
async function send(text, workflow, inputs) {
  if (S.sub && !active(S.runs[S.sub]?.data)) closeSub();  // 看着的那件早做完了，你又说了新的：回主聊天，不然新说的这句看不见
  S.spokeAt = performance.now();  // 你又说话了：还没出来的表情包就不发了
  let r;
  clearNext();
  // 发出去这一刻它是不是在等你回答：回答要进聊天框。不能等后台回话再看——那时它多半已经接着干活了，会被当成插话
  const answering = !!S.run && S.run.data?.status === "waiting";
  const answered = answering ? S.run : null;
  if (answered) answered.answered = (answered.answered || 0) + 1;
  // 它在干活时你说的（插话、闲话）：一发出去你的话就冒，收走后头像上「思考中」，想好了在原处换成回话；录像页同时照着演
  const early = !answering && !!S.run && active(S.run.data);
  if (early) { mine(wordsOf(text)).then(ponder); youSaid(text); }
  else if (answering) youSaid(text);  // 回答它的问题：录像页照样冒你的话、响一声回车（不报的话清空输入框会被当成一个个删字）
  heardYou();
  S.sending = true;  // 发出去到显示之间，别让「跟上」抢先显示一遍
  setTimeout(() => { S.sending = false; }, FOLLOW_MS);
  // 按下发送就在聊天末尾占个位置：几句话同时在等后台判断，谁的回复先到都放回各自的位置，顺序跟你说话的先后一样
  const spot = el(`<div class="assist-spot" hidden></div>`);
  spot.dataset.text = text;
  if (!answering) { if (!early) stampNow(); body.append(spot); }
  const put = (...nodes) => { body.querySelector(".assist-empty")?.remove(); if (spot.isConnected) spot.replaceWith(...nodes); else body.append(...nodes); };
  try {
    r = await fetch("/api/assistant/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, workflow, inputs, persona: personaLine(), grit: Growth.load()?.grit ?? null }) });
  } catch (e) { spot.remove(); if (answered) answered.answered--; note("连不上工作室。确认它还开着，再试一次。", "stopped"); return; }
  const j = await r.json().catch(() => ({}));
  if (answered && r.ok && !j.steered) answered.answered--;  // 没当成回答（另开了一件事、排队了）：不算
  if (r.ok && S.full && !S.chat && !j.steered && !early) mine(wordsOf(text));
  if (early && !j.steered && !j.answer && !j.sticker) speaking.then(() => Greet.unthink());  // 没回话（另派了、排队了）：「思考中」收掉  // 全屏时聊天窗收着：你说的话从输入框上方冒出来（插话本来就冒）
  if (!r.ok) {
    if (answered) answered.answered--;
    put(...youNodes(text));
    // 404：页面是新的，后端还在跑旧代码（后端不会自动更新）
    note(r.status === 404 ? "工作室还在运行旧版本。关掉它，再运行一次 uv run cyber-worker studio。" : j.detail || "没有开始，再试一次。", "stopped");
    return;
  }
  saw(j.entry);
  if (j.answer || j.sticker) {  // 帮手在干活时，助手自己回了一句（闲聊、常识，或者问你交给谁）：照聊天那样进聊天框
    chatTurn(text, j.answer, j.options, j.sticker, put);
    return;
  }
  if (j.queued) {  // 它还在想怎么回上一句：这句照常进聊天记录，标「排队中」，回完上一句接着回它
    addQueued(text, j.as, !!j.place, put);
    body.scrollTop = body.scrollHeight;
    return;
  }
  if (j.steered) spot.remove();  // 插话、回答它的问题：不占这个位置
  if (j.steered && S.run && !answering) {  // 干活时插话：不进聊天记录、不切断思考链，用气泡对话
    if (!early) mine(wordsOf(text)).then(ponder);  // 不先回「等一下」：你的话收走后头像上「思考中」，想好了在原处换成回的那句（heard）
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
  if (S.attached) { sendAttached(); return; }  // 带着照片、文件：传完一起发
  if (!text) return;
  input.value = "";
  syncSend();
  start(withQuote(text));
});
body.addEventListener("click", (e) => {
  // 点例子就直接发：点名项目自带的工作流，照存好的步骤做（判断着做），不经过模型
  if (e.target.closest("[data-example]")) start("打开 GitHub，给本项目点个赞", "给本项目点个赞");
});
