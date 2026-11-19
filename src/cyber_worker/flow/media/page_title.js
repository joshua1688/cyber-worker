// 读网页标题的脚本（各平台后台网页外壳共用）：只看最外层网页，报 {title, og: og:title, site: og:site_name}，
// 标题再变（单页应用先显示网站名、再换成视频名）也报，由调用方决定用哪一个。
(() => {
  if (window.top !== window || window.__cwTitle) return; window.__cwTitle = true;
  const report = (row) => {  // 各平台外壳的消息通道
    try { if (window.webkit) return window.webkit.messageHandlers.cw.postMessage(row); } catch (e) {}
    try { if (window.chrome && chrome.webview) return chrome.webview.postMessage(row); } catch (e) {}
  };
  const meta = (p) => (document.querySelector(`meta[property="${p}"], meta[name="${p}"]`) || {}).content || "";
  let last = "";
  const tell = () => {
    const row = { title: document.title || "", og: meta("og:title"), site: meta("og:site_name") };
    const key = JSON.stringify(row);
    if (key !== last && (row.title || row.og)) { last = key; report(row); }
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", tell); else tell();
  setInterval(tell, 500);
})();
