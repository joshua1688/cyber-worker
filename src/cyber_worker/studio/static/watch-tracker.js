// 观看数据：播放器真正放了多久（暂停、拖过去的不算），报给后台记到视频旁边（automation/media/watch_stats.py）。
// 电脑和手机的播放器共用。放完一遍再重放算新的一次。
"use strict";

const WatchTracker = (() => {
  const SEND_EVERY = 15;  // 每放这么多秒报一次；暂停、放完、关掉时也报
  const SLACK = 1;        // 两次进度之间最多比实际过去的时间多走几秒：再多就是拖的
  const post = (url, body) => fetch(url, { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body) }).catch(() => { /* 没连上：下次报的是累计数，会补上 */ });

  // what()：正在放哪个 {kind, id}，不在视频库里的给 null。换片子、关掉之前先 cut()
  function track(v, what, device) {
    let s = null, last = null;
    const send = () => {
      const it = what();
      if (!s || !it || !(v.duration > 0) || (s.media === s.sent && v.currentTime === s.at)) return;
      s.sent = s.media;
      s.at = v.currentTime;
      post("/api/watching", { ...it, session: s.id, seconds: s.wall, media_seconds: s.media, position: v.currentTime,
        length: v.duration, at: Date.now(), device });
    };
    const tick = () => {
      const now = performance.now(), t = v.currentTime, was = last;
      last = { now, t };
      const by = was ? t - was.t : 0;
      if (by <= 0 || by > (now - was.now) / 1000 * v.playbackRate + SLACK) return;
      s ||= { id: `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`, wall: 0, media: 0, sent: 0, at: 0 };
      s.media += by;
      s.wall += by / v.playbackRate;
      if (s.media - s.sent >= SEND_EVERY) send();
    };
    const cut = () => { send(); s = last = null; };
    v.addEventListener("playing", () => { last = { now: performance.now(), t: v.currentTime }; });
    v.addEventListener("timeupdate", tick);
    v.addEventListener("pause", () => { tick(); send(); });
    v.addEventListener("ended", () => { tick(); cut(); });
    addEventListener("pagehide", send);
    return { cut, stop() { cut(); removeEventListener("pagehide", send); } };
  }

  // 看到哪：这个浏览器记的和后台记的（别的设备看的）取新的那个；没看到 min 秒 = 没有
  function newest(local, server, min) {
    const w = !server?.at || local?.at >= server.at ? local : server;
    return w && w.t >= min ? w : null;
  }

  // 这个浏览器记着、后台还没有的「看到哪」交过去。rows：[{kind, id, local, server}]
  function handOver(rows, min) {
    const body = rows.filter((r) => r.local?.t >= min && !(r.server?.at >= r.local.at)).slice(0, 500)
      .map((r) => ({ kind: r.kind, id: r.id, position: r.local.t, length: r.local.d || 0, at: Math.round(r.local.at) }));
    if (body.length) post("/api/watching/positions", body);
  }

  return { track, newest, handOver };
})();
