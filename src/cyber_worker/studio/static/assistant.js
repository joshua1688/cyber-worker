// 助手窗（固定右下角，和 Agent 对话）+ 直播窗（默认并排在它左边，只在页面内拖动，只用来看）。
// 直播窗放虚拟屏的真实画面。任务在 flow/live.py：先找能复用的流程，有就填上变量回放，没有才新建、边做边录。
(() => {
  const GAP = 12;
  const SNAP = 80;  // 拖回原位附近多少像素就贴回去
  const ASSIST_W = 384;
  const MIN_LIVE_W = 300;
  const LIVE_LINGER_MS = 1500;  // 做完后直播窗再留这么久：最后一个动作的结果（按完「=」出来的 2）传过来，扫一眼再收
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
  // 真在干活：已经做了一步、或者开了虚拟屏。只是在想怎么回你一句话时不算（不亮小点、不写「上班中」、不摆任务卡片）
  const doing = (d) => d?.status === "running" && (d.steps?.length > 0 || !!d.live || !!d.task);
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
    <footer class="assist-foot"><form class="assist-form"><input placeholder="让它做点什么…" aria-label="让它做点什么" autocomplete="off"><button class="assist-send" type="submit" aria-label="发送" disabled>${icon("up")}</button></form></footer>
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
  // 发送键：空着是灰的点不了，有字变绿 ↑；任务进行中、框里没字时变成 ■，点它就停下（有字照样发，插话给正在做的事）
  const sendBtn = assist.querySelector(".assist-send");
  function syncSend() {
    const stop = !input.value.trim() && !!S.run && active(S.run.data);
    const kind = stop ? "stop" : "send";
    if (sendBtn.dataset.kind !== kind) {
      sendBtn.dataset.kind = kind;
      sendBtn.innerHTML = icon(stop ? "square" : "up", stop ? "solid" : "");
      sendBtn.setAttribute("aria-label", stop ? "停下" : "发送");
    }
    sendBtn.disabled = !stop && !input.value.trim();
  }
  input.addEventListener("input", syncSend);
  const assistHead = assist.querySelector(".assist-head");
  const canvas = live.querySelector("canvas");
  const head = live.querySelector(".live-head");

  const S = { open: false, liveOpen: false, run: null, moved: null, ripples: [], image: null, cursor: null, label: null, queue: [] };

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
    const html = m
      ? `<span class="assist-me">${face(m)}</span><div class="assist-who"><span class="assist-name"><b>${esc(m.name)}</b><span class="assist-realm">${esc(m.realm)}</span></span><small class="${running ? "busy" : ""}"><i></i>${running ? QUIPS.assistant.statusBusy : QUIPS.assistant.statusIdle}</small></div>`
      : `<span class="assist-spark" aria-hidden="true">✦</span>助手`;
    if (html !== S.headHtml || !assistHead.contains(closeBtn)) {  // 没变就不重画：重画会打断头像正在做的小动作
      S.headHtml = html;
      assistHead.innerHTML = html;
      assistHead.append(closeBtn);
    }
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
    const busy = !!S.run && doing(S.run.data);
    renderHead(m, busy);
    // 有角色：干活时圆圈、光环照旧，只把右下角的小点点亮（不写「在干活」）。没角色：还是「正在规划 · N 秒」
    fab.classList.toggle("is-me", !!m);
    fab.classList.toggle("is-busy", running);
    fab.className = fab.className.replace(/\bme-l\d\b/g, "").trim();
    if (m) fab.classList.add(`me-l${m.level}`);
    const busyText = running && !m ? `正在规划 · ${secOf(S.run)} 秒` : "";
    const inner = m ? `${fabFace(m)}<i class="assist-dot${busy ? " on" : ""}"></i>`
      : running ? `<span class="assist-spin sm"></span><span data-busy></span>`
        : `<span class="assist-spark" aria-hidden="true">✦</span>助手`;
    if (inner !== S.fabInner) { S.fabInner = inner; fab.innerHTML = inner; }  // 重写会打断正在跳的头像
    const tick = fab.querySelector("[data-busy]");
    if (tick && tick.textContent !== busyText) tick.textContent = busyText;  // 每秒只换秒数，头像的小动作不被打断
    if (S.open || running) Greet.stop();
    fab.setAttribute("aria-label", running ? `打开${m ? m.name : "助手"}，看进度` : `打开${m ? m.name : "助手"}`);
    chip.style.right = S.open ? "" : `${innerWidth - fab.getBoundingClientRect().left + GAP}px`;  // 紧挨着按钮，按钮宽度会变
    live.classList.toggle("idle", !running);
    syncSend();
    if (S.liveOpen) { placeLive(); wake(); }
  }
  Greet.bind(fab, () => me()?.move ?? 0, (from) => enterChat(from));  // 按住放招，单击照常打开
  const working = () => !!S.run && active(S.run.data);
  fab.addEventListener("click", () => enterChat(bubbleSpot(), Greet.poke(working())));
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
  // 规划链：只列做过的和正在想的，步数事先不知道（网页会变）
  // 动手时这一步自己转圈、右边写「操作中」，做完才打勾；等模型时最下面一行转圈写「思考中」。同一时刻只有一个圈在转
  // 每来一次进度整张卡片都会重画：动画按同一个时钟接着走（负的 animation-delay），不然每做完一步就从头转、从头跳
  // 等模型时「思考中」，动手时「操作中」（phase 由后台给）
  // 确定要干活、还一步没做：模型在定整件事怎么做，叫「规划中」；之后每一步之间叫「思考中」
  const thinking = (phase, first = false) => {
    const now = performance.now() / 1000, ago = (period) => `${-(now % period).toFixed(3)}s`;
    const label = phase === "act" ? "操作中" : first ? "规划中" : "思考中";
    return `<div class="assist-node now" role="status" aria-label="${label}" style="--spin-at:${ago(.8)};--hop-at:${ago(1.2)};--sweep-at:${ago(1.8)}"><div class="assist-step"><span class="mark"><span class="assist-spin sm"></span></span><span class="assist-wave" aria-hidden="true">${
      [...label].map((c, i) => `<i style="--i:${i}">${c}</i>`).join("")}<span class="assist-dots">${[3, 4, 5].map((i) => `<b style="--i:${i}"></b>`).join("")}</span></span></div></div>`;
  };
  // 照存好的流程做的那一步：「⟲ 计算器算术 · 3/3」画成回放图标 + 流程名和进度
  const thinkHtml = (t) => (t?.startsWith("⟲ ") ? `${icon("replay", "think-ic")}${esc(t.slice(2))}` : esc(t));
  // 干活时插的话（读到了的）：一行灰字记在链里，气泡没了也查得到。回答它问的问题照常在聊天框里
  const talkRow = (t) => `<div class="assist-node talk"><div class="assist-step"><span class="mark">${icon("chat")}</span>你：${esc(t.you)}</div>${
    t.reply ? `<div class="assist-think">它：${esc(t.reply)}</div>` : ""}</div>`;
  function chainHtml(d, base = 0) {
    const running = d.status === "running";
    const acting = running && d.phase === "act" && d.steps.length > 0;  // 正在动手：这一步自己转圈，做完才打勾
    const talks = (d.talk || []).filter((t) => t.heard && !t.answer && t.at >= base);
    const talkAt = (k) => talks.filter((t) => Math.min(t.at - base, d.steps.length) === k).map(talkRow).join("");
    const rows = d.steps.map((st, i) => {
      const last = i === d.steps.length - 1;
      const after = talkAt(i + 1);
      if (acting && last) {
        const ago = `${-((performance.now() / 1000) % .8).toFixed(3)}s`;  // 每次重画接着转，不从头来
        return `<div class="assist-node now" role="status" aria-label="操作中" style="--spin-at:${ago}"><div class="assist-step"><span class="mark"><span class="assist-spin sm"></span></span>${esc(st.name)}<small>操作中</small></div><div class="assist-think">${thinkHtml(st.think)}</div></div>${after}`;
      }
      const bad = st.failed || (d.status === "failed" && last);
      const stopped = d.status === "stopped" && last;
      const state = bad ? "bad" : stopped ? "stopped" : "done";
      // 一条细灰线串起状态图标。不编号：步数和顺序都是走出来的
      const mark = bad ? "✕" : stopped ? "■" : "✓";
      const t = st.sec != null ? `<small>${st.sec.toFixed(1)}s</small>` : "";  // 刚想好的这一步还没用时：下一步开始才算得出来
      const think = (running && last) || st.failed ? `<div class="assist-think">${thinkHtml(st.think)}</div>` : "";
      return `<div class="assist-node ${state}"><div class="assist-step"><span class="mark">${mark}</span>${esc(st.name)}${t}</div>${think}</div>${after}`;
    }).join("") + (d.steps.length ? "" : talkAt(0)) + (running && !acting ? thinking(d.phase, !d.steps.length && !base) : "");
    return rows ? `<div class="assist-steps">${rows}</div>` : "";
  }
  // 用了多少秒：后台最近报的秒数 + 之后过去的时间（一直在想、没有新进度时也照样走）
  const secOf = (run) => {
    const d = run?.data;
    if (!d) return 0;
    if (!active(d) || run.secAt == null) return d.sec;
    return Math.max(d.sec, Math.floor(d.sec + (performance.now() - run.secAt) / 1000));
  };
  setInterval(() => {  // 每秒刷一下秒数：只换字，不重画卡片（重画会打断转圈和小动作）
    if (!S.run || !active(S.run.data)) return;
    const t = S.run.card?.querySelector("[data-sec]");
    if (t) t.textContent = `${secOf(S.run)} 秒`;
    const tick = fab.querySelector("[data-busy]");
    if (tick) tick.textContent = `正在规划 · ${secOf(S.run)} 秒`;
  }, 1000);
  function cardHtml(run) {
    let d = run.data;
    if (run.backs?.size) d = { ...d, talk: (d.talk || []).map((t, i) => ({ ...t, reply: t.reply || run.backs.get(i) || "" })) };
    if (d.status === "waiting") return chainHtml({ ...d, status: "done", steps: d.steps.slice(run.base || 0) });
    if (d.status === "running") {
      const base = run.base || 0;
      // 还不知道是聊一句还是要干活：先只显示「思考中…」，真做了第一步才变成任务卡片（开场白、计时、思考链）
      if (!doing(d)) return `<div class="assist-steps">${thinking("think")}</div>`;
      d = { ...d, steps: d.steps.slice(base) };
      d.base = base;
      return `<div class="assist-title"><span>${me() ? esc(run.line || (run.line = pickOne(QUIPS.assistant.voices[Growth.load()?.type?.slice(0, 2)]?.working || QUIPS.assistant.working))) : "正在规划……"}</span><small data-sec>${secOf(run)} 秒</small></div>
        ${chainHtml(d, d.base)}`;  // 停下在输入框右边的 ■
    }
    const n = d.steps.length;
    if (!n && d.status === "done") return "";  // 只是聊了一句，没做事：不要「做了 0 步」
    const line = { done: `做了 ${n} 步，用时 ${d.sec} 秒`, stopped: `已停下，用时 ${d.sec} 秒`, failed: `没做完，用时 ${d.sec} 秒` }[d.status];
    const mark = { done: `<span class="tick">✓</span>`, stopped: `<span class="stop">■</span>`, failed: `<span class="fail">✕</span>` }[d.status];
    return `<button class="assist-toggle" type="button" data-toggle aria-expanded="${!!run.open}">${mark}${line}<small>${run.open ? "收起" : "展开"}${icon("chevron")}</small></button>
      ${run.open ? chainHtml(d) : ""}`;
  }
  // 它的回答：检查过才显示，再一个字一个字打出来（一直是约 40 字/秒，长短都一样，不突然变快；点一下就整段出来）。
  // 出错、停下这类正经话（cls 有值）一次显示
  // run：这句回答属于哪件事——接在那件事的卡片后面，你排着队的下一句还在它下面
  function place(n, run) {
    if (run?.tail?.isConnected) { run.tail.after(n); run.tail = n; } else body.append(n);
  }
  function note(text, cls = "", run = null) {
    body.querySelector(".assist-empty")?.remove();
    const n = el(`<div class="assist-result ${cls}"></div>`);
    place(n, run);
    const chars = [...text];
    if (cls || calmMotion() || chars.length < 2) { n.textContent = text; body.scrollTop = body.scrollHeight; return; }
    const step = 1;  // 25 毫秒一个字
    let shown = 0;
    const tick = setInterval(() => {
      const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
      shown = Math.min(chars.length, shown + step);
      n.textContent = chars.slice(0, shown).join("");
      if (keep) body.scrollTop = body.scrollHeight;
      if (shown >= chars.length) clearInterval(tick);
    }, 25);
    n.addEventListener("click", () => { clearInterval(tick); n.textContent = text; }, { once: true });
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
  // 底部的步骤名：出现后停 2 秒再淡出，和系统「短提示」（Android Toast.LENGTH_SHORT）一样长，淡出 200ms
  const LABEL_MS = 2000, LABEL_FADE = 200;
  const labelAlive = (now) => S.label && now - S.label.t < LABEL_MS + LABEL_FADE;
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
    if (d && run && run.id !== d.id && d.prev?.id === run.id) {  // 上一句做完、马上接着做排着队的下一句：先把上一句收尾，再跟上新的
      onState(d.prev);
      if (active(d)) addRun(d.id, d.text, d);
      return;
    }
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
    run.secAt = performance.now();  // 后台只在有新进度时才报秒数：两次之间页面自己往上数
    heard(run, d);
    const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    run.card.innerHTML = cardHtml(run);
    if (keep) body.scrollTop = body.scrollHeight;
    if (d.status === "waiting" && run.asked !== d.note) { run.asked = d.note; note(d.note, "", run); }
    if (d.status === "running") run.asked = null;
    if (!active(d) && before?.status !== d.status && !run.told) {
      run.told = true;
      if (d.status === "done") {
        note(d.note || "做完了。", "", run);
        if (d.flow_id) {
          place(el(`<a class="assist-link" href="/?flow=${encodeURIComponent(d.flow_id)}">打开流程 ›</a>`), run);
          body.scrollTop = body.scrollHeight;
        }
      }
      else if (d.status === "stopped" && d.note) note(d.note, "stopped", run);
      else if (d.status === "failed") note(`${d.error}${d.hint ? `${/[。！？]$/.test(d.error) ? "" : "。"}${d.hint}` : ""}`, "stopped", run);
      if (d.status === "stopped") {  // 你点了停下：排着队的那几句也不做了
        for (const q of S.queue.splice(0)) { q.tag.textContent = "已停下，没回"; }
      }
      setTimeout(() => { if (S.run === run) { closeStream(); hideLive(run); } }, LIVE_LINGER_MS);  // 留一会儿收最后一帧，再收起直播窗
    }
    sync();
    wake();
  }
  // 任务结束：结果已经写在聊天窗里，直播窗看完最后一帧就自己收起。你正指着它、拖着它就等你松开
  function hideLive(run) {
    if (S.run !== run || !S.liveOpen || active(run.data)) return;
    if (live.matches(":hover") || head.classList.contains("dragging")) { setTimeout(() => hideLive(run), 500); return; }
    const done = () => { if (S.run === run && !active(run.data)) { S.liveOpen = false; sync(); } };
    if (calmMotion()) { done(); return; }
    live.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateY(10px) scale(.94)" }],
      { duration: 240, easing: "ease-in" }).onfinish = done;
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
    const card = el(`<div class="assist-card"></div>`);
    // 排着队的那几句一起轮到了（后台合成一句交给它）：去掉「排队中」，卡片接在最后一句下面
    const all = S.queue.map((q) => q.text).join("\n");
    const waited = S.queue.length && (text === all || text === S.queue[0].text) ? S.queue.splice(0, text === all ? S.queue.length : 1) : null;
    if (waited) {
      waited.forEach((q) => q.tag.remove());
      waited[waited.length - 1].you.after(card);
    } else {
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = text;
      body.append(you, card);
    }
    const run = { id, card, tail: card, data: data || { id, status: "running", steps: [], sec: 0 }, open: false, secAt: performance.now() };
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
  // 你在干活时插的话：从发送键上方冒出来（尖角对着发送键），念完收走（不进聊天记录）。收走了才 resolve：它这时才开口
  let speaking = Promise.resolve();
  function mine(text) {
    document.querySelectorAll(".assist-mine").forEach((n) => n.remove());
    const b = el(`<div class="greet-bubble assist-mine" role="status"></div>`);
    b.textContent = text;
    document.body.append(b);
    const box = assist.querySelector(".assist-form").getBoundingClientRect();
    const send = sendBtn.getBoundingClientRect();
    const cx = send.left + send.width / 2, w = b.offsetWidth;
    // 气泡多大就多大，只挪尖角：尖角靠右下对着发送键，气泡往左长；气泡窄时尖角往中间收，不出边框
    const size = 6, half = size / 2;  // 小尖角：一个字的气泡也不显得尖角太宽
    const tip = Math.min(22, (w - size) / 2);  // 尖角左边离气泡右边多远
    const left = Math.min(Math.max(16, cx + tip + half - w), innerWidth - 16 - w);
    b.style.left = `${left}px`;
    b.style.bottom = `${innerHeight - box.top + 10}px`;
    b.style.setProperty("--tip-size", `${size}px`);
    b.style.setProperty("--tip", `${Math.min(Math.max(8, left + w - cx - half), w - 8 - size)}px`);
    const show = Math.min(3000, Math.max(1500, [...text].length * 120));  // 一个字约 0.12 秒，念得完
    speaking = new Promise((done) => setTimeout(() => {
      b.classList.add("greet-bye");
      setTimeout(() => { b.remove(); done(); }, 340);
    }, show));
    return speaking;
  }
  // 模型读到插的话、想好下一步了：头像点一下头，把它回的那句冒在头顶（没回就说「收到」）
  function heard(run, d) {
    // 排着队的那句被当成了回答（它想完接着问了个问题）：不再是「排队中」
    (d.talk || []).filter((t) => t.answer).forEach((t) => {
      const at = S.queue.findIndex((q) => q.text === t.you);
      if (at >= 0) S.queue.splice(at, 1)[0].tag.remove();
    });
    (d.talk || []).forEach((t, i) => {
      run.bubbled ||= new Set();
      if (run.bubbled.has(i) || !t.heard || t.answer) return;
      if (!t.reply && d.phase !== "act" && active(d)) return;  // 还在想怎么回
      run.bubbled.add(i);
      if (!active(d) || !me()) return;  // 活干完了：回答在聊天框的结果里
      speaking.then(() => {  // 你的话还没说完，它不抢话
        const face = S.open ? assist.querySelector(".assist-me") : fab.querySelector(".assist-face");
        const said = Greet.ack(face, face, S.open ? () => {} : (spot) => enterChat(spot), t.reply);
        if (!t.reply && said) {  // 模型没回、说的是「收到」：这句也记进链里，你的话和它的回答成对
          (run.backs ||= new Map()).set(i, said);
          run.card.innerHTML = cardHtml(run);
        }
      });
    });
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
    if (j.queued) {  // 它还在想怎么回上一句：这句照常进聊天记录，标「排队中」，回完上一句接着回它
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = text;
      const tag = el(`<div class="assist-queued">排队中</div>`);
      body.append(you, tag);
      S.queue.push({ text, you, tag });
      body.scrollTop = body.scrollHeight;
      return;
    }
    if (j.steered && S.run && S.run.data.status !== "waiting") {  // 干活时插话：不进聊天记录、不切断思考链，用气泡对话
      // 像两个人说话：你的话说完、气泡收走了，它才开口回「等一下」（按人格）
      mine(text).then(() => {
        const face = assist.querySelector(".assist-me");
        if (me() && face && S.open) Greet.waitWord(face, () => {});
      });
      return;
    }
    if (j.steered && S.run) {  // 回答它问的问题：它没在干活，照常进聊天框
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = text;
      const card = el(`<div class="assist-card"></div>`);
      S.run.card.innerHTML = chainHtml({ ...S.run.data, status: "done", steps: S.run.data.steps.slice(S.run.base || 0) });
      S.run.base = S.run.data.steps.length;
      S.run.card = card;
      S.run.tail = card;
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
    if (!text) {
      if (sendBtn.dataset.kind === "stop") { sendBtn.disabled = true; fetch("/api/assistant/stop", { method: "POST" }).catch(() => {}); }
      return;
    }
    input.value = "";
    syncSend();
    start(text);
  });
  body.addEventListener("click", (e) => {
    if (e.target.closest("[data-example]")) start("打开计算器算一下 1+1");  // 点例子就直接发
  });
  // 刷新页面时任务还在跑：接着看
  // 任务不管从哪发起（别的页面、定时、命令），开着的这一页都跟上：对话、直播、音效、特效都在这里
  // 页面刚打开、刷新：聊天窗是空的，让模型也忘掉之前的对话（正在干活时不忘），看到的和它记得的一致
  fetch("/api/assistant/forget", { method: "POST" }).catch(() => {});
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
    if (running && labelAlive(now) && !typing) pill(S.label.text, null, null, Math.min(1, (now - S.label.t) / 180, (S.label.t + LABEL_MS + LABEL_FADE - now) / LABEL_FADE));  // 步骤名放底部居中，不挡操作；换字时淡入，停一会儿淡出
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
    const moving = S.ripples.length || (S.cursor && n - S.cursor.t < CURSOR_MS) || labelAlive(n) || typedAlive(n);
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
  // tier：干活时被来回点到第几档（Greet.poke），落座以后做小动作、冒气泡；0 = 不说话
  function enterChat(from, tier = 0) {
    const face = fab.querySelector(".assist-face");
    const start = face?.getBoundingClientRect();  // 放招放到一半点的：从它这会儿在的地方飞
    Greet.stop();  // 放招放到一半点的：招式先收掉，再按这个境界的动作飞进去
    const html = face?.innerHTML;
    S.open = true;
    S.openedAt = Date.now();
    sync();
    input.focus();
    const seatNow = () => assist.querySelector(".assist-me");
    if (calmMotion()) { Greet.tease(tier, seatNow(), null, () => {}); return; }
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
      if (S.open) Greet.tease(tier, seatNow(), seatNow(), () => {});  // 落座（招式自带落地回弹）放完才开始
    });
  }
  // 收起：窗口和头像同时开始、同时结束，用同一条曲线，头像落进圆圈的那一刻圆圈才出现
  const OUT_MS = 420, OUT_EASE = "cubic-bezier(.45, 0, .75, .6)";
  let closing = false;
  function leaveChat() {
    const finish = () => { S.open = false; sync(); fab.focus(); };
    if (closing) return;
    const tier = Greet.poke(working());
    const faceNow = () => fab.querySelector(".assist-face");
    const tease = () => { if (!S.open) Greet.tease(tier, faceNow(), faceNow(), (spot) => enterChat(spot)); };
    stopEntering?.();  // 还没飞到就关：直接落座，再一起收回去
    if (calmMotion()) { finish(); tease(); return; }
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
      const land = faceNow()?.animate([{ transform: "scale(1.15, .85)" }, { transform: "scale(.96, 1.05)" }, { transform: "none" }], { duration: 260 });
      if (land) land.onfinish = tease; else tease();  // 落回压扁放完才开始
    };
    if (seat && fab.classList.contains("is-me")) {  // 圆圈里有头像（干活时也是）：头像飞回圆圈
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
