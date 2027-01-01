// 聊天往下滚：贴着底部就跟着滚，翻上去了显示「回到底部」和没看的条数
import { S } from "./core.js";
import { assist, body } from "./dom.js";
const JUMP_AT = 240;  // 离最底下多远（至少这么多、且超过一屏）出「回到最新消息」
// 停在最新处的时候，卡片里的图片晚一步加载出来把内容撑高了：接着停在最新处（你往上翻着看时不动）
let atBottom = true;
let lastTop = 0;
body.addEventListener("scroll", () => {  // 往上翻了才算离开最新处：刚滚到底、还没收到滚动事件内容又长高了，不算
  if (body.scrollHeight - body.scrollTop - body.clientHeight < 40) atBottom = true;
  else if (body.scrollTop < lastTop - 1) atBottom = false;
  lastTop = body.scrollTop;
}, { passive: true });
body.addEventListener("load", (e) => { if (e.target.tagName === "IMG" && atBottom) body.scrollTop = body.scrollHeight; }, true);
// 窗口变矮（手机键盘弹出来）、里面的东西长高：原来停在最新处的接着停在那
export const atEnd = () => fromBottom() < 40;
// 换页后停到了原来看的地方（resume.js）：贴没贴着底部照现在的算，重画出来的不算新消息
export function settleScroll() {
  atBottom = atEnd();
  lastTop = body.scrollTop;
  setTimeout(() => { unread = 0; syncJump(); });  // 等加节点的通知先到
}
export function keepEnd() { if (atBottom) body.scrollTop = body.scrollHeight; }
// 长结果出来时停在它的第一行，不追着往下滚（短的一屏放得下，照旧贴着底）。先调一次记下现在贴没贴着底；
// 你自己滚了、按了键就不再管。keep：又出来一块；end：出完了
const HANDS = ["wheel", "touchmove", "keydown", "pointerdown"];
export function pinTop() {
  let hold = atEnd();
  const off = () => { hold = false; };
  HANDS.forEach((k) => body.addEventListener(k, off, { passive: true }));
  const keep = (first) => {
    if (!hold) return;
    const top = body.scrollTop + first.getBoundingClientRect().top - body.getBoundingClientRect().top - 12;
    body.scrollTop = Math.min(top, body.scrollHeight);
  };
  const end = (first) => {
    keep(first);
    HANDS.forEach((k) => body.removeEventListener(k, off));
    settleScroll();
  };
  return { keep, end };
}
// 往上翻远了：输入框上方出一个「回到最新消息」的圆按钮；翻上去时来了新消息，按钮上写「N 条新消息」（同常见聊天软件）
export const jump = assist.querySelector(".assist-jump");
let unread = 0;
const fromBottom = () => body.scrollHeight - body.scrollTop - body.clientHeight;
// 回答插在上面它自己那句下面、你这会儿看不见：按钮改成往上指，点了跳到那条回答的开头
let above = null;  // {run, nodes}
export function pointUp(n, run) {
  above = { run, nodes: above?.run === run ? [...above.nodes, n] : [n] };
  requestAnimationFrame(syncJump);
}
const outOfView = ({ nodes }) => {
  const last = nodes.filter((n) => n.getClientRects().length).at(-1);  // 还没轮到打出来的几条先不算
  return !!last && last.getBoundingClientRect().bottom < body.getBoundingClientRect().top + 20;
};
function syncJump() {
  if (above && !outOfView(above)) above = null;
  jump.classList.toggle("up", !!above);
  if (above) {
    jump.hidden = false;
    jump.classList.add("news");
    jump.querySelector("span").textContent = "上面有新回答";
    return;
  }
  const far = fromBottom() > Math.max(JUMP_AT, body.clientHeight);
  if (fromBottom() < 40) unread = 0;
  jump.hidden = !far && !unread;
  if (jump.hidden && !S.booting) jump.style.animation = "";  // 收起过了：再出来照旧弹一下
  jump.classList.toggle("news", unread > 0);
  jump.querySelector("span").textContent = unread ? `${unread} 条新消息` : "";
}
body.addEventListener("scroll", throttle(syncJump), { passive: true });
new MutationObserver((list) => {
  if (fromBottom() >= 40) {  // 你在看上面：新来的（不算你自己说的）记一笔
    for (const m of list) for (const n of m.addedNodes) if (n.nodeType === 1 && !n.isOlder && !n.matches(".assist-you, .assist-older, .assist-time")) unread++;
  }
  syncJump();
}).observe(body, { childList: true });
jump.addEventListener("click", () => {
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (above) {
    const top = body.scrollTop + above.nodes[0].getBoundingClientRect().top - body.getBoundingClientRect().top - 12;
    above = null;
    body.scrollTo({ top, behavior: calm ? "auto" : "smooth" });
    syncJump();
    return;
  }
  const far = fromBottom() > body.clientHeight * 3;  // 很远：直接到（慢慢滚要滚好久），近的平滑滚过去
  body.scrollTo({ top: body.scrollHeight, behavior: far || calm ? "auto" : "smooth" });
  unread = 0;
  syncJump();
});
