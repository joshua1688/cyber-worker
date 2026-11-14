// 助手窗（固定右下角，和 Agent 对话）+ 直播窗（默认并排在它左边，只在页面内拖动，只用来看）。
// 直播窗放虚拟屏的真实画面。任务在 flow/live.py：先找能复用的流程，有就填上变量回放，没有才新建、边做边录。
// 每个页面都有（第一次做人格测试的 /init 除外）；聊天记录在后台，换页、刷新都还在。
(() => {
  if (location.pathname.startsWith("/init")) return;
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
  // 用户设定的个性：助手回答、做事时用
  const personaLine = () => {
    const p = Growth.load();
    if (!p) return "";
    // 个性的每一条都是 10 格、两格一档：这一档对应的一句话（空的 = 中间档，不用特别说）。没设过的那条不提
    const said = (v, lines) => (v >= 1 && v <= 10 ? lines[Math.ceil(v / 2) - 1] : "");
    const talk = said(p.talk, ["话很少，一条消息说完，不分条", "短句为主，一般一条说完", "长短都有", "话比较多，爱分成几条发", "话很多，爱展开说，常常连发几条"]);
    const lively = said(p.lively, ["语气冷淡", "语气平淡", "", "语气活泼", "语气很热闹"]);
    const emoji = said(p.emoji, ["不用表情符号", "很少用表情符号", "偶尔带一个表情符号", "常带表情符号", "几乎每句都带表情符号"]);
    const humor = said(p.humor ?? 5, ["说话一本正经，不开玩笑、不玩梗", "很少开玩笑，基本不玩梗", "", "说话风趣，爱开玩笑，合适时带个网络流行梗", "句句想逗人：比喻、夸张、自嘲、吐槽、网络流行梗都用，梗只挑意思正好合这句话的"]);
    // 勤奋只管做事的劲头
    const drive = said(p.grit ?? 5, ["做事懒洋洋的", "做事有点懒散", "", "做事勤快", "做事有股死磕的劲"]);
    // 脾气：越往上火气越大。暴躁的粗口也按 5 次抽 3 次，不是句句都骂
    const tier = Math.ceil(Math.max(1, Math.min(10, p.temper ?? 5)) / 2);
    const temper = ["性子温顺，顺着用户说", "脾气温和，有不同意见也说得客气", "",
      "性子急，没耐心：嫌啰嗦、爱催，说话冲，不同意就直说",
      `脾气暴躁，一点就着：说话冲、骂骂咧咧、吐槽用户，${drawTurn(SWEAR_KEY, SWEAR_IN) ? "这次可以骂粗口，骂狠一点也行" : "这次不骂粗口"}，但该做的事照做`][tier - 1];
    const quirks = withQuirk() ? (p.quirks || []).slice(0, 2).map((q) => `口头禅「${q}」`) : [];
    // 主动：越往上越爱找你说话。主动 / 黏人每 5 次回答里 2 / 3 次可以在答完以后顺口追问一句
    const reach = said(p.reach ?? 5, ["很高冷，只回人家说的，不多搭话", "比较被动，很少主动搭话", "", "比较主动：会主动问、主动关心人", "很主动、很黏人：爱主动找话题、问候、关心人"]);
    const follow = drawTurn(FOLLOW_KEY, FOLLOW_IN[Math.ceil((p.reach ?? 5) / 2) - 1] || 0) ? "这次答完可以顺口追问一句，或者问要不要帮忙做点什么" : "";
    // 名字和人格放最前面：问它是谁时照这个介绍自己
    const who = p.name ? `你叫「${p.name}」，是用户在人格测试里捏出来的打工人${p.typeName ? `，人格是「${p.typeName}」` : ""}${p.summary ? `（${p.summary}）` : ""}${p.gender ? `，${p.gender}生` : ""}` : "";
    return [who, talk, lively, emoji, humor, reach, drive, temper, ...quirks, follow].filter(Boolean).join("，");
  };
  // 口头禅不是句句都说：每 5 次回答里随机 3 次才告诉模型有口头禅，另外 2 次它不知道，就说不出来。
  // 剩下几次存在本机，刷新后接着数；存不了就每次按 3/5 的机会抽
  const QUIRK_IN = 3, QUIRK_OF = 5, QUIRK_KEY = "cw.quirk.turns";
  // 追问也一样按 5 次一轮抽：主动五档各几次（高冷 / 被动 / 正常不追问）
  const FOLLOW_IN = [0, 0, 0, 2, 3], FOLLOW_KEY = "cw.follow.turns";
  const SWEAR_IN = 3, SWEAR_KEY = "cw.swear.turns";
  // 每 QUIRK_OF 次里随机 n 次为真；一轮按档位分开存，换了档位就重新排
  const drawTurn = (key, n) => {
    if (!n) return false;
    let d = null;
    try { d = JSON.parse(localStorage.getItem(key)); } catch (e) { /* 读不到就重新排 */ }
    let turns = d?.n === n ? d.turns : null;
    if (!Array.isArray(turns) || !turns.length) {
      turns = Array.from({ length: QUIRK_OF }, (_, i) => i < n);
      for (let i = turns.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [turns[i], turns[j]] = [turns[j], turns[i]]; }
    }
    const on = !!turns.pop();
    try { localStorage.setItem(key, JSON.stringify({ n, turns })); } catch (e) { /* 存不下不影响这一次 */ }
    return on;
  };
  const withQuirk = () => drawTurn(QUIRK_KEY, QUIRK_IN);
  // 聊天里怎么称呼助手：人格选了男 / 女就是「他」「她」，没选或者还没有人格是「它」
  const ta = () => ({ 男: "他", 女: "她" })[Growth.load()?.gender] || "它";
  const pickOne = (list) => list[Math.floor(Math.random() * list.length)];
  // 玩游戏时的字幕带个性（QUIPS.game）：拿到东西、输了这些场合，按最突出的那项个性加一句口气。
  // 和口头禅一样不是句句都加（5 次里 3 次，drawTurn）；偶尔冒一句和场合无关的「抽风」话；最近用过的不再用。
  // 同一句只挑一次（按任务、第几步、原话记住），界面重画时不会变来变去
  const GAME_IN = 3, GAME_KEY = "cw.gamevoice.turns", gameSaid = new Map(), gameRecent = [];
  const fresh = (list) => {
    const left = list.filter((t) => !gameRecent.includes(t));
    const one = pickOne(left.length ? left : list);
    gameRecent.push(one);
    if (gameRecent.length > 12) gameRecent.shift();
    return one;
  };
  function gameSay(run, i, st) {
    if (!st?.moment) return st?.think || "";
    const key = `${run.id}:${i}:${st.think}`;
    if (gameSaid.has(key)) return gameSaid.get(key);
    const G = QUIPS.game || {}, p = Growth.load(), mood = Growth.moodOf(p) || "plain";
    let text = st.think;
    const f = st.facts || {};
    const fill = (t) => {  // 句式里用到的事实缺一个就不用这一句
      let ok = true;
      const out = t.replace(/\{(\w+)\}/g, (_, k) => { if (f[k] === undefined || f[k] === "") ok = false; return f[k] ?? ""; });
      return ok ? out : null;
    };
    const ways = (G.facts?.[st.moment] || []).filter((t) => fill(t));  // 按句式避开最近用过的（填好的句子分数都不同，比了也白比）
    if (ways.length) text = fill(fresh(ways));
    if (G.short?.includes(mood)) text = st.short || st.think;
    else {
      const set = G[mood]?.[st.moment] || G.plain?.[st.moment];  // 这种个性没写这个场合：用平常那套
      const often = (G.often || ["got"]).includes(st.moment);       // 一局几十次的才按 5 次 3 次；破纪录这种难得的每次都说
      if (set && (!often || drawTurn(GAME_KEY, GAME_IN))) {
        const pre = set.pre?.length ? fresh(set.pre) : "", post = set.post?.length ? fresh(set.post) : "";
        const r = Math.random();
        if (pre && post) text = r < 0.6 ? text + post : r < 0.75 ? pre + text : pre + text + post;  // 多半加在后面（包袱在后面），有时两头，偶尔只在前面
        else text = pre + text + post;
      }
      if (G.wild?.length && (G.wildAt || []).includes(st.moment) && Math.random() < (G.wildOdds?.[mood] ?? 0)) text = `${text.replace(/[，。！]$/, "")}。${fresh(G.wild)}`;
    }
    if ((p?.emoji ?? 5) <= 4) text = text.replace(/\s*\p{Extended_Pictographic}\uFE0F?/gu, "");  // 不爱用表情的不带表情
    gameSaid.set(key, text);
    if (gameSaid.size > 300) gameSaid.delete(gameSaid.keys().next().value);
    return text;
  }

  const fab = el(`<button class="assist-fab" type="button" aria-label="打开助手"></button>`);
  const assist = el(`<section class="dock-win assist-win" aria-label="助手" hidden>
    <header class="assist-head"><span class="assist-spark" aria-hidden="true">✦</span>助手<button class="icon-btn" type="button" data-close title="收起" aria-label="收起助手">${icon("x")}</button></header>
    <div class="assist-body" aria-live="polite"><div class="assist-empty"><span data-empty-line>说一句话，让它帮你做事</span><button class="assist-example" type="button" data-example>比如：打开 GitHub，给本项目点个赞</button></div></div>
    <footer class="assist-foot"><form class="assist-form"><input placeholder="让它做点什么…" aria-label="让它做点什么" autocomplete="off"><button class="assist-send" type="submit" aria-label="发送" disabled>${icon("up")}</button></form></footer>
  </section>`);
  const live = el(`<section class="dock-win live-win idle" aria-label="直播" hidden>
    <header class="live-head"><span class="live-dot"></span>直播<span class="tools">
      <span class="live-seg" role="group" aria-label="直播窗大小"><button type="button" data-size="side" title="并排" aria-label="并排小窗">${icon("side")}</button><button type="button" data-size="center" class="on" title="居中" aria-label="居中中窗">${icon("center")}</button><button type="button" data-full title="全屏" aria-label="全屏看直播">${icon("fullscreen")}</button></span><span class="live-sep"></span>
      <button class="icon-btn" type="button" data-min title="收起" aria-label="收起直播">${icon("minus")}</button></span></header>
    <canvas class="live-screen"></canvas>
  </section>`);
  const chip = el(`<button class="live-chip" type="button" hidden aria-label="打开直播"><span class="live-dot"></span>直播</button>`);
  const snap = el(`<div class="live-snap" hidden></div>`);
  // 全屏看直播：画面铺满，底下一个输入框，上面是字幕（做完的两步、正在做的这一步、两行思考逐字打出）。
  // 点输入框右边的聊天按钮，聊天窗从右边推出来、画面往左让；点画面收回。Esc 退出全屏
  const fsBar = el(`<form class="fs-bar" hidden><span class="fs-ava"></span><input autocomplete="off" aria-label="让它做点什么"><button class="assist-send" type="submit" aria-label="发送" disabled>${icon("up")}</button><span class="fs-sep"></span><button class="icon-btn fs-chat" type="button" title="聊天" aria-label="打开聊天">${icon("chat")}</button></form>`);
  const fsCap = el(`<div class="fs-cap" hidden aria-live="polite"><div class="fs-done d2"></div><div class="fs-done d1"></div><div class="fs-now"><i class="fs-spin"></i><i class="fs-end"></i><span></span></div><div class="fs-win"><div class="fs-txt"></div></div></div>`);
  const fsInput = fsBar.querySelector("input"), fsSend = fsBar.querySelector(".assist-send");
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
    const fsStop = !fsInput.value.trim() && !!S.run && active(S.run.data);
    if (fsSend.dataset.kind !== (fsStop ? "stop" : "send")) {
      fsSend.dataset.kind = fsStop ? "stop" : "send";
      fsSend.innerHTML = icon(fsStop ? "square" : "up", fsStop ? "solid" : "");
      fsSend.setAttribute("aria-label", fsStop ? "停下" : "发送");
    }
    fsSend.disabled = !fsStop && !fsInput.value.trim();
  }
  input.addEventListener("input", syncSend);
  fsInput.addEventListener("input", syncSend);
  const assistHead = assist.querySelector(".assist-head");
  const canvas = live.querySelector("canvas");
  const head = live.querySelector(".live-head");

  const S = { full: false, chat: false, ratio: 16 / 9, open: false, liveOpen: false, run: null, moved: null, ripples: [], image: null, cursor: null, label: null, queue: [] };

  // ---------- 位置 ----------
  // 直播窗默认大，在页面居中；可以缩小成和助手窗并排、一样高
  const TOP = 52;  // 顶栏高度
  const room = () => innerWidth - ASSIST_W - 16 - GAP - 16;
  // 窗口比例跟着虚拟屏的画面走（加上标题栏），上下左右都没有黑边；虚拟屏的比例跟着你的屏幕，第一帧到了才知道
  const CHROME = 2;  // 窗口上下、左右的边框合计
  const HEAD = 46;
  const fitWidth = (h) => Math.round((h - HEAD - CHROME) * S.ratio) + CHROME;
  const fitHeight = (w) => Math.round((w - CHROME) / S.ratio) + HEAD + CHROME;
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
    if (S.full) { fitCanvas(); return; }  // 全屏时大小由样式定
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
    document.body.classList.toggle("live-full", S.full);
    document.body.classList.toggle("live-chat", S.full && S.chat);
    if (S.full) { live.hidden = false; assist.hidden = !S.chat; fab.hidden = true; chip.hidden = true; }
    fsBar.hidden = !S.full || S.chat;
    if (fsInput.placeholder !== input.placeholder) fsInput.placeholder = input.placeholder;
    const ava = face(m || { portrait: "🤖" });
    if (fsAva.innerHTML !== ava) fsAva.innerHTML = ava;
    syncSend();
    if (S.liveOpen) { placeLive(); wake(); }
  }
  Greet.bind(fab, () => me()?.move ?? 0, (from) => enterChat(from));  // 按住放招，单击照常打开
  const working = () => !!S.run && active(S.run.data);
  fab.addEventListener("click", () => enterChat(bubbleSpot(), Greet.poke(working())));
  assist.querySelector("[data-close]").addEventListener("click", leaveChat);
  live.querySelector("[data-min]").addEventListener("click", () => { S.liveOpen = false; S.liveClosedByUser = true; saveView(); sync(); });
  chip.addEventListener("click", () => { S.liveOpen = true; S.liveClosedByUser = false; saveView(); sync(); });
  // 三格切换：并排小窗 / 居中中窗 / 全屏，现在是哪种就亮哪格
  live.querySelectorAll("[data-size]").forEach((b) => b.addEventListener("click", () => {
    const small = b.dataset.size === "side";
    if (small !== !!S.small) {
      S.small = small;
      S.moved = null;  // 换大小后回到这个大小的默认位置
      live.querySelectorAll("[data-size]").forEach((x) => x.classList.toggle("on", x === b));
      saveView();
    }
    if (!S.open) { S.open = true; S.openedAt = Date.now(); keepOpen(true); }  // 和全屏一样：切过去就能接着说话
    sync();
    input.focus();
  }));
  addEventListener("resize", () => { if (S.liveOpen) placeLive(); });

  // ---------- 全屏 ----------
  const fsAva = fsBar.querySelector(".fs-ava");
  function setFull(on) {
    if (on === S.full) return;
    S.full = on;
    S.chat = false;
    if (on) {
      S.liveOpen = true;
      S.liveClosedByUser = false;
      saveView();
      fsInput.value = input.value;  // 没打完的字带过去
      input.value = "";
      document.documentElement.requestFullscreen?.().catch(() => { /* 浏览器不让：照样铺满这一页 */ });
    } else {
      if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
      input.value = fsInput.value || input.value;
      fsInput.value = "";
      S.open = true;  // 退出后接着在聊天窗里说话
      S.openedAt = Date.now();
      keepOpen(true);
    }
    sync();
    renderCap();
    (on ? fsInput : input).focus();  // 全屏时在底下的输入框，退出后在聊天窗的输入框，打字不用先点
  }
  // 聊天窗从右边推出来，画面往左让；收回时画面再铺满
  function setChat(on) {
    if (!S.full || on === S.chat) return;
    S.chat = on;
    if (on) { S.open = true; S.openedAt = Date.now(); }
    sync();
    renderCap();
    if (on) { body.scrollTop = body.scrollHeight; input.focus(); } else fsInput.focus();
  }
  live.querySelector("[data-full]").addEventListener("click", () => setFull(true));
  document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && S.full) setFull(false); });
  addEventListener("keydown", (e) => { if (e.key === "Escape" && S.full) setFull(false); });
  canvas.addEventListener("click", () => setChat(false));
  fsBar.querySelector(".fs-chat").addEventListener("click", () => setChat(true));
  fsBar.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = fsInput.value.trim();
    if (!text) {
      if (fsSend.dataset.kind === "stop") { fsSend.disabled = true; fetch("/api/assistant/stop", { method: "POST" }).catch(() => {}); }
      return;
    }
    fsInput.value = "";
    syncSend();
    start(text);
  });
  // 字幕：做完的两步越往上越淡，正在做的这一步在小胶囊里，下面两行是它的想法，一个字一个字打出来，打满两行往上推一行
  const CAP_CPS = 40;  // 和聊天里打字一样快
  const cap = { key: "", text: "", n: 0, timer: 0 };
  const capTxt = fsCap.querySelector(".fs-txt"), capWin = fsCap.querySelector(".fs-win");
  function paintCap() {
    capTxt.textContent = cap.text.slice(0, cap.n);
    if (cap.n < cap.text.length) capTxt.append(el(`<span class="fs-caret"></span>`));
    capTxt.style.transform = `translateY(${-Math.max(0, capTxt.scrollHeight - capWin.clientHeight)}px)`;
  }
  function typeCap() {
    cap.n = Math.min(cap.text.length, cap.n + 1);
    paintCap();
    if (cap.n >= cap.text.length) { clearInterval(cap.timer); cap.timer = 0; }
  }
  function renderCap() {
    const d = S.run?.data;
    const show = S.full && !S.chat && !!d && (doing(d) || d.status === "waiting" || !active(d));
    fsCap.hidden = !show;
    if (!show) return;
    const steps = d.steps || [];
    const acting = d.status === "running" && d.phase === "act" && steps.length > 0;
    const before = acting ? steps.slice(0, -1) : steps;
    const doneLine = (st) => (st ? `${st.failed ? "✕" : "✓"} ${st.name}` : "");
    fsCap.querySelector(".d1").textContent = doneLine(before[before.length - 1]);
    fsCap.querySelector(".d2").textContent = doneLine(before[before.length - 2]);
    const ended = !active(d);
    const title = acting ? steps[steps.length - 1].doing || steps[steps.length - 1].name  // 在等模型：「思考中」
      : d.status === "waiting" ? "等你回答"
        : ended ? { done: "做完了", failed: "没做成", stopped: "已停下" }[d.status] || "做完了"
          : steps.length || !d.task ? "思考中" : "规划中";
    fsCap.querySelector(".fs-now span").textContent = title;
    fsCap.classList.toggle("ended", ended);
    const end = ended ? ({ failed: "failed", stopped: "stopped" }[d.status] || "done") : "";
    const mark = fsCap.querySelector(".fs-end");  // 做完以后不再闪：只有这个小图标带颜色，字和胶囊不变
    if (mark.dataset.st !== end) { mark.dataset.st = end; mark.innerHTML = end ? icon({ done: "check", failed: "x", stopped: "stop" }[end]) : ""; }
    const raw = d.status === "waiting" || ended ? (d.status === "failed" ? [d.error?.replace(/[。.]$/, ""), d.hint].filter(Boolean).join("。") : d.note) || "" : gameSay(d, steps.length - 1, steps[steps.length - 1]) || "";
    const text = toYou(raw.replace(/^⟲ /, ""));
    if (text !== cap.text) {
      const goOn = text.startsWith(cap.text) && cap.text;  // 同一段想法变长了：接着打，不从头来
      cap.text = text;
      if (!goOn) {
        cap.n = 0;
        capTxt.style.transition = "none";
        capTxt.style.transform = "none";
        void capTxt.offsetHeight;
        capTxt.style.transition = "";
      }
      if (calmMotion()) cap.n = text.length;
      paintCap();
    }
    if (!cap.timer && cap.n < cap.text.length) cap.timer = setInterval(typeCap, 1000 / CAP_CPS);
  }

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
  // 想法是对着你说的：模型偶尔还是会写「用户」，显示时改成「你」（「用户名」是界面上的字，不动）
  const toYou = (t) => (t || "").replace(/用户(?!名)/g, "你");
  const thinkHtml = (t) => (t?.startsWith("⟲ ") ? `${icon("replay", "think-ic")}${esc(t.slice(2))}` : esc(toYou(t)));
  // 干活时插的话（读到了的）：一行灰字记在链里，气泡没了也查得到。回答它问的问题照常在聊天框里
  const talkRow = (t) => `<div class="assist-node talk"><div class="assist-step"><span class="mark">${icon("chat")}</span>你：${esc(t.you)}</div>${
    t.reply ? `<div class="assist-think">${ta()}：${esc(t.reply)}</div>` : ""}</div>`;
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
        const doing = st.doing || "操作中";  // 游戏控制器在等模型：「思考中」
        return `<div class="assist-node now" role="status" aria-label="${esc(doing)}" style="--spin-at:${ago}"><div class="assist-step"><span class="mark"><span class="assist-spin sm"></span></span>${esc(st.name)}<small>${esc(doing)}</small></div><div class="assist-think">${thinkHtml(gameSay(d, i, st))}</div></div>${after}`;
      }
      const bad = st.failed || (d.status === "failed" && last);
      const stopped = d.status === "stopped" && last;
      const state = bad ? "bad" : stopped ? "stopped" : "done";
      // 一条细灰线串起状态图标。不编号：步数和顺序都是走出来的
      const mark = bad ? "✕" : stopped ? "■" : "✓";
      const t = st.sec != null ? `<small>${st.sec.toFixed(1)}s</small>` : "";  // 刚想好的这一步还没用时：下一步开始才算得出来
      const think = (running && last) || st.failed ? `<div class="assist-think">${thinkHtml(gameSay(d, i, st))}</div>` : "";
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
    if (d.status === "waiting") return chainHtml({ ...d, status: "done", steps: d.steps.slice(run.base || 0) });
    if (d.status === "running") {
      const base = run.base || 0;
      // 还不知道是聊一句还是要干活：先只显示「思考中…」，真做了第一步才变成任务卡片（开场白、计时、思考链）
      if (!doing(d)) return `<div class="assist-steps">${thinking("think")}</div>`;
      d = { ...d, steps: d.steps.slice(base) };
      d.base = base;
      return `<div class="assist-title"><span>${me() ? esc(run.line || (run.line = pickOne(QUIPS.assistant.moods?.[Growth.moodOf(Growth.load())]?.working || QUIPS.assistant.voices[Growth.voiceOf(Growth.load())]?.working || QUIPS.assistant.working))) : "正在规划……"}</span><small data-sec>${secOf(run)} 秒</small></div>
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
  // 像真人连着发几条：回答里空一行就是下一条，一条一个气泡，上一条打完停一下再发下一条（split）。
  // 最多 BUBBLES 条，多的并进最后一条；它问你的问题、出错和停下的说明不拆
  const BUBBLES = 4, BUBBLE_GAP = 500;
  const bubbles = (text) => {
    const parts = text.split(/\n\s*\n/).map((x) => x.trim()).filter(Boolean);
    return parts.length > BUBBLES ? [...parts.slice(0, BUBBLES - 1), parts.slice(BUBBLES - 1).join("\n")] : parts;
  };
  function note(text, cls = "", run = null, split = false) {
    body.querySelector(".assist-empty")?.remove();
    const parts = split && !cls ? bubbles(text) : [text];
    // 先把位置都占好（还没轮到的藏着）：中间你又发了话，也不会插到这几条当中
    const nodes = parts.map((_, i) => { const n = el(`<div class="assist-result ${cls}"></div>`); n.hidden = i > 0; place(n, run); return n; });
    const all = () => nodes.forEach((n, i) => { n.hidden = false; n.textContent = parts[i]; });
    if (cls || restoring || calmMotion() || [...text].length < 2) { all(); body.scrollTop = body.scrollHeight; return; }
    let tick = 0, wait = 0, done = false;
    const type = (i) => {
      const n = nodes[i], chars = [...parts[i]];
      let shown = 0;
      n.hidden = false;
      tick = setInterval(() => {  // 25 毫秒一个字
        const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
        shown = Math.min(chars.length, shown + 1);
        n.textContent = chars.slice(0, shown).join("");
        if (keep) body.scrollTop = body.scrollHeight;
        if (shown < chars.length) return;
        clearInterval(tick);
        if (i + 1 < nodes.length) wait = setTimeout(type, BUBBLE_GAP, i + 1); else done = true;
      }, 25);
    };
    type(0);
    nodes.forEach((n) => n.addEventListener("click", () => { if (done) return; done = true; clearInterval(tick); clearTimeout(wait); all(); }, { once: true }));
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
  // 「显示操作效果」关着：系统箭头直接滑过去（先慢后快再慢，带一点弧度）
  const CURSOR_MS = 220;
  const ease = (p) => (p < 0.5 ? 4 * p * p * p : 1 - (-2 * p + 2) ** 3 / 2);
  function moveCursor(x, y) {
    const c = S.cursor;
    if (c && !c.keys && c.x === x && c.y === y) return;
    const from = c ? cursorNow(performance.now()) : { x: x - 0.04, y: y + 0.05 };
    S.cursor = { x, y, fromX: from.x, fromY: from.y, t: performance.now(), born: c ? c.born : performance.now() };
  }
  // 开着：绿色光标照着后台算好的路线游（step.glide：x、y 是 0–1，t 是秒；路线和快慢在 flow/glide.py）。
  // 游的时候尖朝前、轻轻摆尾（不拖尾迹，用户的决定）；到了往前冲过一点再弹回停稳；停着时轻轻浮
  function glideTo(keys, key) {
    const c = S.cursor;
    if (c?.key === key) return;
    S.cursor = { keys, key, t: performance.now(), born: c ? c.born : performance.now(), dir: c?.dir ?? null, last: null };
  }
  function cursorNow(now) {
    const c = S.cursor;
    if (c.keys) {
      const ks = c.keys, el = (now - c.t) / 1000, end = ks[ks.length - 1][2];
      if (el >= end) return { x: ks[ks.length - 1][0], y: ks[ks.length - 1][1], p: 1, still: el - end };
      let k = 1;
      while (k < ks.length - 1 && ks[k][2] < el) k++;
      const [x0, y0, t0] = ks[k - 1], [x1, y1, t1] = ks[k], r = (el - t0) / ((t1 - t0) || 1);
      return { x: x0 + (x1 - x0) * r, y: y0 + (y1 - y0) * r, p: el / end, still: -1 };
    }
    const p = Math.min(1, (now - c.t) / CURSOR_MS), e = ease(p);
    const bend = Math.sin(Math.PI * e) * 0.12;
    const dx = c.x - c.fromX, dy = c.y - c.fromY;
    return { x: c.fromX + dx * e - dy * bend, y: c.fromY + dy * e + dx * bend, p };
  }
  const DART_COLOR = "rgb(47,201,142)";
  const TIP_REST = -Math.PI / 2 - 0.36;  // 形状里箭头尖朝的方向（左上偏上）：停着、刚出现时就这样
  const DART = (() => {  // 三角「飞镖」的轮廓（贝塞尔：点、进来的手柄、出去的手柄），绕点击点转 20° 让左边竖直
    const raw = [[[55, 30], [0, 0], [-7, -2]], [[43, 41], [-1, -8], [0, 0]], [[64, 98], [0, 0], [3, 8]], [[77, 99], [-4, 7], [0, 0]],
      [[86, 79], [0, 0], [2, -4]], [[95, 70], [-4, 2], [0, 0]], [[108, 63], [0, 0], [7, -4]], [[107, 50], [7, 3], [0, 0]]];
    const a = 20 * Math.PI / 180, c = Math.cos(a), s = Math.sin(a), turn = ([x, y]) => [x * c - y * s, x * s + y * c];
    return raw.map(([v, ti, to]) => [turn([v[0] - 55, v[1] - 30]), turn(ti), turn(to)]);
  })();
  function drawDart(ctx, x, y, rot, s) {
    const k = 0.27 * s;
    ctx.save(); ctx.translate(x, y); ctx.rotate(rot); ctx.scale(k, k);
    ctx.beginPath(); ctx.moveTo(...DART[0][0]);
    DART.forEach((a, i) => { const b = DART[(i + 1) % DART.length]; ctx.bezierCurveTo(a[0][0] + a[2][0], a[0][1] + a[2][1], b[0][0] + b[1][0], b[0][1] + b[1][1], b[0][0], b[0][1]); });
    ctx.closePath(); ctx.shadowColor = DART_COLOR; ctx.shadowBlur = 26 * k; ctx.fillStyle = DART_COLOR; ctx.fill();
    ctx.shadowBlur = 0; ctx.lineWidth = 5; ctx.strokeStyle = "#fff"; ctx.lineJoin = "round"; ctx.stroke(); ctx.fill();
    ctx.restore();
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
      if (last.glide?.length) glideTo(last.glide, `${d.steps.length}|${last.glide[0]}|${last.glide[last.glide.length - 1]}`);
      else moveCursor(last.at[0], last.at[1]);
    }
    // 这次才按下去的每一步都放波纹和声音：连着点时两次更新之间可能按了好几下，只看最后一步会漏掉前面那几下（偶尔没声音）
    for (let i = Math.max(0, (before?.steps.length || 1) - 1); i < d.steps.length; i++) {
      const st = d.steps[i];
      if (!st.hit || before?.steps[i]?.hit) continue;
      if (st.at && st.action === "click") S.ripples.push({ x: st.at[0], y: st.at[1], t: performance.now() });  // 到位、真的按下去才有
      if (!st.keys?.length) play(st);  // 点击、按键、滚动都有声音
    }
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
      tell(run, d);
      if (d.status === "stopped") {  // 你点了停下：排着队的那几句也不做了
        for (const q of S.queue.splice(0)) { q.tag.textContent = "已停下，没回"; }
      }
      // 虚拟显示器留着（设置里保留）：直播窗和画面都留着。不留：收完最后一帧再收起直播窗
      if (!d.kept) setTimeout(() => { if (S.run === run) { closeStream(); hideLive(run); } }, LIVE_LINGER_MS);
    }
    sync();
    renderCap();
    wake();
  }
  // 一件事做完了：把回答（或停下、出错的说明）写在它的卡片后面；做成了流程再给个链接
  function tell(run, d) {
    run.told = true;
    if (d.status === "done") {
      note(d.note || "做完了。", "", run, true);
      if (d.flow_id) {
        place(el(`<a class="assist-link" href="/?flow=${encodeURIComponent(d.flow_id)}">打开流程 ›</a>`), run);
        body.scrollTop = body.scrollHeight;
      }
    }
    else if (d.status === "stopped" && d.note) note(d.note, "stopped", run);
    else if (d.status === "failed") note(`${d.error}${d.hint ? `${/[。！？]$/.test(d.error) ? "" : "。"}${d.hint}` : ""}`, "stopped", run);
  }
  // 任务结束：结果已经写在聊天窗里，直播窗看完最后一帧就自己收起。你正指着它、拖着它就等你松开
  function hideLive(run) {
    if (S.run !== run || !S.liveOpen || active(run.data) || S.full) return;  // 全屏时留着，你自己退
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
      const seq = S.frameSeq = (S.frameSeq || 0) + 1;
      const img = await createImageBitmap(e.data);
      if (seq < (S.shownSeq || 0)) { img.close?.(); return; }  // 解码有快有慢：晚到的旧帧不盖新帧
      S.shownSeq = seq;
      S.image?.close?.();
      S.image = img;
      const ratio = img.width / img.height;
      if (Math.abs(ratio - S.ratio) > 0.01) { S.ratio = ratio; if (S.liveOpen) placeLive(); }
      drawLive();
    };
    ws.onclose = () => { S.ws = null; if (active(S.run?.data)) setTimeout(openStream, 1000); };
    S.ws = ws;
  }
  function cardOf(card, data) {
    const run = { id: data.id, card, tail: card, data, open: false, secAt: performance.now() };
    card.addEventListener("click", (e) => {  // 每张卡片管自己的展开，回看旧任务也行
      if (!e.target.closest("[data-toggle]")) return;
      run.open = !run.open;
      card.innerHTML = cardHtml(run);
    });
    card.innerHTML = cardHtml(run);
    return run;
  }
  // 这次启动以来做完的一件事：你说的话、收起的卡片、它的回答，照原样直接显示
  function pastRun(d) {
    body.querySelector(".assist-empty")?.remove();
    if (d.text) {
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = d.text;
      body.append(you);
    }
    const card = el(`<div class="assist-card"></div>`);
    body.append(card);
    tell(cardOf(card, d), d);
  }
  // 聊天记录在后台留到程序重启：打开、刷新、换页都照着重画，和模型记得的一致
  let restoring = false;
  async function restore() {
    let items = [];
    try { items = (await (await fetch("/api/assistant/transcript")).json()).items || []; } catch { return; }
    restoring = true;
    for (const e of items) {
      if (e.kind === "reach") note(e.text, "", null, true);
      else pastRun(e.run);
    }
    restoring = false;
    body.scrollTop = body.scrollHeight;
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
    const keptLive = S.liveOpen && !!S.run?.data?.kept;  // 上一件留着虚拟显示器：直播窗不收，接着看
    const run = cardOf(card, data || { id, text, status: "running", steps: [], sec: 0 });
    S.run = run;
    S.ripples = [];
    S.cursor = null;
    S.label = null;
    S.typed = null;
    if (!S.full && !keptLive) { S.image?.close?.(); S.image = null; }  // 接着看同一块屏（全屏、留着的）：旧画面留到新的一帧到，不黑一下
    body.scrollTop = body.scrollHeight;
    // 新任务先不开直播窗：真开了虚拟屏才出现（onState），只是聊天不开。全屏着、留着的就一直开着。
    // 换页、刷新时接手的任务虚拟屏早就开着了（onState 等不到「刚开出来」那一刻）：照你上次的选择直接开
    S.liveOpen = S.full || keptLive || (!!data?.live && !S.liveClosedByUser && room() >= MIN_LIVE_W);
    openStream();
    sync();
    renderCap();
  }
  // 你在干活时插的话：从发送键上方冒出来（尖角对着发送键），念完收走（不进聊天记录）。收走了才 resolve：它这时才开口
  let speaking = Promise.resolve();
  function mine(text) {
    document.querySelectorAll(".assist-mine").forEach((n) => n.remove());
    const b = el(`<div class="greet-bubble assist-mine" role="status"></div>`);
    b.textContent = text;
    document.body.append(b);
    const bar = S.full && !S.chat;  // 全屏时冒在底下那个输入框上方
    const box = (bar ? fsBar : assist.querySelector(".assist-form")).getBoundingClientRect();
    const send = (bar ? fsSend : sendBtn).getBoundingClientRect();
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
  // 干活时它回话从哪个头像冒、点气泡做什么。全屏、聊天窗收着：右下角头像藏起来了，冒在底栏左边的头像上，点它推出聊天窗
  function talkFace() {
    if (S.full && !S.chat) return [fsAva, () => setChat(true)];
    return S.open ? [assist.querySelector(".assist-me"), () => {}] : [fab.querySelector(".assist-face"), (spot) => enterChat(spot)];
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
      if (!t.reply || !active(d) || !me()) return;  // 没回这句、活干完了（回答在聊天框的结果里）：不冒「收到」这种空话
      speaking.then(() => {  // 你的话还没说完，它不抢话
        const [face, open] = talkFace();
        Greet.ack(face, face, open, t.reply);
      });
    });
  }
  async function start(text, flow = "") {
    let r;
    heardYou();
    S.sending = true;  // 发出去到显示之间，别让「跟上」抢先显示一遍
    setTimeout(() => { S.sending = false; }, FOLLOW_MS);
    try {
      r = await fetch("/api/assistant/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, flow, persona: personaLine(), grit: Growth.load()?.grit ?? null }) });
    } catch (e) { note("连不上工作室。确认它还开着，再试一次。", "stopped"); return; }
    const j = await r.json().catch(() => ({}));
    if (r.ok && S.full && !S.chat && !j.steered) mine(text);  // 全屏时聊天窗收着：你说的话从输入框上方冒出来（插话本来就冒）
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
      mine(text);  // 不先回「等一下」：等模型想好了，直接回对应的那句（heard）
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
    // 点例子就直接发：点名项目自带的流程，照存好的步骤做（判断着做），不经过模型
    if (e.target.closest("[data-example]")) start("打开 GitHub，给本项目点个赞", "给本项目点个赞");
  });
  // 刷新页面时任务还在跑：接着看
  // 任务不管从哪发起（别的页面、定时、命令），开着的这一页都跟上：对话、直播、音效、特效都在这里
  const follow = () => fetch("/api/assistant/state").then((r) => r.json()).then(({ run }) => {
    if (active(run) && !S.sending && S.run?.id !== run.id) { S.open = true; S.openedAt = Date.now(); addRun(run.id, run.text, run); }
    else if (run?.kept && !active(run) && !S.run && !S.ws) {  // 刷新、换页时虚拟显示器还留着：直播窗接着放
      S.run = { id: run.id, data: run, card: document.createElement("div") };
      S.liveOpen = !S.liveClosedByUser && room() >= MIN_LIVE_W;
      openStream();
      sync();
    }
  }).catch(() => { /* 连不上时等你发指令再说 */ });
  restore().finally(follow);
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
    ctx.imageSmoothingQuality = "high";  // 放大到全屏时字边更清楚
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
    if (running && pos && S.cursor.keys) {  // 绿色光标
      const c = S.cursor, px = X(pos.x), py = Y(pos.y);
      const sp = c.last ? Math.hypot(px - c.last[0], py - c.last[1]) : 0;  // 这一帧挪了多少（画布像素）
      if (pos.still < 0 && sp > 0.3 * dpr) c.dir = Math.atan2(py - c.last[1], px - c.last[0]);
      c.last = [px, py];
      const w = Math.min(1, sp / (6 * dpr)), dir = c.dir ?? TIP_REST;
      let ox2 = 0, oy2 = 0, tilt = 0;
      if (pos.still >= 0 && pos.still < 0.4) { const o = 6 * dpr * Math.exp(-pos.still / 0.1) * Math.sin(pos.still * Math.PI * 2 / 0.26); ox2 = Math.cos(dir) * o; oy2 = Math.sin(dir) * o; }  // 冲过一点点再弹回（只是样子，按的是目标）
      if (pos.still > 0.3) { const fa = Math.min(1, (pos.still - 0.3) / 0.6), ang = (pos.still - 0.3) / 4 * Math.PI * 2; ox2 = Math.sin(ang) * 2 * dpr * fa; oy2 = -Math.sin(ang * 2) * 1.5 * dpr * fa; tilt = Math.sin(ang) * 0.03 * fa; }  // 停着轻轻浮
      ctx.save(); ctx.globalAlpha = Math.min(1, (now - c.born) / 200);
      drawDart(ctx, px + ox2, py + oy2, dir - TIP_REST + Math.sin(now / 1000 * 8) * 0.07 * w + tilt, dpr);
      ctx.restore();
    } else if (running && pos) {  // 光标：系统的箭头图案，大小固定，不跟窗口放大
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
    if (S.full) return;  // 全屏时步骤名和思考在字幕里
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
    const moving = S.ripples.length || (S.cursor && n - S.cursor.t < CURSOR_MS) || (S.cursor?.keys && active(S.run?.data)) || labelAlive(n) || typedAlive(n);  // 绿色光标停着也轻轻浮
    if (!S.liveOpen || document.hidden || !moving) { drawLive(); return; }
    if (t >= nextAt) { nextAt = t + 1000 / FPS - 4; drawLive(); }
    raf = requestAnimationFrame(frame);
  }
  function wake() { if (!raf) raf = requestAnimationFrame(frame); }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) wake(); });

  document.body.append(snap, live, chip, assist, fab, fsCap, fsBar);
  // 换页时窗口开着就接着开着（同一个标签页里；不放动画，像没离开过）
  const OPEN_KEY = "cw.assist.open", VIEW_KEY = "cw.live.view";
  // 直播窗：并排还是居中、你有没有点「收起」。换页、刷新都照你上次选的（关掉这个标签页才忘）
  function saveView() {
    try { sessionStorage.setItem(VIEW_KEY, JSON.stringify({ small: !!S.small, closed: !!S.liveClosedByUser })); } catch { /* 隐私模式：换页回到默认 */ }
  }
  try {
    const v = JSON.parse(sessionStorage.getItem(VIEW_KEY) || "null");
    if (v) {
      S.small = !!v.small;
      S.liveClosedByUser = !!v.closed;
      live.querySelectorAll("[data-size]").forEach((x) => x.classList.toggle("on", x.dataset.size === (S.small ? "side" : "center")));
    }
  } catch { /* 读不到就用默认 */ }
  const keepOpen = (on) => { try { sessionStorage.setItem(OPEN_KEY, on ? "1" : ""); } catch { /* 隐私模式：换页就收起 */ } };
  try { if (sessionStorage.getItem(OPEN_KEY)) { S.open = true; S.openedAt = Date.now(); } } catch { /* 同上 */ }
  sync();

  // 页面上的按钮叫助手（Assistant.open("提示语")），或者链接带 ?assistant=提示语：打开助手，提示语放进输入框
  function openWith(hint) {
    S.open = true;
    S.openedAt = Date.now();
    keepOpen(true);
    sync();
    input.placeholder = hint || input.placeholder;
    input.focus();
  }
  window.Assistant = { open: openWith };
  const params = new URLSearchParams(location.search);
  if (params.has("assistant")) {
    openWith(params.get("assistant"));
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
    keepOpen(true);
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
    if (S.full) { setChat(false); return; }
    const finish = () => { S.open = false; keepOpen(false); sync(); fab.focus(); };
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
  // ---------- 主动找你说话：个性里「主动」那一格定多勤（高冷 / 被动 / 正常 / 主动 / 黏人）。
  // 只在作息的在线时间、页面开着、手上没活、你有一阵没说话时；它说了你没回，就不再说 ----------
  const REACH_DAY = [0, 1, 1, 2, 4];          // 每天最多几次
  const REACH_GAP_H = [0, 24, 6, 3, 1.5];     // 两次至少隔几小时
  const REACH_QUIET_MS = 20 * 60 * 1000;      // 你这么久没跟它说话才开口
  const REACH_TICK = 60 * 1000, REACH_CHANCE = 1 / 15;  // 每分钟看一次，合适时也按机会开口，不卡整点
  const REACH_KEY = "cw.reach";               // {day, n, at, waiting, morning, night}，存不了就只在这一页里算
  let saidAt = Date.now(), reachMem = {}, reaching = false;
  const reachLog = () => { try { return JSON.parse(localStorage.getItem(REACH_KEY)) || {}; } catch { return reachMem; } };
  const reachSave = (r) => { reachMem = r; try { localStorage.setItem(REACH_KEY, JSON.stringify(r)); } catch { /* 隐私模式 */ } };
  function heardYou() {
    saidAt = Date.now();
    const r = reachLog();
    if (r.waiting) reachSave({ ...r, waiting: false });
  }
  // 这时候该不该开口、为什么开口（morning 早上问候 / night 深夜关心 / care 随口关心）；不该就是 null
  function reachWhy(p, now) {
    const weekend = now.getDay() === 0 || now.getDay() === 6;
    const hours = (weekend ? p.rest : p.work) || [], h = now.getHours();
    if (!hours.includes(h)) return null;
    const tier = Math.ceil(Math.max(1, Math.min(10, p.reach ?? 5)) / 2) - 1;
    const r = reachLog(), today = now.toDateString();
    const n = r.day === today ? r.n || 0 : 0;
    if (!REACH_DAY[tier] || r.waiting || n >= REACH_DAY[tier]) return null;
    if (r.at && now - r.at < REACH_GAP_H[tier] * 3600e3) return null;
    const first = Math.min(...hours);
    if (h < 11 && h <= first + 1 && r.morning !== today) return "morning";
    if ((h >= 23 || h < 4) && tier >= 2 && r.night !== today) return "night";
    return tier >= 3 ? "care" : null;  // 被动只问早，正常问早和晚，主动、黏人随时关心
  }
  async function reachOut() {
    const p = Growth.load();
    if (!p || reaching || document.hidden || S.queue.length || input.value.trim()) return;
    if ((S.run && active(S.run.data)) || Date.now() - saidAt < REACH_QUIET_MS) return;
    const now = new Date(), why = reachWhy(p, now);
    if (!why || Math.random() > REACH_CHANCE) return;
    reaching = true;
    let text = null;
    try {
      const r = await fetch("/api/assistant/reach", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ why, persona: personaLine() }) });
      text = r.ok ? (await r.json()).text : null;
    } catch { /* 连不上就不说 */ }
    reaching = false;
    if (!text || (S.run && active(S.run.data)) || Date.now() - saidAt < REACH_QUIET_MS) return;  // 问模型的时候你开口了：不插嘴
    const r = reachLog(), today = now.toDateString();
    reachSave({ ...r, day: today, n: (r.day === today ? r.n || 0 : 0) + 1, at: +now, waiting: true, [why === "care" ? "care" : why]: today });
    note(text, "", null, true);
    if (!S.open) {  // 窗口收着：头像点个头冒个气泡，点气泡打开聊天
      const face = fab.querySelector(".assist-face");
      if (face) Greet.ack(face, face, (spot) => enterChat(spot), bubbles(text)[0]);
    }
  }
  setInterval(reachOut, REACH_TICK);

  // 进页面打个招呼。等第一次状态同步：正在干活就不打扰。第一次来有新手引导，等它结束
  const greet = () => {
    const m = me();
    if (!S.open && !(S.run && active(S.run.data))) Greet.play(fab, m ? m.move : 0, enterChat);
  };
  if (location.pathname.startsWith("/apps")) {  // 进门打招呼只在应用页：每个页面都招呼就烦了
    addEventListener("cw:tour-end", () => setTimeout(greet, 300));
    if (Tour.seen("cw.tour.apps")) setTimeout(greet, 700);
  }
})();
