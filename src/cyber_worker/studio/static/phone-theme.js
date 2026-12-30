// 手机页（/m、/pair）首帧前定好深浅，避免闪一下：先用上次记着的，连上后和电脑对一次（assistant/phone/look.js）。
// 在 App 里以壳子存的为准：电脑换了地址，网页自己存的就没了
(() => {
  let pref = "dark", dark = true;
  try {
    const kept = window.CwShell?.look?.();
    if (kept) localStorage.setItem("cw.theme", kept);
    pref = localStorage.getItem("cw.theme") || "dark";
    dark = pref === "system" ? window.CwShell?.dark?.() ?? matchMedia("(prefers-color-scheme: dark)").matches : pref !== "light";
  } catch { /* 存不了：用深色 */ }
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.querySelector('meta[name="theme-color"]').content = dark ? "#000000" : "#f8f6f1";
})();
