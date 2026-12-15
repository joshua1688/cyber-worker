// 助手窗标题栏：状态（上班中 / 摸鱼中 / 思考中… / 正在输入…）和 ⋯ 菜单
import { active, doing, esc, face, me, S } from "./core.js";
import { assist, assistHead, body, closeBtn, input, moreBtn, moreMenu } from "./dom.js";
function showMenu(on) {
  moreMenu.hidden = !on;
  moreBtn.classList.toggle("on", on);
  moreBtn.setAttribute("aria-expanded", String(on));
}
moreBtn.addEventListener("click", () => showMenu(moreMenu.hidden));
moreMenu.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b && b.getAttribute("aria-disabled") !== "true") showMenu(false); });
document.addEventListener("click", (e) => { if (!moreMenu.hidden && clickedOutside(e, ".assist-menu, [data-more]")) showMenu(false); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !moreMenu.hidden) { e.stopPropagation(); showMenu(false); } }, true);
// 窗口顶上是角色：形象、名字、境界、在不在干活，卡面跟着境界升级
export function renderHead(m, running) {
  assistHead.className = m ? `assist-head is-me me-l${m.level}` : "assist-head";
  assist.classList.toggle("has-me", !!m);
  const html = m
    ? `<span class="assist-me">${face(m)}</span><div class="assist-who"><span class="assist-name"><b>${esc(m.name)}</b><span class="assist-realm">${esc(m.realm)}</span></span>${typingNow() ? `<small class="typing">${QUIPS.assistant.statusTyping || "正在输入…"}</small>` : thinkingNow() ? `<small class="typing">${QUIPS.assistant.statusThink || "思考中…"}</small>` : `<small class="${running ? "busy" : ""}"><i></i>${running ? QUIPS.assistant.statusBusy : QUIPS.assistant.statusIdle}</small>`}</div>`
    : `<span class="assist-spark" aria-hidden="true">✦</span>助手`;
  if (html !== S.headHtml || !assistHead.contains(closeBtn)) {  // 没变就不重画：重画会打断头像正在做的小动作
    S.headHtml = html;
    assistHead.innerHTML = html;
    assistHead.append(moreBtn, closeBtn);
  }
  if (m && !S.hinted) {
    S.hinted = true;
    const own = `让${m.name}干点什么…`;
    if (S.suggest) input.dataset.placeholder = own; else input.placeholder = own;
    input.setAttribute("aria-label", own);
    const line = body.querySelector("[data-empty-line]");
    if (line) line.textContent = QUIPS.assistant.idle;
  }
}
// 头部状态行：「正在输入…」只在真往外打字（typeChars）和连着发的几条气泡之间（typeGap，像真人：偶尔停一下再出现，typeRest）；
// 收到你的话、还在想怎么回（还没确定要干活，思考链那一行写「思考中」）就是「思考中…」；
// 确定要干活（规划中、操作中）是「上班中」，具体在做什么聊天里那一行写着；什么都没在做才是「摸鱼中」
const typingNow = () => !!me() && ((S.typeChars || 0) > 0 || (!S.typeRest && (S.typeGap || 0) > 0));
const thinkingNow = () => S.run?.data?.status === "running" && !doing(S.run.data);  // 在等你回答（waiting）不算在想
export const refreshHead = () => renderHead(me(), !!S.run && active(S.run.data));
setInterval(() => {
  if (!S.open || S.typeRest || S.typeChars || !typingNow() || Math.random() > .12) return;
  S.typeRest = true;
  refreshHead();
  setTimeout(() => { S.typeRest = false; refreshHead(); }, 1000 + Math.random() * 1500);
}, 1200);
// 窗口开着、什么都没说：一分钟后吐槽一句
setInterval(() => {
  const line = body.querySelector("[data-empty-line]");
  if (S.open && line && me() && !input.value && Date.now() - S.openedAt > 60000) line.textContent = QUIPS.assistant.nudge;
}, 5000);
