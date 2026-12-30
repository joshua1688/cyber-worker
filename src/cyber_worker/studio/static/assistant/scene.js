// 直播场景：把你看到的样子（全屏没有、聊天开没开、输入框里的字）报给后台，场景页照着显示
import { syncSend } from "./composer.js";
import { active, afterSync, COVER, PHONE, S, SCENE, WORKER } from "./core.js";
import { body, fsInput, input } from "./dom.js";
import { setChat, setFull } from "./fullscreen.js";
import { goBtn } from "./stream.js";
import { mine, ponder } from "./talk.js";
import { youSent, youTyped } from "./you_keys.js";
// ---------- 直播场景：你看到的样子（全屏没有、聊天开没开、输入框里的字）报给后台，场景页照着显示 ----------
export const view = { sent: "", timer: 0, said: null };
const composing = new Set();  // 正在用输入法选字的输入框
for (const box of [input, fsInput]) {
  box.addEventListener("compositionstart", () => composing.add(box));
  box.addEventListener("compositionend", () => composing.delete(box));
}
// 它在干活时你刚发出去的一句：录像页当场冒你的气泡、接着「思考中」，不等它想好回话
export function youSaid(text) {
  view.said = { n: (view.said?.n || 0) + 1, text };
  reportView();
}
// 录像页：这句发出时已经冒过了（后来的插话记录、闲话回话里不再冒一次）
export const saidHere = (text) => !!text && !!S.sceneSaid?.delete(text);
function reportView() {
  // 后台标签页、没在用的另一个窗口、被全屏窗口盖住的这一页都不报：以你正在用的那一页为准（全屏窗口自己会报）
  if (SCENE || PHONE || S.covered || (!COVER && (document.hidden || !document.hasFocus()))) return;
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
// 开始报你看到的样子（场景页自己：照报来的样子显示）
export function startScene() {
  if (PHONE) return;  // 录像、直播跟电脑上的页面，不跟手机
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
}
