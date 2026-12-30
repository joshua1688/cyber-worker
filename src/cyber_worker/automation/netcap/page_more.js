// 带签名的接口要后面几页：在后台网页里把页面一直滚到底，让网页自己（带着它自己算的签名）去要下一页；
// 请求经抓包代理记下来。只滚动，不点、不改页面。报 {scrolled, height, idle}，滚不动了报 {done}。
(() => {
  if (window.top !== window || window.__cwMore) return; window.__cwMore = true;
  const report = (row) => {  // 各平台外壳的消息通道
    try { if (window.webkit) return window.webkit.messageHandlers.cw.postMessage(row); } catch (e) {}
    try { if (window.chrome && chrome.webview) return chrome.webview.postMessage(row); } catch (e) {}
  };
  const IDLE = 6, GAP = 1200;
  let last = 0, idle = 0, n = 0;
  const tick = () => {
    const h = document.documentElement.scrollHeight;
    window.scrollTo(0, h);
    n += 1;
    if (h === last) idle += 1; else { idle = 0; last = h; }
    report({ scrolled: n, height: h, idle });
    if (idle < IDLE) setTimeout(tick, GAP); else report({ done: true });
  };
  setTimeout(tick, 1500);
})();
