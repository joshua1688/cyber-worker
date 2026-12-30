// 放在 <body> 最前面：页面第一次画出来时就有。
// 换页、刷新：先把上一页助手窗的样子摆出来（只是样子，点不动、不挂事件），真的画好了再换上（assistant/resume.js）
(() => {
  const FRESH_MS = 10000, GIVE_UP_MS = 4000;  // 隔久了的样子不要（可能在别处清空过）；一直没画好也不能一直挡着
  const drop = () => document.querySelectorAll(".assist-look").forEach((n) => n.remove());
  const show = () => {
    const kept = JSON.parse(sessionStorage.getItem("cw.assist.look") || "null");
    sessionStorage.removeItem("cw.assist.look");
    if (!kept || Date.now() - kept.at > FRESH_MS || kept.size[0] !== innerWidth || kept.size[1] !== innerHeight) return;
    for (const { html, top, gutter } of kept.wins) {
      const t = document.createElement("template");
      t.innerHTML = html;
      const win = t.content.firstChild;
      win.inert = true;
      win.setAttribute("aria-hidden", "true");
      document.body.append(win);
      const list = win.querySelector(".assist-body"), first = list?.firstElementChild;
      if (!first || top == null) continue;
      list.style.overflow = "hidden";
      // 样子不能滚、没有滚动条：照样空出它占的宽度，不然字换行不一样，换上真的窗口时整片上下跳
      if (gutter) list.style.paddingRight = `${parseFloat(getComputedStyle(list).paddingRight) + gutter}px`;
      const off = top - (first.getBoundingClientRect().top - list.getBoundingClientRect().top);
      for (const n of list.children) { n.style.position = "relative"; n.style.top = `${off}px`; }
    }
    setTimeout(drop, GIVE_UP_MS);
  };
  window.dropAssistLook = drop;
  if (new URLSearchParams(location.search).has("cover")) return;  // 盖满屏幕的直播窗口：不摆
  try { show(); } catch { drop(); }
})();
