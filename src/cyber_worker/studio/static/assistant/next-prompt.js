// 猜你的下一句（后台单独问一次模型，比回答晚一点到）：一条写进输入框（灰字），几条给选项；你说了别的就收掉
import { clearSuggest, showSuggest, start } from "./composer.js";
import { active, el, esc, S, SCENE } from "./core.js";
import { body, input } from "./dom.js";
let block = null;
export function clearNext() {
  block?.remove();
  block = null;
  clearSuggest();
}
export function showNext(offer) {
  if (SCENE || !offer) return;
  clearNext();
  if (offer.suggest) {
    if (!input.value) showSuggest(offer.suggest);
    return;
  }
  if (!offer.options?.length) return;
  const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  // 不是它在问你：没有「其他」，不选直接说话就行
  block = el(`<div class="assist-result ask-opts next-opts"><p>接下来</p><div class="ao-opts">${offer.options.map((o, i) =>
    `<button type="button" class="ao-opt" data-ui="pick" data-next="${i}"><b>${i + 1}</b><span>${esc(o)}</span>${icon("chevron")}</button>`).join("")}</div></div>`);
  block.addEventListener("click", (e) => {
    const b = e.target.closest("[data-next]");
    if (b) start(offer.options[Number(b.dataset.next)]);  // 说出去时一起收掉
  });
  body.append(block);
  if (keep) body.scrollTop = body.scrollHeight;
}
// 回答还在打字：等它打完再出；这期间你又说话了就不出
const CALM_MS = 400, WAIT_MAX = 120000;
export function nextArrived(offer) {
  const spoke = S.spokeAt, until = Date.now() + WAIT_MAX;
  let calm = 0;
  const tick = setInterval(() => {
    if (S.spokeAt !== spoke || Date.now() > until) return clearInterval(tick);
    const busy = active(S.run?.data) || (S.typeChars || 0) > 0 || (S.typeGap || 0) > 0;
    calm = busy ? 0 : calm + 200;
    if (calm < CALM_MS) return;
    clearInterval(tick);
    showNext(offer);
  }, 200);
}
