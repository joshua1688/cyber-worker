// 助手窗（固定右下角，和 Agent 对话）+ 直播窗（默认并排在它左边，只在页面内拖动，只用来看）。
// 直播窗放虚拟屏的真实画面。任务在 flow/live.py：先找能复用的流程，有就填上变量回放，没有才新建、边做边录。
(() => {
  const GAP = 12;
  const SNAP = 80;  // 拖回原位附近多少像素就贴回去
  const ASSIST_W = 384;
  const MIN_LIVE_W = 300;
  const FPS = 60;

  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstChild; };
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  // 助手就是用户的角色：名字、形象、境界都跟角色卡走；还没有角色时是普通的「助手」
  const me = () => {
    const p = Growth.load();
    // 跳过了新手测试：还是那个机器人，和测试页左边摆的一样
    if (!p) return { name: "助手", portrait: "🤖", realm: Growth.realm(0).label, level: 0, move: 0 };
    const r = Growth.realm(p.xp);
    return { name: p.name, portrait: p.portrait, realm: r.label, level: r.i, move: Growth.moveOf(p) };
  };
  const face = (m) => (m.portrait?.startsWith("data:") ? `<img src="${esc(m.portrait)}" alt="">` : esc(m.portrait || "🤖"));
  const fabFace = (m) => `<span class="assist-me-sm"><span class="assist-face">${face(m)}</span></span>`;
  const FOLLOW_MS = 2000;
  const active = (d) => d?.status === "running" || d?.status === "waiting";  // waiting：它问了问题，在等你回答
  // 用户设定的说话风格：助手回答时用
  const personaLine = () => {
    const p = Growth.load();
    if (!p) return "";
    const talk = p.talk <= 3 ? "短句为主" : p.talk <= 6 ? "长短都有" : "话比较多";
    const quirks = (p.quirks || []).slice(0, 2).map((q) => `常说「${q}」`);
    return [talk, ...quirks].join("，");
  };
  const pickOne = (list) => list[Math.floor(Math.random() * list.length)];

  const fab = el(`<button class="assist-fab" type="button" aria-label="打开助手"></button>`);
  const assist = el(`<section class="dock-win assist-win" aria-label="助手" hidden>
    <header class="assist-head"><span class="assist-spark" aria-hidden="true">✦</span>助手<button class="icon-btn" type="button" data-close title="收起" aria-label="收起助手">${icon("x")}</button></header>
    <div class="assist-body" aria-live="polite"><div class="assist-empty"><span data-empty-line>说一句话，让它帮你做事</span><button class="assist-example" type="button" data-example>比如：打开计算器算一下 1+1</button></div></div>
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
  const assistHead = assist.querySelector(".assist-head");
  const canvas = live.querySelector("canvas");
  const head = live.querySelector(".live-head");

  const S = { open: false, liveOpen: false, run: null, moved: null, ripples: [], image: null, cursor: null, label: null };

  // ---------- 位置 ----------
  // 直播窗默认大，在页面居中；可以缩小成和助手窗并排、一样高
  const TOP = 52;  // 顶栏高度
  const room = () => innerWidth - ASSIST_W - 16 - GAP - 16;
  // 窗口比例跟着 16:9 的画面走（加上标题栏），上下左右都没有黑边
  const CHROME = 2;  // 窗口上下、左右的边框合计
  const HEAD = 46;
  const fitWidth = (h) => Math.round((h - HEAD - CHROME) * 16 / 9) + CHROME;
  const fitHeight = (w) => Math.round((w - CHROME) * 9 / 16) + HEAD + CHROME;
  function liveSize() {
    if (room() < MIN_LIVE_W) { const w = Math.min(ASSIST_W, innerWidth - 32); return { w, h: fitHeight(w) }; }
    if (S.small) {  // 和助手窗一样高，宽度随高度定；放不下就窄一点
      const h = assist.getBoundingClientRect().height || Math.min(450, innerHeight - 92);
      return { w: Math.min(fitWidth(h), room()), h };
    }
    const h = Math.min(fitHeight(Math.min(1000, innerWidth - 32)), innerHeight - 84);
    return { w: fitWidth(h), h };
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
  const closeBtn = assist.querySelector("[data-close]");
  // 窗口顶上是角色：形象、名字、境界、在不在干活，卡面跟着境界升级
  function renderHead(m, running) {
    assistHead.className = m ? `assist-head is-me me-l${m.level}` : "assist-head";
    assist.classList.toggle("has-me", !!m);
    assistHead.replaceChildren();
    if (m) {
      assistHead.innerHTML = `<span class="assist-me">${face(m)}</span><div class="assist-who"><b>${esc(m.name)}</b><span class="assist-realm">${esc(m.realm)}</span><small class="${running ? "busy" : ""}"><i></i>${running ? QUIPS.assistant.statusBusy : QUIPS.assistant.statusIdle}</small></div>`;
    } else {
      assistHead.innerHTML = `<span class="assist-spark" aria-hidden="true">✦</span>助手`;
    }
    assistHead.append(closeBtn);
    if (m && !S.hinted) {
      S.hinted = true;
      input.placeholder = `让${m.name}干点什么…`;
      input.setAttribute("aria-label", input.placeholder);
      const line = body.querySelector("[data-empty-line]");
      if (line) line.textContent = QUIPS.assistant.idle;
    }
  }
  // 窗口开着、什么都没说：一分钟后吐槽一句
  setInterval(() => {
    const line = body.querySelector("[data-empty-line]");
    if (S.open && line && me() && !input.value && Date.now() - S.openedAt > 60000) line.textContent = QUIPS.assistant.nudge;
  }, 5000);
  function sync() {
    assist.hidden = !S.open;
    fab.hidden = S.open;
    const running = !!S.run && active(S.run.data);
    live.hidden = !S.liveOpen;
    chip.hidden = S.liveOpen || !running || !S.run?.data?.live;
    const m = me();
    renderHead(m, running);
    fab.classList.toggle("is-me", !!m && !running);
    fab.className = fab.className.replace(/\bme-l\d\b/g, "").trim();
    if (m && !running) fab.classList.add(`me-l${m.level}`);
    const inner = running
      ? `${m ? fabFace(m) : `<span class="assist-spin sm"></span>`}${m ? "在干活" : "正在规划"} · ${S.run.data.sec} 秒`
      : m ? `${fabFace(m)}<i class="assist-dot"></i>` : `<span class="assist-spark" aria-hidden="true">✦</span>助手`;
    if (inner !== S.fabInner) { S.fabInner = inner; fab.innerHTML = inner; }  // 重写会打断正在跳的头像
    if (S.open || running) Greet.stop();
    fab.setAttribute("aria-label", running ? `打开${m ? m.name : "助手"}，看进度` : `打开${m ? m.name : "助手"}`);
    chip.style.right = S.open ? "" : `${innerWidth - fab.getBoundingClientRect().left + GAP}px`;  // 紧挨着按钮，按钮宽度会变
    live.classList.toggle("idle", !running);
    if (S.liveOpen) { placeLive(); wake(); }
  }
  Greet.bind(fab, () => me()?.move ?? 0, (from) => enterChat(from));  // 按住放招，单击照常打开
  fab.addEventListener("click", () => enterChat(bubbleSpot()));
  assist.querySelector("[data-close]").addEventListener("click", leaveChat);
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

  // ---------- 任务 ----------
  // 规划链：只列做过的和正在做的，步数事先不知道（网页会变）
  function chainHtml(d) {
    const rows = d.steps.map((st, i) => {
      const nowOn = d.status === "running" && i === d.steps.length - 1;
      const bad = st.failed || (d.status === "failed" && i === d.steps.length - 1);
      const stopped = d.status === "stopped" && i === d.steps.length - 1;
      const state = nowOn ? "now" : bad ? "bad" : stopped ? "stopped" : "done";
      // 一条细灰线串起状态图标。不编号：步数和顺序都是走出来的
      const mark = nowOn ? `<span class="assist-spin sm"></span>` : bad ? "✕" : stopped ? "■" : "✓";
      const t = st.sec != null && !nowOn ? `<small>${st.sec.toFixed(1)}s</small>` : "";
      const think = nowOn || st.failed ? `<div class="assist-think">${esc(st.think)}</div>` : "";
      return `<div class="assist-node ${state}"><div class="assist-step"><span class="mark">${mark}</span>${esc(st.name)}${t}</div>${think}</div>`;
    }).join("");
    return rows ? `<div class="assist-steps">${rows}</div>` : "";
  }
  function cardHtml(run) {
    let d = run.data;
    if (d.status === "waiting") return chainHtml({ ...d, status: "done", steps: d.steps.slice(run.base || 0) });
    if (d.status === "running") {
      d = { ...d, steps: d.steps.slice(run.base || 0) };
      return `<div class="assist-title"><span class="assist-spin sm"></span><span class="assist-shimmer">${me() ? esc(run.line || (run.line = pickOne(QUIPS.assistant.voices[Growth.load()?.type?.slice(0, 2)]?.working || QUIPS.assistant.working))) : "正在规划……"}</span><small>${d.sec} 秒</small></div>
        ${chainHtml(d)}
        <div class="assist-acts"><button class="btn sm" type="button" data-stop>停下</button></div>`;
    }
    const n = d.steps.length;
    if (!n && d.status === "done") return "";  // 只是聊了一句，没做事：不要「做了 0 步」
    const line = { done: `做了 ${n} 步，用时 ${d.sec} 秒`, stopped: `已停下，用时 ${d.sec} 秒`, failed: `没做完，用时 ${d.sec} 秒` }[d.status];
    const mark = { done: `<span class="tick">✓</span>`, stopped: `<span class="stop">■</span>`, failed: `<span class="fail">✕</span>` }[d.status];
    return `<button class="assist-toggle" type="button" data-toggle aria-expanded="${!!run.open}">${mark}${line}<small>${run.open ? "收起 ⌄" : "展开 ›"}</small></button>
      ${run.open ? chainHtml(d) : ""}`;
  }
  function note(text, cls = "") {
    body.querySelector(".assist-empty")?.remove();
    const n = el(`<div class="assist-result ${cls}"></div>`);
    n.textContent = text;
    body.append(n);
    body.scrollTop = body.scrollHeight;
  }
  function sound(event) {
    if (!S.liveOpen || document.hidden) return;  // 音效只在直播窗开着时响
    fetch("/api/assistant/sound", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(event),
    }).catch(() => { /* 听不到声音不影响看 */ });
  }
  const play = (step) => sound(step.action === "scroll" ? { kind: "scroll", dy: 5 } : { kind: step.action === "key" ? "key" : "click", label: step.name.replace(/^按 /, "") });
  // 打字效果，和真实执行时屏幕上的一样（flow/io/effects.py）：每个字一声青轴，鼠标右下方的标签逐字变长
  const TYPED_MS = 1200, TYPED_FADE = 300, TYPED_MAX = 16;
  function typedEffect(steps, before) {
    steps.forEach((step, i) => {
      const had = before?.steps[i]?.typed || "", now = step.typed || "";
      if (now.length <= had.length) return;
      [...now.slice(had.length)].forEach((text, n) => setTimeout(() => sound({ kind: "type", text }), n * 40));  // 一次收到好几个字也一个个响
      S.typed = { text: now, t: S.typed?.step === i ? S.typed.t : performance.now(), last: performance.now(), step: i };
    });
  }
  // 工具一口气按的键（连续走、走到某处）：每多按一下就响一声，和单按一下一样
  function keyEffect(steps, before) {
    steps.forEach((step, i) => {
      const had = before?.steps[i]?.keys?.length || 0, now = step.keys || [];
      now.slice(had).forEach((label, n) => setTimeout(() => sound({ kind: "key", label }), n * 60));
    });
  }
  const typedText = (t) => `输入  ${t.length <= TYPED_MAX ? t : `…${t.slice(1 - TYPED_MAX)}`}`.replaceAll("\n", "⏎");
  const typedAlive = (now) => S.typed && now - S.typed.last < TYPED_MS + TYPED_FADE;
  function closeStream() {
    if (S.ws) { S.ws.onclose = null; S.ws.close(); S.ws = null; }
  }
  // 系统的箭头光标（28×40 点，点击点在图片里的比例）
  const CURSOR = { img: null, w: 28, h: 40, hx: 5 / 28, hy: 5 / 40 };
  fetch("/api/assistant/cursor").then(async (r) => {
    if (!r.ok) return;
    const [hx, hy] = (r.headers.get("X-Hotspot") || "").split(",").map(Number);
    if (hx >= 0 && hy >= 0) { CURSOR.hx = hx; CURSOR.hy = hy; }
    CURSOR.img = await createImageBitmap(await r.blob());
  }).catch(() => { /* 取不到就画一个 */ });
  // 点击效果，和真实执行时屏幕上的一样（flow/io/effects.py 的 _Click、_ring、_dot）：白描边的绿圈向外扩 + 中心一个点
  const CLICK_MS = 500;
  const CLICK_COLOR = "rgb(33,196,94)";
  function drawClick(ctx, x, y, t, s) {
    const e = 1 - (1 - t) ** 3;
    const ring = (color, width, alpha) => {
      ctx.globalAlpha = alpha; ctx.strokeStyle = color; ctx.lineWidth = width;
      ctx.beginPath(); ctx.arc(x, y, (8 + 24 * e) * s, 0, 7); ctx.stroke();
    };
    const dot = (color, r, alpha) => {
      ctx.globalAlpha = alpha; ctx.fillStyle = color;
      ctx.beginPath(); ctx.arc(x, y, r * s, 0, 7); ctx.fill();
    };
    ctx.save();
    ring("#fff", 5 * s, (1 - t) * 0.85);
    ring(CLICK_COLOR, 3 * s, 1 - t);
    const d = Math.max(0, 1 - 2 * t);
    dot("#fff", 6, d * 0.85);
    dot(CLICK_COLOR, 4.5, d);
    ctx.restore();
  }
  // 光标平滑滑过去：先慢后快再慢，路径带一点弧度，像人的手
  const CURSOR_MS = 220;
  const CALM = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const ease = (p) => (p < 0.5 ? 4 * p * p * p : 1 - (-2 * p + 2) ** 3 / 2);
  function moveCursor(x, y) {
    const c = S.cursor;
    if (c && c.x === x && c.y === y) return;
    const from = c ? cursorNow(performance.now()) : { x: x - 0.04, y: y + 0.05 };
    S.cursor = { x, y, fromX: from.x, fromY: from.y, t: performance.now(), born: c ? c.born : performance.now() };
  }
  function cursorNow(now) {
    const c = S.cursor;
    const p = CALM ? 1 : Math.min(1, (now - c.t) / CURSOR_MS), e = ease(p);
    const bend = Math.sin(Math.PI * e) * 0.12;
    const dx = c.x - c.fromX, dy = c.y - c.fromY;
    return { x: c.fromX + dx * e - dy * bend, y: c.fromY + dy * e + dx * bend, p };
  }
  function onState(d) {
    let run = S.run;
    if (!d || !run || run.id !== d.id) return;
    const before = run.data;
    // 虚拟屏开了才出现。太窄放不下，就只留「直播」小按钮，不盖住助手窗
    if (d.live && !before?.live && !S.liveClosedByUser && room() >= MIN_LIVE_W) S.liveOpen = true;
    const last = d.steps[d.steps.length - 1];
    // 这一步有了位置：光标移过去；按钮类再放波纹和音效
    if (last?.at) {
      const prev = before?.steps[d.steps.length - 1];
      moveCursor(last.at[0], last.at[1]);
      if (last.hit && !prev?.hit && last.action === "click") S.ripples.push({ x: last.at[0], y: last.at[1], t: performance.now() });  // 到位、真的按下去才有
    }
    if (last?.hit && !before?.steps[d.steps.length - 1]?.hit && !last.keys?.length) play(last);  // 点击、按键、滚动都有声音
    typedEffect(d.steps, before);
    keyEffect(d.steps, before);
    if (last && last.name !== S.label?.text) S.label = { text: last.name, t: performance.now() };
    run.data = d;
    const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    run.card.innerHTML = cardHtml(run);
    if (keep) body.scrollTop = body.scrollHeight;
    if (d.status === "waiting" && run.asked !== d.note) { run.asked = d.note; note(d.note); }
    if (d.status === "running") run.asked = null;
    if (!active(d) && before?.status !== d.status && !run.told) {
      run.told = true;
      if (d.status === "done") {
        note(d.note || "做完了。");
        if (d.flow_id) {
          body.append(el(`<a class="assist-link" href="/?flow=${encodeURIComponent(d.flow_id)}">打开流程 ›</a>`));
          body.scrollTop = body.scrollHeight;
        }
      }
      else if (d.status === "stopped" && d.note) note(d.note, "stopped");
      else if (d.status === "failed") note(`${d.error}${d.hint ? `${/[。！？]$/.test(d.error) ? "" : "。"}${d.hint}` : ""}`, "stopped");
      setTimeout(() => { if (S.run === run) closeStream(); }, 3000);  // 留一会儿收最后一帧
    }
    sync();
    wake();
  }
  function openStream() {
    closeStream();
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/assistant/live`);
    ws.binaryType = "blob";
    ws.onmessage = async (e) => {
      if (typeof e.data === "string") { onState(JSON.parse(e.data)); return; }
      const img = await createImageBitmap(e.data);
      S.image?.close?.();
      S.image = img;
      drawLive();
    };
    ws.onclose = () => { S.ws = null; if (active(S.run?.data)) setTimeout(openStream, 1000); };
    S.ws = ws;
  }
  function addRun(id, text, data = null) {
    body.querySelector(".assist-empty")?.remove();
    const you = el(`<div class="assist-you"></div>`);
    you.textContent = text;
    const card = el(`<div class="assist-card"></div>`);
    body.append(you, card);
    const run = { id, card, data: data || { id, status: "running", steps: [], sec: 0 }, open: false };
    card.addEventListener("click", (e) => {  // 每张卡片管自己的展开，回看旧任务也行
      if (!e.target.closest("[data-toggle]")) return;
      run.open = !run.open;
      card.innerHTML = cardHtml(run);
    });
    S.run = run;
    S.ripples = [];
    S.cursor = null;
    S.label = null;
    S.typed = null;
    S.image?.close?.();
    S.image = null;
    card.innerHTML = cardHtml(run);
    body.scrollTop = body.scrollHeight;
    S.liveOpen = false;  // 新任务先不开直播窗：真开了虚拟屏才出现（onState），只是聊天不开
    openStream();
    sync();
  }
  async function start(text) {
    let r;
    S.sending = true;  // 发出去到显示之间，别让「跟上」抢先显示一遍
    setTimeout(() => { S.sending = false; }, FOLLOW_MS);
    try {
      r = await fetch("/api/assistant/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, persona: personaLine() }) });
    } catch (e) { note("连不上工作室。确认它还开着，再试一次。", "stopped"); return; }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) {
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = text;
      body.querySelector(".assist-empty")?.remove();
      body.append(you);
      // 404：页面是新的，后端还在跑旧代码（后端不会自动更新）
      note(r.status === 404 ? "工作室还在运行旧版本。关掉它，再运行一次 uv run cyber-worker studio。" : j.detail || "没有开始，再试一次。", "stopped");
      return;
    }
    if (j.steered && S.run) {  // 交给了进行中的任务（插话、回答问题）：接着往下显示
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = text;
      const card = el(`<div class="assist-card"></div>`);
      S.run.card.innerHTML = chainHtml({ ...S.run.data, status: "done", steps: S.run.data.steps.slice(S.run.base || 0) });
      S.run.base = S.run.data.steps.length;
      S.run.card = card;
      body.append(you, card);
      card.innerHTML = cardHtml(S.run);
      body.scrollTop = body.scrollHeight;
      return;
    }
    addRun(j.id, text);
  }
  assist.querySelector("form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    start(text);
  });
  body.addEventListener("click", (e) => {
    if (e.target.closest("[data-stop]")) {
      e.target.closest("[data-stop]").disabled = true;
      fetch("/api/assistant/stop", { method: "POST" }).catch(() => {});
    }
    if (e.target.closest("[data-example]")) start("打开计算器算一下 1+1");  // 点例子就直接发
  });
  // 刷新页面时任务还在跑：接着看
  // 任务不管从哪发起（别的页面、定时、命令），开着的这一页都跟上：对话、直播、音效、特效都在这里
  const follow = () => fetch("/api/assistant/state").then((r) => r.json()).then(({ run }) => {
    if (active(run) && !S.sending && S.run?.id !== run.id) { S.open = true; S.openedAt = Date.now(); addRun(run.id, run.text, run); }
  }).catch(() => { /* 连不上时等你发指令再说 */ });
  follow();
  setInterval(() => { if (!document.hidden && !active(S.run?.data)) follow(); }, FOLLOW_MS);

  // ---------- 直播画面：真实画面，上面只叠当前动作（光标、波纹、目标框、标签）。
  // 不画步骤序号和连线：页面一变，标在旧位置上的序号就指错了；序号在右边的规划链和保存好的流程里看 ----------
  function drawLive() {
    if (!S.liveOpen) return;
    const ctx = canvas.getContext("2d");
    const W = canvas.width, H = canvas.height;
    if (!W || !H) return;
    ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, H);
    const img = S.image;
    if (!img) {
      ctx.fillStyle = "#fff"; ctx.font = `${14 * (W / 600)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(active(S.run?.data) ? "正在准备虚拟屏…" : "开始干活后这里显示操作", W / 2, H / 2);
      return;
    }
    // 不变形：按比例放进窗口。比例只差一点点（取整造成的）就铺满，免得边上露出一条细黑边
    const fit = Math.min(W / img.width, H / img.height), fill = Math.max(W / img.width, H / img.height);
    const k = fill / fit < 1.03 ? fill : fit;
    const iw = img.width * k, ih = img.height * k, ox = (W - iw) / 2, oy = (H - ih) / 2;
    ctx.drawImage(img, ox, oy, iw, ih);
    const d = S.run?.data;
    if (!d) return;
    const X = (v) => ox + v * iw, Y = (v) => oy + v * ih;
    const dpr = devicePixelRatio || 1;
    const running = active(d);
    const cur = d.steps[d.steps.length - 1];
    const now = performance.now();
    const pos = S.cursor ? cursorNow(now) : null;
    if (d.status === "failed" && cur?.at) {  // 停在出错的这一步
      ctx.strokeStyle = css("--danger"); ctx.lineWidth = 2 * dpr;
      ctx.beginPath(); ctx.arc(X(cur.at[0]), Y(cur.at[1]), 14 * dpr, 0, 7); ctx.stroke();
    }
    S.ripples = S.ripples.filter((r) => now - r.t < CLICK_MS);
    for (const r of S.ripples) drawClick(ctx, X(r.x), Y(r.y), (now - r.t) / CLICK_MS, dpr);
    if (running && pos) {  // 光标：系统的箭头图案，大小固定，不跟窗口放大
      ctx.save();
      ctx.globalAlpha = Math.min(1, (now - S.cursor.born) / 200);
      const px = X(pos.x), py = Y(pos.y);
      if (CURSOR.img) {
        const w = CURSOR.w * dpr, h = CURSOR.h * dpr;
        ctx.drawImage(CURSOR.img, px - CURSOR.hx * w, py - CURSOR.hy * h, w, h);
      } else {
        ctx.translate(px, py); ctx.scale(dpr, dpr);
        ctx.fillStyle = "#000"; ctx.strokeStyle = "#fff"; ctx.lineWidth = 1; ctx.lineJoin = "round";
        ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(0, 16); ctx.lineTo(4, 12.5); ctx.lineTo(7, 19); ctx.lineTo(9.5, 18); ctx.lineTo(6.5, 11.5); ctx.lineTo(11.5, 11.5); ctx.closePath(); ctx.fill(); ctx.stroke();
      }
      ctx.restore();
    }
    const pill = (text, cx, cy, alpha) => {  // 和操作效果的标签同一个样子
      const v = dpr;
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.font = `${13 * v}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      const tw = ctx.measureText(text).width + 24 * v;
      const lx = cx ?? ox + iw / 2, ly = cy ?? oy + ih - 24 * v;
      ctx.fillStyle = "rgba(24,24,27,.88)"; ctx.strokeStyle = "rgba(255,255,255,.24)"; ctx.lineWidth = v;
      ctx.beginPath(); ctx.roundRect(lx - tw / 2, ly - 13 * v, tw, 26 * v, 13 * v); ctx.fill(); ctx.stroke();
      ctx.fillStyle = "#fff"; ctx.fillText(text, lx, ly);
      ctx.restore();
      return tw;
    };
    const typing = running && typedAlive(now);
    if (running && S.label && !typing) pill(S.label.text, null, null, Math.min(1, (now - S.label.t) / 180));  // 步骤名放底部居中，不挡操作；换字时淡入
    if (typing) {  // 打字的标签在鼠标右下方，和真实执行一样；没有鼠标位置就放底部
      const text = typedText(S.typed.text);
      ctx.font = `${13 * dpr}px sans-serif`;
      const half = (ctx.measureText(text).width + 24 * dpr) / 2, gap = 6 * dpr;
      const cx = pos ? Math.min(Math.max(X(pos.x) + 20 * dpr + half, ox + half + gap), ox + iw - half - gap) : null;
      const cy = pos ? Math.min(Y(pos.y) + 44 * dpr, oy + ih - 19 * dpr) : null;
      pill(text, cx, cy, Math.min(1, (now - S.typed.t) / 100 + 0.2, (S.typed.last + TYPED_MS + TYPED_FADE - now) / TYPED_FADE));
    }
  }
  // 限帧：只在开着、在干活、页面在前台时才动
  let raf = 0, nextAt = 0;
  function frame(t) {
    raf = 0;
    const n = performance.now();  // 平时有新画面才重画，只有动画进行时才逐帧
    const moving = S.ripples.length || (S.cursor && n - S.cursor.t < CURSOR_MS) || (S.label && n - S.label.t < 180) || typedAlive(n);
    if (!S.liveOpen || document.hidden || !moving) { drawLive(); return; }
    if (t >= nextAt) { nextAt = t + 1000 / FPS - 4; drawLive(); }
    raf = requestAnimationFrame(frame);
  }
  function wake() { if (!raf) raf = requestAnimationFrame(frame); }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) wake(); });

  document.body.append(snap, live, chip, assist, fab);
  sync();

  // 别的页面跳过来找助手（/apps?assistant=提示语）：打开助手，提示语放进输入框
  const params = new URLSearchParams(location.search);
  if (params.has("assistant")) {
    S.open = true;
    S.openedAt = Date.now();
    sync();
    input.placeholder = params.get("assistant") || input.placeholder;
    input.focus();
    params.delete("assistant");
    history.replaceState(null, "", location.pathname + (params.size ? `?${params}` : ""));
  }
  // 打开：气泡或头像展开成聊天窗，头像划一道弧线飞进标题栏。收起时倒着来。
  const ZOOM_MS = 620;
  // 没有气泡时（单击头像）也从气泡的位置和大小展开：从小圆圈放大是另一种感觉
  const bubbleSpot = () => {
    const width = 190, height = 56, right = innerWidth - 84, bottom = innerHeight - 20;
    return { right, bottom, width, height, left: right - width, top: bottom - height };
  };
  const calmMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  let stopEntering = null;
  const centre = (r) => [r.left + r.width / 2, r.top + r.height / 2];
  const centred = (r) => [r.left + r.width / 2 - 27, r.top + r.height / 2 - 27];
  const growFrom = (rect) => {
    const box = assist.getBoundingClientRect();
    assist.style.transformOrigin = "100% 100%";
    return [{ opacity: 0, transform: `translate(${rect.right - box.right}px, ${rect.bottom - box.bottom}px) scale(${rect.width / box.width}, ${rect.height / box.height})` }, { opacity: 1, transform: "none" }];
  };
  function flyFace(html, from, to, { lift, ms, ease, scale }, done) {
    const fly = el(`<div class="assist-fly">${html}</div>`);
    document.body.append(fly);
    const dx = to[0] - from[0], dy = to[1] - from[1];
    const frames = Array.from({ length: 21 }, (_, i) => {
      const u = i / 20, s = Math.sin(Math.PI * u);
      return { left: `${from[0] + dx * u}px`, top: `${from[1] + dy * u - lift * s}px`, transform: `rotate(${-20 * s}deg) scale(${scale[0] + (scale[1] - scale[0]) * u + .2 * s})` };
    });
    fly.animate(frames, { duration: ms, easing: ease }).onfinish = () => { done(); fly.remove(); };
  }
  function enterChat(from) {
    const face = fab.querySelector(".assist-face");
    const start = face?.getBoundingClientRect();  // 放招放到一半点的：从它这会儿在的地方飞
    Greet.stop();  // 放招放到一半点的：招式先收掉，再按这个境界的动作飞进去
    const html = face?.innerHTML;
    S.open = true;
    S.openedAt = Date.now();
    sync();
    input.focus();
    if (calmMotion()) return;
    assist.getAnimations().forEach((x) => x.cancel());  // 窗口自带的淡入会把它往下挪 8px：先关掉，不然量到的座位是偏的
    const seat = assist.querySelector(".assist-me");
    const spot = seat?.getBoundingClientRect();  // 窗口开始缩放之前量：量晚了头像会飞错地方
    assist.animate(growFrom(from), { duration: ZOOM_MS, easing: "cubic-bezier(.2, 1.1, .3, 1)" });
    if (!face || !seat) return;
    seat.style.visibility = "hidden";
    const size = seat.querySelector("img") ? 56 / 48 : 50 / 30;  // 落座时正好是座位上的大小
    stopEntering = Greet.enter(me()?.move ?? 0, html, centre(start), centre(spot), size, assist.querySelector(".assist-head"), () => {
      stopEntering = null;
      seat.style.visibility = "";
    });
  }
  // 收起：窗口和头像同时开始、同时结束，用同一条曲线，头像落进圆圈的那一刻圆圈才出现
  const OUT_MS = 420, OUT_EASE = "cubic-bezier(.45, 0, .75, .6)";
  let closing = false;
  function leaveChat() {
    const finish = () => { S.open = false; sync(); fab.focus(); };
    if (closing) return;
    stopEntering?.();  // 还没飞到就关：直接落座，再一起收回去
    if (calmMotion()) { finish(); return; }
    closing = true;
    fab.hidden = false;
    const home = fab.getBoundingClientRect();  // 按钮这时候藏着，先亮一下才量得到
    fab.hidden = true;
    const small = growFrom(home)[0].transform;  // 和头像一起收进圆圈
    const out = { duration: OUT_MS, fill: "forwards" };
    const shrink = assist.animate([{ transform: "none" }, { transform: small }], { ...out, easing: OUT_EASE });
    const fade = assist.animate({ opacity: [1, 1, 0], offset: [0, .6, 1] }, out);
    const seat = assist.querySelector(".assist-me");
    const end = () => {
      finish();
      closing = false;
      shrink.cancel();
      fade.cancel();
      if (seat) seat.style.visibility = "";
      fab.querySelector(".assist-face")?.animate([{ transform: "scale(1.15, .85)" }, { transform: "scale(.96, 1.05)" }, { transform: "none" }], { duration: 260 });
    };
    if (seat && S.run == null) {
      const start = centred(seat.getBoundingClientRect());
      flyFace(seat.innerHTML, start, centred(home), { lift: 40, ms: OUT_MS, ease: OUT_EASE, scale: [seat.querySelector("img") ? 56 / 48 : 50 / 30, 1] }, end);
      seat.style.visibility = "hidden";
    } else shrink.onfinish = end;
  }
  // 进页面打个招呼。等第一次状态同步：正在干活就不打扰。第一次来有新手引导，等它结束
  const greet = () => {
    const m = me();
    if (!S.open && !(S.run && active(S.run.data))) Greet.play(fab, m ? m.move : 0, enterChat);
  };
  addEventListener("cw:tour-end", () => setTimeout(greet, 300));
  if (Tour.seen("cw.tour.apps")) setTimeout(greet, 700);
})();
