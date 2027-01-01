// 「正在重置」那一页的进度：后台收到了 → 后台停了 → 桌面应用说清完了（routes/desktop.py 的 /reset，desktop.swift 的 tellPage）
// 前两段走得快慢是估的，走到头一定是真做完了
"use strict";

(() => {
  const EVERY = 400, GIVE_UP = 60000;  // 毫秒：多久问一次；一直没消息就不等了
  const bar = document.querySelector(".reset-bar"), began = Date.now();
  const say = (title, text) => { document.querySelector("h1").textContent = title; document.querySelector("main p").textContent = text; };
  const to = (pct, sec) => { bar.firstElementChild.style.cssText = `width: ${pct}%; transition-duration: ${sec}s`; };
  let stopped = false;

  const ask = () => fetch("/api/desktop/reset", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  async function look() {
    const state = (await ask())?.state;
    if (state === "done") {
      to(100, 0.3);
      return setTimeout(() => say("重置好了", "到刚打开的「赛博打工人」窗口里，从头开始"), 300);  // 等进度条走到头
    }
    if (state === "none") { bar.hidden = true; return say("没重置成", "数据都还在。到「赛博打工人」窗口里看看原因，再试一次"); }
    if (!state && !stopped) { stopped = true; to(90, 5); }
    if (Date.now() - began > GIVE_UP) {
      bar.hidden = true;
      return say("等了很久没有消息", "看一下「赛博打工人」窗口：停在开权限那一页，就是重置好了");
    }
    setTimeout(look, EVERY);
  }
  bar.getBoundingClientRect();  // 先按 0 排好版，不然没有走的过程，直接跳过去
  to(45, 5);
  look();
})();
