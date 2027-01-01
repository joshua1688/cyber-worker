// 外观：深色 / 浅色 / 跟随系统。和电脑是同一个设置，哪边改了另一边马上跟上
import { shell } from "./shell.js";
import { drawSpeaker } from "./speaker.js";

const LOOKS = [["dark", "moon", "深色"], ["light", "sun", "浅色"], ["system", "contrast", "跟随系统"]];
const root = document.documentElement;
let dimmed = false;
let sending = 0;  // 自己刚选的还在路上：先不听电脑的，免得跳回去

export const lookRow = () => `<div class="ph-set ph-look"><b>外观</b><div role="radiogroup" aria-label="外观">${LOOKS.map(([key, ic, name]) =>
  `<button type="button" role="radio" data-ui="pick" data-look="${key}" aria-checked="${Theme.pref === key}">${icon(ic)}${name}</button>`).join("")}</div></div>`;

function wear(look) {
  if (Theme.pref !== look) Theme.set(look);
  if (shell?.look?.() !== look) shell?.setLook?.(look);  // 壳子也记着：下次打开的第一眼、没连上电脑时用
  for (const one of document.querySelectorAll("[data-look]")) one.setAttribute("aria-checked", String(one.dataset.look === look));
}

export async function pickLook(look) {
  const before = Theme.pref;
  if (look === before) return;
  wear(look);
  sending++;
  try { await Commands.call("setting.set", { key: "theme", value: look }); } catch {
    if (Theme.pref === look) wear(before);
    toast("没改成，看看电脑还连着没有", true);
  } finally { sending--; }
}

export const lookArrived = (look) => { if (look && !sending) wear(look); };
export const syncLook = () => api("GET", "/api/phone/look").then((r) => { lookArrived(r.theme); drawSpeaker(r); }).catch(() => { /* 没连上：先用记着的 */ });

// 看直播时整屏黑底：浅色主题也先换成深色，回到聊天再换回来
export function dim(on) {
  if (on === dimmed) return;
  dimmed = on;
  shell?.dim?.(on);
  Theme.apply();
}

export function setupLook() {
  document.addEventListener("themechange", () => {
    if (dimmed && root.dataset.theme !== "dark") { Theme.paint(true); return; }
    document.querySelector('meta[name="theme-color"]').content = root.dataset.theme === "dark" ? "#000000" : "#f8f6f1";
  });
  syncLook();  // 推送可能早就连上了，等不到那一次
  window.cwLook = () => Theme.apply();  // 跟随系统时手机换了深浅：壳子来叫
}
