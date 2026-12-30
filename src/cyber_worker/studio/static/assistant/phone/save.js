// 存到手机：按钮跟着这个视频的状态走（没存过 / 正在存 / 存好了就是「打开」/ 没存成）。存没存过以手机里的文件为准，删了就能再存
import { saveToPhone, shell, stopSaving } from "./shell.js";

const jobs = new Map();  // 地址 → {id, pct} 正在存，{failed: true} 没存成；离开播放页再回来还认得
const kept = new Map();  // 地址 → 手机里有没有
const watching = [];  // {node, draw}：节点不在页面上了就不再管
const FOLDER = "相册的「CyberWorker」里";

const where = (f) => [f.name, f.bytes || 0];
function look(files) {  // 一次问完，选集有几十个
  if (!files.length) return;
  try {
    JSON.parse(shell.saved(JSON.stringify(files.map(where)))).forEach((yes, i) => kept.set(files[i].url, yes));
  } catch { /* 老版 App 查不了：只记得这次打开后存过的 */ }
}
export const isKept = (f) => kept.get(f.url) === true;
export const savingPct = (f) => jobs.get(f.url)?.pct ?? null;  // 没在存就是 null

/** files()：这块画面用到的文件 [{url, name, bytes}]；手机里的情况变了就叫 draw。 */
export function followSaves(node, files, draw) {
  watching.push({ node, files, draw });
  if (shell) look(files());
  draw();
}
const redraw = () => {
  for (let i = watching.length - 1; i >= 0; i--) if (!watching[i].node.isConnected) watching.splice(i, 1);
  watching.forEach((w) => w.draw());
};
document.addEventListener("visibilitychange", () => {  // 可能刚在相册里删了
  if (document.hidden || !shell) return;
  watching.forEach((w) => { if (w.node.isConnected) look(w.files()); });
  redraw();
});

function open(f) {
  let ok = true;
  try { ok = shell.openSaved(...where(f)); } catch { toast(`存在${FOLDER}`, "info"); return; }
  if (ok) return;
  look([f]);
  if (isKept(f)) toast("手机上没有能打开它的应用", true);
  else toast("手机里的那份已经删掉了，可以重新存", "info");
  redraw();
}
export function saveFile(f) {
  if (!shell?.save) {
    saveToPhone(f.url, f.name);
    toast("开始下载了，在浏览器的下载里看", "info");
    return;
  }
  const job = { pct: 0 };
  jobs.set(f.url, job);
  job.id = saveToPhone(f.url, f.name, (pct, error) => {
    if (error) {
      jobs.set(f.url, { failed: true });
      toast(error, true);
    } else if (pct >= 100) {
      jobs.delete(f.url);
      kept.set(f.url, true);
      toast(`已存到${FOLDER}`, false, { label: "打开", run: () => open(f) });
    } else job.pct = pct;
    redraw();
  });
  redraw();
}
function stop(f) {
  stopSaving(jobs.get(f.url).id);
  jobs.delete(f.url);
  toast("不存了", "info");
  redraw();
}

/** file()：点的时候、画的时候才问，播放页里会换集。saved()：正在存的这个存好了（菜单里的按钮用它收起菜单）。返回重画这个按钮的函数。 */
export function saveButton(btn, file, saved = null) {
  let going = "";  // 正在存的地址
  const draw = () => {
    const f = file(), job = jobs.get(f.url), busy = !!job && !job.failed;
    if (shell && !kept.has(f.url)) look([f]);
    btn.classList.toggle("going", busy);
    btn.style.setProperty("--p", `${busy ? job.pct : 0}%`);
    btn.innerHTML = busy ? `正在存 ${job.pct}%${icon("x")}`
      : job ? `${icon("refresh")}重试` : isKept(f) ? `${icon("image")}打开` : `${icon("download")}存到手机`;
    btn.setAttribute("aria-label", busy ? `正在存 ${job.pct}%，点一下取消` : job ? "没存成，重试" : isKept(f) ? "打开，已存到手机" : "存到手机");
    const done = going === f.url && !job && isKept(f);
    going = busy ? f.url : "";
    if (done) saved?.();
  };
  btn.addEventListener("click", () => {
    const f = file(), job = jobs.get(f.url);
    if (job && !job.failed) return stop(f);
    if (shell) look([f]);  // 点的这一刻再认一次：刚在相册里删了就重新存
    if (isKept(f)) open(f); else saveFile(f);
  });
  followSaves(btn, () => [file()], draw);
  return draw;
}
