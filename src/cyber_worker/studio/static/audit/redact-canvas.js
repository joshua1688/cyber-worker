// 打过码的截图：在图上拖一下，把漏掉的地方再盖住一块；能一步步撤销。
"use strict";

const RedactCanvas = (() => {
  const LEAST = 4;  // 拖得比这还小（图上的像素）：是点了一下，不算
  // blob：打过码的图；onChange(图, 盖了几块)：每盖一块、撤销一块都给一张新的
  async function mount(box, blob, onChange) {
    const img = await createImageBitmap(blob);
    const canvas = document.createElement("canvas"), g = canvas.getContext("2d");
    canvas.width = img.width;
    canvas.height = img.height;
    canvas.dataset.ui = "input";
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", "打过码的截图，拖一下能再盖住一块");
    box.replaceChildren(canvas);
    const areas = [];
    let from = null, now = null;
    const at = (e) => {
      const r = canvas.getBoundingClientRect();
      const clamp = (v, most) => Math.max(0, Math.min(most, v));
      return [clamp((e.clientX - r.left) * canvas.width / r.width, canvas.width), clamp((e.clientY - r.top) * canvas.height / r.height, canvas.height)];
    };
    const area = () => [Math.min(from[0], now[0]), Math.min(from[1], now[1]), Math.abs(from[0] - now[0]), Math.abs(from[1] - now[1])].map(Math.round);
    const paint = () => {
      g.drawImage(img, 0, 0);
      g.fillStyle = "#6b7078";
      areas.forEach((a) => g.fillRect(...a));
      if (from) g.fillRect(...area());
    };
    const save = () => new Promise((done) => canvas.toBlob((b) => { onChange(b, areas.length); done(); }, "image/png"));
    canvas.addEventListener("pointerdown", (e) => {
      if (e.button) return;
      e.preventDefault();
      canvas.setPointerCapture(e.pointerId);
      from = now = at(e);
    });
    canvas.addEventListener("pointermove", (e) => { if (from) { now = at(e); paint(); } });
    const end = (keep) => {
      if (!from) return;
      const a = area();
      from = null;
      const added = keep && a[2] >= LEAST && a[3] >= LEAST;
      if (added) areas.push(a);
      paint();
      if (added) save();
    };
    canvas.addEventListener("pointerup", (e) => { if (from) now = at(e); end(true); });
    canvas.addEventListener("pointercancel", () => end(false));
    paint();
    return { undo: () => { areas.pop(); paint(); return save(); } };
  }
  return { mount };
})();
