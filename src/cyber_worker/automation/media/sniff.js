// 在网页里找视频地址的脚本：各平台的后台网页引擎（macOS WKWebView、Windows WebView2 …）都把它放进每一层网页。
// 找到一个地址就交给 report({url, how, page})：外壳负责把它按行输出成 JSON。
// 另外报 report({layout, page})：这一层网页里的播放器（子页面、<video>）按页面上的先后排的地址，
// 好几个视频（一部剧的几集）按网页上的真实顺序排，不按谁先加载出来。
// how：net 网络请求（地址像视频，或服务器回的类型是视频）；tag <video> 的地址；og og:video；
//      page 写在网页里、还没加载的（播放器设置、标签属性、子页面播放器地址的参数，编码过的解开）。
// 「点一下才播放」的网页不点：翻网页里写着的地址，再叫常见网页播放器自己开播（播放命令，不是点击）。
// 接口回来的文字（JSON、脚本）里写着的视频地址也算（how: api）：点了「解析」「获取」以后地址常在接口的回答里。
// 放在助手自己的浏览器里时（window.__cwSniffBrowser）只看不动：不叫播放器开播，免得打扰助手正在做的事。
(() => {
  if (window.__cwSniff) return; window.__cwSniff = true;
  const QUIET = !!window.__cwSniffBrowser;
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
  const TEXTY = /json|javascript|text\//i;
  const BODY_MAX = 2e6;  // 接口回答超过这么长不翻（大文件、页面）
  try {
    const f = window.fetch;
    window.fetch = function (...a) {
      return f.apply(this, a).then((r) => {
        try {
          const type = r.headers.get("content-type") || "";
          byType(r.url, type);
          if (TEXTY.test(type) && Number(r.headers.get("content-length") || 0) < BODY_MAX) {
            r.clone().text().then((t) => fromText(t, "api")).catch(() => {});
          }
        } catch (e) {}
        return r;
      });
    };
    const o = XMLHttpRequest.prototype.open;
    XMLHttpRequest.prototype.open = function (m, u, ...rest) {
      this.addEventListener("readystatechange", () => {
        if (this.readyState === 2) { try { byType(this.responseURL || u, this.getResponseHeader("content-type")); } catch (e) {} }
        if (this.readyState === 4) {
          try {
            if (TEXTY.test(this.getResponseHeader("content-type") || "") && (!this.responseType || this.responseType === "text")
                && this.responseText.length < BODY_MAX) fromText(this.responseText, "api");
          } catch (e) {}
        }
      });
      return o.call(this, m, u, ...rest);
    };
  } catch (e) {}

  // 写在网页里、还没加载的视频地址：播放器设置、标签属性、子页面播放器地址的参数（编码过、base64 包过的也解开）
  const IN_TEXT = /((?:https?:)?\/\/[^\s"'<>\\]+?|[\w\-.\/]+?)\.(?:m3u8|mpd|mp4|m4v|webm|mov|flv)(?:\?[^\s"'<>\\]*)?(?=[\s"'<>\\),;}\]]|$)/gi;
  const unescape = (t) => t.replace(/\\\//g, "/").replace(/\\u002[fF]/g, "/").replace(/&amp;/g, "&");
  const fromText = (t, how = "page") => {
    if (!t || t.length > 4e6) return;
    for (const m of unescape(t).matchAll(IN_TEXT)) {
      try { const u = new URL(m[0], location.href); if (/^https?:$/.test(u.protocol) && isMedia(u.href)) send(u.href, how); } catch (e) {}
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

  // 这一层网页里的播放器按文档顺序：子页面（懒加载的先写在 data-src）、<video>、<source>
  let laid = "";
  const layout = () => {
    const out = [];
    document.querySelectorAll("iframe, frame, video, source").forEach((el) => {
      const s = el.currentSrc || el.src || el.getAttribute("data-src") || "";
      if (!s || /^(blob|data|about|javascript):/.test(s)) return;
      try { out.push(new URL(s, location.href).href); } catch (e) {}
    });
    const key = out.join("\n");
    if (out.length && key !== laid) { laid = key; report({ layout: out, page: location.href }); }
  };

  // 懒加载的子页面（loading="lazy"）滚到附近才打开，后台网页不滚动：改成马上加载，里面的播放器才会出现
  const wake = () => {
    document.querySelectorAll('iframe[loading="lazy" i]').forEach((f) => { f.loading = "eager"; });
  };

  let rounds = 0;
  const scan = () => {
    if (!QUIET) { try { wake(); } catch (e) {} }
    try { layout(); } catch (e) {}
    try {
      for (const e of performance.getEntriesByType("resource")) {
        if (isMedia(e.name) || e.initiatorType === "video" || e.initiatorType === "audio") send(e.name, "net");
      }
    } catch (e) {}
    document.querySelectorAll("video, source").forEach((v) => send(v.currentSrc || v.src, "tag"));
    const og = document.querySelector('meta[property="og:video:secure_url"], meta[property="og:video:url"], meta[property="og:video"]');
    if (og && og.content) send(new URL(og.content, location.href).href, "og");
    if (rounds++ % 3 === 0 && rounds < 12) {  // 翻网页、叫播放器：开头几次就够
      try { deep(); } catch (e) {}
      if (!QUIET) { try { kick(); } catch (e) {} }
    }
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", scan); else scan();
  setInterval(scan, 700);
})();
