// 在网页里找视频地址的脚本：各平台的后台网页引擎（macOS WKWebView、Windows WebView2 …）都把它放进每一层网页。
// 找到一个地址就交给 report({url, how, page})：外壳负责把它按行输出成 JSON。
// how：net 网络请求（地址像视频，或服务器回的类型是视频）；tag <video> 的地址；og og:video；
//      page 写在网页里、还没加载的（播放器设置、标签属性、子页面播放器地址的参数，编码过的解开）。
// 「点一下才播放」的网页不点：翻网页里写着的地址，再叫常见网页播放器自己开播（播放命令，不是点击）。
(() => {
  if (window.__cwSniff) return; window.__cwSniff = true;
  const seen = new Set();
  const MEDIA = /\.(m3u8|mpd|mp4|m4v|webm|mov|flv)$/i;
  const report = (row) => {  // 各平台外壳的消息通道
    try { if (window.webkit) return window.webkit.messageHandlers.cw.postMessage(row); } catch (e) {}
    try { if (window.chrome && chrome.webview) return chrome.webview.postMessage(row); } catch (e) {}
  };
  const send = (url, how) => {
    if (!url || seen.has(url) || /^(blob|data):/.test(url)) return;
    seen.add(url);
    report({ url: String(url), how, page: location.href });
  };
  const isMedia = (url) => { try { return MEDIA.test(new URL(url, location.href).pathname); } catch (e) { return false; } };
  try { performance.setResourceTimingBufferSize(10000); } catch (e) {}

  // 地址没有扩展名的（/api/play?id=1）：看服务器回的类型
  const TYPE = /^(video\/|audio\/mp4)|mpegurl|dash\+xml/i;
  const byType = (url, type) => { if (type && TYPE.test(type)) send(new URL(url, location.href).href, "net"); };
  try {
    const f = window.fetch;
    window.fetch = function (...a) {
      return f.apply(this, a).then((r) => { try { byType(r.url, r.headers.get("content-type")); } catch (e) {} return r; });
    };
    const o = XMLHttpRequest.prototype.open;
    XMLHttpRequest.prototype.open = function (m, u, ...rest) {
      this.addEventListener("readystatechange", () => {
        if (this.readyState === 2) { try { byType(this.responseURL || u, this.getResponseHeader("content-type")); } catch (e) {} }
      });
      return o.call(this, m, u, ...rest);
    };
  } catch (e) {}

  // 写在网页里、还没加载的视频地址：播放器设置、标签属性、子页面播放器地址的参数（编码过、base64 包过的也解开）
  const IN_TEXT = /((?:https?:)?\/\/[^\s"'<>\\]+?|[\w\-.\/]+?)\.(?:m3u8|mpd|mp4|m4v|webm|mov|flv)(?:\?[^\s"'<>\\]*)?(?=[\s"'<>\\),;}\]]|$)/gi;
  const unescape = (t) => t.replace(/\\\//g, "/").replace(/\\u002[fF]/g, "/").replace(/&amp;/g, "&");
  const fromText = (t) => {
    if (!t || t.length > 4e6) return;
    for (const m of unescape(t).matchAll(IN_TEXT)) {
      try { const u = new URL(m[0], location.href); if (/^https?:$/.test(u.protocol) && isMedia(u.href)) send(u.href, "page"); } catch (e) {}
    }
  };
  const B64 = /^[A-Za-z0-9+\/_-]{16,}={0,2}$/;
  const fromValue = (v) => {
    if (!v) return;
    let d = v;
    for (let i = 0; i < 3; i++) { try { const n = decodeURIComponent(d); if (n === d) break; d = n; } catch (e) { break; } }
    fromText(d);
    if (B64.test(v)) { try { fromText(atob(v.replace(/-/g, "+").replace(/_/g, "/"))); } catch (e) {} }
  };
  const fromUrl = (url) => {
    try { const u = new URL(url, location.href); u.searchParams.forEach((v) => fromValue(v)); fromValue(u.hash.slice(1)); } catch (e) {}
  };
  const deep = () => {
    fromUrl(location.href);
    document.querySelectorAll("script:not([src])").forEach((s) => fromText(s.textContent));
    document.querySelectorAll("*").forEach((el) => {
      for (const at of el.attributes) {
        if (at.name === "src" || at.name === "href" || at.name === "data" || at.name.startsWith("data-") || at.name.startsWith("on")) {
          fromValue(at.value);
          if (/^(https?:)?\/\//.test(at.value) || at.value.startsWith("/")) fromUrl(at.value);
        }
      }
    });
  };

  // 网页播放器自己开播（叫播放器的播放命令，不是点击）：开播以后视频地址就会出现在加载记录里
  const PLAYER = /player|dplayer|artplayer|plyr|jwplayer|videojs|ckplayer|xgplayer|aliplayer|tcplayer|hls|flv/i;
  const kick = () => {
    document.querySelectorAll("video").forEach((v) => { try { v.muted = true; if (v.paused) v.play().catch(() => {}); } catch (e) {} });
    try { if (window.jwplayer) window.jwplayer().play(); } catch (e) {}
    try { if (window.videojs && videojs.getPlayers) Object.values(videojs.getPlayers()).forEach((p) => p && p.muted(true) && p.play()); } catch (e) {}
    for (const k of Object.keys(window)) {
      let o;
      try { o = window[k]; } catch (e) { continue; }
      if (!o || typeof o !== "object" || typeof o.play !== "function" || o === window) continue;
      const name = (o.constructor && o.constructor.name) || "";
      if (!(PLAYER.test(name) || PLAYER.test(k) || o.video instanceof HTMLVideoElement)) continue;
      try { if (o.video instanceof HTMLVideoElement) o.video.muted = true; const r = o.play(); if (r && r.catch) r.catch(() => {}); } catch (e) {}
    }
  };

  let rounds = 0;
  const scan = () => {
    try {
      for (const e of performance.getEntriesByType("resource")) {
        if (isMedia(e.name) || e.initiatorType === "video" || e.initiatorType === "audio") send(e.name, "net");
      }
    } catch (e) {}
    document.querySelectorAll("video, source").forEach((v) => send(v.currentSrc || v.src, "tag"));
    const og = document.querySelector('meta[property="og:video:secure_url"], meta[property="og:video:url"], meta[property="og:video"]');
    if (og && og.content) send(new URL(og.content, location.href).href, "og");
    if (rounds++ % 3 === 0 && rounds < 12) { try { deep(); } catch (e) {} try { kick(); } catch (e) {} }  // 翻网页、叫播放器：开头几次就够
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", scan); else scan();
  setInterval(scan, 700);
})();
