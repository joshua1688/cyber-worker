// 手机上的配对页：二维码里的地址带着一次性口令（# 后面，不发给服务器），拿它换这台手机自己的钥匙（HttpOnly cookie）。
// 安卓手机：先试着打开 App（口令交给它），没装就到下载这一屏；苹果手机没有 App，直接在浏览器里连。
// 没带口令、口令用不了：说清楚去哪里再扫一个。
const box = document.getElementById("pair");
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const code = new URLSearchParams(location.hash.slice(1)).get("c") || "";
const done = new URLSearchParams(location.hash.slice(1)).get("done");  // App 已经配好了：只显示「连上了」
const invite = `${location.origin}/pair${location.hash}`;
const noApp = new URLSearchParams(location.search).has("get");  // 打开 App 没成，浏览器回到这里
const DOWNLOAD = "https://github.com/joshua1688/cyber-worker/releases/latest/download/cyber-worker.apk";  // 安装包：总是最新一次发布里的
history.replaceState(null, "", location.pathname);  // 口令不留在地址栏和历史记录里

const STEPS = ["电脑上打开赛博打工人", "助手窗口右上角 ⋯ › 连手机，会出现二维码", "用手机相机扫一下"];
function welcome(note) {
  box.innerHTML = `<div class="pr-mid"><img class="pr-logo" src="/static/app-icon.png" alt=""><h1>赛博打工人</h1><p>${esc(note || "用手机找助手聊天，它在电脑上干活")}</p></div>
    <ol class="pr-steps">${STEPS.map((s, i) => `<li><i>${i + 1}</i>${esc(s)}</li>`).join("")}</ol>
    <small>手机和电脑要连同一个 Wi-Fi</small>`;
}
async function linked(computer) {
  const p = await fetch("/api/persona").then((r) => r.json()).catch(() => null);
  const me = p?.persona || p || {};
  const face = String(me.portrait || "🤖");
  box.innerHTML = `<div class="pr-mid"><div class="pr-ok"><svg viewBox="0 0 24 24"><path d="M5 12.500l4.500 4.500L19 7.500"/></svg></div><h1>连上了</h1><p>${esc(computer)}</p>
    <div class="pr-hi"><span>${face.startsWith("data:") ? `<img src="${esc(face)}" alt="">` : esc(face)}</span>${esc(me.name || "助手")}：来了来了，以后在手机上找我</div></div>
    <a class="pr-go" href="/m">开始聊天</a><small>下次打开会自己连上，不用再扫</small>`;
}
async function pair() {
  if (!code) return welcome();
  let got = null;
  try { got = await fetch("/pair", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }) }); } catch { /* 下面按连不上说 */ }
  if (!got) return welcome("没连上电脑，看看是不是同一个 Wi-Fi，再扫一次");
  if (!got.ok) return welcome("这个二维码过期了，在电脑上换一个再扫");
  return linked((await got.json()).computer);
}
// 装了就打开 App，没装浏览器自己转到后面那个地址（Android intent 链接的 browser_fallback_url）
const appLink = () => `intent://pair?u=${encodeURIComponent(invite)}#Intent;scheme=cyberworker;package=com.cyberworker.phone;S.browser_fallback_url=${encodeURIComponent(invite.replace("/pair#", "/pair?get=1#"))};end`;
function getApp() {
  box.innerHTML = `<div class="pr-mid"><img class="pr-logo" src="/static/app-icon.png" alt=""><h1>赛博打工人</h1><p>${DOWNLOAD ? "装上 App，打开后再扫一次电脑上的码" : "App 还在做，先用浏览器也能聊"}</p></div>
    ${DOWNLOAD ? `<a class="pr-go" href="${esc(DOWNLOAD)}">下载 App</a>` : ""}
    <button class="pr-go${DOWNLOAD ? " alt" : ""}" type="button" data-ui="nav">先用浏览器聊</button>`;
  box.querySelector("button").addEventListener("click", pair);
}
if (done) linked(done);
else if (!code || !/Android/.test(navigator.userAgent)) pair();
else if (noApp) getApp();
else {
  getApp();
  location.href = appLink();
}
