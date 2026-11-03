// 助手窗（固定右下角，和 Agent 对话）+ 直播窗（默认并排在它左边，只在页面内拖动，只用来看）。
// 现在还没接模型和虚拟屏：发一句话只跑一段界面示例，并明说没有真的操作电脑。
(() => {
  const GAP = 12;
  const SNAP = 80;  // 拖回原位附近多少像素就贴回去
  const ASSIST_W = 384;
  const MIN_LIVE_W = 300;
  const FPS = 30;

  // 示例任务：步骤 + 画面上的位置（画面坐标 0–1）
  const SAMPLE = [
    { name: "打开百度", think: "先在浏览器里打开百度", at: [0.3, 0.147], label: "打开 baidu.com", sound: "key" },
    { name: "点搜索框", think: "搜索框在页面中间，先点它", at: [0.34, 0.47], box: [0.2026, 0.436, 0.515, 0.068], label: "点击搜索框", sound: "click" },
    { name: "在搜索框输入", think: "把要搜的字打进去", at: [0.47, 0.47], label: "输入「今天的天气」", sound: "type" },
    { name: "点击「百度一下」", think: "搜索按钮在输入框右边", at: [0.638, 0.47], box: [0.558, 0.436, 0.16, 0.068], label: "点击「百度一下」", sound: "click" },
    { name: "看结果", think: "结果出来了", at: [0.45, 0.68], label: "读到结果", sound: null },
  ];
  const STEP_MS = 1600;

  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstChild; };
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  const fab = el(`<button class="assist-fab" type="button" aria-label="打开助手"></button>`);
  const assist = el(`<section class="dock-win assist-win" aria-label="助手" hidden>
    <header class="assist-head"><span class="assist-spark" aria-hidden="true">✦</span>助手<button class="icon-btn" type="button" data-close title="收起" aria-label="收起助手">${icon("x")}</button></header>
    <div class="assist-body" aria-live="polite"><div class="assist-empty">说一句话，让它帮你做事<button class="assist-example" type="button" data-example>比如：打开浏览器搜索今天的天气</button></div></div>
    <footer class="assist-foot"><form class="assist-form"><input placeholder="让它做点什么…" aria-label="让它做点什么" autocomplete="off"><button class="btn primary sm" type="submit">发送</button></form></footer>
  </section>`);
  const live = el(`<section class="dock-win live-win idle" aria-label="直播" hidden>
    <header class="live-head"><span class="live-dot"></span>直播<span class="tools">
      <button class="icon-btn" type="button" data-size title="缩小" aria-label="缩小直播">${icon("minimize")}</button>
      <button class="icon-btn" type="button" data-min title="收起" aria-label="收起直播">${icon("minus")}</button></span></header>
    <canvas class="live-screen"></canvas>
  </section>`);
  const chip = el(`<button class="live-chip" type="button" hidden aria-label="打开直播"><span class="live-dot"></span>直播</button>`);
  const snap = el(`<div class="live-snap" hidden></div>`);
  const body = assist.querySelector(".assist-body");
  const input = assist.querySelector("input");
  const canvas = live.querySelector("canvas");
  const head = live.querySelector(".live-head");

  const S = { open: false, liveOpen: false, run: null, moved: null, ripples: [] };

  // ---------- 位置 ----------
  // 直播窗默认大，在页面居中；可以缩小成和助手窗并排、一样高
  const TOP = 52;  // 顶栏高度
  const room = () => innerWidth - ASSIST_W - 16 - GAP - 16;
  function liveSize() {
    if (room() < MIN_LIVE_W) { const w = Math.min(ASSIST_W, innerWidth - 32); return { w, h: Math.round(w * 0.68) }; }
    if (S.small) return { w: Math.min(600, room()), h: assist.getBoundingClientRect().height || Math.min(410, innerHeight - 92) };
    return { w: Math.min(1000, innerWidth - 32), h: Math.min(680, innerHeight - 84) };
  }
  function homeOf(w, h) {
    if (room() < MIN_LIVE_W) return { left: Math.max(8, innerWidth - 16 - w), top: 60 };  // 窄屏放不下并排，放到上面
    if (S.small) return { left: innerWidth - 16 - ASSIST_W - GAP - w, top: innerHeight - 16 - h };
    return { left: (innerWidth - w) / 2, top: 64 };  // 默认：大，在页面居中
  }
  function placeLive() {
    const { w, h } = liveSize();
    live.style.setProperty("--live-w", `${w}px`);
    live.style.setProperty("--live-h", `${h}px`);
    const p = S.moved || homeOf(w, h);
    live.style.left = `${Math.round(Math.max(0, Math.min(p.left, innerWidth - w)))}px`;
    live.style.top = `${Math.round(Math.max(TOP, Math.min(p.top, innerHeight - h)))}px`;
    fitCanvas();
  }
  function fitCanvas() {
    const r = canvas.getBoundingClientRect();
    const k = devicePixelRatio || 1;
    const w = Math.round(r.width * k), h = Math.round(r.height * k);
    if (w && h && (canvas.width !== w || canvas.height !== h)) { canvas.width = w; canvas.height = h; }
    drawLive();
  }

  // 拖标题栏，只在页面里动；拖回原位附近出现虚线，松手贴回去
  head.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button") || e.button !== 0) return;
    const r = live.getBoundingClientRect();
    const dx = e.clientX - r.left, dy = e.clientY - r.top;
    const home = homeOf(r.width, r.height);
    head.setPointerCapture(e.pointerId);
    head.classList.add("dragging");
    Object.assign(snap.style, { left: `${home.left}px`, top: `${home.top}px`, width: `${r.width}px`, height: `${r.height}px` });
    let near = false;
    const move = (m) => {
      const left = Math.max(0, Math.min(m.clientX - dx, innerWidth - r.width));
      const top = Math.max(TOP, Math.min(m.clientY - dy, innerHeight - r.height));
      live.style.left = `${left}px`;
      live.style.top = `${top}px`;
      near = Math.abs(left - home.left) < SNAP && Math.abs(top - home.top) < SNAP;
      snap.hidden = !near;
      S.drop = { left, top };
    };
    const up = () => {
      head.removeEventListener("pointermove", move);
      head.removeEventListener("pointerup", up);
      head.removeEventListener("pointercancel", up);
      head.classList.remove("dragging");
      snap.hidden = true;
      if (S.drop) {
        S.moved = near ? null : S.drop;
        S.drop = null;
        placeLive();
      }
    };
    head.addEventListener("pointermove", move);
    head.addEventListener("pointerup", up);
    head.addEventListener("pointercancel", up);
  });

  // ---------- 开合 ----------
  function sync() {
    assist.hidden = !S.open;
    fab.hidden = S.open;
    const running = !!S.run && !S.run.over;
    live.hidden = !S.liveOpen;
    chip.hidden = S.liveOpen || !running;
    fab.innerHTML = running ? `<span class="assist-spin sm"></span>第 ${S.run.at + 1} 步 · ${S.run.sec} 秒` : `<span class="assist-spark" aria-hidden="true">✦</span>助手`;
    fab.setAttribute("aria-label", running ? "打开助手，看进度" : "打开助手");
    chip.style.right = S.open ? "" : `${innerWidth - fab.getBoundingClientRect().left + GAP}px`;  // 紧挨着按钮，按钮宽度会变
    live.classList.toggle("idle", !running);
    if (S.liveOpen) { placeLive(); wake(); }
  }
  fab.addEventListener("click", () => { S.open = true; sync(); input.focus(); });
  assist.querySelector("[data-close]").addEventListener("click", () => { S.open = false; sync(); fab.focus(); });
  live.querySelector("[data-min]").addEventListener("click", () => { S.liveOpen = false; S.liveClosedByUser = true; sync(); });
  chip.addEventListener("click", () => { S.liveOpen = true; S.liveClosedByUser = false; sync(); });
  live.querySelector("[data-size]").addEventListener("click", (e) => {
    S.small = !S.small;
    S.moved = null;  // 换大小后回到这个大小的默认位置
    const b = e.currentTarget;
    b.innerHTML = icon(S.small ? "maximize" : "minimize");
    b.title = S.small ? "放大" : "缩小";
    b.setAttribute("aria-label", S.small ? "放大直播" : "缩小直播");
    placeLive();
  });
  addEventListener("resize", () => { if (S.liveOpen) placeLive(); });

  // ---------- 示例任务 ----------
  // 规划链路（Agent 规划的步骤和每一步的操作）：做的时候展开；做完折叠成一行摘要，点开能回看
  function chainHtml(run) {
    const rows = SAMPLE.map((st, i) => {
      if (run.over && i > run.at) return "";  // 停下了，没做到的不再列
      const state = i < run.at || run.over === "done" ? "done" : i === run.at && !run.over ? "now" : run.over && i === run.at ? "stopped" : "todo";
      // 序号和直播画面上的步骤标记一一对应
      const mark = state === "now" ? `<span class="assist-spin"></span>${i + 1}` : String(i + 1);
      const t = run.times[i] != null ? `<small>${run.times[i].toFixed(1)}s</small>` : "";
      const think = state === "now" ? `<div class="assist-think">${esc(st.think)}</div>` : "";
      return `<div class="assist-node ${state}"><div class="assist-step"><span class="mark">${mark}</span>${esc(st.name)}${t}</div>${think}</div>`;
    }).join("");
    return `<div class="assist-steps">${rows}</div>`;
  }
  function cardHtml(run) {
    if (!run.over) {
      return `<div class="assist-title"><span class="assist-spin sm"></span><span class="assist-shimmer">正在规划……</span><small>${run.sec} 秒</small></div>
        ${chainHtml(run)}
        <div class="assist-acts"><button class="btn sm" type="button" data-stop>停下</button></div>`;
    }
    const n = run.over === "done" ? SAMPLE.length : run.at;
    const line = run.over === "done" ? `做了 ${n} 步，用时 ${run.sec} 秒` : `已停下，做了 ${n} 步，用时 ${run.sec} 秒`;
    const mark = run.over === "done" ? `<span class="tick">✓</span>` : `<span class="stop">■</span>`;
    return `<button class="assist-toggle" type="button" data-toggle aria-expanded="${!!run.open}">${mark}${line}<small>${run.open ? "收起 ⌄" : "展开 ›"}</small></button>
      ${run.open ? chainHtml(run) : ""}`;
  }
  function paint() {
    const run = S.run;
    if (!run) return;
    const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    run.card.innerHTML = cardHtml(run);
    if (keep) body.scrollTop = body.scrollHeight;
    sync();
  }
  function finish(how) {
    const run = S.run;
    if (!run || run.over) return;
    clearTimeout(run.timer);
    clearInterval(run.tick);
    run.over = how;
    paint();
    const note = how === "done"
      ? "这是界面示例，还没接模型，也没有真的操作电脑。"
      : "已停下。这是界面示例，没有真的操作电脑。";
    body.append(el(`<div class="assist-result ${how === "done" ? "" : "stopped"}">${esc(note)}</div>`));
    body.scrollTop = body.scrollHeight;
    sync();
  }
  function play(sound, label) {
    if (!S.liveOpen || !sound || document.hidden) return;  // 音效只在直播窗开着时响
    fetch("/api/assistant/sound", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: sound, label, text: sound === "type" ? "a" : "" }),
    }).catch(() => { /* 听不到声音不影响看 */ });
  }
  function step(run) {
    if (S.run !== run || run.over) return;
    const s = SAMPLE[run.at];
    const [x, y] = s.at;
    run.cursor = { x, y };
    if (s.sound === "click") S.ripples.push({ x, y, t: performance.now() });
    run.label = s.label;
    play(s.sound, s.label);
    paint();
    wake();
    run.timer = setTimeout(() => {
      if (S.run !== run || run.over) return;
      run.times[run.at] = STEP_MS / 1000;
      if (run.at + 1 >= SAMPLE.length) { finish("done"); return; }
      run.at += 1;
      step(run);
    }, STEP_MS);
  }
  function start(text) {
    if (S.run && !S.run.over) finish("stopped");
    body.querySelector(".assist-empty")?.remove();
    body.append(el(`<div class="assist-you">${esc(text)}</div>`));
    const card = el(`<div class="assist-card"></div>`);
    body.append(card);
    card.addEventListener("click", (e) => {  // 每张卡片管自己的展开，回看旧任务也行
      if (!e.target.closest("[data-toggle]")) return;
      run.open = !run.open;
      card.innerHTML = cardHtml(run);
    });
    const run = { card, at: 0, sec: 0, times: [], cursor: { x: 0.08, y: 0.08 }, label: "", over: null, began: Date.now() };
    S.run = run;
    S.ripples = [];
    run.tick = setInterval(() => { run.sec = Math.round((Date.now() - run.began) / 1000); paint(); }, 1000);
    // 太窄放不下，就只留「直播」小按钮，不盖住助手窗
    if (!S.liveClosedByUser && room() >= MIN_LIVE_W) S.liveOpen = true;  // 开始干活时直播窗自动出来；你关过就不再自己弹
    step(run);
  }
  assist.querySelector("form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    start(text);
  });
  body.addEventListener("click", (e) => {
    if (e.target.closest("[data-stop]")) finish("stopped");
    if (e.target.closest("[data-example]")) start("打开浏览器搜索今天的天气");  // 点例子就直接发
  });
  // 急停按钮两边都算：示例也立刻停
  document.getElementById("btn-panic")?.addEventListener("click", () => finish("stopped"));

  // ---------- 直播画面（示例画面；步骤标记、流动连线的样子和编辑器画布一致） ----------
  // 所有尺寸按画面宽度算（u = 宽度的 1/600），窗口放大时比例不变
  function drawPage(ctx, W, H, u) {
    const g = ctx.createLinearGradient(0, 0, W, H);
    g.addColorStop(0, "#30465f"); g.addColorStop(0.62, "#8c6a4f"); g.addColorStop(1, "#33424f");
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    const bx = W * 0.07, by = H * 0.09, bw = W * 0.78, bh = H * 0.82;
    ctx.save(); ctx.shadowColor = "rgba(0,0,0,.35)"; ctx.shadowBlur = 18 * u; ctx.shadowOffsetY = 6 * u;
    ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.roundRect(bx, by, bw, bh, 6 * u); ctx.fill(); ctx.restore();
    ctx.fillStyle = "#e8eaed"; ctx.beginPath(); ctx.roundRect(bx, by, bw, bh * 0.14, [6 * u, 6 * u, 0, 0]); ctx.fill();
    ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.roundRect(bx + 7 * u, by + bh * 0.04, bw - 14 * u, bh * 0.06, 8 * u); ctx.fill();
    ctx.fillStyle = "#555"; ctx.font = `${10 * u}px sans-serif`; ctx.textBaseline = "middle"; ctx.textAlign = "left";
    ctx.fillText("baidu.com", bx + 14 * u, by + bh * 0.07);
    ctx.fillStyle = "#3056d3"; ctx.font = `800 ${17 * u}px sans-serif`; ctx.textAlign = "center";
    ctx.fillText("百度", bx + bw / 2, H * 0.34);
    const sx = W * 0.2026, sw = W * 0.515, sh = 20 * u, sy = H * 0.47 - sh / 2;
    ctx.fillStyle = "#fff"; ctx.strokeStyle = "#4e6ef2"; ctx.lineWidth = 1.5 * u; ctx.beginPath(); ctx.roundRect(sx, sy, sw, sh, 6 * u); ctx.stroke();
    ctx.fillStyle = "#4e6ef2"; ctx.beginPath(); ctx.roundRect(sx + sw * 0.69, sy, sw * 0.31, sh, [0, 6 * u, 6 * u, 0]); ctx.fill();
    ctx.fillStyle = "#fff"; ctx.font = `${10 * u}px sans-serif`; ctx.fillText("百度一下", sx + sw * 0.845, H * 0.47);
    const run = S.run;
    if (run && (run.at >= 2 || run.over === "done")) {
      ctx.fillStyle = "#222"; ctx.textAlign = "left";
      ctx.fillText("今天的天气", sx + 6 * u, H * 0.47);
    }
  }
  function drawLive() {
    if (!S.liveOpen) return;
    const ctx = canvas.getContext("2d");
    const W = canvas.width, H = canvas.height;
    if (!W || !H) return;
    const u = W / 600;
    drawPage(ctx, W, H, u);
    const run = S.run;
    if (!run) {
      ctx.fillStyle = "rgba(0,0,0,.62)"; ctx.fillRect(0, 0, W, H);
      ctx.fillStyle = "#fff"; ctx.font = `${14 * u}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText("开始干活后这里显示操作", W / 2, H / 2);
      return;
    }
    const accent = css("--accent"), fg = css("--accent-fg");
    const last = run.over === "done" ? SAMPLE.length - 1 : run.at;
    const pts = SAMPLE.slice(0, last + 1).map((st) => [st.at[0] * W, st.at[1] * H]);
    if (pts.length > 1) {  // 流动虚线，和编辑器画布同一个样子
      ctx.save();
      ctx.lineJoin = "round"; ctx.lineCap = "round";
      ctx.beginPath();
      pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.shadowColor = "rgba(0,0,0,.4)"; ctx.shadowBlur = 3 * u;
      ctx.strokeStyle = accent; ctx.lineWidth = 3.2 * u;
      const dash = [9.5 * u, 7 * u];
      ctx.setLineDash(dash);
      ctx.lineDashOffset = -((performance.now() * 0.03 * u) % (dash[0] + dash[1]));
      ctx.stroke();
      ctx.restore();
    }
    const box = !run.over && SAMPLE[run.at].box;
    if (box) {  // 当前目标的绿框
      ctx.strokeStyle = accent; ctx.lineWidth = 3 * u;
      ctx.beginPath(); ctx.roundRect(box[0] * W - 3 * u, box[1] * H - 3 * u, box[2] * W + 6 * u, box[3] * H + 6 * u, 7 * u); ctx.stroke();
    }
    pts.forEach(([x, y], i) => {
      ctx.fillStyle = accent; ctx.beginPath(); ctx.arc(x, y, 13 * u, 0, 7); ctx.fill();
      ctx.fillStyle = fg; ctx.font = `700 ${14 * u}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(String(i + 1), x, y + 0.5 * u);
    });
    const now = performance.now();
    S.ripples = S.ripples.filter((r) => now - r.t < 700);
    for (const r of S.ripples) {
      const p = (now - r.t) / 700;
      ctx.strokeStyle = accent; ctx.globalAlpha = 1 - p; ctx.lineWidth = 3 * u;
      ctx.beginPath(); ctx.arc(r.x * W, r.y * H, (13 + 16 * p) * u, 0, 7); ctx.stroke(); ctx.globalAlpha = 1;
    }
    if (!run.over) {
      const cx = run.cursor.x * W, cy = run.cursor.y * H;
      ctx.save(); ctx.translate(cx, cy); ctx.scale(1.7 * u, 1.7 * u);
      ctx.fillStyle = "#fff"; ctx.strokeStyle = "#000"; ctx.lineWidth = 0.8;
      ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(0, 16); ctx.lineTo(4, 12.5); ctx.lineTo(7, 19); ctx.lineTo(9.5, 18); ctx.lineTo(6.5, 11.5); ctx.lineTo(11.5, 11.5); ctx.closePath(); ctx.fill(); ctx.stroke();
      ctx.restore();
      if (run.label) {
        ctx.font = `${16 * u}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        const tw = ctx.measureText(run.label).width + 30 * u;
        const lx = Math.min(W - tw / 2 - 8 * u, Math.max(tw / 2 + 8 * u, cx));
        const ly = Math.min(H - 22 * u, cy + 54 * u);
        ctx.fillStyle = "rgba(0,0,0,.74)"; ctx.beginPath(); ctx.roundRect(lx - tw / 2, ly - 18 * u, tw, 36 * u, 18 * u); ctx.fill();
        ctx.fillStyle = "#fff"; ctx.fillText(run.label, lx, ly);
      }
    }
  }
  // 限帧：只在开着、在干活、页面在前台时才动
  let raf = 0, nextAt = 0;
  function frame(t) {
    raf = 0;
    if (!S.liveOpen || document.hidden || !S.run || (S.run.over && !S.ripples.length)) { drawLive(); return; }
    if (t >= nextAt) { nextAt = t + 1000 / FPS - 4; drawLive(); }
    raf = requestAnimationFrame(frame);
  }
  function wake() { if (!raf) raf = requestAnimationFrame(frame); }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) wake(); });

  document.body.append(snap, live, chip, assist, fab);
  sync();
})();
