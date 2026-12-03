// 数字加减框（number stepper，shadcn Number Field / Ant Design InputNumber 的样子）：页面上所有 input[type=number]
// 自动套成「− 数字 ＋」一体的框，后来重画出来的也一样（MutationObserver）。
// 输入框本身不换（type、data-*、value 照旧），只在外面套一层、两头加按钮：各页原来的读写和 change 监听都不用改。
// 点按钮改一下发 input；按住连着加减；松手发一次 change（按住连加时不每一下都保存）。键盘 ↑ ↓ 是输入框自带的。
(() => {
  const HOLD_MS = 400;  // 按住多久开始连着加减
  const REPEAT_MS = 60;  // 连着加减时每下隔多久
  const WIDEST = 6;  // 数字最多按几位宽
  const MINUS = '<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 6h7" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';
  const PLUS = '<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 6h7M6 2.5v7" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';

  const bound = (v, fallback) => (v === "" || !Number.isFinite(+v) ? fallback : +v);

  function button(dir) {
    const b = document.createElement("button");
    b.type = "button";
    b.tabIndex = -1;  // Tab 只停在数字上
    b.dataset.ui = "input";
    b.dataset.step = String(dir);
    b.setAttribute("aria-label", dir < 0 ? "减" : "加");
    b.innerHTML = dir < 0 ? MINUS : PLUS;
    return b;
  }

  // 到最小 / 最大值时那一边变灰；框按数字的位数放宽（最大值有几位就留几位）
  function sync(box) {
    const input = box.querySelector("input");
    const [dec, inc] = box.querySelectorAll(":scope > button");
    if (!input || !dec || !inc) return;
    const v = bound(input.value, NaN);
    dec.disabled = input.disabled || v <= bound(input.min, -Infinity);
    inc.disabled = input.disabled || v >= bound(input.max, Infinity);
    const digits = Math.min(WIDEST, Math.max(2, input.max.length, input.value.length));
    input.style.width = `${digits + 1}ch`;
  }

  function wrap(input) {
    if (input.parentElement?.classList.contains("stepper")) return;
    const box = document.createElement("span");
    box.className = "stepper" + (input.classList.contains("ctl-input") ? " in-text" : "");
    input.before(box);
    box.append(button(-1), input, button(1));
    input.classList.add("stepper-in");
    sync(box);
  }

  function scan(root) {
    if (root.nodeType !== 1) return;
    if (root.matches('input[type="number"]')) wrap(root);
    root.querySelectorAll?.('input[type="number"]').forEach(wrap);
  }

  function bump(input, dir) {
    try {
      if (dir > 0) input.stepUp(); else input.stepDown();
    } catch { return false; }  // 值不是数字时浏览器不让加减
    input.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  }

  let held = null;  // 正按着的：{ input, timer, changed }
  function release() {
    if (!held) return;
    clearTimeout(held.timer);
    if (held.changed) held.input.dispatchEvent(new Event("change", { bubbles: true }));
    held = null;
  }

  document.addEventListener("pointerdown", (e) => {
    const b = e.target.closest?.(".stepper > button");
    if (!b || b.disabled || e.button !== 0) return;
    e.preventDefault();  // 不抢输入框的焦点
    const box = b.parentElement, input = box.querySelector("input"), dir = +b.dataset.step;
    release();
    held = { input, timer: 0, changed: bump(input, dir) };
    sync(box);
    const again = () => {
      if (!held || b.disabled) return;
      held.changed = bump(input, dir) || held.changed;
      sync(box);
      held.timer = setTimeout(again, REPEAT_MS);
    };
    held.timer = setTimeout(again, HOLD_MS);
  });
  addEventListener("pointerup", release);
  addEventListener("pointercancel", release);
  addEventListener("blur", release);

  // 打字、键盘 ↑ ↓、代码里改了值以后：按钮可不可点跟着变
  document.addEventListener("input", (e) => { const box = e.target.closest?.(".stepper"); if (box) sync(box); });
  document.addEventListener("change", (e) => { const box = e.target.closest?.(".stepper"); if (box) sync(box); });
  document.addEventListener("pointerover", (e) => { const box = e.target.closest?.(".stepper"); if (box) sync(box); });

  new MutationObserver((records) => {
    for (const r of records) r.addedNodes.forEach(scan);
  }).observe(document.documentElement, { childList: true, subtree: true });
  scan(document.documentElement);
})();
