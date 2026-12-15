// 录像、直播的场景页：你在输入框里打字，照助手打字的样子来：字一个一个匀速出来（和助手一样每个字 TYPE_MS），
// 标签「输入  …」逐字变长、位置不动（助手的标签挂在不动的鼠标光标旁边；这里挂在开始打字时输入框里光标的位置），
// 回车只有一声，不显示。位置照助手打字的规则：光标右下方（往右 20、第二行），出不了画面。声音由后台按 you 操作合成，节奏一样。
import { el } from "./core.js";
import { TYPED_MS, typedText } from "./effects.js";

export const TYPE_MS = 150, TYPE_MAX_MS = 3000;  // 两个字之间、一次进来的一段最多打多久（和后台 YOU_TYPE_GAP / YOU_TYPE_MAX 一样：照人打字的速度，字多才打快点）
let tag = null, hide = 0, anchor = null;  // anchor：这一串字的标签挂在哪，打完淡出前不动
const typing = { box: null, target: "", timer: 0, changed: null, gap: TYPE_MS, done: null };

// 输入框里字的末尾在屏幕上的位置
function caret(box) {
  const r = box.getBoundingClientRect(), cs = getComputedStyle(box);
  const ctx = document.createElement("canvas").getContext("2d");
  ctx.font = cs.font;
  const x = r.left + parseFloat(cs.paddingLeft || "0") + ctx.measureText(box.value).width - box.scrollLeft;
  return { x: Math.min(x, r.right - parseFloat(cs.paddingRight || "0")), y: r.top + r.height / 2 };
}
function show(text, ms) {
  if (!tag) { tag = el(`<div class="you-key" aria-hidden="true"></div>`); document.body.append(tag); }
  tag.textContent = text;
  tag.classList.add("on");
  const half = tag.offsetWidth / 2, gap = 6;
  tag.style.left = `${Math.min(Math.max(anchor.x + 20 + half, half + gap), innerWidth - half - gap)}px`;
  tag.style.top = `${Math.min(anchor.y + 14 + 30, innerHeight - 19)}px`;
  clearTimeout(hide);
  hide = setTimeout(() => { tag.classList.remove("on"); anchor = null; }, ms);
}
function label(box) {
  if (!box.value) { tag?.classList.remove("on"); anchor = null; return; }
  anchor ||= caret(box);
  show(typedText(box.value), TYPED_MS);
}
function step() {
  const { box, target } = typing;
  if (!box || box.value === target) {
    typing.timer = 0;
    const done = typing.done;
    typing.done = null;
    done?.();
    return;
  }
  box.value = target.slice(0, box.value.length + 1);
  typing.changed?.();
  label(box);
  typing.timer = setTimeout(step, typing.gap);
}
// 输入框里的字该变成 target：接着往后打的一个字一个字匀速出来；删了、改了的直接换（标签跟着变）
export function youTyped(box, target, changed) {
  Object.assign(typing, { box, target, changed });
  if (target.startsWith(box.value) && target.length > box.value.length) {
    typing.gap = Math.min(TYPE_MS, TYPE_MAX_MS / (target.length - box.value.length));  // 这一段照帮手打一段字的节奏
    if (!typing.timer) step();
    return;
  }
  clearTimeout(typing.timer); typing.timer = 0;
  box.value = target;
  changed?.();
  label(box);
}
// 发出去了：你最后那几个字还没报过来就按了回车（输入法选完字马上回车）：先照打字的节奏把缺的字打出来，
// 再回车（done：清空输入框、冒你的气泡）；标签收起（回车只有一声，由后台合成，不显示）
export function youSent(box, text, done) {
  const finish = () => { tag?.classList.remove("on"); anchor = null; done(); };
  if (text && text !== box.value && text.startsWith(box.value)) {
    Object.assign(typing, { box, target: text, changed: null, done: finish, gap: Math.min(TYPE_MS, TYPE_MAX_MS / (text.length - box.value.length)) });
    if (!typing.timer) step();
    return;
  }
  clearTimeout(typing.timer); typing.timer = 0; typing.done = null;
  finish();
}
