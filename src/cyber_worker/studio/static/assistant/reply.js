// 引用回复：对着一条消息说话。电脑上右键或双击一条消息，手机上长按；引的那句先摆在输入框上方，跟着下一句一起发。
// 发出去写成「（引用助手说的：「…」）你的话」，和聊天软件里来的引用同一种写法（engine/notify.quoted_head），画法在 cards.js
import { cardText, saidIn } from "./bubbles.js";
import { el, esc, me, PHONE, S, SCENE } from "./core.js";
import { assist, body, input } from "./dom.js";

const MAX = 300;       // 引的那句最多带多少字（engine/notify.QUOTE_MAX）
const HOLD_MS = 450;   // 手机上按多久算长按
const SLOP = 10;       // 按着时手指挪了这么多：是在滚动
const BUBBLE = ".assist-you:not(.assist-file):not(.sec), .assist-result.bub, .assist-result.quotable";
// 结果卡片里的一条：在哪条上点，就只引哪条；点在标题、空白处引整张
const ITEM = ".sh-row, .sh-cards > div, .va-hit, .sh-big figure, tr:has(td), .ui-list > li, .ui-msg, .ui-st";

let now = null;   // 正引着的 { mine, text }
let menu = null;
const bar = el(`<div class="assist-reply" hidden>${icon("undo")}<div><b></b><span></span></div><button type="button" class="icon-btn" data-ui="close" aria-label="不引用了">${icon("x")}</button></div>`);
const clean = (t) => t.replace(/\s+/g, " ").trim();
function itemAt(e, n) {
  const one = n.matches(".quotable") && e.target.closest(ITEM);
  return one && n.contains(one) ? cardText(one).trim() : "";
}

function quote(one, focus = true) {
  now = one;
  bar.hidden = !one;
  if (!one) return;
  bar.querySelector("b").textContent = one.mine ? "回复自己" : `回复 ${me().name}`;
  bar.querySelector("span").textContent = one.text;
  if (focus) input.focus();
}
// 要发的话带上引的那句；引一次用一次
export function withQuote(text) {
  if (!now) return text;
  const { mine, text: said } = now;
  quote(null);
  return `（引用${mine ? "我自己" : "助手"}说的：「${said.length > MAX ? `${said.slice(0, MAX)}…` : said}」）${text}`;
}

export const quotedNow = () => now;       // 换页时带过去（resume.js）
export const quoteAgain = (one) => quote(one, false);

function closeMenu() {
  if (!menu) return;
  menu.drop?.();
  menu.remove();
  menu = null;
}
function openMenu(bubble, part, x, y) {
  closeMenu();
  const text = clean(part || saidIn(bubble));
  if (!text) return;
  menu = el(`<div class="menu assist-msg-menu" role="menu"><button type="button" role="menuitem" data-ui="pick" data-do="reply">${icon("undo")}回复</button><button type="button" role="menuitem" data-ui="copy" data-do="copy">${icon("copy")}复制</button></div>`);
  menu.addEventListener("click", (e) => {
    const what = e.target.closest("[data-do]")?.dataset.do;
    if (!what) return;
    closeMenu();
    if (what === "reply") quote({ mine: bubble.classList.contains("assist-you"), text });
    else copy(part || saidIn(bubble).trim());
  });
  assist.append(menu);
  const box = assist.getBoundingClientRect(), gap = 8;
  menu.style.left = `${Math.max(gap, Math.min(x - box.left, box.width - menu.offsetWidth - gap))}px`;
  const top = y - box.top;
  menu.style.top = `${top + menu.offsetHeight + gap > box.height ? top - menu.offsetHeight : top}px`;
  if (S.pushLayer) menu.drop = S.pushLayer(closeMenu);  // 手机的返回键先收它
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast("复制好了"); } catch { toast("没复制成，再试一次", true); }
}
const bubbleAt = (e) => { const n = e.target.closest?.(BUBBLE); return n && body.contains(n) ? n : null; };
const CONTROL = "a, button, input, textarea, video, summary, [role=button]";  // 气泡里自己能点的

function onComputer() {
  let part = "";  // 按下右键之前选中的字：有的浏览器一按右键就自己选中一个词，那个不算
  body.addEventListener("pointerdown", (e) => {
    if (e.button !== 2 && !e.ctrlKey) return;
    const sel = getSelection(), n = bubbleAt(e);
    part = n && !sel.isCollapsed && n.contains(sel.anchorNode) && n.contains(sel.focusNode) ? clean(sel.toString()) : "";
  }, true);
  body.addEventListener("contextmenu", (e) => {
    const n = bubbleAt(e);
    if (!n || e.target.closest("a, img, input, textarea")) return;
    e.preventDefault();
    if (!part) getSelection().removeAllRanges();
    openMenu(n, part || itemAt(e, n), e.clientX, e.clientY);
  });
  body.addEventListener("dblclick", (e) => {
    const n = bubbleAt(e);
    if (!n || e.target.closest(CONTROL)) return;
    getSelection().removeAllRanges();
    const text = clean(itemAt(e, n) || saidIn(n));
    if (text) quote({ mine: n.classList.contains("assist-you"), text });
  });
}
function onPhone() {
  let timer = 0, from = null, held = false;
  const off = () => clearTimeout(timer);
  body.addEventListener("pointerdown", (e) => {
    off();
    held = false;
    const n = bubbleAt(e);
    if (!n || !e.isPrimary) return;
    from = [e.clientX, e.clientY];
    const item = itemAt(e, n);
    timer = setTimeout(() => {
      held = true;
      window.CwShell?.buzz?.();
      openMenu(n, item, from[0], from[1] + 12);
    }, HOLD_MS);
  });
  body.addEventListener("pointermove", (e) => { if (from && Math.hypot(e.clientX - from[0], e.clientY - from[1]) > SLOP) off(); });
  for (const ev of ["pointerup", "pointercancel"]) body.addEventListener(ev, off);
  body.addEventListener("click", (e) => { if (held) { held = false; e.preventDefault(); e.stopPropagation(); } }, true);  // 长按松手不算点了里面的链接
  body.addEventListener("contextmenu", (e) => { if (bubbleAt(e)) e.preventDefault(); });
}

if (!SCENE) {
  assist.querySelector(".assist-form").before(bar);
  bar.querySelector("button").addEventListener("click", () => { quote(null); input.focus(); });
  (PHONE ? onPhone : onComputer)();
  body.addEventListener("scroll", closeMenu, { passive: true });
  document.addEventListener("pointerdown", (e) => { if (menu && !menu.contains(e.target)) closeMenu(); }, true);
  addEventListener("keydown", (e) => {  // Esc：先收菜单，再取消引用，都没有才轮到别的
    if (e.key !== "Escape" || !(menu || (now && assist.contains(document.activeElement)))) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    if (menu) closeMenu(); else quote(null);
  }, true);
}
