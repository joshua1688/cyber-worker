// 手机 App 的壳子（安卓）给网页的几件事；在手机浏览器里打开时没有壳子，各处自己退一步
export const shell = window.CwShell || null;
export const computer = () => shell?.computer?.() || "电脑";
export const computerShort = () => (/mac/i.test(computer()) ? "Mac" : "电脑");

// 一层层盖上来的页面：返回键、左上角的 ‹ 都关最上面那层
const layers = [];
export function pushLayer(close) {
  const one = { close };
  layers.push(one);
  return () => {  // 自己关的：从栈里拿掉
    const i = layers.indexOf(one);
    if (i >= 0) layers.splice(i, 1);
  };
}
window.cwBack = () => {  // 壳子的返回键：true = 网页处理了
  const top = layers.pop();
  top?.close();
  return !!top;
};
Events.lost = () => shell?.lost?.();  // 推送断了：壳子去看电脑还在不在、换没换地址

// 存到手机：壳子自己下（证书是自签的，系统下载器不认），进度回到这里；浏览器里用普通下载
const saving = new Map();
let n = 0;
window.cwSaved = (id, pct, error) => {
  const s = saving.get(id);
  if (!s) return;
  if (error || pct >= 100) saving.delete(id);
  s(error ? -1 : pct, error);
};
export function stopSaving(id) {
  saving.delete(id);
  shell?.stopSaving?.(id);
}
export function saveToPhone(url, name, onStep) {
  if (shell?.save) {
    const id = `s${++n}`;
    saving.set(id, onStep);
    shell.save(id, url, name);
    return id;
  }
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
}
