// 跟着后台走：问一次现在的状态、收后台推来的事件，干活时隔一会儿再问
import { showMemo } from "./cards.js";
import { active, ONLY, S, SCENE } from "./core.js";
import { body } from "./dom.js";
import { addRun, answersOf, redrawChat, wipeChat } from "./history.js";
import { MIN_LIVE_W, room } from "./layout.js";
import { openStream } from "./live-view.js";
import { showAside } from "./reach.js";
import { sync } from "./window.js";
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
if (!SCENE) connectEvents((ev) => {
  if (ev.type === "memo") showMemo(ev.changes);
  else if (ev.type === "aside") showAside(ev);
  else if (ev.type === "chat_cleared" && !body.querySelector(".assist-undo")) wipeChat(true);  // 别的页面清的：这里也清
  else if (ev.type === "chat_restored" && body.querySelector(".assist-undo")) redrawChat();
});  // 记忆改了：马上说  // 帮手自己的场景不放聊天记录
setInterval(() => { if (!document.hidden && !active(S.run?.data)) follow(); }, FOLLOW_MS);
