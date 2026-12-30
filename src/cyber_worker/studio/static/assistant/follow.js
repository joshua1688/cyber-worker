// 跟着后台走：问一次现在的状态、收后台推来的事件，干活时隔一会儿再问
import { publishChanged } from "./publish-card.js";
import { postChanged, showMemo } from "./cards.js";
import { draftChanged } from "./draft-card.js";
import { active, ONLY, S, SCENE, SHOT } from "./core.js";
import { body } from "./dom.js";
import { addRun, answersOf, chatCleared, clearedHere, redrawChat, restoredHere } from "./history.js";
import { MIN_LIVE_W, room } from "./layout.js";
import { openStream } from "./live-view.js";
import { nextArrived } from "./next-prompt.js";
import { showAside, showMention } from "./reach.js";
import { saw } from "./older.js";
import { sync } from "./window.js";
import { lookAtBusy } from "./workers.js";
export const FOLLOW_MS = 2000;
// 刷新页面时任务还在跑：接着看
// 任务不管从哪发起（别的页面、定时、命令），开着的这一页都跟上：对话、直播、音效、特效都在这里
export const follow = () => fetch(`/api/assistant/state${ONLY}`).then((r) => r.json()).then(({ run }) => {
  if (active(run) && !S.sending && S.run?.id !== run.id) { S.open = true; S.openedAt = Date.now(); addRun(run.id, run.text, run); }
  else if (run?.kept && !active(run) && !S.run && !S.ws) {  // 刷新、换页时虚拟显示器还留着：直播窗接着放
    // 只为接着放画面：聊天记录里已经画过它的回答和结果，不再补画一遍（不然「你的回答」和卡片会重复）
    S.run = { id: run.id, data: run, card: document.createElement("div"), answered: answersOf(run).length, told: true, opsSeen: null, hunchShown: true };
    S.liveOpen = !S.liveClosedByUser && room() >= MIN_LIVE_W;
    openStream();
    sync();
  }
}).catch(() => { /* 连不上时等你发指令再说 */ });
// 助手自己清空 / 放回聊天记录：等它那句「好，清了」打完字、看得见一会儿再动
const LINGER_MS = 1200, TYPING_MAX = 15000;
function afterTyping(fn) {
  const until = Date.now() + TYPING_MAX;
  let calm = 0;
  const tick = setInterval(() => {
    const busy = active(S.run?.data) || (S.typeChars || 0) > 0 || (S.typeGap || 0) > 0;
    calm = busy ? 0 : calm + 200;
    if (calm < LINGER_MS && Date.now() < until) return;
    clearInterval(tick);
    fn();
  }, 200);
}
if (!SCENE && !SHOT) connectEvents((ev) => {
  saw(ev.entry);  // 下面马上画：对聊天记录时不再画一遍
  if (ev.type === "memo") showMemo(ev.changes);
  else if (ev.type === "draft_card") draftChanged(ev);
  else if (ev.type === "review") { publishChanged(ev.id); postChanged(ev.id); }
  else if (ev.type === "aside") showAside(ev);
  else if (ev.type === "mention") afterTyping(() => showMention(ev.text, ev.action));
  else if (ev.type === "next") nextArrived(ev);
  else if (ev.type === "video_moved") {  // 视频改了名、换了文件夹：聊天里的卡片跟着换，照样点得开
    body.querySelectorAll(".assist-files").forEach((n) => n.moved?.(ev));
    S.phoneMoved?.(ev);
  }
  else if (ev.type === "chat_cleared" && !clearedHere()) afterTyping(chatCleared);  // 助手或别的页面清的：这里也清
  else if (ev.type === "chat_restored" && !restoredHere()) afterTyping(redrawChat);
});  // 记忆改了：马上说  // 帮手自己的场景不放聊天记录
if (!SHOT) setInterval(() => { if (!document.hidden && !active(S.run?.data)) { follow(); lookAtBusy(); } }, FOLLOW_MS);
