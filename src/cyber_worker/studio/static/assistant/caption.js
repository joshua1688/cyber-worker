// 全屏字幕：做完的两步淡出、正在做的一步、这一步在想什么逐字打出来
import { toYou } from "./chain.js";
import { active, doing, el, S } from "./core.js";
import { fsCap } from "./dom.js";
import { plainOf } from "./markdown.js";
import { goOn } from "./stream.js";
import { gameSay } from "./voice.js";
import { calmMotion } from "./window.js";
// 字幕：做完的两步越往上越淡，正在做的这一步在小胶囊里，下面两行是它的想法，一个字一个字打出来，打满两行往上推一行
export const CAP_CPS = 40;  // 和聊天里打字一样快
export const cap = { key: "", text: "", n: 0, timer: 0 };
const capTxt = fsCap.querySelector(".fs-txt"), capWin = fsCap.querySelector(".fs-win");
// 一行放得下：居中，整句的位置一开始就定好（没打到的字先透明占着位），字在原位出现、整行不左右挪。
// 放不下要换行、往上滚的：靠左，照常打
function paintCap() {
  capTxt.textContent = cap.text.slice(0, cap.n);
  if (cap.n < cap.text.length) capTxt.append(el(`<span class="fs-caret"></span>`));
  if (cap.one && cap.n < cap.text.length) capTxt.append(Object.assign(document.createElement("span"), { className: "fs-rest", textContent: cap.text.slice(cap.n) }));
  capTxt.style.transform = `translateY(${-Math.max(0, capTxt.scrollHeight - capWin.clientHeight)}px)`;
}
function fitsOneLine(text) {
  capTxt.textContent = text;
  const line = parseFloat(getComputedStyle(capTxt).lineHeight) || 24;
  const one = capTxt.scrollHeight < line * 1.5;
  capTxt.textContent = "";
  return one;
}
function typeCap() {
  cap.n = Math.min(cap.text.length, cap.n + 1);
  paintCap();
  if (cap.n >= cap.text.length) { clearInterval(cap.timer); cap.timer = 0; }
}
export function renderCap() {
  const d = S.run?.data;
  const show = S.full && !S.chat && !!d && (doing(d) || d.status === "waiting" || !active(d));
  fsCap.hidden = !show;
  if (!show) return;
  const steps = d.steps || [];
  const acting = d.status === "running" && d.phase === "act" && steps.length > 0;
  const before = acting ? steps.slice(0, -1) : steps;
  const doneLine = (st) => (st ? `${st.failed ? "✕" : "✓"} ${st.name}` : "");
  fsCap.querySelector(".d1").textContent = doneLine(before[before.length - 1]);
  fsCap.querySelector(".d2").textContent = doneLine(before[before.length - 2]);
  const ended = !active(d);
  const title = acting ? steps[steps.length - 1].doing || steps[steps.length - 1].name  // 在等模型：「思考中」
    : d.status === "waiting" ? "等你回答"
      : ended ? { done: "做完了", failed: "没做成", stopped: "已停下" }[d.status] || "做完了"
        : steps.length || !d.task ? "思考中" : "规划中";
  fsCap.querySelector(".fs-now span").textContent = title;
  fsCap.classList.toggle("ended", ended);
  // 只是回你一句话（没动手）：想完胶囊就收起来，只留回答的字幕；「做完了」只给干完的活
  fsCap.classList.toggle("talk", ended && d.status === "done" && !d.task && !steps.length);
  const end = ended ? ({ failed: "failed", stopped: "stopped" }[d.status] || "done") : "";
  const mark = fsCap.querySelector(".fs-end");  // 做完以后不再闪：只有这个小图标带颜色，字和胶囊不变
  if (mark.dataset.st !== end) { mark.dataset.st = end; mark.innerHTML = end ? icon({ done: "check", failed: "x", stopped: "stop" }[end]) : ""; }
  const raw = d.status === "waiting" || ended ? (d.status === "failed" ? [d.error?.replace(/[。.]$/, ""), d.hint].filter(Boolean).join("。") : plainOf(d.note)) || "" : gameSay(d, steps.length - 1, steps[steps.length - 1]) || "";
  const text = toYou(raw.replace(/^⟲ /, ""));
  if (text !== cap.text) {
    const goOn = text.startsWith(cap.text) && cap.text;  // 同一段想法变长了：接着打，不从头来
    cap.text = text;
    cap.one = fitsOneLine(text);
    capTxt.classList.toggle("one", cap.one);
    const seen = !cap.shown && text;  // 刚进全屏：已经有的这句之前看过，整句直接出来；之后的新想法才一个字一个字打
    cap.shown ||= !!text;
    if (!goOn) {
      cap.n = 0;
      capTxt.style.transition = "none";
      capTxt.style.transform = "none";
      void capTxt.offsetHeight;
      capTxt.style.transition = "";
    }
    if (calmMotion() || seen) cap.n = text.length;
    paintCap();
  }
  if (!cap.timer && cap.n < cap.text.length) cap.timer = setInterval(typeCap, 1000 / CAP_CPS);
}
