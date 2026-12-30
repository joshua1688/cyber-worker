// 我来操作：直播窗标题栏的按钮，接管时画面上盖一层提示
import { active, PHONE, S } from "./core.js";
import { live } from "./dom.js";
// 接管（take over）：直播窗标题栏「✋ 我来操作」；接管着的时候它变成橙色「你在操作」，画面上盖一层「窗口在你的屏幕上」
export const takeBtn = live.querySelector("[data-take]"), held = live.querySelector(".live-held");
export function syncTake(d) {
  const on = !!d?.taken, can = !!d && active(d) && !!d.live;
  takeBtn.hidden = !(can || on);
  takeBtn.classList.toggle("taken", on);
  takeCmd(on);
  takeBtn.querySelector("span").textContent = on ? "你在操作" : "我来操作";
  takeBtn.title = on ? "点一下交还给助手" : "助手停下来，它正在用的窗口挪到你的屏幕上，你自己操作";
  held.hidden = !on;
  if (on) held.style.top = `${live.querySelector(".live-screen").offsetTop}px`;
}
// 按钮上的命令（data-command）跟着状态换：我来操作 = live.take，你在操作 = live.give_back；带上正看着的帮手
const takeCmd = (on) => {
  takeBtn.dataset.command = on ? "live.give_back" : "live.take";
  takeBtn.dataset.args = JSON.stringify({ worker: S.run?.data?.worker || "" });
};
export const takeOver = () => Commands.run("live.take", { worker: S.run?.data?.worker || "" })
  .then(() => { if (PHONE) toast("窗口在电脑屏幕上了，去电脑上弄；弄完点右上角「直播」交还"); }).catch((e) => toast(e.message, true));
