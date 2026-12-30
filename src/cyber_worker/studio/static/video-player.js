// 视频播放器：视频页和别的页面（审核页、聊天卡片点了配的视频）共用一个。VideoPlayer.open(视频, 从第几秒)。
// 视频 it：{id, title, dl / cut（下载的 / 剪好的，都没有 = 录像）, src（不在视频库里的直接给地址）}；
// loose = 不在视频库里（不记看到哪）；plain = 在别的页面放，只有播放，不带分享和 ⋯ 菜单。
// 控制条和按键在 video-controls.js、看了多久在 watch-tracker.js（都要先加载）。剧集的下一集、整名这些由视频页接上（host），别的页面用默认的。
"use strict";

const VideoPlayer = (() => {
  const host = { next: () => null, epName: () => "", title: (it) => it.title || "视频", changed() {}, renamed() {} };
  const now = { player: null };  // 正开着的播放器（video.control 用）
  const enc = (id) => id.split("/").map(encodeURIComponent).join("/");
  const kindOf = (it) => (it.cut ? "cut" : it.dl ? "dl" : "rec");
  const argsAttr = (o) => escapeHtml(JSON.stringify(o));  // data-args 里的 JSON
  const videoUrl = (it) => it.src || (it.cut ? `/api/edits/file/${enc(it.id)}` : it.dl ? `/api/videos/file/${enc(it.id)}` : `/api/recordings/video/${enc(it.id)}`);
  const clock = (sec) => clockText(Math.round(sec || 0));

  // 进度条只标高光时刻（破纪录、一次大爆发、连着得分）；以前录的普通得分、输了的标记不显示
  const HIGHLIGHTS = new Set(["best", "big", "streak"]);
  function marksHtml(it) {
    const marks = (it.marks || []).filter((m) => HIGHLIGHTS.has(m.kind));
    if (!it.seconds || !marks.length) return "";
    return `<div class="vid-marks">${marks.map((m) =>
      `<button type="button" class="vid-mark" data-ui="view" style="left:${(100 * m.t / it.seconds).toFixed(2)}%"
         data-seek="${m.t}" title="${escapeHtml(`${clock(m.t)} ${m.text || ""}`)}"></button>`).join("")}</div>`;
  }

  // 看到哪（视频平台的续播）：每个视频一条 {t 看到第几秒, d 总长, at}，存在这个浏览器里；后台也记着一份（it.watch，
  // 别的设备看的也在里面），两份取新的。看了不到 MIN_WATCH 秒不算；看到 DONE_AT 以后算看完（卡片满条，下次从头放）
  const WATCH_KEY = "cw.watch", MIN_WATCH = 10, DONE_AT = 0.95, WATCH_MAX = 500, SAVE_EVERY = 5;
  const watchKey = (it) => `${it.cut ? "c" : it.dl ? "v" : "r"}:${it.id}`;
  function watchedAll() {
    try { return JSON.parse(localStorage.getItem(WATCH_KEY)) || {}; } catch { return {}; }
  }
  // 视频搬进各自的文件夹以前，编号只是文件名：以前看到哪的记录照样认
  const localOf = (it, all = watchedAll()) => all[watchKey(it)] || (it.dl && all[`v:${it.id.split("/").pop()}`]) || null;
  const watchOf = (it) => WatchTracker.newest(localOf(it), it.watch, MIN_WATCH);
  // 这个浏览器以前记的「看到哪」交给后台（页面打开时一次）
  const handOver = (items) => { const all = watchedAll(); WatchTracker.handOver(items.map((it) => ({ kind: kindOf(it), id: it.id, local: localOf(it, all), server: it.watch })), MIN_WATCH); };
  function remember(it, t, d) {
    if (it.loose) return;  // 不在视频库里的（审核那条你自己加的视频）：不记看到哪
    const all = watchedAll(), k = watchKey(it);
    if (!(d > 0) || (t < MIN_WATCH && !it.watch)) delete all[k];
    else all[k] = { t: Math.round(t), d: Math.round(d), done: t >= d * DONE_AT, at: Date.now() };
    const keys = Object.keys(all);
    if (keys.length > WATCH_MAX) keys.sort((a, b) => all[a].at - all[b].at).slice(0, keys.length - WATCH_MAX).forEach((x) => delete all[x]);
    try { localStorage.setItem(WATCH_KEY, JSON.stringify(all)); } catch {}
  }
  const watchedPart = (it) => { const w = watchOf(it); return w ? (w.done ? 1 : Math.min(1, w.t / w.d)) : 0; };

  // ---------------- 过程记录（助手录像右边一栏） ----------------

  // 一件事做到哪一步：你的原话、插的话、每一步想了什么 / 做了什么 / 用了几秒，播到哪一步亮到哪一步，点一步跳过去。
  // 录像开始前（后台搜索、读网页，没有画面）单独一组，没有时间点。调试模式录的还能看每一步发给模型的完整内容。
  const TRACE_W = 340;
  function traceSide(dlg, it, v) {
    const aside = document.createElement("aside");
    aside.className = "tr";
    aside.innerHTML = `<div class="tr-h">过程</div>`;
    const body = dlg.querySelector(".vid-body"), wrap = document.createElement("div");
    wrap.className = "tr-wrap";
    body.before(wrap);
    wrap.append(body, aside);
    dlg.classList.add("traced");
    const fitHeight = () => { aside.style.height = `${body.getBoundingClientRect().height}px`; };
    new ResizeObserver(fitHeight).observe(body);
    let tr = null, open = -1, cur = -2;
    const secs = (x) => (x == null ? "—" : `${Math.round(x)} 秒`);
    const total = (s) => (s.think_s || 0) + (s.act_s || 0);
    const rate = (v) => (v == null ? "<b>—</b>" : `<b>${v}</b> tok/s`);
    const more = (s, i) => `<div class="tr-more">想了 <b>${secs(s.think_s)}</b> · 动手 <b>${secs(s.act_s)}</b>
      <br>读提示 ${rate(s.pre)} · 出字 ${rate(s.dec)}
      ${s.prompts ? `<button type="button" class="tr-link" data-ui="view" data-prompts="${i}">看发给模型的完整内容 ›</button>` : ""}</div>`;
    const row = (s, i) => `<div class="tr-row${s.t == null ? " pre" : ""}${s.ok ? "" : " bad"}${i === open ? " open" : ""}" data-i="${i}" data-ui="view" role="button" tabindex="0">
      <span class="tm">${s.t == null ? "" : clock(s.t)}</span><span class="dd">${escapeHtml(s.did)}</span><span class="sec">${secs(total(s))}</span>
      ${s.think ? `<span class="th">${escapeHtml(s.think)}</span>` : ""}${i === open ? more(s, i) : ""}</div>`;
    // 干活时你说的（插话、闲话）：照助手窗思考链里插话那一行，按录像里的时刻排在步骤中间，下面灰字是回的那句
    const ta = () => ({ 男: "他", 女: "她" })[Growth.load()?.gender] || "它";
    const sayRow = (x, k) => `<div class="tr-row tr-you" data-k="${k}" data-ui="view" role="button" tabindex="0">
      <span class="tm">${x.t == null ? "" : clock(x.t)}</span><span class="dd">${icon("chat")}<span>你：${escapeHtml(x.text)}</span></span><span class="sec"></span>
      ${x.reply ? `<span class="th">${ta()}：${replyHtml(x.reply, x.sticker, "tr-stk")}</span>` : ""}</div>`;
    const list = () => {
      let h = "", before = false, k = 0;
      const talk = tr.talk || [];
      const said = (upTo) => { while (k < talk.length && (talk[k].t == null || (upTo != null && talk[k].t < upTo))) { h += sayRow(talk[k], k); k++; } };
      tr.steps.forEach((s, i) => {
        if (s.t == null && !before && i === 0) { h += `<div class="tr-sep">录像开始前（在后台做的）</div>`; before = true; }
        if (s.t != null && before) { said(null); h += `<div class="tr-sep">录像里</div>`; before = false; }
        if (s.t != null) said(s.t);
        h += row(s, i);
      });
      while (k < talk.length) { h += sayRow(talk[k], k); k++; }
      return h;
    };
    const sum = () => { const t = tr.steps.reduce((a, s) => a + total(s), 0); return `${tr.steps.length} 步 · ${t >= 60 ? `${Math.floor(t / 60)} 分 ` : ""}${Math.round(t % 60)} 秒`; };
    const draw = () => {
      aside.innerHTML = `<div class="tr-h">过程<small>${sum()}</small></div><div class="tr-ask">${escapeHtml(tr.text)}</div>
        <div class="tr-list">${list()}</div>${tr.answer ? `<div class="tr-ans"><b>${tr.status === "failed" ? "没做成" : "回答"}</b>${escapeHtml(tr.answer)}</div>` : ""}`;
      cur = -2;
      mark(true);
    };
    // 播到哪一步：最后一个开始时间不晚于现在的那步亮，自动滚到中间；进度条上那道刻度也亮
    const mark = (scroll) => {
      if (!tr) return;
      const now = v.currentTime;
      const at = tr.steps.reduce((k, s, i) => (s.t != null && s.t <= now + 0.05 ? i : k), -1);
      // 你说的那句在这一步之后、还没到下一步：亮它（键 "k3"），不亮步骤
      const st = at >= 0 ? tr.steps[at].t : -1;
      const sk = (tr.talk || []).reduce((k, x, n) => (x.t != null && x.t <= now + 0.05 && x.t >= st ? n : k), -1);
      const key = sk >= 0 ? `k${sk}` : at;
      if (key === cur) return;
      cur = key;
      aside.querySelectorAll(".tr-row").forEach((r) => r.classList.toggle("on", sk >= 0 ? r.dataset.k === String(sk) : r.dataset.i !== undefined && Number(r.dataset.i) === at));
      dlg.querySelectorAll(".tr-tick").forEach((t) => t.classList.toggle("on", sk < 0 && Number(t.dataset.i) === at));
      const l = aside.querySelector(".tr-list"), on = aside.querySelector(".tr-row.on");
      if (l && on && (scroll || !l.matches(":hover"))) l.scrollTo({ top: on.offsetTop - l.offsetTop - l.clientHeight / 2 + on.offsetHeight / 2, behavior: scroll ? "auto" : "smooth" });
    };
    const ticks = () => {
      const dur = v.duration || it.seconds || 0, track = dlg.querySelector(".vid-track");
      track.querySelectorAll(".tr-tick").forEach((t) => t.remove());  // 步骤刻度和你说话的标记
      if (!dur) return;
      tr.steps.forEach((s, i) => {
        if (s.t == null || s.t > dur) return;
        const t = document.createElement("i");
        t.className = "tr-tick";
        t.dataset.i = i;
        t.style.left = `${(100 * s.t / dur).toFixed(2)}%`;
        track.append(t);
      });
      // 你说话的地方（开始打字那一刻）：进度条上一道橙黄竖线 + 上方一个聊天小气泡，鼠标放上去看说了什么，点它跳过去
      (tr.talk || []).forEach((x) => {
        if (x.t == null || x.t > dur) return;
        const line = document.createElement("i");
        line.className = "tr-tick tr-say-line";
        line.style.left = `${(100 * x.t / dur).toFixed(2)}%`;
        track.append(line);
        const b = document.createElement("button");
        b.type = "button";
        b.dataset.ui = "view";
        b.className = "tr-tick tr-say";
        b.title = `你：${x.text}`;
        b.innerHTML = icon("chat");
        b.style.left = `${(100 * x.t / dur).toFixed(2)}%`;
        ["pointerdown", "mousedown"].forEach((ev) => b.addEventListener(ev, (e) => e.stopPropagation()));  // 不当成拖进度条
        b.addEventListener("click", (e) => { e.stopPropagation(); v.currentTime = x.t; v.play(); });
        track.append(b);
      });
      cur = -2; mark(false);
    };
    // 调试模式记下的：这一步发给模型的全文和模型回的原话（一步里问了几次就有几份）
    const textOf = (c) => (Array.isArray(c) ? c.map((p) => (p.type === "text" ? p.text : "[图片]")).join("\n") : String(c ?? ""));
    const showPrompts = async (i) => {
      const s = tr.steps[i];
      aside.innerHTML = `<div class="tr-back"><button type="button" class="icon-btn" data-ui="nav" data-back title="回到过程">‹</button>第 ${i + 1} 步 · ${escapeHtml(s.did)}</div><div class="tr-code">正在读取…</div>`;
      let got;
      try { got = await api("GET", `/api/recordings/prompts/${enc(it.id)}?step=${i}`); } catch (e) { aside.querySelector(".tr-code").textContent = e.message; return; }
      const asks = got.exchanges || [];
      const sent = asks.map((x, k) => `${asks.length > 1 ? `━━ 第 ${k + 1} 次问 ━━\n` : ""}${(x.messages || []).map((m) => `# ${m.role}\n${textOf(m.content)}`).join("\n\n")}`).join("\n\n");
      const said = asks.map((x, k) => `${asks.length > 1 ? `━━ 第 ${k + 1} 次问 ━━\n` : ""}${x.reply || ""}${(x.calls || []).length ? `\n\n${JSON.stringify(x.calls, null, 1)}` : ""}`).join("\n\n");
      const tokens = asks.reduce((a, x) => a + (x.stats?.prompt || 0) + (x.stats?.cached || 0), 0);
      const tab = (k) => {
        aside.querySelectorAll(".tr-tabs button").forEach((b, n) => b.classList.toggle("on", n === k));
        aside.querySelector(".tr-code").textContent = k ? said : sent;
      };
      aside.querySelector(".tr-back").insertAdjacentHTML("afterend", `<div class="tr-tabs"><button type="button" data-ui="nav" class="on">发给模型的</button><button type="button" data-ui="nav">模型回的</button>${tokens ? `<small>${shortCount(tokens)} Token</small>` : ""}</div>`);
      aside.querySelectorAll(".tr-tabs button").forEach((b, n) => b.addEventListener("click", () => tab(n)));
      tab(0);
    };
    aside.addEventListener("click", (e) => {
      if (e.target.closest("[data-back]")) { draw(); return; }
      const p = e.target.closest("[data-prompts]");
      if (p) { showPrompts(Number(p.dataset.prompts)); return; }
      const r = e.target.closest(".tr-row");
      if (!r || e.target.closest(".tr-more")) return;
      if (String(getSelection()).trim()) return;  // 拖着选了字（要复制）：不当成点这一行
      if (r.dataset.k !== undefined) {  // 你说的那句：跳到那一刻
        const x = tr.talk[Number(r.dataset.k)];
        if (x?.t != null) { v.currentTime = x.t; v.play(); }
        return;
      }
      const i = Number(r.dataset.i), s = tr.steps[i];
      open = open === i ? -1 : i;  // 点一下展开这一步的用时，再点收起
      if (s.t != null) { v.currentTime = s.t; v.play(); }
      draw();
    });
    aside.addEventListener("keydown", (e) => {
      const r = e.target.closest?.(".tr-row");
      if (r && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.stopPropagation(); r.click(); }
    });
    ["timeupdate", "seeked"].forEach((t) => v.addEventListener(t, () => mark(false)));
    v.addEventListener("loadedmetadata", () => tr && ticks());
    api("GET", `/api/recordings/trace/${enc(it.id)}`).then((got) => {
      tr = got;
      draw();
      if (v.duration) ticks();
    }).catch(() => { aside.innerHTML = `<div class="tr-h">过程</div><p class="tr-none">读不到这段录像的过程记录。</p>`; });
    fitHeight();
  }

  // at：从第几秒开始放（图片查看器的「从这里开始播放」），不给就接着上次看到的地方
  function openPlayer(it, at) {
    $$("dialog.vid-dialog").forEach((d) => d.open && d.close());
    let nx = host.next(it);
    const dlg = document.createElement("dialog");
    dlg.className = "vid-dialog play";
    // 窗口按视频自己的比例：画面铺满，竖屏视频就是窄高的窗口；拿到真实尺寸再校一次
    const fit = (w, h) => { if (w > 0 && h > 0) dlg.style.setProperty("--ar", (w / h).toFixed(4)); };
    if (it.width > 0 && it.height > 0) fit(it.width, it.height); else fit(16, 9);  // 缺一个就先按 16:9
    // 菜单里的都是命令（和助手说的走同一条）；改名是原地变输入框，存的时候才改
    const one = argsAttr({ id: it.id }), both = argsAttr({ id: it.id, kind: kindOf(it) });
    const domain = it.cut ? "edit" : it.dl ? "video" : "recording";
    dlg.innerHTML = `<div class="vid-head"><b title="${escapeHtml(host.title(it))}">${escapeHtml(host.title(it))}</b><span class="grow"></span>
        ${it.loose || it.plain ? "" : `<button type="button" class="btn primary" data-command="recording.share" data-args="${both}">分享</button>`}
        ${it.loose || it.plain ? "" : `<span class="vid-more-wrap"><button type="button" class="icon-btn" data-ui="toggle" data-act="more" title="更多" aria-haspopup="menu">${icon("more")}</button>
          <div class="menu vid-menu" role="menu" hidden>
            ${it.cut ? `<button type="button" role="menuitem" data-command="edit.review" data-args="${one}">${icon("cut")}<span>核对剪了哪里</span></button>`
      : `${it.shots ? `<button type="button" role="menuitem" data-command="video.shots" data-args="${one}">${icon("image")}<span>看分镜和文字稿</span></button>`
        : `<button type="button" role="menuitem" data-command="video.analyse" data-args="${both}">${icon("scan")}<span>视频分析</span></button>`}
            <button type="button" role="menuitem" data-command="video.autocut" data-args="${both}">${icon("cut")}<span>自动剪辑</span></button>`}
            <button type="button" role="menuitem" data-command="${domain}.reveal" data-args="${one}">${icon("folder")}<span>在文件夹中显示</span></button>
            ${it.dl && !it.cut ? `<button type="button" role="menuitem" data-ui="input" data-act="rename">${icon("pencil")}<span>重命名</span></button>` : ""}
            <button type="button" role="menuitem" data-command="${domain}.delete" data-args="${one}" class="danger">${icon("trash")}<span>删除</span></button>
          </div></span>`}
        <button type="button" class="icon-btn" data-ui="close" data-act="close" title="关闭 (Esc)">${icon("x")}</button></div>
      <div class="vid-body"><div class="vid-stage"><video src="${videoUrl(it)}" autoplay playsinline></video><span class="vid-flash" hidden></span><span class="vid-resume" hidden></span></div>
      ${VideoControls.html({ seconds: it.seconds, marks: it.dl ? "" : marksHtml(it), next: nx ? `<button type="button" class="icon-btn" data-ui="view" data-act="next" title="下一集：${escapeHtml(host.epName(nx))}（Shift + N）">${icon("next-solid")}</button>` : "" })}</div>`;
    document.body.append(dlg);
    hydrateIcons(dlg);
    if (!it.dl && !it.cut && it.trace) traceSide(dlg, it, dlg.querySelector("video"));  // 助手的录像：右边一栏它这次是怎么做的
    const v = dlg.querySelector("video"), menu = dlg.querySelector(".vid-menu:not(.vid-rates)") || document.createElement("div");
    const stageBox = dlg.querySelector(".vid-body"), controls = VideoControls.bind(stageBox, { seconds: () => it.seconds }), { say } = controls;
    // 续播：打开时从上次看到的地方接着放，左下角提示几秒（能点「从头看」）；看完了的从头放
    const resume = dlg.querySelector(".vid-resume");
    let resumeTimer = 0, savedAt = 0;
    const save = () => { if (v.duration) remember(it, v.currentTime, v.duration); savedAt = v.currentTime; };
    const resumeAt = () => {
      if (at != null) { v.currentTime = Math.min(at, v.duration || at); return; }
      const w = it.loose ? null : watchOf(it);
      if (!w || w.done || w.t >= v.duration * DONE_AT) return;
      v.currentTime = w.t;
      resume.innerHTML = `已从 ${clock(w.t)} 继续<button type="button" data-ui="view" data-act="restart">从头看</button>`;
      resume.hidden = false;
      resumeTimer = setTimeout(() => { resume.hidden = true; }, 5000);
    };
    const tracker = WatchTracker.track(v, () => (it.loose ? null : { kind: kindOf(it), id: it.id }), "computer");
    v.addEventListener("loadedmetadata", resumeAt, { once: true });
    v.addEventListener("timeupdate", () => { if (Math.abs(v.currentTime - savedAt) >= SAVE_EVERY) save(); });
    v.addEventListener("pause", save);
    v.addEventListener("ended", save);
    v.addEventListener("loadedmetadata", () => fit(v.videoWidth, v.videoHeight));
    // 下一集：就在这个播放器里换片子（不关窗口，全屏也不退出）；这一集的进度先记下，下一集接着它自己上次看到的地方
    const goNext = () => {
      if (!nx) return;
      save();
      tracker.cut();
      clearTimeout(resumeTimer);
      resume.hidden = true;
      const name = host.epName(nx);
      it = nx; at = undefined; savedAt = 0;
      nx = host.next(it);
      const head = dlg.querySelector(".vid-head b");
      head.textContent = head.title = host.title(it);
      if (it.width > 0 && it.height > 0) fit(it.width, it.height); else fit(16, 9);
      const btn = dlg.querySelector("[data-act=next]");
      if (nx) btn.title = `下一集：${host.epName(nx)}（Shift + N）`; else btn.remove();
      dlg.querySelector(".vid-track").style.setProperty("--p", "0%");
      dlg.querySelector(".vid-time").textContent = `0:00 / ${clock(it.seconds)}`;
      v.addEventListener("loadedmetadata", resumeAt, { once: true });
      v.src = videoUrl(it);
      v.play().catch(() => {});
      say(name);
    };
    // 按键挂在页面上：点过的按钮被藏起来后焦点会掉到页面上，挂在对话框上就收不到了
    const onKey = (e) => {
      if (!dlg.open || e.target.closest?.("input")) return;  // 在改名：键盘是打字用的
      if (e.key === "N" && e.shiftKey && nx && !e.metaKey && !e.ctrlKey && !e.altKey) { e.preventDefault(); goNext(); return; }
      controls.key(e);
    };
    // 空格在按钮上是松开时才按下去：也拦住，免得点过的按钮被空格再按一次
    const onKeyUp = (e) => { if (dlg.open && e.key === " " && !e.target.closest?.("input")) e.preventDefault(); };
    document.addEventListener("keydown", onKey);
    document.addEventListener("keyup", onKeyUp);
    dlg.addEventListener("close", () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("keyup", onKeyUp);
      save();
      tracker.stop();
      clearTimeout(resumeTimer);
      controls.close();
      dlg.remove(); now.player = null;
      host.changed();  // 卡片上的进度条跟着更新
    });
    dlg.addEventListener("click", (e) => {
      if (backdropClick(e, dlg)) return dlg.close();
      const cmd = e.target.closest("[data-command]");
      if (cmd) {  // 命令由页面上的 Commands 做；要点两次的（删除）第一次点了菜单留着
        if (!cmd.dataset.confirm || cmd.dataset.armed) menu.hidden = true;
        return;
      }
      const act = e.target.closest("[data-act]")?.dataset.act;
      if (act !== "more" && clickedOutside(e, ".vid-menu")) menu.hidden = true;
      if (act === "more") menu.hidden = !menu.hidden;
      if (act === "restart") { v.currentTime = 0; v.play(); resume.hidden = true; clearTimeout(resumeTimer); }
      if (act === "close") dlg.close();
      if (act === "next") goNext();
      if (act === "rename") { menu.hidden = true; renameIn(dlg, it, v); }
    });
    // 助手管着这个播放器用的（video.control，videos-commands.js）
    now.player = { ...controls, v, dlg, rates: VideoControls.RATES, goNext, hasNext: () => !!nx,
      restart: () => { v.currentTime = 0; v.play(); resume.hidden = true; } };
    dlg.showModal();
    stageBox.tabIndex = -1;  // 打开时焦点放在画面上，不落到第一个按钮（⋯）上
    stageBox.focus({ preventScroll: true });
  }

  // 改名：标题原地变成输入框，回车或点别处保存，Esc 取消；文件夹、文件一起改，看到哪的记录、正在放的位置都接上
  function renameIn(dlg, it, v) {
    const b = dlg.querySelector(".vid-head b");
    if (!b || dlg.querySelector(".vid-rename")) return;
    const box = document.createElement("input");
    box.className = "vid-rename";
    box.value = it.title;
    box.maxLength = 200;
    b.replaceWith(box);
    box.focus();
    box.select();
    let done = false;
    const finish = async (save) => {
      if (done) return;
      done = true;
      const title = box.value.trim();
      if (save && title && title !== it.title) {
        let r = null;
        try { r = await api("PATCH", `/api/videos/${enc(it.id)}`, { title }); } catch (e) { toast(e.message, true); }
        if (r) {
          const all = watchedAll(), old = watchKey(it);
          const at = v.currentTime, playing = !v.paused;
          Object.assign(it, { id: r.id, title: r.title });
          if (all[old]) { all[watchKey(it)] = all[old]; delete all[old]; try { localStorage.setItem(WATCH_KEY, JSON.stringify(all)); } catch {} }
          v.src = videoUrl(it);  // 文件挪了地方：接着从刚才的位置放
          v.addEventListener("loadedmetadata", () => { v.currentTime = at; if (playing) v.play(); }, { once: true });
          host.renamed();
        }
      }
      b.textContent = it.title;
      b.title = it.title;
      box.replaceWith(b);
    };
    box.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); finish(true); }
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(false); }
    });
    box.addEventListener("blur", () => finish(true));
  }

  return { host, now, enc, kindOf, argsAttr, videoUrl, clock, watchOf, watchedPart, handOver, open: openPlayer };
})();
