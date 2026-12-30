// 每一页第一次进来时，助手在右下角说一句这一页管什么。点「详细看看」才一步步指着讲（各页的 page.tour）
import { el, esc, PHONE, S, SCENE } from "./core.js";
import { teaching } from "./onboard.js";

const TIPS = {
  "/persona": ["persona", "设定助手的性格和说话方式，查看它记住的内容。"],
  "/apps": ["apps", "管理各个应用的工作流，录制一次就能重复执行。"],
  "/review": ["review", "助手拟好的回复在这里等你确认，确认后才会发送。"],
  "/schedule": ["schedule", "管理定时任务：执行时间、下次运行和上次结果。"],
  "/videos": ["videos", "管理下载的视频、助手的录像和剪辑成品。发链接给助手，就能下载。"],
  "/audit": ["audit2", "查看每件任务的步骤和截图，定位没做成的原因。"],
  "/": ["editor", "录制操作、调整步骤，先空跑确认再执行。"],
};
const WAIT = 4000;  // 先让它打完招呼（招式、音效、一句话），再说这一页管什么
const busy = () => teaching() || S.open || S.full || document.querySelector("dialog[open], .tour-pop, .pn-up, .pn-dialog, .greet-bubble");

function show([key, text]) {
  const tip = el(`<div class="page-tip" role="status">${esc(text)}<div><button type="button" class="btn primary sm" data-ui="close" data-ok>知道了</button><button type="button" class="btn sm" data-ui="tour" data-more>详细看看</button></div></div>`);
  document.body.append(tip);
  tip.addEventListener("click", (e) => {
    const more = e.target.closest("[data-more]");
    if (!more && !e.target.closest("[data-ok]")) return;
    tip.remove();
    try { localStorage.setItem(`cw.tour.${key}`, "1"); } catch { /* 记不住：下次再说一遍 */ }
    dispatchEvent(new Event("cw:tour-end"));
    if (more) Commands.run("page.tour");
  });
}
export function tipOnPage() {
  const tip = TIPS[location.pathname];
  if (PHONE || SCENE || !tip || Tour.seen(`cw.tour.${tip[0]}`)) return;
  const wait = () => {
    if (Tour.seen(`cw.tour.${tip[0]}`)) return;  // 等的时候自己点开看过了
    if (busy()) setTimeout(wait, 1000); else show(tip);
  };
  setTimeout(wait, WAIT);
}
