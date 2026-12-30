// 视频控制条：播放、进度、倍速、音量、全屏和按键。播放器（video-player.js）和核对剪辑（assistant/edit-review.js）共用这一份，
// 样子在 css/videos.css 的 .vid-bar。用法：.vid-body 里放 .vid-stage（video + .vid-flash）和 html() 出来的控制条，再 bind()。
"use strict";

const VideoControls = (() => {
  const VOL_STEP = 0.1;
  const WHEEL_STEP = 0.05;  // 滚轮一格调多少音量（桌面播放器常见的 5%）
  const WHEEL_PX = 40;      // 触控板滑这么多像素算一格（它一次只发很小的一点）
  const RATES = [0.5, 0.75, 1, 1.25, 1.5, 2];
  const SKIP = 5;  // ← → 一次跳几秒
  const IDLE_MS = 3000;  // 全屏播放时鼠标多久不动就藏起控制条
  const clock = (sec) => clockText(Math.round(sec || 0));
  function savedVolume() {
    try { return { v: Math.min(1, Math.max(0, Number(localStorage.getItem("cw.videoVolume") ?? 1))), m: localStorage.getItem("cw.videoMuted") === "1" }; }
    catch { return { v: 1, m: false }; }
  }
  function savedRate() {
    try { const r = Number(localStorage.getItem("cw.videoRate")); return RATES.includes(r) ? r : 1; } catch { return 1; }
  }

  // 一次只有一个标签页在放：这边一放，别的标签页的就暂停
  const Playing = new BroadcastChannel("cw.video");
  const live = new Set();
  Playing.onmessage = () => live.forEach((v) => (v.isConnected ? v.pause() : live.delete(v)));

  // next：播放键后面接的按钮；marks：进度条上的标记
  function html({ seconds = 0, next = "", marks = "" } = {}) {
    return `<div class="vid-bar">
        <button type="button" class="icon-btn" data-ui="view" data-act="play" title="播放 / 暂停（空格）">${icon("pause-solid")}</button>
        ${next}
        <div class="vid-track" data-act="track"><i class="vid-fill"></i>${marks}</div>
        <span class="vid-time">0:00 / ${clock(seconds)}</span>
        <span class="vid-rate-wrap"><button type="button" class="vid-rate" data-ui="view" data-act="rate" title="倍速（< >）" aria-haspopup="menu">1×</button>
          <div class="menu vid-menu vid-rates" role="menu" hidden>${RATES.map((r) =>
            `<button type="button" role="menuitemradio" data-ui="view" data-rate="${r}">${r}×</button>`).join("")}</div></span>
        <span class="vid-vol"><button type="button" class="icon-btn" data-ui="view" data-act="mute" title="静音（M），↑ ↓ 或在画面上滚动调音量">${icon("volume-solid")}</button>
          <span class="vid-vpop"><span class="vid-vbox"><b class="vid-vnum">100</b><span class="vid-vtrack" data-act="volume"><i></i><b></b></span></span></span></span>
        <button type="button" class="icon-btn" data-ui="view" data-act="full" title="全屏（F）">${icon("fullscreen")}</button>
      </div>`;
  }

  // body：.vid-body（全屏的就是它）；seconds()：视频还没读到长度时先用的总长
  function bind(body, { seconds = () => 0 } = {}) {
    const $in = (sel) => body.querySelector(sel);
    const area = body.closest("dialog") || body;
    const v = $in("video"), rates = $in(".vid-rates"), bar = $in(".vid-bar"), track = $in(".vid-track");
    const length = () => v.duration || seconds() || 0;
    const toggle = () => { if (v.paused) v.play().catch(() => {}); else v.pause(); };
    // 倍速：选过的记住，下次打开还是这个速度
    const setRate = (r) => {
      v.playbackRate = v.defaultPlaybackRate = r;
      $in(".vid-rate").textContent = `${r}×`;
      rates.querySelectorAll("[data-rate]").forEach((b) => b.classList.toggle("on", Number(b.dataset.rate) === r));
      try { localStorage.setItem("cw.videoRate", String(r)); } catch {}
    };
    setRate(savedRate());
    // 键盘跳转、换倍速：画面中间短暂浮出一句，按到了看得见
    const flash = $in(".vid-flash");
    let flashTimer = 0;
    const say = (text) => {
      flash.textContent = text;
      flash.hidden = false;
      flash.classList.remove("go"); void flash.offsetWidth; flash.classList.add("go");
      clearTimeout(flashTimer);
      flashTimer = setTimeout(() => { flash.hidden = true; }, 700);
    };
    const skip = (sec) => {
      v.currentTime = Math.min(length() || Infinity, Math.max(0, v.currentTime + sec));
      say(`${sec > 0 ? "+" : "−"}${Math.abs(sec)} 秒`);
    };
    const step = (dir) => {
      const r = RATES[Math.min(RATES.length - 1, Math.max(0, RATES.indexOf(v.playbackRate) + dir))] ?? 1;
      setRate(r);
      say(`${r}×`);
    };
    // 音量：喇叭点一下静音；鼠标停在喇叭上往上弹出竖条，拖或点都行；M 静音，↑ ↓ 每次 10%，在画面上滚轮每格 5%
    const vtrack = $in(".vid-vtrack");
    const showVolume = () => {
      const pct = v.muted ? 0 : Math.round(v.volume * 100);
      $in(".vid-vnum").textContent = pct;
      vtrack.style.setProperty("--v", `${pct}%`);
      $in("[data-act=mute]").innerHTML = icon(pct === 0 ? "volume-off-solid" : pct < 50 ? "volume-low-solid" : "volume-solid");
      if (quietNow()) return;  // 免打扰时的静音、临时开声音都不算偏好
      try { localStorage.setItem("cw.videoVolume", String(v.volume)); localStorage.setItem("cw.videoMuted", v.muted ? "1" : "0"); } catch {}
    };
    const setVolume = (x) => { v.volume = Math.min(1, Math.max(0, Math.round(x * 100) / 100)); v.muted = v.volume === 0; };
    const vol = savedVolume();
    v.volume = vol.v; v.muted = vol.m;
    quietVideo(v, () => savedVolume().m);
    showVolume();
    v.addEventListener("volumechange", showVolume);
    // 按住拖：音量条、进度条
    const drag = (el, to) => {
      el.addEventListener("pointerdown", (e) => {
        if (e.button || e.target.closest("[data-seek]")) return;
        el.setPointerCapture(e.pointerId);
        to(e, el.getBoundingClientRect());
      });
      el.addEventListener("pointermove", (e) => { if (el.hasPointerCapture(e.pointerId)) to(e, el.getBoundingClientRect()); });
    };
    drag(vtrack, (e, r) => setVolume((r.bottom - e.clientY) / r.height));
    drag(track, (e, r) => { v.currentTime = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * length(); });
    const nudge = (dir, by = VOL_STEP) => {
      if (v.muted && dir > 0) { v.muted = false; if (!v.volume) v.volume = by; } else setVolume(v.volume + dir * by);
      say(v.muted || !v.volume ? "静音" : `音量 ${Math.round(v.volume * 100)}%`);
    };
    // 鼠标在画面上或音量条上滚：往上大、往下小（桌面播放器的做法；对话框后面的页面不用滚）。
    // 鼠标滚一格算一格；触控板一次只发一点点，攒够 WHEEL_PX 才算一格，不会一滑到底
    let wheelAcc = 0;
    const onWheel = (e) => {
      e.preventDefault();
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY;
      if (!dy) return;
      if (Math.abs(dy) >= 50) { wheelAcc = 0; nudge(dy < 0 ? 1 : -1, WHEEL_STEP); return; }
      if (Math.sign(dy) !== Math.sign(wheelAcc)) wheelAcc = 0;
      wheelAcc += dy;
      if (Math.abs(wheelAcc) < WHEEL_PX) return;
      nudge(wheelAcc < 0 ? 1 : -1, WHEEL_STEP);
      wheelAcc = 0;
    };
    v.addEventListener("wheel", onWheel, { passive: false });
    $in(".vid-vol").addEventListener("wheel", onWheel, { passive: false });
    const toggleMute = () => {
      if (v.muted || !v.volume) { v.muted = false; if (!v.volume) v.volume = 0.5; } else v.muted = true;
      say(v.muted ? "静音" : `音量 ${Math.round(v.volume * 100)}%`);
    };
    const sync = () => {
      const dur = length();
      track.style.setProperty("--p", `${dur ? (100 * v.currentTime / dur).toFixed(2) : 0}%`);  // 放到哪了：进度和进度条上的标记都看它
      $in(".vid-time").textContent = `${clock(v.currentTime)} / ${clock(dur)}`;
      $in("[data-act=play]").innerHTML = icon(v.paused ? "play-solid" : "pause-solid");
    };
    ["timeupdate", "seeking", "play", "pause", "loadedmetadata"].forEach((t) => v.addEventListener(t, sync));
    v.addEventListener("click", toggle);
    // 全屏：画面 + 控制条铺满屏幕（对话框本身不能全屏）；双击画面、F 键、按钮都行，Esc 退出
    const full = () => (document.fullscreenElement ? document.exitFullscreen() : body.requestFullscreen())?.catch?.(() => {});
    v.addEventListener("dblclick", full);
    // 全屏时控制条盖在画面底部；播放中鼠标 IDLE_MS 不动，控制条和鼠标一起藏起来（同视频平台），动鼠标、点、按键再出来。
    // 暂停、鼠标在控制条上、倍速菜单开着时不藏
    let idleTimer = 0;
    const hideBar = () => {
      if (document.fullscreenElement !== body) return;
      if (v.paused || !rates.hidden || bar.matches(":hover")) { wake(); return; }
      body.classList.add("idle");
    };
    const wake = () => {
      clearTimeout(idleTimer);
      body.classList.remove("idle");
      if (document.fullscreenElement === body) idleTimer = setTimeout(hideBar, IDLE_MS);
    };
    ["mousemove", "pointerdown", "wheel"].forEach((t) => body.addEventListener(t, wake, { passive: true }));
    ["play", "pause"].forEach((t) => v.addEventListener(t, wake));
    area.addEventListener("fullscreenchange", () => {
      $in("[data-act=full]").innerHTML = icon(document.fullscreenElement ? "minimize" : "fullscreen");
      wake();
    });
    // 焦点留在画面上（同视频平台的播放器）：鼠标点按钮不把焦点拿走，按键时就不会冒出按钮、窗口的焦点框
    area.addEventListener("mousedown", (e) => { if (e.target.closest("button") && !e.target.closest("input")) e.preventDefault(); });
    area.addEventListener("click", (e) => {
      const seek = e.target.closest("[data-seek]");
      if (seek) {
        v.currentTime = Math.max(0, Number(seek.dataset.seek) - 2);
        v.play().catch(() => {});
        return;
      }
      const act = e.target.closest("[data-act]")?.dataset.act;
      if (act !== "rate" && clickedOutside(e, ".vid-rates")) rates.hidden = true;
      if (act === "rate") rates.hidden = !rates.hidden;
      const pick = e.target.closest("[data-rate]");
      if (pick) { setRate(Number(pick.dataset.rate)); rates.hidden = true; return; }
      if (act === "play") toggle();
      if (act === "mute") toggleMute();
      if (act === "full") full();
    });
    // 按键（谁监听由用它的窗口定）
    const key = (e) => {
      wake();
      if (e.key === " ") { e.preventDefault(); toggle(); }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "f" || e.key === "F") { e.preventDefault(); full(); }
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); skip(e.key === "ArrowLeft" ? -SKIP : SKIP); }
      if (e.key === "<" || e.key === ">") { e.preventDefault(); step(e.key === "<" ? -1 : 1); }
      if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); nudge(e.key === "ArrowUp" ? 1 : -1); }
      if (e.key === "m" || e.key === "M") { e.preventDefault(); toggleMute(); }
    };
    live.add(v);
    v.addEventListener("play", () => Playing.postMessage("play"));
    const close = () => {
      live.delete(v);
      clearTimeout(idleTimer);
      if (document.fullscreenElement === body) document.exitFullscreen().catch(() => {});
    };
    sync();
    return { setRate, setVolume, skip, nudge, toggleMute, full, say, key, close };
  }

  return { RATES, html, bind };
})();
