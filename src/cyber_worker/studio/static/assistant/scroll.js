// 聊天往下滚：贴着底部就跟着滚，翻上去了显示「回到底部」和没看的条数
import { assist, body } from "./dom.js";
const JUMP_AT = 240;  // 离最底下多远（至少这么多、且超过一屏）出「回到最新消息」
// 停在最新处的时候，卡片里的图片晚一步加载出来把内容撑高了：接着停在最新处（你往上翻着看时不动）
let atBottom = true;
body.addEventListener("scroll", () => { atBottom = body.scrollHeight - body.scrollTop - body.clientHeight < 40; }, { passive: true });
body.addEventListener("load", (e) => { if (e.target.tagName === "IMG" && atBottom) body.scrollTop = body.scrollHeight; }, true);
// 往上翻远了：输入框上方出一个「回到最新消息」的圆按钮；翻上去时来了新消息，按钮上写「N 条新消息」（同常见聊天软件）
export const jump = assist.querySelector(".assist-jump");
let unread = 0;
const fromBottom = () => body.scrollHeight - body.scrollTop - body.clientHeight;
function syncJump() {
  const far = fromBottom() > Math.max(JUMP_AT, body.clientHeight);
  if (fromBottom() < 40) unread = 0;
  jump.hidden = !far && !unread;
  jump.classList.toggle("news", unread > 0);
  jump.querySelector("span").textContent = unread ? `${unread} 条新消息` : "";
}
body.addEventListener("scroll", syncJump, { passive: true });
new MutationObserver((list) => {
  if (fromBottom() >= 40) {  // 你在看上面：新来的（不算你自己说的）记一笔
    for (const m of list) for (const n of m.addedNodes) if (n.nodeType === 1 && !n.classList.contains("assist-you")) unread++;
  }
  syncJump();
}).observe(body, { childList: true });
jump.addEventListener("click", () => {
  const far = fromBottom() > body.clientHeight * 3;  // 很远：直接到（慢慢滚要滚好久），近的平滑滚过去
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  body.scrollTo({ top: body.scrollHeight, behavior: far || calm ? "auto" : "smooth" });
  unread = 0;
  syncJump();
});
