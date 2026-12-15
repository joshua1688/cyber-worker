// 选时间：时、分两列，滚到正中那一行就是选中的，点一行会滚到正中（css/time-picker.css）。
// 只出 HTML 和接滚动；值写回哪里由页面的 onPick 决定。
const TimePicker = {
  ROW: 34,  // 一行 32 高 + 2 间隔，和 CSS 一致
  html(value) {
    const [h, m] = value.split(":");
    const mins = Array.from({ length: 12 }, (_, i) => String(i * 5).padStart(2, "0"));
    if (!mins.includes(m)) mins.push(m), mins.sort();  // 原来定的不是 5 的倍数（助手建的）：也列出来
    const hours = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, "0"));
    const col = (part, vals, on) => `<div class="tp-col" data-part="${part}">${vals.map((v) =>
      `<button type="button" class="tp-c ${v === on ? "on" : ""}" data-ui="pick" data-v="${v}">${v}</button>`).join("")}</div>`;
    return `<div class="tp-hd"><b>时</b><b>分</b></div><div class="tp-cols">${col("h", hours, h)}${col("m", mins, m)}</div>`;
  },
  // 弹出后调用：选中的滚到正中；滚停了取正中那一行，点一行滚过去
  bind(pop, onPick) {
    pop.querySelectorAll(".tp-col").forEach((col) => {
      const rows = [...col.children];
      const centre = (b, smooth) => col.scrollTo({ top: b.offsetTop - (col.clientHeight - b.offsetHeight) / 2, behavior: smooth ? "smooth" : "instant" });
      const on = col.querySelector(".on");
      if (on) centre(on, false);
      let timer = 0;
      col.addEventListener("scroll", () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          const mid = col.scrollTop + col.clientHeight / 2;
          const near = rows.reduce((a, b) => (Math.abs(b.offsetTop + b.offsetHeight / 2 - mid) < Math.abs(a.offsetTop + a.offsetHeight / 2 - mid) ? b : a));
          if (near.classList.contains("on")) return;
          rows.forEach((r) => r.classList.toggle("on", r === near));
          onPick(col.dataset.part, near.dataset.v);
        }, 120);
      });
      col.addEventListener("click", (e) => {
        const b = e.target.closest(".tp-c");
        if (b) centre(b, true);
      });
    });
  },
};
