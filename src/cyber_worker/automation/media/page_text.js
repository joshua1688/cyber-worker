// 读网页正文的脚本（各平台后台网页外壳共用）：只读，不点、不填、不滚。
// 等网页的字不再变（单页应用、要脚本才显示的正文），报一次 {url, title, text, html}：正文优先取 <article> / <main>，不够长就取整页。
// html：写着价格的网页才带，用来认出清单里每样东西自己的链接。
(() => {
  if (window.top !== window || window.__cwText) return; window.__cwText = true;
  const report = (row) => {  // 各平台外壳的消息通道
    try { if (window.webkit) return window.webkit.messageHandlers.cw.postMessage(row); } catch (e) {}
    try { if (window.chrome && chrome.webview) return chrome.webview.postMessage(row); } catch (e) {}
  };
  const STEADY = 3, TICK = 500, MIN = 200, HTML_MAX = 3e6;  // 连着这么多次字数不变算加载完
  let last = -1, same = 0, sent = false;
  const read = () => {
    const main = document.querySelector("article, main, [role=main]");
    const text = (main && main.innerText.trim().length >= MIN ? main : document.body)?.innerText || "";
    return text.trim();
  };
  const tick = () => {
    if (sent) return;
    const text = read();
    same = text.length === last ? same + 1 : 0;
    last = text.length;
    if (same >= STEADY && text.length) {
      sent = true;
      const html = /[¥￥]\s*\d|\d\s*元/.test(text) ? document.body.outerHTML : "";
      report({ url: location.href, title: document.title || "", text, html: html.length <= HTML_MAX ? html : "" });
    }
  };
  setInterval(tick, TICK);
})();
