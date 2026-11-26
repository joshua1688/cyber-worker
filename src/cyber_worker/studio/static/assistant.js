// 助手窗（固定右下角，和 Agent 对话）+ 直播窗（默认并排在它左边，只在页面内拖动，只用来看）。
// 直播窗放虚拟屏的真实画面。任务在 flow/live.py：先找能复用的流程，有就填上变量回放，没有才新建、边做边录。
// 每个页面都有（第一次做人格测试的 /init 除外）；聊天记录在后台，换页、刷新都还在。
(() => {
  if (location.pathname.startsWith("/init")) return;
  // 直播场景（/scene）：专用虚拟屏上的只读页面，录像和推流抓它。永远是全屏直播的样子，跟着你页面上的聊天开合和输入框
  const SCENE = location.pathname === "/scene";
  // 帮手自己的直播场景（/scene?worker=编号，录像用）：只跟这一个帮手，永远是全屏、聊天收着、输入栏空着
  const WORKER = SCENE ? new URLSearchParams(location.search).get("worker") || "" : "";
  const ONLY = WORKER ? `?worker=${encodeURIComponent(WORKER)}` : "";
  const GAP = 12;
  const SNAP = 80;  // 拖回原位附近多少像素就贴回去
  const HIT_ROWS = 3;  // 找到的片段超过这么多处：卡片里排成一格一格的拼图
  const JUMP_AT = 240;  // 离最底下多远（至少这么多、且超过一屏）出「回到最新消息」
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
  // 个性的每一条都是 10 格、两格一档：这一档对应的一句话（空的 = 中间档，不用特别说）。没设过的那条不提
  const said = (v, lines) => (v >= 1 && v <= 10 ? lines[Math.ceil(v / 2) - 1] : "");
  const TALK = ["话很少，一条消息说完，不分条", "短句为主，一般一条说完", "长短都有", "话比较多，爱分成几条发", "话很多，爱展开说，常常连发几条"];
  const LIVELY = ["语气冷淡", "语气平淡", "", "语气活泼", "语气很热闹"];
  const EMOJI = ["不用表情符号", "很少用表情符号", "偶尔带一个表情符号", "常带表情符号", "几乎每句都带表情符号"];
  const HUMOR = ["说话一本正经，不开玩笑、不玩梗", "很少开玩笑，基本不玩梗", "", "说话风趣，爱开玩笑，合适时带个网络流行梗", "句句想逗人：比喻、夸张、自嘲、吐槽、网络流行梗都用，梗只挑意思正好合这句话的"];
  const personaLine = () => {
    const p = Growth.load();
    if (!p) return "";
    const talk = said(p.talk, TALK);
    const lively = said(p.lively, LIVELY);
    const emoji = said(p.emoji, EMOJI);
    const humor = said(p.humor ?? 5, HUMOR);
    // 勤奋只管做事的劲头
    const drive = said(p.grit ?? 5, ["做事懒洋洋的", "做事有点懒散", "", "做事勤快", "做事有股死磕的劲"]);
    // 脾气：越往上火气越大。暴躁的粗口也按 5 次抽 3 次，不是句句都骂
    const tier = Math.ceil(Math.max(1, Math.min(10, p.temper ?? 5)) / 2);
    const temper = ["性子温顺，顺着用户说", "脾气温和，有不同意见也说得客气", "被损会怼回去一句，点到为止，不服软",
      "性子急，没耐心：嫌啰嗦、爱催，说话冲，不同意就直说",
      "脾气暴躁，一点就着：说话冲、骂骂咧咧、吐槽用户，但该做的事照做"][tier - 1];
    const swear = tier === 5 ? (drawTurn(SWEAR_KEY, SWEAR_IN) ? "可以骂粗口，骂狠一点也行" : "不骂粗口") : "";
    const quirks = withQuirk() ? (p.quirks || []).slice(0, 2).map((q) => `口头禅「${q}」`) : [];
    // 主动：越往上越爱找你说话。主动 / 黏人每 5 次回答里 2 / 3 次可以在答完以后顺口追问一句
    const reach = said(p.reach ?? 5, ["很高冷，只回人家说的，不多搭话", "比较被动，很少主动搭话", "", "比较主动：会主动问、主动关心人", "很主动、很黏人：爱主动找话题、问候、关心人"]);
    const follow = drawTurn(FOLLOW_KEY, FOLLOW_IN[Math.ceil((p.reach ?? 5) / 2) - 1] || 0) ? "这次答完可以顺口追问一句，或者问要不要帮忙做点什么" : "";
    // 名字和人格放最前面：问它是谁时照这个介绍自己
    const who = p.name ? `你叫「${p.name}」，是用户在人格测试里捏出来的打工人${p.typeName ? `，人格是「${p.typeName}」` : ""}${p.summary ? `（${p.summary}）` : ""}${p.gender ? `，${p.gender}生` : ""}` : "";
    // 每次都一样的在前；这一次抽到的开关（粗口、口头禅、追问）放在「\n这次：」后面，后台把它挪到消息最后，
    // 前面那一大段提示词每次都一样，模型服务的缓存才接得上（engine/chat.NOW_SEP）
    const now = [swear, ...quirks, follow].filter(Boolean);
    return [who, talk, lively, emoji, humor, reach, drive, temper].filter(Boolean).join("，") + (now.length ? `\n这次：${now.join("，")}` : "");
  };
  // 自动拟回复（监控读到新消息）用的人格：替你回别人，所以用你的名字、说话方式、兴趣、雷区和不理的人；
  // 不抽签（口头禅只说「偶尔用」，粗口不带），话量定字数上限。有变化才送给工作室
  const REPLY_CHARS = [15, 20, 30, 45, 60];
  const replyProfile = (p) => ({
    name: p.name || "",
    style: [said(p.talk, TALK), said(p.lively, LIVELY), said(p.emoji, EMOJI), said(p.humor ?? 5, HUMOR),
      (p.temper ?? 5) >= 7 ? "说话冲、直来直去" : (p.temper ?? 5) <= 4 ? "说话客气" : "",
      ...(p.quirks || []).slice(0, 2).map((q) => `偶尔用口头禅「${q}」`)].filter(Boolean).join("，"),
    interests: (p.likes || []).join("、"),
    boundaries: (p.noTopics || []).length ? `不聊${p.noTopics.join("、")}` : "",
    never: p.noPeople || [],
    max_chars: REPLY_CHARS[Math.ceil(Math.max(1, Math.min(10, p.talk ?? 5)) / 2) - 1],
  });
  const sendReplyProfile = () => {
    const p = Growth.load();
    if (!p) return;
    const body = JSON.stringify(replyProfile(p));
    try { if (localStorage.getItem("cw.replyProfile") === body) return; } catch { /* 存不了就每次送 */ }
    fetch("/api/review/persona", { method: "PUT", headers: { "Content-Type": "application/json" }, body })
      .then((r) => { if (r.ok) try { localStorage.setItem("cw.replyProfile", body); } catch { /* 下次再送 */ } })
      .catch(() => {});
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
    <footer class="assist-foot"><button class="assist-jump" type="button" hidden title="回到最新消息" aria-label="回到最新消息">${icon("down")}<span></span></button><form class="assist-form"><input placeholder="让它做点什么…" aria-label="让它做点什么" autocomplete="off"><button class="assist-send" type="submit" aria-label="发送" disabled>${icon("up")}</button></form></footer>
  </section>`);
  const live = el(`<section class="dock-win live-win idle" aria-label="直播" hidden>
    <header class="live-head"><span class="live-dot"></span>直播<span class="live-state"></span><span class="tools">
      <button class="go-live live-take" type="button" data-take hidden title="助手停下来，它正在用的窗口挪到你的屏幕上，你自己操作">✋ <span>我来操作</span></button>
      <button class="go-live" type="button" data-go hidden><i class="go-dot"></i><span>开播</span></button>
      <span class="live-seg" role="group" aria-label="直播窗大小"><button type="button" data-size="side" title="并排" aria-label="并排小窗">${icon("side")}</button><button type="button" data-size="center" class="on" title="居中" aria-label="居中中窗">${icon("center")}</button><button type="button" data-full title="全屏" aria-label="全屏看直播">${icon("fullscreen")}</button></span><span class="live-sep"></span>
      <button class="icon-btn" type="button" data-min title="收起" aria-label="收起直播">${icon("minus")}</button></span></header>
    <canvas class="live-screen"></canvas>
    <div class="lv-rest" hidden><span class="lr-p"><i></i>空闲中 · 等你说下一个目标</span><span class="lr-s"></span></div>
    <div class="live-held" hidden><div><span class="held-ico">🖐️</span><b>窗口在你的屏幕上</b>
      <small>弄好以后点「交还给助手」，它挪回来接着做。这段时间助手停着，不看画面。</small>
      <button type="button" class="btn primary" data-handback>交还给助手</button></div></div>
  </section>`);
  const chip = el(`<button class="live-chip" type="button" hidden aria-label="打开直播"><span class="live-dot"></span>直播</button>`);
  const snap = el(`<div class="live-snap" hidden></div>`);
  // 全屏看直播：画面铺满，底下一个输入框，上面是字幕（做完的两步、正在做的这一步、两行思考逐字打出）。
  // 点输入框右边的聊天按钮，聊天窗从右边推出来、画面往左让；点画面收回。Esc 退出全屏
  const fsBar = el(`<form class="fs-bar" hidden><span class="fs-ava"></span><input autocomplete="off" aria-label="让它做点什么"><button class="assist-send" type="submit" aria-label="发送" disabled>${icon("up")}</button><span class="fs-sep"></span><button class="icon-btn fs-chat" type="button" title="聊天" aria-label="打开聊天">${icon("chat")}</button></form>`);
  const fsCap = el(`<div class="fs-cap" hidden aria-live="polite"><div class="fs-done d2"></div><div class="fs-done d1"></div><div class="fs-now"><i class="fs-spin"></i><i class="fs-end"></i><span></span></div><div class="fs-win"><div class="fs-txt"></div></div></div>`);
  const fsInput = fsBar.querySelector("input"), fsSend = fsBar.querySelector(".assist-send");
  const body = assist.querySelector(".assist-body");
  // 停在最新处的时候，卡片里的图片晚一步加载出来把内容撑高了：接着停在最新处（你往上翻着看时不动）
  let atBottom = true;
  body.addEventListener("scroll", () => { atBottom = body.scrollHeight - body.scrollTop - body.clientHeight < 40; }, { passive: true });
  body.addEventListener("load", (e) => { if (e.target.tagName === "IMG" && atBottom) body.scrollTop = body.scrollHeight; }, true);
  // 往上翻远了：输入框上方出一个「回到最新消息」的圆按钮；翻上去时来了新消息，按钮上写「N 条新消息」（同常见聊天软件）
  const jump = assist.querySelector(".assist-jump");
  let unread = 0;
  const fromBottom = () => body.scrollHeight - body.scrollTop - body.clientHeight;
  function syncJump() {
    const far = fromBottom() > Math.max(JUMP_AT, body.clientHeight);
    if (fromBottom() < 40) unread = 0;
    jump.hidden = !far && !unread;
    jump.classList.toggle("news", unread > 0);
    jump.querySelector("span").textContent = unread ? `${unread} 条新消息` : "";
  }
  body.addEventListener("scroll", syncJump, { passive: true });
  new MutationObserver((list) => {
    if (fromBottom() >= 40) {  // 你在看上面：新来的（不算你自己说的）记一笔
      for (const m of list) for (const n of m.addedNodes) if (n.nodeType === 1 && !n.classList.contains("assist-you")) unread++;
    }
    syncJump();
  }).observe(body, { childList: true });
  jump.addEventListener("click", () => {
    const far = fromBottom() > body.clientHeight * 3;  // 很远：直接到（慢慢滚要滚好久），近的平滑滚过去
    const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    body.scrollTo({ top: body.scrollHeight, behavior: far || calm ? "auto" : "smooth" });
    unread = 0;
    syncJump();
  });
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
  // 建议的下一句（做完时模型给的 suggest）：输入框里灰着显示，Tab 填进去再发；你打了别的字、发了别的话就没了
  const boxes = [input, fsInput];
  function showSuggest(text) {
    S.suggest = text;
    for (const box of boxes) {
      box.dataset.placeholder ??= box.placeholder;
      box.placeholder = text;
      box.closest("form")?.classList.add("suggesting");
    }
  }
  function clearSuggest() {
    if (!S.suggest) return;
    S.suggest = "";
    for (const box of boxes) {
      if (box.dataset.placeholder != null) box.placeholder = box.dataset.placeholder;
      delete box.dataset.placeholder;
      box.closest("form")?.classList.remove("suggesting");
    }
  }
  for (const box of boxes) {
    box.addEventListener("keydown", (e) => {
      if (e.key !== "Tab" || e.shiftKey || box.value || !S.suggest || e.isComposing) return;
      e.preventDefault();
      box.value = S.suggest;
      clearSuggest();
      syncSend();
    });
    box.addEventListener("input", () => { if (box.value && box.value !== S.suggest) clearSuggest(); });
  }
  const assistHead = assist.querySelector(".assist-head");
  const canvas = live.querySelector("canvas");
  const head = live.querySelector(".live-head");

  const S = { full: false, chat: false, ratio: 16 / 9, open: false, liveOpen: false, run: null, moved: null, ripples: [], image: null, cursor: null, label: null, queue: [], runs: {}, workers: [] };

  // ---------- 帮手栏：两个以上帮手同时干活时才出现（一个就是平常的聊天）。一格 = 图标 + 简称；
  // 橙边 = 在等你回答，绿边 = 直播窗正放着它。放不下的收进「+N」。点一格：直播窗、字幕、思考链换成它的 ----------
  const strip = el(`<div class="wk-strip" hidden></div>`);
  assistHead.after(strip);

  const WK_SHOWN = 3;
  const stopBody = () => JSON.stringify({ worker: S.run?.data?.worker || "" });  // 停正看着的那个帮手
  const wkBusy = () => S.workers.filter((w) => w.status === "running" || w.status === "waiting");
  const wkTip = (w) => `${w.title} · ${w.status === "waiting" ? "在等你回答" : w.progress || "在干活"}`;
  // 另派的做完了：打勾；还没看过结果的再带个小圆点（看过、离开以后并回主助手，这一格就没了）
  const wkChip = (w, cls = "wk-chip") => {
    const done = w.side && !isBusy(w);
    return `<button class="${cls}${w.status === "waiting" ? " ask" : ""}${w.focus ? " on" : ""}${done ? " done" : ""}${done && !w.seen ? " new" : ""}" type="button" data-wk="${esc(w.id)}" title="${esc(done ? `${w.title}（做完了${w.seen ? "" : "，还没看"}）` : wkTip(w))}"><span>${done ? icon("check") : esc(w.icon || "✦")}</span>${esc(w.short || w.title)}</button>`;
  };
  // 帮手栏：最左边是主助手（最早交代的那件事，它的窗口是完整的聊天记录；它先做完了也留着当入口），后面是另派出去的、还在干的帮手
  const isBusy = (w) => w.status === "running" || w.status === "waiting";
  function wkShown() {
    const sides = S.workers.filter((w) => w.side);
    if (!sides.length) return wkBusy();  // 没有另派的帮手：照旧，两个以上在干才显示
    const main = S.workers.find((w) => !w.side);  // 最早交代的那件 = 主助手，排最左边
    return main ? [main, ...sides] : sides;
  }
  // 帮手 → 它这件事（正看着的那个，帮手卡片里不带 run：记下来，点回它时不用等后台）
  const workerRun = {};
  const runOf = (w) => w && (w.run?.id || (w.focus ? S.run?.id : null) || workerRun[w.id] || null);
  // 看主助手：完整记录，只收起另派出去、还没并回来的帮手（它们在自己的小窗里，并回来以后按你交代的时间出现）；
  // 看另派的帮手：只有它自己这件事，之前的记录一条都不显示
  function scopeView(list, many) {
    const kids = [...body.children];
    if (!many) { kids.forEach((n) => n.classList.remove("wk-off")); return; }
    const main = runOf(list[0]), view = S.run?.id;
    // 另派的（还在干的、做完了还没并回去的）各在自己的小窗里；并回去以后不在帮手栏了，在完整记录里照常显示
    const sides = new Set(list.slice(1).map(runOf).filter(Boolean));
    const inSide = view && view !== main && sides.has(view);
    kids.forEach((n) => n.classList.toggle("wk-off", inSide ? n.dataset.run !== view : sides.has(n.dataset.run)));
  }
  function renderStrip() {
    const busy = wkBusy(), list = wkShown();
    const many = list.length >= 2;
    scopeView(list, many);
    strip.hidden = !many;
    // 全屏时画面上不放帮手栏（在推出的聊天面板里切换）；有帮手等你回答，聊天按钮亮小橙点
    fsBar.querySelector(".fs-chat")?.classList.toggle("ask", busy.some((w) => w.status === "waiting"));
    if (!many) { S.wkPop?.remove(); S.wkPop = null; return; }
    const shown = list.slice(0, WK_SHOWN);
    const at = list.findIndex((w) => w.focus);
    if (at >= WK_SHOWN) shown[WK_SHOWN - 1] = list[at];  // 正看着的收在「+N」里：换到最后一格，看得到在看谁
    const more = list.length - shown.length;
    const html = shown.map((w) => wkChip(w)).join("") + (more ? `<button class="wk-more" type="button" data-wk-more aria-label="还有 ${more} 个帮手">+${more}</button>` : "");
    if (html !== strip.dataset.html) { strip.dataset.html = html; strip.innerHTML = html; }
    if (S.wkPop) S.wkPop.innerHTML = list.map((w) => `<button class="wk-row${w.status === "waiting" ? " ask" : ""}${w.focus ? " on" : ""}" type="button" data-wk="${esc(w.id)}"><span>${esc(w.icon || "✦")}</span><b>${esc(w.title)}</b><small>${esc(w.status === "waiting" ? "等你回答" : w.progress || "在干活")}</small></button>`).join("");
  }
  strip.addEventListener("click", (e) => {
    const chipEl = e.target.closest("[data-wk]");
    if (chipEl) { focusWorker(chipEl.dataset.wk); return; }
    if (!e.target.closest("[data-wk-more]")) return;
    if (S.wkPop) { S.wkPop.remove(); S.wkPop = null; return; }
    S.wkPop = el(`<div class="wk-pop" role="menu"></div>`);
    assist.append(S.wkPop);
    S.wkPop.style.top = `${strip.offsetTop + strip.offsetHeight + 4}px`;
    S.wkPop.addEventListener("click", (ev) => { const row = ev.target.closest("[data-wk]"); if (row) focusWorker(row.dataset.wk); });
    renderStrip();
  });
  addEventListener("pointerdown", (e) => { if (S.wkPop && !e.composedPath().includes(S.wkPop) && !e.target.closest("[data-wk-more]")) { S.wkPop.remove(); S.wkPop = null; } });
  addEventListener("keydown", (e) => { if (e.key === "Escape" && S.wkPop) { S.wkPop.remove(); S.wkPop = null; } });
  function focusWorker(id) {
    S.wkPop?.remove(); S.wkPop = null;
    // 点下去马上切（等后台推新状态要一两秒，像没点上）；后台的状态随后再对齐
    const w = S.workers.find((x) => x.id === id), run = S.runs[runOf(w)];
    if (w && run && run !== S.run) {
      S.workers.forEach((x) => { x.focus = x.id === id; });
      switchTo(run);
      run.card.innerHTML = cardHtml(run);
      renderStrip();
      sync();
    }
    fetch("/api/assistant/focus", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ worker: id }) }).catch(() => {});
  }
  // 换成看另一个帮手：卡片还是它自己的那张，光标、波纹、标签重新来（画面等它那块屏的下一帧）
  function switchTo(run) {
    const ops = run.data?.ops || [];
    run.opsSeen = ops.length ? ops[ops.length - 1].n : run.opsSeen ?? 0;  // 切过去：它之前做的不补放声音
    if (S.run !== run) {  // 换了看哪个帮手：旧画面不留（它没有画面时还停在上一个的最后一帧，像没切过去）
      S.image?.close?.();
      S.image = null;
    }
    S.run = run;
    resetFx();
    S.cursor = null;
    S.label = null;
    S.typed = null;
    if (run.data) placeCursor(run.data);
    if (run.data?.live && !run.data.quiet && !S.liveClosedByUser && room() >= MIN_LIVE_W) S.liveOpen = true;
    drawLive();  // 马上换：有画面的等它下一帧，没画面的写明在后台干活
  }
  // 拿不准的事先凭印象回的那句（「好像是…我查一下」）：放在你那句后面、卡片前面，只放一次
  function hunchOf(run, d) {
    if (!d.hunch || run.hunchShown) return;
    run.hunchShown = true;
    const card = run.card;
    card.hidden = true;  // 先把这句说完，再出卡片（「规划中」）；后台照常同时在查
    note(d.hunch, "", { id: run.id, tail: card.previousElementSibling }, true).then(() => {
      const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
      card.hidden = false;
      if (keep) body.scrollTop = body.scrollHeight;
    });
  }
  // 没在看的帮手：卡片照常更新（收着也更新，点开就是最新的），回话冒气泡，做完把结果写进聊天
  function onOther(d) {
    const run = S.runs[d.id];
    if (!run) return;
    const before = run.data;
    run.data = d;
    run.secAt = performance.now();
    heard(run, d);
    hunchOf(run, d);
    run.card.innerHTML = cardHtml(run);
    if (!active(d) && active(before) && !run.told) tell(run, d);
  }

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
      ? `<span class="assist-me">${face(m)}</span><div class="assist-who"><span class="assist-name"><b>${esc(m.name)}</b><span class="assist-realm">${esc(m.realm)}</span></span>${typingNow() ? `<small class="typing">${QUIPS.assistant.statusTyping || "正在输入…"}</small>` : thinkingReply() ? `<small class="typing">${QUIPS.assistant.statusThinking || "思考中…"}</small>` : `<small class="${running ? "busy" : ""}"><i></i>${running ? QUIPS.assistant.statusBusy : QUIPS.assistant.statusIdle}</small>`}</div>`
      : `<span class="assist-spark" aria-hidden="true">✦</span>助手`;
    if (html !== S.headHtml || !assistHead.contains(closeBtn)) {  // 没变就不重画：重画会打断头像正在做的小动作
      S.headHtml = html;
      assistHead.innerHTML = html;
      assistHead.append(closeBtn);
    }
    if (m && !S.hinted) {
      S.hinted = true;
      const own = `让${m.name}干点什么…`;
      if (S.suggest) input.dataset.placeholder = own; else input.placeholder = own;
      input.setAttribute("aria-label", own);
      const line = body.querySelector("[data-empty-line]");
      if (line) line.textContent = QUIPS.assistant.idle;
    }
  }
  // 头部状态行：「正在输入…」只在真往外打字（typeChars）和连着发的几条气泡之间（typeGap，像真人：偶尔停一下再出现，typeRest）；
  // 在想怎么回你（还没看出是要干活）是「思考中…」；干活时是「上班中」（具体哪一步聊天里那一行写着）
  const thinkingReply = () => !!S.run && S.run.data?.status === "running" && !doing(S.run.data);
  const typingNow = () => !!me() && ((S.typeChars || 0) > 0 || (!S.typeRest && (S.typeGap || 0) > 0));
  const refreshHead = () => renderHead(me(), !!S.run && doing(S.run.data));
  setInterval(() => {
    if (!S.open || S.typeRest || S.typeChars || !typingNow() || Math.random() > .12) return;
    S.typeRest = true;
    refreshHead();
    setTimeout(() => { S.typeRest = false; refreshHead(); }, 1000 + Math.random() * 1500);
  }, 1200);
  // 窗口开着、什么都没说：一分钟后吐槽一句
  setInterval(() => {
    const line = body.querySelector("[data-empty-line]");
    if (S.open && line && me() && !input.value && Date.now() - S.openedAt > 60000) line.textContent = QUIPS.assistant.nudge;
  }, 5000);
  function sync() {
    if (SCENE) S.liveOpen = true;  // 没在干活时也留着直播画面（黑屏 + 输入栏），不收起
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
    const busyText = running && !m ? `正在规划 · ${spanText(secOf(S.run))}` : "";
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
    renderStrip();  // 进出全屏、推出聊天窗：帮手栏换地方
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

  // ---------- 开播：直播窗标题栏的按钮。没填过 stream key 时点它弹出设置面板，填过就直接开播；
  // 直播中按钮变红显示时长，再点一下停播。状态在直播中每 2 秒轮询一次（时长每秒本地走） ----------
  const goBtn = live.querySelector("[data-go]");
  const Go = { cfg: null, pop: null, ddOpen: false, poll: 0, tick: 0, busy: false, draft: {} };
  const goState = () => Go.cfg?.status?.state || "off";
  const goOn = () => ["connecting", "live", "reconnecting", "switching"].includes(goState());
  function renderGo() {
    if (!Go.cfg) return;
    goBtn.hidden = false;
    const st = Go.cfg.status || {}, state = goState();
    const t = st.started ? clockText(Date.now() / 1000 - st.started) : "";
    const text = { connecting: "连接中…", live: `直播中 <small>${t}</small>`, reconnecting: `重连中 <small>${t}</small>`,
      switching: `换清晰度 <small>${t}</small>` }[state] || "开播";
    goBtn.classList.toggle("on", goOn());
    goBtn.querySelector("span").innerHTML = text;
    goBtn.title = goOn() ? "点一下停播" : "开播";
    goBtn.setAttribute("aria-label", goOn() ? "停播" : "开播");
  }
  async function loadGo() {
    try { Go.cfg = await api("GET", "/api/stream"); } catch { return; }
    renderGo();
    syncGoPoll();
  }
  function syncGoPoll() {
    const want = goOn();
    if (want && !Go.poll) {
      Go.poll = setInterval(async () => {
        const was = goState();
        try { Go.cfg = await api("GET", "/api/stream"); } catch { return; }
        const st = Go.cfg.status || {};
        if (st.state === "failed" && was !== "failed") toast(st.error || "开播失败", true);
        renderGo();
        syncGoPoll();
      }, 2000);
      Go.tick = setInterval(renderGo, 1000);
    } else if (!want && Go.poll) {
      clearInterval(Go.poll); clearInterval(Go.tick);
      Go.poll = Go.tick = 0;
    }
  }
  function closeGoPop() { Go.pop?.remove(); Go.pop = null; Go.ddOpen = false; }
  function goPopHtml() {
    const c = Go.cfg, d = Go.draft;
    const pid = d.platform || c.platform;
    const p = c.platforms.find((x) => x.id === pid) || c.platforms[0];
    const q = d.quality || c.quality;
    const items = platMenu(c.platforms, pid, "data-go-plat");
    const url = d.url ?? (pid === c.platform ? c.url : p.url);  // 换了平台：显示新平台的默认地址
    const get = p.key_link ? `<a class="go-get" href="${escapeHtml(p.key_link)}" target="_blank" rel="noopener">${escapeHtml(p.key_label)}</a>` : "";
    return `<b class="go-title">开播</b>
      <p class="muted">第一次开播填好就行，以后点一下直接开</p>
      <label class="go-label">直播平台</label>
      <div class="dd"><button type="button" class="dd-trigger" data-go-dd aria-haspopup="listbox" aria-expanded="${Go.ddOpen}">${platLogo(p)}<span>${escapeHtml(p.name)}</span>${icon("chevron")}</button>
        <div class="menu dd-pop" role="listbox" ${Go.ddOpen ? "" : "hidden"}>${items}</div></div>
      <div class="go-lh"><label class="go-label" for="go-url">推流地址</label>${get}</div>
      <input class="input" id="go-url" data-go-field="url" spellcheck="false" autocomplete="off" placeholder="${escapeHtml(`例如 ${p.example || p.url}`)}" value="${escapeHtml(url)}">
      <div class="go-lh"><label class="go-label" for="go-key">推流码</label>${get}</div>
      <input class="input" id="go-key" type="password" data-go-field="key" autocomplete="off" placeholder="${c.has_key ? `已填（末尾 ${escapeHtml(c.key_tail || "…")}）` : "粘贴推流码"}" value="${escapeHtml(d.key || "")}">
      <label class="go-label">清晰度</label>
      <div class="seg go-seg" role="radiogroup" aria-label="清晰度">${c.qualities.map((x) => `<button type="button" data-go-q="${x.id}" class="${x.id === q ? "on" : ""}">${escapeHtml(x.label)}</button>`).join("")}</div>
      <small class="go-note">${escapeHtml(c.qualities.map((x) => `${x.label} ${x.note}`).join(" · "))}</small>
      <button type="button" class="btn danger go-start" data-go-start ${Go.busy ? "disabled" : ""}>${Go.busy ? "正在开播…" : "开播"}</button>`;
  }
  function renderGoPop() {
    if (!Go.pop) return;
    const focused = document.activeElement?.dataset?.goField;
    Go.pop.innerHTML = goPopHtml();
    hydrateIcons(Go.pop);
    if (focused) Go.pop.querySelector(`[data-go-field="${focused}"]`)?.focus();
  }
  // 浮在直播窗外（直播窗裁掉溢出的部分），贴着开播按钮的右下
  function placeGoPop() {
    if (!Go.pop) return;
    const b = goBtn.getBoundingClientRect(), w = live.getBoundingClientRect();
    const top = b.bottom + 8;
    Object.assign(Go.pop.style, { top: `${top}px`, right: `${Math.max(8, innerWidth - w.right + 8)}px`, maxHeight: `${innerHeight - top - 12}px` });
  }
  function openGoPop() {
    Go.draft = {};
    Go.pop = el(`<div class="go-pop" role="dialog" aria-label="开播"></div>`);
    Go.pop.addEventListener("click", onGoPopClick);
    Go.pop.addEventListener("input", (e) => { const f = e.target.dataset?.goField; if (f) Go.draft[f] = e.target.value; });
    document.body.append(Go.pop);
    renderGoPop();
    placeGoPop();
    Go.pop.querySelector("[data-go-field]")?.focus();
  }
  addEventListener("resize", placeGoPop);
  async function goStart(body) {
    Go.busy = true; renderGoPop();
    try {
      Go.cfg = await api("POST", "/api/stream/start", body);
      closeGoPop();
    } catch (err) {
      toast(err.message, true);
    } finally {
      Go.busy = false; renderGoPop();
    }
    renderGo();
    syncGoPoll();
  }
  goBtn.addEventListener("click", async () => {
    if (goOn()) {
      try { Go.cfg = await api("POST", "/api/stream/stop", {}); } catch (err) { toast(err.message, true); }
      renderGo(); syncGoPoll();
      return;
    }
    if (Go.pop) return closeGoPop();
    const c = Go.cfg;
    if (c && c.has_key && c.url) return goStart(null);  // 填过：直接开播
    openGoPop();
  });
  function onGoPopClick(e) {
    if (e.target.closest("[data-go-dd]")) { Go.ddOpen = !Go.ddOpen; return renderGoPop(); }
    const plat = e.target.closest("[data-go-plat]");
    if (plat) { Go.draft.platform = plat.dataset.goPlat; Go.ddOpen = false; return renderGoPop(); }
    const q = e.target.closest("[data-go-q]");
    if (q) { Go.draft.quality = q.dataset.goQ; return renderGoPop(); }
    if (Go.ddOpen && clickedOutside(e, ".dd-pop")) { Go.ddOpen = false; renderGoPop(); }
    if (e.target.closest("[data-go-start]")) {
      const d = Go.draft;
      if (!d.key?.trim() && !Go.cfg.has_key) { toast("先填推流码：在直播平台的开播设置里复制", true); return; }
      const p = Go.cfg.platforms.find((x) => x.id === d.platform);
      const url = d.url ?? (p && d.platform !== Go.cfg.platform ? p.url : null);
      if (!(url ?? Go.cfg.url)?.trim()) { toast("先填推流地址：在直播平台的开播设置里复制", true); return; }
      goStart({ platform: d.platform ?? null, quality: d.quality ?? null, url, key: d.key?.trim() || null });
    }
  }
  addEventListener("pointerdown", (e) => {
    if (Go.pop && !e.composedPath().includes(Go.pop) && !e.composedPath().includes(goBtn)) closeGoPop();
  });
  addEventListener("keydown", (e) => { if (e.key === "Escape" && Go.pop) { closeGoPop(); goBtn.focus(); } });
  if (!SCENE) loadGo();

  // ---------- 全屏 ----------
  const fsAva = fsBar.querySelector(".fs-ava");
  // macOS 的全屏是一个盖满屏幕的窗口（?cover=1）：系统全屏是单独的桌面空间，那时后台开的程序读不到窗口
  const COVER = new URLSearchParams(location.search).has("cover");
  const DRAFT_KEY = "cw.cover.draft";
  async function goFull() {
    if (!COVER && /Mac/.test(navigator.platform)) {
      const storage = {};
      try {
        for (let i = 0; i < localStorage.length; i++) {
          const k = localStorage.key(i);
          if (k.startsWith("cw.")) storage[k] = localStorage.getItem(k);
        }
      } catch { /* 读不到：全屏窗口里用默认 */ }
      storage[DRAFT_KEY] = input.value;  // 没打完的字带过去
      try {
        const r = await fetch("/api/assistant/cover", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ storage }) });
        if (r.ok && (await r.json()).ok) { input.value = ""; S.covered = true; watchCover(); return; }  // 全屏窗口盖在上面：这一页不打字、不出声
      } catch { /* 开不了：用浏览器的全屏 */ }
    }
    setFull(true);
  }
  function setFull(on) {
    if (COVER && !on) { window.webkit?.messageHandlers?.cover?.postMessage("close"); return; }  // 关掉全屏窗口，回到浏览器
    if (on === S.full) return;
    S.full = on;
    S.chat = false;
    if (on) {
      cap.shown = false;  // 进全屏时字幕上已经有的那句不再从头打
      S.liveOpen = true;
      S.liveClosedByUser = false;
      saveView();
      fsInput.value = input.value;  // 没打完的字带过去
      input.value = "";
      if (!COVER && !SCENE) document.documentElement.requestFullscreen?.().catch(() => { /* 浏览器不让：照样铺满这一页 */ });
    } else {  // 退出全屏回到全屏之前的大小（并排还是居中），像看视频那样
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
  live.querySelector("[data-full]").addEventListener("click", goFull);
  document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && S.full) setFull(false); });
  addEventListener("keydown", (e) => { if (e.key === "Escape" && S.full) setFull(false); });
  canvas.addEventListener("click", () => setChat(false));
  // 双击画面切换大小，像看视频：全屏时退回原来的大小，不是全屏就进全屏
  canvas.addEventListener("dblclick", (e) => {
    if (SCENE) return;
    e.preventDefault();
    if (S.full) setFull(false); else goFull();
  });
  fsBar.querySelector(".fs-chat").addEventListener("click", () => setChat(true));
  fsBar.addEventListener("submit", (e) => {
    e.preventDefault();
    if (SCENE) return;
    const text = fsInput.value.trim();
    if (!text) {
      if (fsSend.dataset.kind === "stop") { fsSend.disabled = true; fetch("/api/assistant/stop", { method: "POST", headers: { "Content-Type": "application/json" }, body: stopBody() }).catch(() => {}); }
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
  // 一行放得下：居中，整句的位置一开始就定好（没打到的字先透明占着位），字在原位出现、整行不左右挪。
  // 放不下要换行、往上滚的：靠左，照常打
  function paintCap() {
    capTxt.textContent = cap.text.slice(0, cap.n);
    if (cap.n < cap.text.length) capTxt.append(el(`<span class="fs-caret"></span>`));
    if (cap.one && cap.n < cap.text.length) capTxt.append(Object.assign(document.createElement("span"), { className: "fs-rest", textContent: cap.text.slice(cap.n) }));
    capTxt.style.transform = `translateY(${-Math.max(0, capTxt.scrollHeight - capWin.clientHeight)}px)`;
  }
  function fitsOneLine(text) {
    capTxt.textContent = text;
    const line = parseFloat(getComputedStyle(capTxt).lineHeight) || 24;
    const one = capTxt.scrollHeight < line * 1.5;
    capTxt.textContent = "";
    return one;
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
    // 只是回你一句话（没动手）：想完胶囊就收起来，只留回答的字幕；「做完了」只给干完的活
    fsCap.classList.toggle("talk", ended && d.status === "done" && !d.task && !steps.length);
    const end = ended ? ({ failed: "failed", stopped: "stopped" }[d.status] || "done") : "";
    const mark = fsCap.querySelector(".fs-end");  // 做完以后不再闪：只有这个小图标带颜色，字和胶囊不变
    if (mark.dataset.st !== end) { mark.dataset.st = end; mark.innerHTML = end ? icon({ done: "check", failed: "x", stopped: "stop" }[end]) : ""; }
    const raw = d.status === "waiting" || ended ? (d.status === "failed" ? [d.error?.replace(/[。.]$/, ""), d.hint].filter(Boolean).join("。") : d.note) || "" : gameSay(d, steps.length - 1, steps[steps.length - 1]) || "";
    const text = toYou(raw.replace(/^⟲ /, ""));
    if (text !== cap.text) {
      const goOn = text.startsWith(cap.text) && cap.text;  // 同一段想法变长了：接着打，不从头来
      cap.text = text;
      cap.one = fitsOneLine(text);
      capTxt.classList.toggle("one", cap.one);
      const seen = !cap.shown && text;  // 刚进全屏：已经有的这句之前看过，整句直接出来；之后的新想法才一个字一个字打
      cap.shown ||= !!text;
      if (!goOn) {
        cap.n = 0;
        capTxt.style.transition = "none";
        capTxt.style.transform = "none";
        void capTxt.offsetHeight;
        capTxt.style.transition = "";
      }
      if (calmMotion() || seen) cap.n = text.length;
      paintCap();
    }
    if (!cap.timer && cap.n < cap.text.length) cap.timer = setInterval(typeCap, 1000 / CAP_CPS);
  }

  // ---------- 任务卡片（objective tracker）和画面标注（callout） ----------
  // 都画在直播画面自己的坐标里：按 1920 宽的录像画面排好，整层跟着画面等比缩放。
  // 录像（场景页）和你看的直播窗不管多大都是同一份、一模一样
  const OV_W = 1920;  // 排版用的画面宽度（高按画面比例）
  const CARD = { x: 28, y: 48, w: 340, gap: 16 };  // 卡片在左上角（菜单栏下面）
  const MARK_MS = 15000, MARK_FADE = 400, MOMENT_MS = 1600;  // 游戏高光只闪一下  // 一条标注最多留多久（平时后台按读完要几秒收掉，这里只是保险）、淡出多久
  const NOTE_W = 250;  // 便签宽
  const WATERMARK = { w: 380, h: 120 };  // 录像右上角的水印：便签、卡片不压它
  const CAP_TOP = 0.76;  // 底部字幕大约从这里往下（画面高的比例）
  const TARGET_IC = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2.4"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1" fill="currentColor"/></svg>`;
  const CHECK_IC = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="3"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>`;
  const CROSS_IC = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="3"><path d="M6 6l12 12M18 6L6 18"/></svg>`;
  const STOP_IC = `<svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>`;
  const over = el(`<div class="lv-over" aria-hidden="true" hidden><div class="lv-stage"><img class="lv-wm" alt="" hidden><div class="lv-marks"></div><div class="ga" hidden></div></div></div>`);
  live.append(over);
  const stage = over.querySelector(".lv-stage"), goalCard = over.querySelector(".ga"), marksLayer = over.querySelector(".lv-marks");
  const G = { run: "", n: -1, text: "", side: "", got: 0, sec: 0, ended: false, timer: 0, upd: 0, shown: new Map(), notes: [] };
  const ovH = () => Math.round(OV_W / (S.ratio || 16 / 9));
  // 画面画在画布的哪一块（画布像素）→ 标注层放到同一块上、按比例缩放
  function placeOver(ox, oy, iw, ih) {
    const k = canvas.width / (canvas.getBoundingClientRect().width || 1) || 1;
    const key = [ox, oy, iw, ih, canvas.offsetLeft, canvas.offsetTop, k].map((v) => Math.round(v)).join(",");
    over.hidden = false;
    if (over.dataset.at === key) return;
    over.dataset.at = key;
    Object.assign(over.style, { left: `${canvas.offsetLeft + ox / k}px`, top: `${canvas.offsetTop + oy / k}px`, width: `${iw / k}px`, height: `${ih / k}px` });
    stage.style.height = `${ovH()}px`;
    stage.style.transform = `scale(${iw / k / OV_W})`;
    placeWatermark();
  }
  // 右上角的水印：和录像里同一张图、同一个位置、同样的透明度（录像的场景页不画，录像由后台加，免得叠两层）
  const wm = over.querySelector(".lv-wm");
  function placeWatermark() {
    if (SCENE) return;
    const h = ovH();
    if (wm.dataset.h === String(h)) return;
    wm.dataset.h = String(h);
    api("GET", `/api/assistant/watermark?w=${OV_W}&h=${h}`).then((m) => {
      if (wm.dataset.h !== String(h)) return;
      Object.assign(wm.style, { left: `${m.x}px`, top: `${m.y}px`, opacity: m.opacity });
      wm.src = m.src;
      wm.hidden = false;
    }).catch(() => { /* 没有水印不影响看 */ });
  }
  const clock = (t) => { const m = Math.floor(t / 60), x = Math.floor(t % 60); return `${m}:${String(x).padStart(2, "0")}`; };
  function tickGoal() {
    const t = G.ended ? G.sec : G.sec + (performance.now() - G.got) / 1000;
    const el2 = goalCard.querySelector(".ga-t");
    if (el2) el2.textContent = clock(t);
  }
  const hit = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
  const winRect = (d) => d?.window ? { x: d.window[0] * OV_W, y: d.window[1] * ovH(), w: d.window[2] * OV_W, h: d.window[3] * ovH() } : null;
  // 卡片放哪：总在左上角（菜单栏下面），压住窗口左边一点没关系（设计图就是这样）。
  // 只有程序窗口把左上角整个盖住（铺满屏幕，左上角那一块就是程序自己的内容，比如游戏的分数）才缩成一行胶囊
  function placeCard(d) {
    const win = winRect(d);
    const covered = !!win && win.x <= CARD.x + 8 && win.y <= CARD.y + 8;
    goalCard.classList.toggle("pill", covered);
    goalCard.style.left = `${CARD.x}px`;
    goalCard.style.top = `${CARD.y}px`;
    return { x: CARD.x, y: CARD.y, w: goalCard.offsetWidth || CARD.w, h: goalCard.offsetHeight || 120 };
  }
  function renderGoal() {
    const d = S.run?.data;
    const show = !!d && !!d.task && !!d.objective;
    goalCard.hidden = !show;
    if (!show) { clearInterval(G.timer); G.timer = 0; renderMarks(null); return; }
    const status = d.status;
    const ended = !active(d), waiting = status === "waiting";
    const st = ended ? ({ failed: "failed", stopped: "stopped" }[status] || "done") : waiting ? "wait" : "";
    const label = { done: "已完成", failed: "没做成", stopped: "已停下", wait: "等你回答" }[st] || "任务目标";
    const ic = { done: CHECK_IC, failed: CROSS_IC, stopped: STOP_IC }[st] || TARGET_IC;
    const fresh = G.run !== d.id;
    const updated = !fresh && d.objective_n > G.n && G.n >= 1 && G.text && G.text !== d.objective && !calmMotion();
    const old = G.text;
    G.run = d.id; G.n = d.objective_n; G.text = d.objective;
    G.sec = d.sec || 0; G.got = performance.now(); G.ended = ended;
    const p = d.progress;
    const bump = !!p?.side && p.side !== G.side && !fresh && !calmMotion();
    G.side = p?.side || "";
    // 最多四行：标题、目标、再加两样，挤的时候 等你回答 > 进度 > 在重试
    // 等你回答：只放它问的那一句（回答里常先列一大段，问题在最后）
    const asked = (d.note || "").split(/\n+/).map((x) => x.trim()).filter(Boolean);
    const question = waiting ? toYou(asked.reverse().find((x) => /[？?]$/.test(x)) || asked[0] || "") : "";
    // 同一个地方换了做法再试：标题旁写「第 N 次尝试」，刚换的那一下亮一下（原样再来一遍不算，有进展就收起）
    const sg = d.strategy || {};
    const switched = !!sg.n && G.strat?.run === d.id && sg.n > G.strat.n && !calmMotion();
    G.strat = { run: d.id, n: sg.n || 0 };
    if (switched) G.flashTill = performance.now() + 1600;  // 速度每半秒一更新会重画：亮的这一下按时间留着，不被打断
    const flash = performance.now() < (G.flashTill || 0);
    const retry = !ended && !waiting && sg.n > 1 && !(question && p)
      ? `<span class="gr${flash ? " new" : ""}"${sg.name ? ` title="${esc(sg.name)}"` : ""}>第 ${sg.n} 次尝试</span>` : "";
    const parts = (d.parts || []).length ? `<ul class="gl">${d.parts.map((x, i, all) => {
      const now = !x.done && all.findIndex((y) => !y.done) === i && !ended;
      return `<li class="${x.done ? "ok" : now ? "now" : ""}"><span class="gl-m">${x.done ? CHECK_IC : now ? "<i></i>" : ""}</span>${esc(x.text)}</li>`;
    }).join("")}</ul>` : "";
    const bar = p && p.pct != null ? `<div class="gp-bar"><i style="width:${Math.max(0, Math.min(100, ended && st === "done" ? 100 : p.pct))}%"></i></div>` : "";
    // 最底下一行：用的哪个模型，靠右只显示正在进行的那一个速度：读提示时转圈 + prefill，出字时绿点 + decode；
    // 两样都没在进行（等画面、动手、做完）只有一个「—」
    const m = d.model?.name ? d.model : null, sp = d.speed || {};
    const reading = !ended && sp.state === "read", writing = !ended && sp.state === "out";
    const num = (v) => (v == null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(1)}k` : `${Math.round(v)}`);
    const part = (mark, key, v) => `<span class="gm-v">${mark}<span class="gm-k">${key}</span><b>${num(v)}</b></span><span class="gm-u">tok/s</span>`;
    const speed = reading ? part(`<span class="gm-spin"></span>`, "prefill", sp.pre)
      : writing ? part(`<span class="gm-dot"></span>`, "decode", sp.tps) : `<b class="gm-none">—</b>`;
    const model = m ? `<span class="gm-n">${m.icon ? `<span class="gm-i"><img src="/static/providers/${esc(m.icon)}.svg" alt=""></span>` : ""}${esc(m.name)}</span>`
      + `<span class="gm-s${reading || writing ? "" : " idle"}">${speed}</span>` : "";
    const prog = p ? `<div class="gp"><div class="gp-row"><span>${esc(p.main || "")}</span>${p.eta && !ended ? `<span class="gp-e">${esc(p.eta)}</span>` : ""}${p.side ? `<span class="gp-f${bump ? " bump" : ""}">${esc(p.side)}</span>` : ""}</div>${bar}</div>` : "";
    // 骨架建一次，之后只改变了的那几处：整张重画会让「目标更新」的动画从头再播（旧目标又冒出来，闪一下）
    if (fresh || !goalCard.querySelector(".ga-h")) {
      goalCard.innerHTML = `<div class="ga-h"><span class="ga-i"></span><span class="ga-l"><span class="l1"></span><span class="l2">目标更新</span></span><span class="ga-r"></span><span class="ga-t"></span></div><div class="ga-goal"></div><div class="ga-rest"></div><div class="gm"></div>`;
    }
    const set = (sel, html) => { const n = goalCard.querySelector(sel); if (n.innerHTML !== html) n.innerHTML = html; };
    set(".ga-i", ic);
    set(".l1", esc(label));
    set(".ga-r", retry);
    if (updated) {
      set(".ga-goal", `<div class="ga-swap"><div class="ga-g o">${esc(old)}</div><div class="ga-g n">${esc(d.objective)}</div></div>`);
      clearTimeout(G.upd);
      G.upd = setTimeout(() => { G.upd = 0; goalCard.classList.remove("upd"); set(".ga-goal", `<div class="ga-g">${esc(G.text)}</div>`); }, 2200);
    } else if (!G.upd) set(".ga-goal", `<div class="ga-g">${esc(d.objective)}</div>`);
    set(".ga-rest", parts + prog + (question ? `<div class="ga-q">${esc(question)}</div>` : ""));
    set(".gm", model);
    goalCard.querySelector(".gm").hidden = !model;
    goalCard.className = `ga${st ? ` ${st}` : ""}${updated || G.upd ? " upd" : ""}`;
    tickGoal();
    if (!ended && !G.timer) G.timer = setInterval(tickGoal, 1000);
    if (ended) { clearInterval(G.timer); G.timer = 0; }
    G.card = placeCard(d);
    renderMarks(d);
  }
  // 画面标注：后台给的这一批同时放（同一屏里挑中的几条），后台换下一批或清掉（画面动了）就淡出
  function renderMarks(d) {
    const marks = d && active(d) ? d.marks || [] : [];
    const ids = new Set(marks.map((m) => m.id));
    for (const [id, cur] of G.shown || new Map()) if (!ids.has(id)) dropMark(id);
    G.shown ||= new Map();
    if (!G.gone || G.goneOf !== d?.id) { G.gone = new Set(); G.goneOf = d?.id; }  // 自己到时间收掉的：后台还没换下一批也不再放一遍（编号每件事从头数）
    const fresh = marks.filter((m) => !G.shown.has(m.id) && !G.gone.has(m.id));
    if (!fresh.length) return;
    G.notes = [...G.shown.values()].map((x) => x.note).filter(Boolean);
    for (const m of fresh) G.shown.set(m.id, showMark(m, d));
  }
  function dropMark(id, timeUp = false) {
    if (timeUp) G.gone.add(id);
    const cur = G.shown.get(id);
    G.shown.delete(id);
    if (!cur) return;
    clearTimeout(cur.timer);
    cur.node.classList.add("out");
    setTimeout(() => cur.node.remove(), calmMotion() ? 0 : MARK_FADE);
  }
  // 便签放哪：先在程序窗口外面（桌面空地），再是那句旁边、上面、下面；不压卡片、水印、底部字幕。都放不下就贴在那句上方
  function noteSpot(box, nh, d) {
    const W = OV_W, H = ovH(), win = winRect(d), cy = box.y + box.h / 2;
    const keepOut = [G.card, { x: W - WATERMARK.w, y: 0, w: WATERMARK.w, h: WATERMARK.h }, { x: W / 2 - 360, y: H * CAP_TOP, w: 720, h: H }, box, ...(G.notes || [])].filter(Boolean);
    const at = (x, y) => ({ x, y: Math.max(12, Math.min(H - nh - 12, y)), w: NOTE_W, h: nh });
    const tries = [];
    if (win) for (const dy of [0, 1, -1, 2, -2, 3, -3]) tries.push(at(win.x + win.w + 28, cy - nh / 2 + dy * (nh + 12)), at(win.x - 28 - NOTE_W, cy - nh / 2 + dy * (nh + 12)));
    tries.push(at(box.x + box.w + 28, cy - nh / 2), at(box.x - 28 - NOTE_W, cy - nh / 2),
      at(box.x + box.w - NOTE_W, box.y - nh - 18), at(box.x + box.w - NOTE_W, box.y + box.h + 18));
    const fits = (r) => r.x >= 12 && r.x + r.w <= W - 12 && !keepOut.some((k) => hit(r, k));
    return tries.find(fits) || at(Math.max(12, Math.min(W - NOTE_W - 12, box.x)), box.y - nh - 12);
  }
  function showMark(m, d) {
    const W = OV_W, H = ovH();
    const box = { x: m.box[0] * W, y: m.box[1] * H, w: m.box[2] * W, h: m.box[3] * H };
    if (m.kind === "moment") {  // 游戏高光：那里闪一圈 + 上方一句，不连线
      const side = Math.max(box.w, box.h);
      const node = el(`<div class="lv-mark"><div class="mo-ring" style="left:${box.x}px;top:${box.y}px;width:${side}px;height:${side}px"></div>`
        + (m.text ? `<div class="mo-say" style="left:${box.x + side / 2}px;top:${Math.max(40, box.y - 10)}px">${esc(m.text)}</div>` : "") + "</div>");
      marksLayer.append(node);
      return { node, note: null, timer: setTimeout(() => dropMark(m.id, true), MOMENT_MS) };
    }
    const node = el(`<div class="lv-mark${m.kind === "box" ? " box" : ""}"></div>`);
    const pad = m.kind === "box" ? 6 : 3;
    // 关键句按行涂：每一行一条荧光（一句话常折成好几行）；拿不到行的就是整块绿框
    const rows = m.kind === "box" || !(m.lines || []).length ? [m.box] : m.lines;
    for (const r of rows) {
      const b = { x: r[0] * W, y: r[1] * H, w: r[2] * W, h: r[3] * H };
      node.append(el(`<div class="${m.kind === "box" ? "hb" : "hp"}" style="left:${b.x - pad}px;top:${b.y - pad}px;width:${b.w + pad * 2}px;height:${b.h + pad * 2}px"></div>`));
    }
    const note = el(`<div class="hp-note"><div class="hp-k">${CHECK_IC}${m.n ? `第 ${m.n} 条` : "找到"}</div>${m.text ? `<div class="hp-v">${esc(m.text)}</div>` : ""}</div>`);
    marksLayer.append(node);
    node.append(note);
    const nh = note.offsetHeight || 70;
    const spot = noteSpot(box, nh, d);
    Object.assign(note.style, { left: `${Math.round(spot.x)}px`, top: `${Math.round(spot.y)}px` });
    // 虚线：从那句靠便签的一边，连到便签靠那句的一边
    const right = spot.x >= box.x + box.w, left = spot.x + NOTE_W <= box.x;
    const sx = right ? box.x + box.w + pad : left ? box.x - pad : box.x + box.w / 2;
    const sy = right || left ? box.y + box.h / 2 : spot.y > box.y ? box.y + box.h + pad : box.y - pad;
    const ex = right ? spot.x : left ? spot.x + NOTE_W : Math.max(spot.x + 20, Math.min(spot.x + NOTE_W - 20, sx));
    const ey = right || left ? spot.y + nh / 2 : spot.y > box.y ? spot.y : spot.y + nh;
    const mx = (sx + ex) / 2;
    node.append(el(`<svg class="hp-line" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}"><path d="M${sx} ${sy} C${mx} ${sy} ${mx} ${ey} ${ex} ${ey}" fill="none" stroke="var(--accent)" stroke-width="2.5" stroke-dasharray="5 5"/><circle cx="${sx}" cy="${sy}" r="5" fill="var(--accent)"/></svg>`));
    G.notes.push({ x: spot.x, y: spot.y, w: NOTE_W, h: nh });
    return { node, note: { x: spot.x, y: spot.y, w: NOTE_W, h: nh }, timer: setTimeout(() => dropMark(m.id, true), MARK_MS) };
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
  // 后台任务的进度：灰底小圆，绿色扇形从 12 点钟方向顺时针填（半径 3.5、线宽 7 的一圈描边正好是一块扇形）
  const pie = (pct) => `<svg class="assist-pie" viewBox="0 0 16 16" aria-hidden="true"><circle class="tr" cx="8" cy="8" r="7"/><circle class="ar" cx="8" cy="8" r="3.5" pathLength="100" stroke-dasharray="${Math.max(0, Math.min(100, pct))} 100"/></svg>`;
  function chainHtml(d, base = 0) {
    const running = d.status === "running";
    const lastStep = d.steps[d.steps.length - 1];
    // 正在动手、或者在等后台任务（下载、分析视频，带进度）：这一步自己转圈 / 画圆环，做完才打勾
    const acting = running && d.steps.length > 0 && (d.phase === "act" || !!lastStep.progress);
    const talks = (d.talk || []).filter((t) => t.heard && !t.answer && t.at >= base);
    const talkAt = (k) => talks.filter((t) => Math.min(t.at - base, d.steps.length) === k).map(talkRow).join("");
    const rows = d.steps.map((st, i) => {
      const last = i === d.steps.length - 1;
      const after = talkAt(i + 1);
      if (acting && last) {
        const ago = `${-((performance.now() / 1000) % .8).toFixed(3)}s`;  // 每次重画接着转，不从头来
        const doing = st.doing || "操作中";  // 游戏控制器在等模型：「思考中」；等后台任务：「等待中」
        const p = st.progress;  // 后台任务的进度：圆环填到几成，小字最左边是百分比
        const mark = p?.pct != null ? pie(p.pct) : `<span class="assist-spin sm"></span>`;
        const line = p ? `${p.pct != null ? `<b class="assist-pct">${p.pct}%</b>` : ""}${p.pct != null && p.text ? " · " : ""}${esc(p.text || "")}` : thinkHtml(gameSay(d, i, st));
        return `<div class="assist-node now" role="status" aria-label="${esc(doing)}" style="--spin-at:${ago}"><div class="assist-step"><span class="mark">${mark}</span>${esc(st.name)}<small>${esc(doing)}</small></div><div class="assist-think">${line}</div></div>${after}`;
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
    if (t) t.textContent = `${spanText(secOf(S.run))}`;
    const tick = fab.querySelector("[data-busy]");
    if (tick) tick.textContent = `正在规划 · ${spanText(secOf(S.run))}`;
  }, 1000);
  function cardHtml(run) {
    let d = run.data;
    if (d.status === "waiting") return chainHtml({ ...d, status: "done", steps: d.steps.slice(run.base || 0) });
    if (d.status === "running") {
      const base = run.base || 0;
      // 还不知道是聊一句还是要干活：先只显示「思考中…」，真做了第一步才变成任务卡片（开场白、计时、思考链）
      if (!doing(d)) return me() ? "" : `<div class="assist-steps">${thinking("think")}</div>`;  // 有角色：头部写「正在输入…」，聊天里不多一行
      d = { ...d, steps: d.steps.slice(base) };
      d.base = base;
      return `<div class="assist-title"><span>${me() ? esc(run.line || (run.line = pickOne(QUIPS.assistant.moods?.[Growth.moodOf(Growth.load())]?.working || QUIPS.assistant.voices[Growth.voiceOf(Growth.load())]?.working || QUIPS.assistant.working))) : "正在规划……"}</span><small data-sec>${spanText(secOf(run))}</small></div>
        ${chainHtml(d, d.base)}`;  // 停下在输入框右边的 ■
    }
    const n = d.steps.length;
    if (!n && d.status === "done") return "";  // 只是聊了一句，没做事：不要「做了 0 步」
    const line = { done: `做了 ${n} 步，用时 ${spanText(d.sec)}`, stopped: `已停下，用时 ${spanText(d.sec)}`, failed: `没做完，用时 ${spanText(d.sec)}` }[d.status];
    const mark = { done: `<span class="tick">✓</span>`, stopped: `<span class="stop">■</span>`, failed: `<span class="fail">✕</span>` }[d.status];
    return `<button class="assist-toggle" type="button" data-toggle aria-expanded="${!!run.open}">${mark}${line}<small>${run.open ? "收起" : "展开"}${icon("chevron")}</small></button>
      ${run.open ? chainHtml(d) : ""}`;
  }
  // 它的回答：检查过才显示，再一个字一个字打出来（一直是约 40 字/秒，长短都一样，不突然变快；点一下就整段出来）。
  // 出错、停下这类正经话（cls 有值）一次显示
  // run：这句回答属于哪件事——接在那件事的卡片后面，你排着队的下一句还在它下面
  function place(n, run) {
    if (run?.id) n.dataset.run = run.id;  // 属于哪件事：几个帮手同时干时，没在看的那个的东西整组收起来
    if (run?.tail?.isConnected && !othersAfter(run)) { run.tail.after(n); run.tail = n; return; }
    // 它的卡片后面已经有别的帮手的事了（几件同时干、那件先做完）：按发生的先后接在最后，不插回前面
    body.append(n);
    if (run) run.tail = n;
  }
  // 这件事的卡片后面，有没有别的帮手的东西（你排队的话、它自己的回答不算）
  function othersAfter(run) {
    for (let n = run.tail?.nextElementSibling; n; n = n.nextElementSibling) {
      if (n.dataset.run && n.dataset.run !== run.id) return true;
    }
    return false;
  }
  // 像真人连着发几条：回答里空一行就是下一条，一条一个气泡，上一条打完停一下再发下一条（split）。
  // 最多 BUBBLES 条（后台按话量最多拆 6 条，再加一条改错字），多的并进最后一条；它问你的问题、出错和停下的说明不拆。
  // 两条之间停多久看下一条多长：像在打下一条，一个字补发得快
  const BUBBLES = 7;
  const bubbleGap = (next) => {
    const n = [...next.replace(/\s/g, "")].length;
    return n <= 1 ? 150 + Math.random() * 100 : Math.min(900, 200 + n * 20) * (0.85 + Math.random() * 0.3);
  };
  // most：最多几条。干活的结果不限（要点多就一条一个，话量只管每条说得多简短）；闲聊最多 BUBBLES 条
  const LIST_ITEM = /^\s*(?:\d+[.、．)）]|[-•·*]\s)/;  // 清单的一条：编号或项目符号开头
  const bubbles = (text, most = BUBBLES) => {
    // 连着的清单条目合成一个气泡（一眼看全，不刷屏）；开头、结尾的话各自一个
    const parts = text.split(/\n\s*\n/).map((x) => x.trim()).filter(Boolean)
      .reduce((out, x) => {
        if (LIST_ITEM.test(x) && out.length && LIST_ITEM.test(out[out.length - 1])) out[out.length - 1] += `\n${x}`;
        else out.push(x);
        return out;
      }, []);
    return parts.length > most ? [...parts.slice(0, most - 1), parts.slice(most - 1).join("\n")] : parts;
  };
  // 全屏窗口（另一个页面）盖在这一页上面、或者这一页看不见时：同一段回答那边在打，这边不再打一遍、不再响一遍；
  // 回到这一页时，还没打完的直接整段出来（被盖住时计时器被放慢，回来会像又打了一遍）
  const typers = new Set();
  const quiet = () => document.hidden || !!S.covered;
  // 全屏窗口没了（按 Esc、被关掉、工作室重启带走了）这一页不一定收到焦点：以为还被盖着就一直不出声。
  // 盖着的期间隔 COVER_CHECK_MS 问一次后台它还在不在，不在了就当没盖着
  const COVER_CHECK_MS = 2000;
  async function checkCover() {
    if (!S.covered) return;
    try {
      const r = await fetch("/api/assistant/cover");
      if (r.ok && !(await r.json()).open) { S.covered = false; finishTyping(); }
    } catch { /* 问不到：下次再问 */ }
  }
  function watchCover() {
    clearInterval(S.coverTimer);
    S.coverTimer = setInterval(() => { if (S.covered) checkCover(); else clearInterval(S.coverTimer); }, COVER_CHECK_MS);
  }
  const finishTyping = () => [...typers].forEach((f) => f());
  addEventListener("focus", () => { if (S.covered) { S.covered = false; finishTyping(); } });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) finishTyping(); });
  // 一条开头几行「> 原话」：引用你（或它自己）说过的那句，照 QQ 画在气泡里上方，点了跳回原消息
  const QUOTED = /^(?:>[^\n]*(?:\n|$))+/;
  const flat = (t) => (t || "").replace(/\s+/g, "");
  function quoteOf(part) {
    const m = part.match(QUOTED);
    if (!m) return [null, part];
    return [m[0].split("\n").map((l) => l.replace(/^>\s?/, "")).join("\n").trim(), part.slice(m[0].length).trim()];
  }
  // 被引用的那条：从最近往前找你说的、它说的气泡里含这句的
  function quoted(q) {
    const want = flat(q);
    const all = [...body.querySelectorAll(".assist-you, .assist-result.bub")].reverse();
    return want ? all.find((n) => flat(n.querySelector(".tx")?.textContent ?? n.textContent).includes(want)) : null;
  }
  function quoteEl(q) {
    const src = quoted(q);
    const who = !src || src.classList.contains("assist-you") ? "你" : me()?.name || "助手";
    const b = el(`<button type="button" class="assist-quote" title="跳到原消息"><b>${esc(who)}</b><span>${esc(q)}</span><i aria-hidden="true">⤒</i></button>`);
    b.addEventListener("click", (e) => {
      e.stopPropagation();
      if (!src?.isConnected) return;
      src.scrollIntoView({ block: "center", behavior: calmMotion() ? "auto" : "smooth" });
      src.classList.remove("assist-flash");
      void src.offsetWidth;  // 再点一次也重新闪
      src.classList.add("assist-flash");
      src.addEventListener("animationend", () => src.classList.remove("assist-flash"), { once: true });
    });
    return b;
  }
  // stk：这句配的表情包。回答里单独一条 [表情包] 是放图的位置（模型看语境定：前、中、后），打字打到那里再放；
  // 没写位置就放在最后（stickerAfter）
  function note(text, cls = "", run = null, split = false, stk = null) {
    body.querySelector(".assist-empty")?.remove();
    const parts = split && !cls ? bubbles(text, split === "all" ? Infinity : BUBBLES) : [text];
    const slotted = !!stk?.src && parts.includes(STICKER_MARK);
    const got = slotted && !restoring ? fetch(stk.src).then((r) => (r.ok ? r.blob() : null)).catch(() => null) : null;
    const asked = performance.now();
    const isSlot = (i) => slotted && parts[i] === STICKER_MARK;
    // 轮到放图：图好了马上放，没好最多等 STICKER_WAIT；等不到、你又说话了就把这个位置去掉
    const fill = (n) => {
      if (restoring) { n.replaceWith(stickerEl(stk.src, stk.alt, n.dataset.run)); return Promise.resolve(); }
      return Promise.race([got, new Promise((r) => setTimeout(() => r(null), STICKER_WAIT))]).then((blob) => {
        if (blob && (S.spokeAt || 0) <= asked) n.replaceWith(stickerEl(URL.createObjectURL(blob), stk.alt, n.dataset.run));
        else n.remove();
        body.scrollTop = body.scrollHeight;
      });
    };
    // 先把位置都占好（还没轮到的藏着）：中间你又发了话，也不会插到这几条当中
    const bodies = parts.map((p, i) => (cls || isSlot(i) ? (isSlot(i) ? "" : p) : quoteOf(p)[1]));
    const nodes = parts.map((p, i) => {
      if (isSlot(i)) { const n = el(`<div class="assist-stk-slot" hidden></div>`); place(n, run); return n; }
      const n = el(`<div class="assist-result ${cls || "bub"}"></div>`);
      n.hidden = i > 0;
      place(n, run);
      if (!cls) {
        const q = quoteOf(p)[0];
        if (q) n.append(quoteEl(q));
        n.append(el(`<span class="tx"></span>`));
      }
      return n;
    });
    const textOf = (n) => n.querySelector(".tx") || n;
    const all = () => nodes.forEach((n, i) => { if (isSlot(i)) { if (n.isConnected) fill(n); return; } n.hidden = false; textOf(n).textContent = bodies[i]; });
    const later = (over) => { if (stk && !slotted) stickerAfter(stk, run, over); return over; };  // 没写位置：放在最后
    if (cls || restoring || calmMotion() || quiet() || [...text].length < 2) { all(); body.scrollTop = body.scrollHeight; return later(Promise.resolve()); }
    let tick = 0, wait = 0, done = false, gap = false, keys = false, typed;
    const over = new Promise((r) => { typed = r; });  // 最后一条打完
    const gapOff = () => { if (gap) { gap = false; S.typeGap--; refreshHead(); } };
    const keysOn = (on) => { if (keys !== on) { keys = on; S.typeChars = (S.typeChars || 0) + (on ? 1 : -1); refreshHead(); } };  // 正在一个字一个字打
    const type = (i) => {
      gapOff();
      if (isSlot(i)) {  // 轮到放图的位置
        fill(nodes[i]).then(() => { if (done) return; if (i + 1 < nodes.length) type(i + 1); else { done = true; typers.delete(finish); typed(); } });
        return;
      }
      const n = nodes[i], chars = [...bodies[i]];
      let shown = 0;
      n.hidden = false;
      keysOn(true);
      tick = setInterval(() => {  // 25 毫秒一个字
        const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
        shown = Math.min(chars.length, shown + 1);
        textOf(n).textContent = chars.slice(0, shown).join("");
        if (keep) body.scrollTop = body.scrollHeight;
        if (shown < chars.length) return;
        clearInterval(tick);
        keysOn(false);
        if (i + 1 < nodes.length) {  // 下一条还在「输入」
          gap = true; S.typeGap = (S.typeGap || 0) + 1; refreshHead();
          wait = setTimeout(type, isSlot(i + 1) ? 300 : bubbleGap(bodies[i + 1]), i + 1);
        } else { done = true; typers.delete(finish); typed(); }
      }, 25);
    };
    const finish = () => {  // 一下子整段出来（切回这一页、点了气泡）：原来停在最新处就接着停在最新处，不被多出来的几行顶上去
      if (done) return;
      done = true; clearInterval(tick); clearTimeout(wait); gapOff(); keysOn(false);
      const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
      all();
      if (keep) body.scrollTop = body.scrollHeight;
      typers.delete(finish);
      typed();
    };
    typers.add(finish);
    type(0);
    nodes.forEach((n) => n.addEventListener("click", finish, { once: true }));
    return later(over);
  }
  // 功能要用的小模型还没下（现在只有表情包）：在聊天里问一次。点了直接下或作罢，不经过模型；进度在 设置 › 功能组件
  const MODEL_ASK = {
    stickers: { q: "这句挺适合配张表情包。发表情包要先下一个 24 MB 的小模型，下吗？",
      yes: ["下载，以后聊天配表情包", "24 MB，几秒钟"], no: ["先不用", "以后可以在 设置 › 功能组件 里下"],
      done: "好，在下了，下好就能发表情包", skip: "好，以后想要可以在 设置 › 功能组件 里下" },
  };
  function modelAsk(id) {
    const a = MODEL_ASK[id];
    const n = el(`<div class="assist-result ask-opts"></div>`);
    if (!a) return n;
    n.innerHTML = `<p>${esc(a.q)}</p><div class="ao-opts">${[a.yes, a.no].map(([t, d], i) => `
      <button type="button" class="ao-opt" data-pick="${i}"><b>${i + 1}</b><span>${esc(t)}${i === 0 ? `<i class="ao-rec">推荐</i>` : ""}<small>${esc(d)}</small></span>${icon("chevron")}</button>`).join("")}</div>`;
    n.addEventListener("click", (e) => {
      const b = e.target.closest("[data-pick]");
      if (!b || !n.isConnected || !n.classList.contains("ask-opts")) return;
      const yes = b.dataset.pick === "0";
      // 收成一问一答：它问的那句、你挑的那项（你的一句），再回一句
      const [q, you, reply] = [el(`<div class="assist-result bub"></div>`), el(`<div class="assist-you"></div>`), el(`<div class="assist-result bub"></div>`)];
      q.textContent = a.q;
      you.textContent = (yes ? a.yes : a.no)[0];
      reply.textContent = yes ? a.done : a.skip;
      n.replaceWith(q, you, reply);
      body.scrollTop = body.scrollHeight;
      if (yes) fetch(`/api/models/${id}`, { method: "POST" }).catch(() => {});
    });
    return n;
  }
  // 回答配的表情包：图在后台换字。字先发，打完最多再等 STICKER_WAIT；等不到、你又说话了，这次就不发也不补。
  // 只发一张表情包（没有字）却没做出来：把图上那句当成字发
  const STICKER_WAIT = 3000;
  const STICKER_MARK = "[表情包]";  // 和 engine/humanize.STICKER_MARK 一样
  function stickerAfter(s, run, typed, alone = false) {
    if (s?.ask && !restoring) { Promise.resolve(typed).then(() => place(modelAsk(s.ask), run)); return; }
    if (!s?.src) return;
    if (restoring) { sticker(s.src, run, s.alt); return; }
    const asked = performance.now();
    const got = fetch(s.src).then((r) => (r.ok ? r.blob() : null)).catch(() => null);  // 字还在打时就开始取
    const late = new Promise((r) => setTimeout(() => r(null), STICKER_WAIT));
    // 先等字全部打完，再看图：好了马上发，没好最多再等 STICKER_WAIT（图先到也不插到字中间）
    Promise.resolve(typed).then(() => Promise.race([got, late])).then((blob) => {
      if ((S.spokeAt || 0) > asked) return;
      if (blob) sticker(URL.createObjectURL(blob), run, s.alt);
      else if (alone && s.alt) note(s.alt, "", run);
    });
  }
  // 表情包：单独一条，不套气泡；点开整页黑底看大图，Esc / ✕ 关
  function stickerEl(src, alt = "", runId = "") {
    const n = el(`<button type="button" class="assist-sticker" aria-label="表情包${alt ? `「${esc(alt)}」` : ""}，点开看大图"><img alt="" src="${esc(src)}"></button>`);
    if (runId) n.dataset.run = runId;
    n.querySelector("img").addEventListener("error", () => n.remove(), { once: true });  // 程序重启过，做好的图不在了
    n.querySelector("img").addEventListener("load", () => { if (body.scrollHeight - body.scrollTop - body.clientHeight < 200) body.scrollTop = body.scrollHeight; }, { once: true });
    n.addEventListener("click", () => viewSticker(src, n));
    return n;
  }
  function sticker(src, run = null, alt = "") {
    body.querySelector(".assist-empty")?.remove();
    const n = stickerEl(src, alt);
    const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    place(n, run);
    const bottom = () => { if (keep) body.scrollTop = body.scrollHeight; };
    bottom();
    n.querySelector("img").addEventListener("load", bottom, { once: true });  // 图出来才知道多高
    return n;
  }
  function viewSticker(src, from) {
    const box = el(`<div class="stk-view" role="dialog" aria-modal="true" aria-label="表情包"><img alt="" src="${esc(src)}"><button type="button" class="icon-btn" data-close aria-label="关闭">${icon("x")}</button></div>`);
    document.body.append(box);
    const img = box.querySelector("img");  // 小图最多放大到 2 倍，再大就糊了
    const fit = () => { img.style.width = `${img.naturalWidth * 2}px`; };
    if (img.complete) fit(); else img.addEventListener("load", fit, { once: true });
    const close = () => { removeEventListener("keydown", onKey, true); box.remove(); from?.focus(); };
    const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } };
    addEventListener("keydown", onKey, true);
    box.querySelector("[data-close]").addEventListener("click", close);
    box.querySelector("[data-close]").focus();
  }
  function sound(event) {
    if (SCENE || !S.liveOpen || quiet() || mediaPlaying()) return;  // 场景页不出声：声音由你看的那一页放，录像里的由后台按帮手合成  // 音效只在直播窗开着时响；全屏窗口开着时由它响，这一页不再响一遍
    fetch("/api/assistant/sound", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(event),
    }).catch(() => { /* 听不到声音不影响看 */ });
  }
  // 声音按每一个真实操作出（点一下、按一个键、打一个字、滚轮一下），不按步骤：后台每做一下记一条（d.ops，编号递增）
  const opSound = (o) => (o.kind === "type" ? { kind: "type", text: o.text } : o.kind === "key" ? { kind: "key", label: o.label }
    : o.kind === "scroll" ? { kind: "scroll", dy: o.dy || (o.dx ? 0 : 3), dx: o.dx || 0 }
    : { kind: o.kind || "click", button: o.button || "left" });
  function opsEffect(run, d) {
    const ops = d.ops || [], last = ops.length ? ops[ops.length - 1].n : 0;
    if (run.opsSeen == null) { run.opsSeen = last; return; }
    const fresh = ops.filter((o) => o.n > run.opsSeen);
    run.opsSeen = Math.max(run.opsSeen, last);
    // 一下一声、一下一个特效，隔开一点；按着挪的位置（move）不出声、不占间隔，排在它前面那下之后
    let k = 0;
    for (const o of fresh) {
      // 带上哪件事的第几下：几个页面（全屏窗口和原页面）同时在看，后台同一下只放一次
      const at = k * 45, go = () => { if (o.kind !== "move") sound({ ...opSound(o), run: d.id || run.id || "", n: o.n }); opFx(o); wake(); };
      if (o.kind !== "move") k++;
      if (at) setTimeout(go, at); else go();
    }
  }
  // 操作特效，和「执行」时真实屏幕上的一样（flow/io/effects.py 的 EffectBoard）：画在光标那里，一个真实操作一个。
  // 颜色：左键绿、右键橙、中键蓝；标签在光标右下方，第一行是鼠标的（双击、右键、长按、拖动、滚动、悬停），第二行是键盘的
  const BUTTON_COLOR = { left: "rgb(33,196,94)", right: "rgb(245,158,10)", middle: "rgb(56,189,247)" };
  const BUTTON_TEXT = { right: "右键", middle: "中键" };
  const HOVER_COLOR = BUTTON_COLOR.middle;
  const DRAG_SLOP = 8, PRESS_FADE_MS = 600, HOVER_MS = 1000, KBD_MS = 1200, WHEEL_MS = 800;
  function resetFx() {
    S.ripples = []; S.press = null; S.presses = []; S.tags = []; S.wheel = null; S.kbd = null; S.hovers = [];
  }
  resetFx();
  function tag(text, x, y, ms, accent, row = 0) {  // 鼠标旁的小标签：ms 之后 0.3 秒淡出
    const t = performance.now();
    S.tags = S.tags.filter((g) => g.row !== row);  // 同一行只留最新的一个，不叠在一起
    const g = { text, x, y, t, until: t + ms, accent, row };
    S.tags.push(g);
    return g;
  }
  const HAND_MS = 60;  // 按着挪时光标从上一个位置走到新位置用多久
  const TURN_MIN = 5;  // 光标挪了这么多（点，按画布缩放）才转朝向
  function opFx(o) {
    if (o.kind === "move") {  // 按着挪：光标照真实位置走；这一步的光标不再照步骤的位置摆（S.hand）。按着的路线在 drawLive 里跟着光标记
      const c = S.cursor, from = c ? cursorNow(performance.now()) : { x: o.x, y: o.y };
      const now = performance.now(), born = c ? c.born : now;
      S.cursor = !S.glides ? { x: o.x, y: o.y, fromX: from.x, fromY: from.y, t: now, born }  // 「显示操作效果」关着：系统箭头
        : { keys: [[from.x, from.y, 0], [o.x, o.y, HAND_MS / 1000]], key: `hand|${o.n}`, t: now, born, dir: c?.dir ?? null,
          last: c?.last ?? null, turnFrom: c?.turnFrom ?? null };
      S.hand = S.stepKey;
      return;
    }
    if (!S.cursor || o.kind === "type") return;  // 打字的标签跟着步骤里打出来的字走（typedEffect）
    const now = performance.now(), { x, y } = cursorNow(now), button = o.button || "left", color = BUTTON_COLOR[button] || CLICK_COLOR;
    if (o.kind === "click" || o.kind === "double") {
      S.ripples.push({ x, y, t: now, color, double: o.kind === "double" });
      const text = o.kind === "double" ? `${BUTTON_TEXT[button] || ""}双击` : BUTTON_TEXT[button];
      if (text) tag(text, x, y, 600, color);
    } else if (o.kind === "press") {
      S.press = { x, y, t: now, color, path: [[x, y]], released: null };
    } else if (o.kind === "release") {
      const p = S.press;
      if (!p) return;
      p.path.push([x, y]);
      p.released = now;
      S.presses.push(p);
      S.press = null;
      tag(p.dragged ? "拖动" : `长按 ${((now - p.t) / 1000).toFixed(1)} 秒`, x, y, 700, color);
    } else if (o.kind === "scroll") {
      const w = S.wheel, dy = o.dy || 0, dx = o.dx || 0;
      const same = w && now < w.tag.until + 600 && w.dy * dy >= 0 && w.dx * dx >= 0;
      S.wheel = same ? w : { dy: 0, dx: 0, tag: tag("", x, y, WHEEL_MS, HOVER_COLOR) };
      S.wheel.dy += dy; S.wheel.dx += dx;
      const parts = [S.wheel.dy && `${S.wheel.dy > 0 ? "↓" : "↑"} ${Math.abs(S.wheel.dy)}`, S.wheel.dx && `${S.wheel.dx > 0 ? "→" : "←"} ${Math.abs(S.wheel.dx)}`].filter(Boolean);
      Object.assign(S.wheel.tag, { text: `滚动  ${parts.join("  ") || "0"}`, x, y, until: now + WHEEL_MS });
      if (!S.tags.includes(S.wheel.tag)) S.tags.push(S.wheel.tag);
    } else if (o.kind === "key") {
      const k = S.kbd && now < S.kbd.tag.until + 1000 ? S.kbd : { items: [], tag: tag("", x, y, KBD_MS, "rgb(230,230,230)", 1) };
      k.items = [...k.items, keyName(o.label || "")].slice(-3);
      Object.assign(k.tag, { text: `按键  ${k.items.join(" → ")}`, x, y, until: now + KBD_MS });
      if (!S.tags.includes(k.tag)) S.tags.push(k.tag);
      S.kbd = k;
      S.typed = null;  // 键盘那一行换成按键
    } else if (o.kind === "hover") {
      S.hovers.push({ x, y, t: now, ms: HOVER_MS });
      tag("悬停", x, y, HOVER_MS, HOVER_COLOR);
    }
  }
  // 按键的名字照执行时的写法：ctrl+v → Ctrl + V
  const keyName = (k) => String(k).split("+").map((p) => (p.length === 1 ? p.toUpperCase()
    : { cmd: "⌘", command: "⌘", ctrl: "Ctrl", control: "Ctrl", alt: "Alt", option: "⌥", shift: "Shift", enter: "Enter", return: "Enter",
      esc: "Esc", escape: "Esc", space: "空格", tab: "Tab", backspace: "Backspace", delete: "Delete" }[p.toLowerCase()] || p)).join(" + ");
  const fxAlive = (now) => S.ripples.length || S.press || S.presses.length || S.hovers.length
    || S.tags.some((g) => now < g.until + 300);
  // 打字效果，和真实执行时屏幕上的一样（flow/io/effects.py）：每个字一声青轴，鼠标右下方的标签逐字变长
  const TYPED_MS = 1200, TYPED_FADE = 300, TYPED_MAX = 16;
  // 底部的步骤名：出现后停 2 秒再淡出，和系统「短提示」（Android Toast.LENGTH_SHORT）一样长，淡出 200ms
  const LABEL_MS = 2000, LABEL_FADE = 200;
  const labelAlive = (now) => S.label && now - S.label.t < LABEL_MS + LABEL_FADE;
  function typedEffect(steps, before) {
    steps.forEach((step, i) => {
      const had = before?.steps[i]?.typed || "", now = step.typed || "";
      if (now.length <= had.length) return;
      S.typed = { text: now, t: S.typed?.step === i ? S.typed.t : performance.now(), last: performance.now(), step: i };
      S.tags = S.tags.filter((g) => g.row !== 1); S.kbd = null;  // 键盘那一行换成打的字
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
  function drawClick(ctx, x, y, t, s, color = CLICK_COLOR, double = false) {
    const e = 1 - (1 - t) ** 3;
    const ring = (c, width, alpha, r = (8 + 24 * e) * s) => {
      ctx.globalAlpha = alpha; ctx.strokeStyle = c; ctx.lineWidth = width;
      ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.stroke();
    };
    const dot = (color, r, alpha) => {
      ctx.globalAlpha = alpha; ctx.fillStyle = color;
      ctx.beginPath(); ctx.arc(x, y, r * s, 0, 7); ctx.fill();
    };
    ctx.save();
    ring("#fff", 5 * s, (1 - t) * 0.85);
    ring(color, 3 * s, 1 - t);
    if (double) {  // 第二圈稍晚一点、小一点：两下点击
      const t2 = Math.max(0, t - 0.25) / 0.75, r2 = (6 + 16 * (1 - (1 - t2) ** 3)) * s;
      if (t2 > 0) { ring("#fff", 4.5 * s, (1 - t2) * 0.85, r2); ring(color, 2.5 * s, 1 - t2, r2); }
    }
    const d = Math.max(0, 1 - 2 * t);
    dot("#fff", 6, d * 0.85);
    dot(color, 4.5, d);
    ctx.restore();
  }
  // 长按：淡淡一圈 + 每秒转一圈的进度弧 + 中心一个点
  function drawHold(ctx, x, y, held, a, s, color) {
    ctx.save();
    ctx.lineCap = "round";
    ctx.globalAlpha = 0.35 * a; ctx.strokeStyle = color; ctx.lineWidth = 2 * s;
    ctx.beginPath(); ctx.arc(x, y, 16 * s, 0, 7); ctx.stroke();
    const turn = held < 30 ? (held % 1) * Math.PI * 2 : Math.PI * 2;
    ctx.globalAlpha = a; ctx.lineWidth = 4 * s;
    ctx.beginPath(); ctx.arc(x, y, 16 * s, -Math.PI / 2, -Math.PI / 2 + Math.max(0.02, turn)); ctx.stroke();
    ctx.fillStyle = color;
    ctx.beginPath(); ctx.arc(x, y, 5 * s, 0, 7); ctx.fill();
    ctx.restore();
  }
  // 悬停：呼吸的一圈 + 中心一个点
  function drawHover(ctx, x, y, age, a, s) {
    ctx.save();
    ctx.globalAlpha = 0.8 * a; ctx.strokeStyle = HOVER_COLOR; ctx.fillStyle = HOVER_COLOR; ctx.lineWidth = 2.5 * s;
    ctx.beginPath(); ctx.arc(x, y, (13 + 4 * Math.sin(age / 1200 * Math.PI * 2)) * s, 0, 7); ctx.stroke();
    ctx.beginPath(); ctx.arc(x, y, 3.5 * s, 0, 7); ctx.fill();
    ctx.restore();
  }
  // 拖动：起点一个点、沿路的线（白边、按键颜色的芯）、末端一个圈；a = 不透明度（松手后淡出）
  function drawDrag(ctx, pts, a, s, color = CLICK_COLOR) {
    if (pts.length < 2) return;
    const [x0, y0] = pts[0], [x1, y1] = pts[pts.length - 1];
    ctx.save();
    ctx.lineCap = "round"; ctx.lineJoin = "round";
    for (const [ink, width, alpha] of [["#fff", 7 * s, 0.7], [color, 4 * s, 0.9]]) {
      ctx.globalAlpha = alpha * a; ctx.strokeStyle = ink; ctx.lineWidth = width;
      ctx.beginPath(); ctx.moveTo(x0, y0);
      for (const [x, y] of pts.slice(1)) ctx.lineTo(x, y);
      ctx.stroke();
    }
    ctx.globalAlpha = a; ctx.fillStyle = color;
    ctx.beginPath(); ctx.arc(x0, y0, 5 * s, 0, 7); ctx.fill();
    for (const [ink, width, alpha] of [["#fff", 5 * s, 0.85], [color, 3 * s, 1]]) {
      ctx.globalAlpha = alpha * a; ctx.strokeStyle = ink; ctx.lineWidth = width;
      ctx.beginPath(); ctx.arc(x1, y1, 12 * s, 0, 7); ctx.stroke();
    }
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
    S.glides = true;  // 后台给了路线 = 开着「显示操作效果」：按着挪时也画绿色光标
    if (c?.key === key) return;
    S.cursor = { keys, key, t: performance.now(), born: c ? c.born : performance.now(), dir: c?.dir ?? null, last: null };
  }
  // 中途接上一件正在做的事（全屏窗口是另开的一页、刷新、切帮手）：光标直接停在最后一个有位置的步骤上。
  // 只看最后一步的话，最后一步是「放大看」「等一下」这类没有位置的，光标就不见了
  function placeCursor(d) {
    const i = (d.steps || []).findLastIndex((s) => s.at);
    if (i < 0) return;
    const st = d.steps[i], now = performance.now();
    if (st.glide?.length) {
      glideTo(st.glide, `${i + 1}|${st.glide[0]}|${st.glide[st.glide.length - 1]}`);
      S.cursor.t = now - (st.glide[st.glide.length - 1][2] + 1) * 1000;  // 已经游完、冲过头那一下也弹完了
    } else {
      moveCursor(st.at[0], st.at[1]);
      S.cursor.t = now - CURSOR_MS;
    }
    S.cursor.born = now - 1000;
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
  // 全屏时有帮手问你问题：底栏右边的聊天按钮上冒一个气泡提醒，点它推出聊天面板回答
  function askedYou(workers) {
    S.wkAsked ||= {};
    for (const w of workers) {
      const was = S.wkAsked[w.id];
      S.wkAsked[w.id] = w.status;
      if (w.status !== "waiting" || was === "waiting" || !S.full || S.chat || !me()) continue;
      const btn = fsBar.querySelector(".fs-chat");
      speaking.then(() => Greet.ack(btn, btn, () => setChat(true), `${w.icon || "✦"} ${w.short || w.title}在等你回答`));
    }
  }
  // 接管（take over）：直播窗标题栏「✋ 我来操作」；接管着的时候它变成橙色「你在操作」，画面上盖一层「窗口在你的屏幕上」
  const takeBtn = live.querySelector("[data-take]"), held = live.querySelector(".live-held");
  function syncTake(d) {
    const on = !!d?.taken, can = !!d && active(d) && !!d.live;
    takeBtn.hidden = !(can || on);
    takeBtn.classList.toggle("taken", on);
    takeBtn.querySelector("span").textContent = on ? "你在操作" : "我来操作";
    takeBtn.title = on ? "点一下交还给助手" : "助手停下来，它正在用的窗口挪到你的屏幕上，你自己操作";
    held.hidden = !on;
    if (on) held.style.top = `${live.querySelector(".live-screen").offsetTop}px`;
  }
  const takeOver = () => api("POST", "/api/assistant/takeover", { worker: S.run?.data?.worker || "" }).catch((e) => toast(e.message, true));
  const handBack = () => api("POST", "/api/assistant/handback", { worker: S.run?.data?.worker || "" }).catch((e) => toast(e.message, true));
  takeBtn.addEventListener("click", () => (takeBtn.classList.contains("taken") ? handBack() : takeOver()));
  held.querySelector("[data-handback]").addEventListener("click", handBack);

  function onState(d) {
    // 服务器一件事都没有（工作室重启过）：页面上还在做的那件已经没了，收尾说一声，不然一直转圈
    if (!d && active(S.run?.data)) d = { ...S.run.data, status: "failed", error: "工作室重启了，这件事没做完", hint: "要的话再说一遍" };
    if (d?.workers) {
      askedYou(d.workers);
      S.workers = d.workers;
      for (const w of d.workers) if (w.run?.id) workerRun[w.id] = w.run.id;
      if (d.worker) workerRun[d.worker] = d.id;
      for (const w of d.workers) if (w.run && active(w.run) && !S.runs[w.run.id] && S.run) addRun(w.run.id, w.run.text, w.run, false);  // 刷新后没在看的帮手：卡片也接上
      for (const w of d.workers) if (w.run && S.runs[w.run.id]) S.runs[w.run.id].icon = w.icon;  // 做完收起时那一行用它的图标
      for (const w of d.workers) if (w.run) onOther(w.run);  // 没在看的帮手（也包括刚才还在看的那个）
    }
    if (d && S.run && S.run.id !== d.id) {
      if (S.runs[d.id]) switchTo(S.runs[d.id]);  // 正看着的帮手换了
      else if (active(d) && !d.prev && !S.sending) { addRun(d.id, d.text, d); return; }  // 别处派的、正看着的帮手：跟上
    }
    let run = S.run;
    if (d && run && run.id !== d.id && d.prev?.id === run.id) {  // 上一句做完、马上接着做排着队的下一句：先把上一句收尾，再跟上新的
      onState(d.prev);
      if (active(d)) addRun(d.id, d.text, d);
      return;
    }
    if (!d || !run || run.id !== d.id) return;
    const before = run.data;
    // 虚拟屏开了才出现。太窄放不下，就只留「直播」小按钮，不盖住助手窗
    // 不用人看着的事（下载这类）：不自动弹，想看点「直播」
    if (d.live && !d.quiet && !before?.live && !S.liveClosedByUser && room() >= MIN_LIVE_W) S.liveOpen = true;
    const last = d.steps[d.steps.length - 1];
    if (run.joined) {  // 中途接上的：停在最后一个有位置的步骤上，不从头游
      placeCursor(d);
      run.joined = false;
    }
    // 这一步有了位置：光标移过去；按钮类再放波纹和音效
    S.stepKey = `${d.steps.length}|${last?.at}`;
    // 按着挪的时候光标跟真实位置，不回到这一步的位置；拖动那一步只跟真实的手走（预定路线跑在手前面，会被往回拉）
    if (last?.at && S.hand !== S.stepKey && !last.drag) {
      if (last.glide?.length) glideTo(last.glide, `${d.steps.length}|${last.glide[0]}|${last.glide[last.glide.length - 1]}`);
      else moveCursor(last.at[0], last.at[1]);
    }
    // 波纹、长按、拖动这些特效按每一个真实操作画（opsEffect），不按步骤：连着点时两次更新之间按了好几下也一下不漏
    typedEffect(d.steps, before);
    opsEffect(run, d);
    if (last && last.name !== S.label?.text) S.label = { text: last.name, t: performance.now() };
    run.data = d;
    syncTake(d);
    run.secAt = performance.now();  // 后台只在有新进度时才报秒数：两次之间页面自己往上数
    heard(run, d);
    hunchOf(run, d);
    const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    run.card.innerHTML = cardHtml(run);
    if (keep) body.scrollTop = body.scrollHeight;
    if (d.status === "waiting" && run.asked !== d.note) {
      run.asked = d.note;
      const was = restoring;
      restoring ||= !!run.resumed;  // 换页回来：问过的那句早就打出来过了，直接摆上
      if (d.questions?.length) { run.askBlock = questionsBlock(d.note, d.questions); place(run.askBlock, run); body.scrollTop = body.scrollHeight; }
      else if (d.options?.length) { run.askBlock = choiceBlock(d.note, d.options); place(run.askBlock, run); body.scrollTop = body.scrollHeight; }
      else note(d.note, "", run);
      restoring = was;
    }
    run.resumed = false;
    if (run.askBlock && d.status !== "waiting") {  // 答过了（点的、打字回的都算）：按钮收起来，标出选的哪项
      settleChoice(run.askBlock);
      run.askBlock = null;
    }
    drawAnswers(run, d);
    if (d.status === "running") run.asked = null;
    for (const c of d.cards || []) {  // 网页里有好几个视频：挑选卡片（和视频页弹窗里的是同一项）
      if (c.kind !== "pick") continue;
      const open = (run.pickOpen ||= {})[c.id];
      if (c.picked && open?.isConnected) { open.replaceWith(pickCard(c, true)); delete run.pickOpen[c.id]; }  // 打字挑的：也收起来
      if ((run.pickShown ||= new Set()).has(c.id)) continue;
      run.pickShown.add(c.id);
      const card = pickCard(c, !!c.picked);
      if (!c.picked) run.pickOpen[c.id] = card;
      place(card, run);
      body.scrollTop = body.scrollHeight;
    }
    for (const c of d.cards || []) {  // 下载的文件：第一行出现就放进聊天，之后每次更新进度
      if (c.kind !== "files" || !fileRows(c).length) continue;
      if (run.filesCard) run.filesCard.update(c);
      else if (!run.told) { run.filesCard = filesCard(c); place(run.filesCard, run); body.scrollTop = body.scrollHeight; }  // 已经收尾的（刷新后只为接着放画面的那个）：聊天记录里画过了
    }
    if (!active(d) && before?.status !== d.status && !run.told) {
      tell(run, d);
      if (d.status === "stopped") {  // 你点了停下：排着队的那几句也不做了
        for (const q of S.queue.splice(0)) { q.tag.textContent = "已停下，没回"; }
      }
      // 虚拟显示器留着（设置里保留）：直播窗和画面都留着。不留：收完最后一帧再收起直播窗
      // 别的帮手还在干：通道留着（状态更新也走它，关了帮手栏、别的帮手的进展都不再动），只收起直播窗
      if (!d.kept) setTimeout(() => { if (S.run === run) { if (!wkBusy().length) closeStream(); hideLive(run); } }, LIVE_LINGER_MS);
    }
    sync();
    renderStrip();
    renderCap();
    renderGoal();
    renderRest();
    wake();
  }
  // 直播窗常驻：做完了、虚拟显示器留着，直播窗不收，等最后的字幕打完换成「空闲中」（画面调暗，写上一个目标）。
  // 新的一件事开始就撤掉。场景页（录像、直播推流用的）不显示：录像结尾不录到变暗的画面
  const REST_AFTER_MS = 2500, REST_MAX_MS = 20000;
  const REST_WORD = { done: "已完成", failed: "没做成", stopped: "已停下" };
  function renderRest() {
    const d = S.run?.data;
    const resting = !SCENE && !!d && !active(d) && !!d.kept;
    if (!resting) { clearTimeout(S.restTimer); S.restTimer = 0; S.restOf = null; setRest(null); return; }
    if (S.restOf === d.id) return;
    S.restOf = d.id;
    const typing = Math.min(REST_MAX_MS, [...(d.note || "")].length / CAP_CPS * 1000);
    clearTimeout(S.restTimer);
    S.restTimer = setTimeout(() => { if (S.run?.data?.id === d.id && !active(S.run.data)) setRest(S.run.data); }, typing + REST_AFTER_MS);
  }
  function setRest(d) {
    live.classList.toggle("rest", !!d);
    live.querySelector(".lv-rest").hidden = !d;
    live.querySelector(".live-state").textContent = d ? "· 空闲中" : "";
    if (!d) return;
    const goal = d.objective || "", word = REST_WORD[d.status] || "已完成";
    live.querySelector(".lr-s").innerHTML = goal ? `上一个：${esc(goal)} · <b class="${d.status === "done" ? "ok" : ""}">${word}</b>` : "";
  }
  // 回答的出处：平时只露一行「N 个来源」，点开是来源列表（每行前面是网站图标），点一条直接在新标签页打开那个网站。
  // 图标直接从那个网站取（/favicon.ico，浏览器自己缓存），取不到换成按网站名配色的小圆点
  const siteIcon = (c) => `<img class="ct-fav" alt="" src="${esc(`${new URL(c.url).origin}/favicon.ico`)}" data-h="${hueOf(c.site)}" referrerpolicy="no-referrer">`;
  function citeFold(cites, run, last) {
    const box = el(`<div class="ct"><button type="button" class="ct-fold">${cites.length} 个来源<span class="ct-arrow">›</span></button><div class="ct-list" hidden>${
      cites.map((c) => `<a class="ct-item" href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">${siteIcon(c)}<span>${esc(c.title || c.site)}</span><small>${esc(c.site)}</small></a>`).join("")}</div></div>`);
    box.querySelectorAll("img.ct-fav").forEach((img) => img.addEventListener("error", () => {
      img.replaceWith(Object.assign(document.createElement("i"), { className: "ct-fav ct-dot", style: `--h:${img.dataset.h}` }));
    }, { once: true }));
    if (last?.isConnected && last.classList.contains("bub")) last.append(box); else place(box, run);
    const list = box.querySelector(".ct-list");
    box.querySelector(".ct-fold").addEventListener("click", () => {
      list.hidden = !list.hidden;
      box.classList.toggle("open", !list.hidden);
    });
  }
  // 一件事做完了：把回答（或停下、出错的说明）写在它的卡片后面；做成了流程再给个链接
  function tell(run, d) {
    run.told = true;
    // 自动剪辑的结果卡片：放在回答前面（回答一两句说剪了什么，卡片是细节）
    (d.cards || []).forEach((c) => { if (c.kind === "edit" && !(run.editShown ||= new Set()).has(c.id)) { run.editShown.add(c.id); place(editCard(c), run); } });
    if (d.status === "done") {
      if (d.note || !d.sticker) {
        const typed = note(d.note || "做完了。", "", run, d.task ? "all" : true, d.sticker);
        const last = run.tail;  // 回答的最后一条气泡：「N 个来源」收在它里面
        if (d.cites?.length) Promise.resolve(typed).then(() => citeFold(d.cites, run, last));
      } else stickerAfter(d.sticker, run, null, true);
      if (d.suggest && !restoring && run === S.run) showSuggest(d.suggest);
      (d.cards || []).forEach((c) => {
        if (c.kind === "pick" && !(run.pickShown ||= new Set()).has(c.id)) place(pickCard(c, true), run);  // 回看旧任务：只看
        if (c.kind === "moments" && c.hits?.length) place(momentsCard(c), run);
        if (c.kind === "show") place(showCard(c), run);
        if (c.kind === "files" && !run.filesCard && fileRows(c).length) place(run.filesCard = filesCard(c), run);  // 回看旧任务
        if (c.kind !== "video") return;
        place(videoCard(c), run);
        const sum = videoSummary(c);
        if (sum) place(sum, run);
      });
      if (d.flow_id) {
        place(el(`<a class="assist-link" href="/?flow=${encodeURIComponent(d.flow_id)}">打开流程 ›</a>`), run);
        body.scrollTop = body.scrollHeight;
      }
    }
    else if (d.status === "stopped" && d.note) note(d.note, "stopped", run);
    else if (d.status === "failed") note(`${d.error}${d.hint ? `${/[。！？]$/.test(d.error) ? "" : "。"}${d.hint}` : ""}`, "stopped", run);
    // 回答放好了再接上（马上放：重画聊天记录时推迟放会跑到所有记录的最后面）：
    // 记忆更新；改了软件里的东西跟「设置改了」卡片（停下、出错了也照样列出已经改了的）
    (run.memos || []).splice(0).forEach((c) => place(memoCard(c), run));
    (d.cards || []).forEach((c) => { if (c.kind === "settings") place(settingsCard(c), run); });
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
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/assistant/live${ONLY}`);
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
    ws.onclose = () => { S.ws = null; if (active(S.run?.data) || wkBusy().length) setTimeout(openStream, 1000); };
    S.ws = ws;
  }
  // ---------------- 让你挑一个（选择题） ----------------
  // 问题 + 一项一块按钮（圆圈序号、做法、一句说明），最可能的在最上面。点一下 = 回答；回序号、回名字也行（后台认）。
  // 答过以后按钮不能再点，选中的那项标出来
  // 「设置改了」：哪一项 旧 → 新，右上角「撤销」（点了改回去，卡片划掉、写「已撤销」）
  function settingsCard(c) {
    const n = el(`<div class="assist-set"></div>`);
    const draw = () => {
      const tail = c.undone ? `<span class="u">已撤销</span>` : c.undo ? `<button type="button" data-undo>${icon("undo")}撤销</button>` : "";
      n.classList.toggle("undone", !!c.undone);
      n.innerHTML = `<h5>${icon(c.icon || "gear")}${esc(c.title || "设置改了")}${tail}</h5>${(c.rows || []).map((r) => `<div class="r"><b>${esc(r.label)}</b><span>${
        r.after ? `${r.before ? `<s>${esc(r.before)}</s><i>→</i>` : ""}<em>${esc(r.after)}</em>` : `<s>${esc(r.before)}</s>`}</span></div>`).join("")}`;
    };
    draw();
    n.addEventListener("click", async (e) => {
      const b = e.target.closest("[data-undo]");
      if (!b || c.undone) return;
      b.disabled = true;
      try {
        const r = await fetch(`/api/actions/undo/${encodeURIComponent(c.id)}`, { method: "POST" });
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "撤销不了");
        c.undone = true;
        draw();
      } catch (err) {
        b.disabled = false;
        toast(err.message || String(err), true);
      }
    });
    return n;
  }
  // 删东西前的确认：红色「删除」和「算了」，点了就当你说了那一句
  function deleteBlock(question, options) {
    const n = el(`<div class="assist-del"></div>`);
    n.dataset.q = question;
    const [yes, no] = options;
    n.innerHTML = `<b>${esc(question)}</b>${yes.detail ? `<p>${esc(yes.detail)}</p>` : ""}
      <div class="acts"><button type="button" class="btn" data-pick="1">${esc(no?.title || "算了")}</button><button type="button" class="btn danger-fill" data-pick="0">${esc(yes.title)}</button></div>`;
    n.addEventListener("click", (e) => {
      const b = e.target.closest("[data-pick]");
      if (!b || n.dataset.q == null) return;
      settleChoice(n);
      start(options[Number(b.dataset.pick)].title);
    });
    return n;
  }
  // 选项上的排法示意图（拿不准怎么排时让你挑）：一行一个 / 一行两个大图 / 表格，灰色块画个大概
  function layoutSketch(kind) {
    const line = (w) => `<i style="width:${w}%"></i>`;
    const body = kind === "cards" ? [0, 1, 2, 3].map(() => `<span><b></b>${line(80)}</span>`).join("")
      : kind === "table" ? [0, 1, 2, 3].map(() => `<span>${line(100)}${line(100)}${line(100)}</span>`).join("")
        : [0, 1, 2].map(() => `<span><b></b><em>${line(70)}${line(45)}</em></span>`).join("");
    return `<span class="ao-sk ${esc(kind)}" aria-hidden="true">${body}</span>`;
  }
  function choiceBlock(question, options) {
    if (options[0]?.danger) return deleteBlock(question, options);
    const n = el(`<div class="assist-result ask-opts"></div>`);
    n.dataset.q = question;
    n.innerHTML = `<p>${esc(question)}</p><div class="ao-opts">${options.map((o, i) => `
      <button type="button" class="ao-opt" data-pick="${i}"><b>${i + 1}</b><span>${esc(o.title)}${o.recommend ? `<i class="ao-rec">推荐</i>` : ""}${o.detail ? `<small>${esc(o.detail)}</small>` : ""}${o.changes?.length ? `<span class="ao-chips">${o.changes.map((x) => `<em>${esc(x)}</em>`).join("")}</span>` : ""}${
        o.preview ? layoutSketch(o.preview) : ""}</span>${icon("chevron")}</button>`).join("")}
      <button type="button" class="ao-opt ao-other" data-other><b>${icon("edit")}</b><span>其他<small>不是上面这些：直接打字说你想怎么做</small></span></button></div>`;
    n.addEventListener("click", (e) => {
      if (e.target.closest("[data-other]") && n.dataset.q != null) return sayOther();  // 其他：自己说，说的话就是回答
      const b = e.target.closest("[data-pick]");
      if (!b || n.dataset.q == null) return;
      const o = options[Number(b.dataset.pick)];
      if (o.secrets?.length) return secretForm(n, b, o.secrets);  // 「告诉你账号、密码」：在这里填，不当回答发出去
      settleChoice(n);
      if (o.takeover) return takeOver();  // 「我来操作」：窗口挪到你的屏幕上，交还时助手收到「我操作完了」
      start(o.title);
    });
    return n;
  }
  // 一次问几道题（多问题表单）：顶上一排小标签，一次看一题，选了自动到下一题；
  // 带 show_if 的题，前面那题选的不是那项就划掉跳过；最后一页列出选了什么，点「提交」才交出去（「下载视频 · 只下载」）
  function questionsBlock(question, qs) {
    const n = el(`<div class="assist-result ask-opts mq"></div>`);
    n.dataset.q = question;
    const picks = qs.map(() => null);
    let at = 0;  // 第几题；qs.length = 提交页
    const shown = () => {
      const on = [];
      qs.forEach((q, i) => {
        const c = q.show_if;
        on.push(!c || (on[c.question] && picks[c.question] != null && qs[c.question].options[picks[c.question]].title === c.answer));
      });
      return on;
    };
    const next = (from) => { const on = shown(); for (let i = from; i < qs.length; i++) if (on[i] && picks[i] == null) return i; return qs.length; };
    const draw = () => {
      const on = shown();
      // 划掉 = 前面那题答了、选的不是它要的那项（用不着）；前面还没答 = 还没轮到，普通灰色、点不了
      const skip = [];
      qs.forEach((q, i) => {
        const c = q.show_if;
        skip.push(!on[i] && !!c && (picks[c.question] != null || skip[c.question]));
      });
      const tabs = qs.map((q, i) => `<button type="button" data-tab="${i}" class="${i === at ? "on" : skip[i] ? "skip" : picks[i] != null ? "done" : ""}"${
        on[i] ? "" : " disabled"}>${on[i] && picks[i] != null && i !== at ? icon("check") : ""}${esc(q.header)}</button>`);
      const ready = qs.every((q, i) => !on[i] || picks[i] != null);
      tabs.push(`<button type="button" data-tab="${qs.length}" class="${at === qs.length ? "on" : ""}"${ready ? "" : " disabled"}>提交</button>`);
      let html = `<div class="mq-tabs">${tabs.join(`<em>›</em>`)}</div>`;
      if (at < qs.length) {
        const q = qs[at];
        const prev = qs.slice(0, at).map((_, i) => i).filter((i) => on[i]).pop();
        html += `<p>${esc(q.question)}</p><div class="ao-opts">${q.options.map((o, k) => `
          <button type="button" class="ao-opt${picks[at] === k ? " on" : ""}" data-pick="${k}"><b>${k + 1}</b><span>${esc(o.title)}${
            o.recommend ? `<i class="ao-rec">推荐</i>` : ""}${o.detail ? `<small>${esc(o.detail)}</small>` : ""}</span>${icon("chevron")}</button>`).join("")}
          <button type="button" class="ao-opt ao-other" data-other><b>${icon("edit")}</b><span>其他<small>不是上面这些：直接打字说你想怎么做</small></span></button></div>${
          prev != null ? `<div class="mq-foot"><button type="button" class="mq-back" data-tab="${prev}">← 上一题</button></div>` : ""}`;
      } else {
        const skipped = qs.filter((q, i) => skip[i]).map((q) => `「${esc(q.header)}」`);
        html += `<p>就这么做？</p><div class="mq-sum">${qs.map((q, i) => on[i] ? `<button type="button" data-tab="${i}"><b>${esc(q.header)}</b><span>${
          esc(q.options[picks[i]].title)}</span></button>` : "").join("")}</div><div class="mq-foot"><span>${
          skipped.length ? `${skipped.join("")}不用答` : "点上面一项可以改"}</span><button type="button" class="btn primary" data-submit>提交</button></div>`;
      }
      n.innerHTML = html;
    };
    n.addEventListener("click", (e) => {
      if (n.dataset.q == null) return;
      if (e.target.closest("[data-other]")) return sayOther();
      const tab = e.target.closest("[data-tab]");
      if (tab && !tab.disabled) { at = Number(tab.dataset.tab); return draw(); }
      const b = e.target.closest("[data-pick]");
      if (b) {
        picks[at] = Number(b.dataset.pick);
        shown().forEach((on, i) => { if (!on) picks[i] = null; });  // 前面改了：用不着的题清掉
        at = next(at + 1) === qs.length ? next(0) : next(at + 1);
        return draw();
      }
      if (e.target.closest("[data-submit]")) {
        const on = shown();
        settleChoice(n);
        start(qs.flatMap((q, i) => on[i] ? [q.options[picks[i]].title] : []).join(" · "));
      }
    });
    draw();
    return n;
  }
  // 账号 / 密码 / 验证码：填的时候明文（看得清打对没有），填完不走对话，只交给这件事；
  // 你那条画成小条（账号、验证码照写，密码是圆点），助手只拿到代号
  function secretForm(n, b, kinds) {
    if (n.querySelector(".sec-form")) return n.querySelector(".sec-form input")?.focus();
    const f = el(`<form class="sec-form">${kinds.map((k) => `<label><span>${esc(k)}</span>
      <input name="${esc(k)}" autocomplete="off" spellcheck="false" autocapitalize="off"></label>`).join("")}
      <button type="submit" class="btn primary">填进去</button><small>只用在这个网站上，做完就忘</small></form>`);
    b.after(f);
    f.querySelector("input").focus();
    f.addEventListener("click", (e) => e.stopPropagation());
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const values = Object.fromEntries(kinds.map((k) => [k, f.elements[k].value.trim()]).filter(([, v]) => v));
      const empty = kinds.find((k) => !f.elements[k].value.trim());
      if (empty) return f.elements[empty].focus();
      f.querySelector("button").disabled = true;
      try {
        await api("POST", "/api/assistant/secrets", { worker: S.run?.data?.worker || "", values });
        settleChoice(n);  // 你那条（小条）跟着状态画出来
      } catch (err) {
        f.querySelector("button").disabled = false;
        toast(err.message, true);
      }
    });
  }
  // 你给的保密内容：一样一个气泡（账号、验证码照写，密码只画圆点，不露长度）
  const SECRET_ICON = { 账号: "user", 密码: "lock", 验证码: "shield" };
  function youLines(t) {
    const one = (html, text) => {
      const you = el(`<div class="assist-you"></div>`);
      if (html) { you.classList.add("sec"); you.innerHTML = html; } else you.textContent = text;
      return you;
    };
    if (!t?.secrets?.length) return [one("", t?.shown || t?.you || "")];
    return t.secrets.map((c) => one(`${icon(SECRET_ICON[c.kind] || "lock")}${esc(c.kind)}<b>${c.text ? esc(c.text) : "••••••"}</b>`));
  }
  // 选择题的「其他」：光标放进输入框、提示自己说；说完照常是回答（选择题跟着收成一问一答）
  function sayOther() {
    const box = S.full && fsInput.offsetParent ? fsInput : input;
    clearSuggest();
    box.dataset.otherPh ??= box.placeholder;
    box.placeholder = "说说你想怎么做…";
    box.addEventListener("blur", () => {
      if (box.dataset.otherPh != null && !box.value) box.placeholder = box.dataset.otherPh;
      delete box.dataset.otherPh;
    }, { once: true });
    box.focus();
  }
  // 答过了（点的、打字回的都算）：选项收起来，只留问题那一句；你的回答照常作为你的一句话出现在下面
  // 删除确认也一样：收成和它平时说话一样的灰色气泡
  function settleChoice(n) {
    const q = n.dataset.q;
    if (q == null) return;  // 已经收起过了（点了一下收一次，状态变了又来一次）
    delete n.dataset.q;
    n.className = "assist-result bub";
    n.textContent = q;
  }

  // ---------------- 记忆更新 ----------------
  // 记忆里记下、改了、忘了什么：聊天里一张小卡片，每条一行（改了的把旧内容划掉），右上角去人格页管理
  const MEMO_OP = { add: "记住", update: "改了", forget: "忘了" };
  function memoCard(changes) {
    const n = el(`<div class="assist-memo"></div>`);
    n.innerHTML = `<h5>${icon("brain")}记忆更新<a href="/persona?memory=about">管理记忆</a></h5>${changes.map((c) => `
      <div><b class="${esc(c.op)}">${MEMO_OP[c.op] || "记住"}</b><span>${c.op === "forget" ? `<s>${esc(toYou(c.content))}</s>`
        : esc(toYou(c.content))}${c.op === "update" && c.before ? ` <s>${esc(toYou(c.before))}</s>` : ""}</span></div>`).join("")}`;
    return n;
  }
  function showMemo(changes) {
    if (!changes?.length) return;
    // 有事还在做（回答还没出来）：先留着，这件事的回答出来以后跟在回答下面
    const busy = Object.values(S.runs || {}).find((r) => active(r.data));
    if (busy) { (busy.memos ||= []).push(changes); return; }
    body.querySelector(".assist-empty")?.remove();
    const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    body.append(memoCard(changes));
    if (keep) body.scrollTop = body.scrollHeight;
  }

  // ---------------- 视频分析的结果卡片 ----------------
  // 网格图 + 每个分镜的开始时间和说的话（原样）；总结是卡片后面单独的气泡；点网格图看大图（单个分镜 + 底下一排小图，顶上切「整体」）
  const briefUrl = (rel) => `/api/videos/brief/${rel.split("/").map(encodeURIComponent).join("/")}`;
  const clockOf = clockText;
  // 几个人说的：换人就另起一行，前面标「声音N」，情绪、语种跟在后面；没人说话的标出听到的声音（背景音乐、笑声……）
  const turnHtml = (t) => {
    const tags = t.lang || "";
    return `<span class="va-turn">${t.who ? `<b class="va-who">${esc(t.name || `说话人${t.who}`)}</b>` : ""}${tags ? `<i class="va-mood">${esc(tags)}</i>` : ""}${esc(t.text)}</span>`;
  };
  const shotSaid = (r) => r.turns?.length ? r.turns.map(turnHtml).join("")
    : r.text ? esc(r.text)
      : `<span class="va-none">${r.repeat ? `（画面又回到镜头 ${r.n}）` : r.continued ? "（接上一段）" : "（这一段没有说话）"}</span>`;
  // 每段标时间段（像视频章节）；以前存下的总结没有时间，照旧显示镜头号
  const segLabel = (x) => x.start != null ? `${clockOf(x.start)}–${clockOf(x.end ?? x.start)}`
    : x.from === x.to ? x.from : `${x.from}–${x.to}`;
  // 总结单独一个气泡，放在卡片后面：聊天滚到底就是它，不用翻过长长的分镜列表
  function videoSummary(c) {
    if (!c.summary) return null;
    return el(`<div class="assist-result va-sum"><h4>总结</h4><p>${esc(c.summary.overall)}</p>
      ${c.summary.parts.map((x) => `<div class="va-seg"><b>${segLabel(x)}</b><span>${esc(x.text)}</span></div>`).join("")}</div>`);
  }
  // ---------------- 自动剪辑 ----------------
  // 剪掉的每一类：叫法和颜色（时间条、各类几处、核对视图的列表都用这一份；后台的叫法在 live.EDIT_KINDS）
  const EDIT_KINDS = {
    pause: ["停顿", "var(--teal)"], head: ["片头空白", "var(--teal)"], tail: ["片尾空白", "var(--teal)"],
    filler: ["语气词", "var(--orange)"], stutter: ["结巴", "var(--violet)"],
    filler_only: ["口头禅", "var(--info)"], hesitation: ["卡壳", "var(--warn)"], retake: ["说错重来", "var(--danger)"],
    fast_forward: ["快进", "var(--accent)"], idle: ["空闲", "var(--text-3)"],
  };
  const editKind = (k) => EDIT_KINDS[k] || [k, "var(--text-3)"];
  const editSaved = (c) => Math.max(0, Math.round(c.duration || 0) - Math.round(c.kept || 0));  // 和卡片上两个时长相减对得上
  // 结果卡片（设计图 A）：剪前 → 剪后、省多少；时间条上每一道是剪过的地方（颜色是类别）；各类几处；看剪后的 / 核对剪了哪里
  function editCard(c) {
    const n = el(`<div class="assist-result ae"></div>`);
    const kept = c.kept || 1;
    const kinds = Object.keys(EDIT_KINDS).filter((k) => c.counts?.[k]);
    n.innerHTML = `<div class="ae-h">自动剪辑<small title="${esc(c.title)}">${esc(c.title)}</small></div>
      <div class="ae-big"><b>${clockOf(Math.round(c.duration || 0))}</b><i>→</i><b>${clockOf(Math.round(c.kept || 0))}</b><em>省 ${spanText(editSaved(c))}</em></div>
      <div class="ae-bar">${(c.marks || []).map(([t, k]) => `<span style="left:${Math.min(100, (t / kept) * 100).toFixed(2)}%;background:${editKind(k)[1]}"></span>`).join("")}</div>
      ${kinds.length ? `<div class="ae-chips">${kinds.map((k) => `<span><i style="background:${editKind(k)[1]}"></i>${editKind(k)[0]}<b>${c.counts[k]}</b></span>`).join("")}</div>`
        : `<p class="ae-none">没有找到要剪的地方，视频原样留着</p>`}
      <div class="ae-btns"><button type="button" class="pri" data-ae="play">${icon("play")}看剪后的</button>
        <button type="button" data-ae="review">${icon("layers")}核对剪了哪里</button></div>`;
    n.addEventListener("click", (e) => {
      const b = e.target.closest("[data-ae]");
      if (!b) return;
      if (b.dataset.ae === "review") return EditReview.open(c.id);
      if (location.pathname === "/videos") dispatchEvent(new CustomEvent("cw:play-edit", { detail: { id: c.id } }));
      else location.href = `/videos?edit=${encodeURIComponent(c.id)}`;
    });
    return n;
  }

  // 核对视图（设计图 V2）：一个大画面，「剪后 / 原片」切换（切到原片接着同一处放，听剪之前什么样）；
  // 画面下的时间条上每一道是剪过的地方；右边全部剪辑点，按类别筛，点一条跳到那一处前 2 秒播放；← → 上一处 / 下一处。
  // 盖满整页，和分镜查看器同一个底；只有 Esc / ✕ 关
  const EditReview = (() => {
    const BEFORE = 2;  // 点一条：从那一处前几秒开始放
    let box = null, P = null, mode = "cut", only = "", cur = -1, held = null;  // held：点的那一条，放到它之前一直亮它
    const segs = () => [...P.spans.map(([a, b]) => [a, b, 1]), ...(P.ff || [])].sort((x, y) => x[0] - y[0]);
    const outOf = (t) => { let done = 0; for (const [a, b, k] of segs()) { if (t < a) return done; if (t < b) return done + (t - a) / k; done += (b - a) / k; } return done; };
    const srcOf = (o) => { let done = 0; for (const [a, b, k] of segs()) { const len = (b - a) / k; if (o < done + len) return a + (o - done) * k; done += len; } return P.duration; };
    const video = () => box?.querySelector("video");
    const nowOut = () => { const v = video(); return !v ? 0 : mode === "cut" ? v.currentTime : outOf(v.currentTime); };
    const rows = () => (P.removed || []).filter((r) => !only || r.kind === only);
    function mark(text) { return esc(text || "").replace(/【(.+?)】/g, "<s>$1</s>"); }
    function draw() {
      const kinds = Object.keys(EDIT_KINDS).filter((k) => (P.removed || []).some((r) => r.kind === k));
      const count = (k) => (P.removed || []).filter((r) => r.kind === k).length;
      box.innerHTML = `<div class="va-lb-top"><b>核对剪辑</b><small>${esc(P.title)} · ${clockOf(Math.round(P.duration))} → ${clockOf(Math.round(P.kept))} · ${(P.removed || []).length} 处</small>
          <button type="button" class="va-lb-x" data-er="close" title="关闭 (Esc)" aria-label="关闭">${icon("x")}</button></div>
        <div class="er-main"><div class="er-stage">
          <span class="va-lb-seg er-seg">${[["cut", "剪后"], ["src", "原片"]].map(([m, t]) => `<button type="button" data-er-mode="${m}" class="${mode === m ? "on" : ""}"
            ${m === "src" && !P.source_ok ? `disabled title="原片不在了，可能已经删掉"` : ""}>${t}</button>`).join("")}</span>
          <video playsinline controls src="${mode === "cut" ? `/api/edits/file/${encodeURIComponent(P.id)}` : `/api/edits/source/${encodeURIComponent(P.id)}`}"></video>
          <div class="er-tl" data-er="track"><i class="er-done"></i>${(P.removed || []).map((r) => `<span style="left:${Math.min(100, (r.out / (P.kept || 1)) * 100).toFixed(2)}%;background:${editKind(r.kind)[1]}"></span>`).join("")}<i class="er-ph"></i></div>
          <div class="er-tlx"><span>0:00</span><span>每一道是剪过的地方，颜色是类别</span><span>${clockOf(Math.round(P.kept))}</span></div>
          <p class="er-hint">切到「原片」接着同一处放，听剪之前是什么样 · ← → 上一处 / 下一处</p>
        </div><div class="er-side">
          <div class="er-filters"><button type="button" class="${only ? "" : "on"}" data-er-only="">全部 <b>${(P.removed || []).length}</b></button>${kinds.map((k) => `<button type="button" class="${only === k ? "on" : ""}" data-er-only="${k}"><i style="background:${editKind(k)[1]}"></i>${editKind(k)[0]} <b>${count(k)}</b></button>`).join("")}</div>
          <div class="er-rows">${rows().map((r, i) => `<button type="button" class="er-row" data-er-row="${i}"><span class="t">${clockOf(r.out)}</span>
            <span class="w"><em style="background:${editKind(r.kind)[1]}">${editKind(r.kind)[0]}</em><span class="l">${r.kind === "fast_forward" ? `快进 ${r.to - r.from < 60 ? `${(r.to - r.from).toFixed(1)} 秒` : spanText(r.to - r.from)}` : `−${(r.to - r.from).toFixed(2)} 秒`}</span></span>
            ${r.text ? `<span class="x">${mark(r.text)}</span>` : ""}</button>`).join("")}</div>
        </div></div>`;
      hydrateIcons(box);
      const v = video();
      v.addEventListener("timeupdate", tick);
    }
    function tick() {
      if (!box) return;
      const o = nowOut(), pct = `${Math.min(100, (o / (P.kept || 1)) * 100).toFixed(2)}%`;
      box.querySelector(".er-ph").style.left = pct;
      box.querySelector(".er-done").style.width = pct;
      const list = rows();
      let i = -1;
      for (let k = 0; k < list.length && list[k].out <= o + 0.05; k++) i = k;
      if (held != null) { if (o < list[held]?.out + 0.05 && o >= list[held]?.out - BEFORE - 0.5) i = held; else held = null; }
      if (i !== cur) {
        cur = i;
        box.querySelectorAll(".er-row.on").forEach((x) => x.classList.remove("on"));
        const row = box.querySelector(`[data-er-row="${i}"]`);
        if (row) { row.classList.add("on"); row.scrollIntoView({ block: "nearest" }); }
      }
    }
    function seekOut(o, play = true) {
      const v = video();
      const go = () => { v.currentTime = Math.max(0, mode === "cut" ? o : srcOf(o)); if (play) v.play().catch(() => {}); };
      if (v.readyState >= 1) go(); else v.addEventListener("loadedmetadata", go, { once: true });
    }
    function jump(i) {
      const list = rows();
      if (!list.length) return;
      i = Math.max(0, Math.min(list.length - 1, i));
      const r = list[i];
      held = i;
      if (mode === "cut") seekOut(Math.max(0, r.out - BEFORE));
      else { const v = video(); v.currentTime = Math.max(0, r.from - BEFORE); v.play().catch(() => {}); }
    }
    function switchTo(m) {
      if (m === mode || (m === "src" && !P.source_ok)) return;
      const o = nowOut(), was = !video()?.paused;
      mode = m;
      draw();
      seekOut(o, was);  // 接着同一处放
    }
    function onClick(e) {
      const t = e.target;
      if (t.closest("[data-er=close]")) return close();
      const m = t.closest("[data-er-mode]");
      if (m) return switchTo(m.dataset.erMode);
      const f = t.closest("[data-er-only]");
      if (f) { only = f.dataset.erOnly; cur = -1; held = null; const o = nowOut(), was = !video().paused; draw(); seekOut(o, was); return; }
      const r = t.closest("[data-er-row]");
      if (r) return jump(Number(r.dataset.erRow));
      const tr = t.closest("[data-er=track]");
      if (tr) { const b = tr.getBoundingClientRect(); seekOut(Math.min(1, Math.max(0, (e.clientX - b.left) / b.width)) * (P.kept || 0), !video().paused); }
    }
    function onKey(e) {
      if (!box) return;
      if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); return close(); }
      if (e.target.closest?.("input, textarea")) return;
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault(); e.stopImmediatePropagation();
        jump(e.key === "ArrowRight" ? cur + 1 : (cur > 0 ? cur - 1 : 0));
      }
      if (e.key === " " && e.target === document.body) { e.preventDefault(); const v = video(); if (v.paused) v.play().catch(() => {}); else v.pause(); }
    }
    function close() {
      video()?.pause();
      box?.remove();
      box = null;
      removeEventListener("keydown", onKey, true);
    }
    async function open(id) {
      let plan;
      try { plan = await (await fetch(`/api/edits/plan/${encodeURIComponent(id)}`)).json(); } catch { plan = null; }
      if (!plan?.spans) { toast("这个剪好的视频不在了，可能已经删掉", true); return; }
      close();
      P = plan; mode = "cut"; only = ""; cur = -1; held = null;
      box = el(`<div class="va-lb er-lb" role="dialog" aria-modal="true" aria-label="核对剪辑：${esc(P.title)}"></div>`);
      document.body.append(box);
      box.addEventListener("click", onClick);
      addEventListener("keydown", onKey, true);
      draw();
    }
    return { open };
  })();
  window.EditReview = EditReview;

  function videoCard(c) {
    const n = el(`<div class="assist-result va"></div>`);
    const shots = c.shots || [];
    const count = shots.filter((r) => !r.repeat).length;
    const pic = c.grids?.length ? `<button type="button" class="va-grid" data-va="grid" title="看网格图"><img src="${briefUrl(c.grids[0])}" alt="网格图"></button>` : "";
    n.innerHTML = `<div class="va-h">分镜和文字稿<small><span class="va-name" title="${esc(c.title)}">${esc(c.title)}</span><span class="va-num">· ${count} 个分镜 · ${clockOf(c.seconds || 0)}</span></small></div>
      ${pic}${c.speech_ok === false ? `<p class="va-note">语音识别用不了，只有分镜画面</p>` : ""}
      <ol class="va-list" style="--nd:${String(Math.max(1, ...shots.map((r) => r.n || 0))).length}">${shots.map((r) => r.repeat  // 画面切回之前的镜头：不占序号，写明回到第几个，再接这段说的话
        ? `<li class="re"><b title="画面回到镜头 ${esc(r.n)}">↺</b><span><small>${clockOf(r.start || 0)}</small><em>回到镜头 ${esc(r.n)}</em>${r.text ? `：${esc(r.text)}` : ""}</span></li>`
        : `<li><b>${esc(r.n)}</b><span><small>${clockOf(r.start || 0)}</small>${shotSaid(r)}</span></li>`).join("")}</ol>`;
    n.addEventListener("click", (e) => {  // 点网格图打开查看器（在文件夹中显示在视频页的播放窗口里）
      const b = e.target.closest("[data-va]");
      if (b) viewImages(c, b.dataset.va, 0);
    });
    return n;
  }
  // ---------------- 下载的文件（浏览器下的文件 + 助手下的视频，一行一个） ----------------
  // 在下的那一行整行就是进度条（灰底 = 全部，淡绿 = 已经下好的）；下好了：打开、在文件夹中显示；没下成：红字原因 + 再试一次
  const sizeText = (n) => n >= 1 << 30 ? `${(n / (1 << 30)).toFixed(1)} GB` : n >= 1 << 20 ? `${(n / (1 << 20)).toFixed(1)} MB`
    : n >= 1024 ? `${Math.round(n / 1024)} KB` : n > 0 ? `${n} B` : "";
  const FILE_POLL_MS = 1000;
  // 卡片上放哪几行：助手下的视频（v-）不放，进度在那一步上，详细的在视频页「下载视频」按钮的弹窗里
  const fileRows = (c) => (c.items || []).filter((r) => !String(r.id).startsWith("v-"));
  function filesCard(c) {
    const n = el(`<div class="assist-files"></div>`);
    let rows = fileRows(c).map((r) => ({ ...r }));
    const pct = (r) => r.size > 0 ? Math.min(100, Math.floor(r.got * 100 / r.size)) : 0;
    const sub = (r) => {
      if (r.status === "going") {
        const part = r.size > 0 ? `${sizeText(r.got)} / ${sizeText(r.size)}` : sizeText(r.got) || "开始下载";
        return `${r.size > 0 ? `<b>${pct(r)}%</b> · ` : ""}${esc(part)}`;
      }
      if (r.status === "failed") return `<span class="bad">没下成：${esc(r.error || "下载没成功")}</span>`;
      if (r.status === "stopped") return "已停下";
      return esc([sizeText(r.size), r.site].filter(Boolean).join(" · "));
    };
    const acts = (r) => r.status === "done" ? `<button type="button" data-f="open" title="打开">${icon(r.kind === "video" ? "play" : "page")}</button>
        <button type="button" data-f="reveal" title="在文件夹中显示">${icon("folder")}</button>`
      : r.status === "going" ? `<button type="button" data-f="stop" title="停下">${icon("x")}</button>`
        : `<button type="button" data-f="retry" title="再试一次">${icon("refresh")}</button>`;
    const draw = () => {
      // 视频在视频库里（不在「下载」文件夹）：全是视频就带去视频页；有别的文件才打开「下载」文件夹
      const onlyVideos = rows.length > 0 && rows.every((r) => r.kind === "video");  // 浏览器下的视频也进视频库
      const where = onlyVideos ? `<a href="/videos?tab=dl" data-f="videos">去视频页看</a>` : `<a href="#" data-f="folder">打开「下载」文件夹</a>`;
      n.innerHTML = `<h5>${icon("download")}下载的文件${where}</h5>${rows.map((r) => `
        <div class="fr ${esc(r.status)}" data-id="${esc(r.id)}" style="--p:${pct(r)}%">
          <span class="ft ${esc(r.kind)}">${esc(r.ext || "")}</span>
          <div class="fm"><div class="fn" title="${esc(r.name)}">${esc(r.name)}</div><div class="fs">${sub(r)}</div></div>
          <span class="fa">${acts(r)}</span></div>`).join("")}`;
    };
    const post = async (url) => {
      const r = await fetch(url, { method: "POST" });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "没做成");
      return r.json();
    };
    // 任务结束以后还在下的（再试一次的）：自己问进度，直到下完
    let polling = false;
    const follow = async () => {
      if (polling) return;
      polling = true;
      while (rows.some((r) => r.status === "going") && n.isConnected) {
        await new Promise((ok) => setTimeout(ok, FILE_POLL_MS));
        for (const r of rows.filter((x) => x.status === "going")) {
          const got = await fetch(`/api/files/${encodeURIComponent(r.id)}`).then((x) => x.ok ? x.json() : null).catch(() => null);
          if (got) Object.assign(r, got); else r.status = "stopped";  // 问不到了（工作室重启过）：不再转
        }
        draw();
      }
      polling = false;
    };
    n.addEventListener("click", async (e) => {
      const b = e.target.closest("[data-f]");
      if (!b) return;
      e.preventDefault();
      const r = rows.find((x) => x.id === b.closest("[data-id]")?.dataset.id);
      const id = r && encodeURIComponent(r.id);
      try {
        if (b.dataset.f === "videos") location.href = "/videos?tab=dl";  // 下的视频在「下载的视频」标签
        else if (b.dataset.f === "folder") await post("/api/files/folder");
        else if (b.dataset.f === "open" && r.kind === "video" && r.play) playAt(r.play, 0);  // 视频用视频页的播放器
        else if (b.dataset.f === "open") await post(`/api/files/${id}/open`);
        else if (b.dataset.f === "reveal") await post(`/api/files/${id}/reveal`);
        else if (b.dataset.f === "stop") { await post(`/api/files/${id}/stop`); }
        else if (b.dataset.f === "retry") {
          b.disabled = true;
          Object.assign(r, await post(`/api/files/${id}/retry`));
          draw();
          follow();
        }
      } catch (err) {
        b.disabled = false;
        toast(err.message || String(err), true);
      }
    });
    n.update = (fresh) => {  // 任务还在做：后台给的是最新的
      const mine = new Map(rows.map((r) => [r.id, r]));
      rows = fileRows(fresh).map((r) => ({ ...(mine.get(r.id) || {}), ...r }));
      draw();
    };
    draw();
    if (rows.some((r) => r.status === "going") && !active(S.run?.data)) follow();
    return n;
  }
  // 网页里找到好几个视频：勾选要下的（同视频页的下载弹窗），下载选中的交给同一个下载队列
  // 挑好了（或回看旧任务）：卡片收成普通的一问一答，和别的选择题一样
  function pickCard(c, done) {
    const asked = () => { const q = el(`<div class="assist-result bub"></div>`); q.textContent = PickList.asked(c); return q; };
    if (done) return asked();
    const n = el(`<div class="assist-result pk-card"></div>`);
    let sel = PickList.all(c), sending = false;
    const draw = () => { n.innerHTML = PickList.html(c, sel); };
    n.addEventListener("click", async (e) => {
      if (sending) return;
      const got = PickList.click(e, c, sel);
      if (got === "go") {
        sending = true;
        try { await PickList.send(c.id, c, sel); } catch (err) { sending = false; toast(err.message, true); return; }
        const you = el(`<div class="assist-you"></div>`);
        you.textContent = PickList.answer(c, sel);
        n.replaceWith(asked(), you);
        return;
      }
      if (got) { sel = got; draw(); }
    });
    draw();
    return n;
  }
  // 在视频里找到的片段：每处一张分镜图（序号、时间角标同网格图）+ 时间段 + 画面里发生了什么 + 这段说的话；点图打开查看器
  function momentsCard(c) {
    const n = el(`<div class="assist-result va"></div>`);
    const tile = (h, k) => `<button type="button" class="va-pic" data-hit="${k}" title="${clockOf(h.start || 0)}–${clockOf(h.end || h.start || 0)}"><img src="${briefUrl(h.image)}" alt=""><span class="va-no">${esc(h.n)}</span><span class="va-tm">${clockOf(h.start || 0)}</span></button>`;
    // 找到的多（数几次、都找出来）：像网格图那样一格一格全排出来，点一格看那个镜头；少的照旧一处一行
    const many = c.hits.length > HIT_ROWS;
    n.innerHTML = `<div class="va-h">找到的片段<small><span class="va-name" title="${esc(c.title)}">${esc(c.title)}</span><span class="va-num">· ${c.total != null && c.total > c.hits.length ? `${c.hits.length} / 共 ${c.total} 处` : `${c.hits.length} 处`}</span></small></div>
      ${many ? `<div class="va-hits">${c.hits.filter((h) => h.image).map((h) => tile(h, c.hits.indexOf(h))).join("")}</div>` : ""}
      ${(many ? [] : c.hits).map((h, k) => `<div class="va-hit">
        ${h.image ? `<button type="button" class="va-pic" data-hit="${k}"><img src="${briefUrl(h.image)}" alt=""><span class="va-no">${esc(h.n)}</span><span class="va-tm">${clockOf(h.start || 0)}</span></button>` : ""}
        <div class="va-hit-t"><b>${clockOf(h.start || 0)}–${clockOf(h.end || h.start || 0)}</b>${h.what ? ` ${esc(h.what)}` : ""}</div>
        ${h.said ? `<div class="va-hit-said">「${esc(h.said)}」</div>` : ""}</div>`).join("")}`;
    n.addEventListener("click", (e) => {
      const b = e.target.closest("[data-hit]");
      if (!b) return;
      const want = c.hits[Number(b.dataset.hit)].n;
      const at = (c.shots || []).filter((r) => r.image && !r.repeat).findIndex((r) => r.n === want);
      viewImages(c, "one", Math.max(0, at));
    });
    return n;
  }
  // 把找到的东西给你看（模型用 show 挑的方式）：拼图按出场分段 / 列表左图右字（没图就只有文字）/ 表格 / 一两张大图。
  // 图都是分析过的视频里的镜头：点一张打开大图查看器，前后翻得到
  function showCard(c) {
    const n = el(`<div class="assist-result va sh sh-${esc(c.view)}"></div>`);
    // 缺画面（这一集没有、这一行没图）放空图，和真图一样大小
    const none = (label) => `<span class="va-pic no-pic">${emptyPic(label)}</span>`;
    const pic = (h, cls = "va-pic") => h?.image ? `<button type="button" class="${cls}" data-n="${esc(h.n)}" data-set="${esc(h.set ?? "")}"><img src="${briefUrl(h.image)}" alt=""><span class="va-no">${esc(h.n)}</span><span class="va-tm">${clockOf(h.start || 0)}</span></button>` : "";
    const count = (c.groups || []).reduce((k, g) => k + g.items.length, 0);  // 几个视频放在一张卡片里：title 是「N 个视频」
    const head = c.title ? `<div class="va-h">${esc(c.heading || "找到的片段")}<small><span class="va-name" title="${esc(c.title)}">${esc(c.title)}</span>${count ? `<span class="va-num">· ${count} 处</span>` : ""}</small></div>`
      : c.heading ? `<div class="va-h">${esc(c.heading)}</div>` : "";
    let body = "";
    if (c.view === "grid") {
      body = (c.groups || []).map((g) => `<div class="sh-seg">${g.title || g.note ? `<div class="sh-seg-h"><b>${esc(g.title)}</b><small>${g.items.length ? `${g.items.length} 个镜头` : "没有"}${g.note ? ` · ${esc(g.note)}` : ""}</small></div>` : ""}
        <div class="sh-strip">${g.items.length ? g.items.map((h) => pic(h)).join("") : none()}</div></div>`).join("");
    } else if (c.view === "list") {
      const imgs = (c.rows || []).some((r) => r.image || r.cover);
      const cover = (r) => r.cover ? `<span class="va-pic"><img src="/api/videos/thumb/${r.cover.split("/").map(encodeURIComponent).join("/")}" alt="" loading="lazy">${
        r.length ? `<span class="va-tm">${esc(r.length)}</span>` : ""}</span>` : "";
      // 视频时长：有封面就标在图右下角（同视频页），没图才跟在名字后面
      const len = (r) => r.length && !r.cover ? ` <span class="sh-len">${esc(r.length)}</span>` : "";
      // 上面标题、下面说明；镜头图右下角已经标了开始时间，时间只是那个时就不再写一遍
      const tm = (r) => r.time && !(r.image && r.time.trim() === clockOf(r.start || 0)) ? r.time : "";
      // 带网址的一行：标题是字，下面一行小字是网址本身，只有它能点（新标签页打开）；没有标题就只放这行网址
      const url = (r) => r.url ? `<a class="sh-url" href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">${esc(r.url)}</a>` : "";
      const words = (r) => `${r.title ? `<b class="sh-tt">${esc(r.title)}</b>` : ""}${url(r)}${tm(r) ? `<b>${esc(tm(r))}</b>` : ""}${r.text || len(r) ? `<p>${esc(r.text || "")}${len(r)}</p>` : ""}${r.small ? `<small>${esc(r.small)}</small>` : ""}`;
      // 怎么排是模型挑的（layout）：大图卡片 / 表格 / 一行一条（没写就一行一条）
      const rs = c.rows || [];
      const col = (k) => rs.some((r) => r[k]);
      body = c.layout === "cards" ? `<div class="sh-cards">${rs.map((r) => `<div>${pic(r) || cover(r) || (imgs ? none() : "")}${words(r)}</div>`).join("")}</div>`
        : c.layout === "table" ? `<div class="sh-tw"><table class="sh-table">${rs.map((r) => `<tr>${imgs ? `<td class="pic">${pic(r) || cover(r) || none()}</td>` : ""}${
          col("title") ? `<td class="first">${esc(r.title || "")}</td>` : ""}${col("url") ? `<td>${url(r)}</td>` : ""}${
          col("time") ? `<td${col("title") ? "" : ' class="first"'}>${esc(r.time || "")}</td>` : ""}${col("text") ? `<td${col("time") || col("title") ? "" : ' class="first"'}>${esc(r.text || "")}</td>` : ""}${
          col("small") ? `<td>${esc(r.small || "")}</td>` : ""}${col("length") && !imgs ? `<td class="n">${esc(r.length || "")}</td>` : ""}</tr>`).join("")}</table></div>`
        : `<div class="sh-list ${imgs ? "" : "plain"}">${(c.rows || []).map((r) => `<div class="sh-row">${imgs ? pic(r) || cover(r) || none() : ""}
        <div>${words(r)}</div></div>`).join("")}</div>`;
    } else if (c.view === "table") {
      body = `<div class="sh-tw"><table class="sh-table">${c.columns?.length ? `<tr>${c.columns.map((x) => `<th>${esc(x)}</th>`).join("")}</tr>` : ""}
        ${(c.cells || []).map((row) => `<tr>${row.map((x, i) => `<td${i === 0 ? ' class="first"' : ""}>${esc(x)}</td>`).join("")}</tr>`).join("")}</table></div>`;
    } else if (c.view === "image") {
      const two = (c.images || []).length > 1;
      body = `<div class="sh-big ${two ? "two" : ""}">${(c.images || []).map((h) => `<figure>${pic(h)}${h.caption ? `<figcaption>${esc(h.caption)}</figcaption>` : ""}</figure>`).join("")}</div>`;
    }
    n.innerHTML = head + body;
    n.addEventListener("click", (e) => {
      const b = e.target.closest("[data-n]");
      if (!b) return;
      const v = c.sets?.[b.dataset.set] ? { ...c, ...c.sets[b.dataset.set] } : c;  // 这个镜头是哪个视频的
      const at = (v.shots || []).filter((r) => r.image && !r.repeat).findIndex((r) => String(r.n) === b.dataset.n);
      viewImages(v, "one", Math.max(0, at));
    });
    return n;
  }
  // 图片查看器右上角 ⋯ 里的操作：跟着看的是什么变（单个分镜 / 网格图），图来自哪个视频文件夹（folder）才有播放、设封面。
  // 叫法按两个平台通用的写：在文件夹中显示（访达 / 资源管理器）、用默认程序打开（预览 / 照片）
  const COPY_KEY = IS_MAC ? "⌘C" : "Ctrl+C";
  function viewerItems(c, mode, r) {
    const said = (c.shots || []).filter((x) => x.text);
    const items = mode === "one" ? [
      c.folder && ["play", "play", "从这里开始播放"], null,
      ["copy-img", "copy", "复制图片", COPY_KEY], r.text && ["copy-text", "page", "复制这段话"], null,
      c.folder && ["cover", "image", "设为视频封面"], ["save", "download", "存到下载文件夹"], null,
      ["open", "window", "用默认程序打开"], ["reveal", "folder", "在文件夹中显示"],
    ] : [
      said.length && ["copy-all", "page", "复制全部文字稿"], c.grids?.length && ["save-grids", "download", c.grids.length > 1 ? `存 ${c.grids.length} 张网格图到下载文件夹` : "存网格图到下载文件夹"], null,
      (c.grids?.length || c.folder) && ["reveal-grid", "folder", "在文件夹中显示"],
    ];
    // 去掉没有的项、开头结尾和连着的分隔线
    const out = items.filter((x) => x !== false && x !== undefined && x !== "" && x !== 0);
    return out.filter((x, k) => x || (k > 0 && k < out.length - 1 && out[k - 1]));
  }
  const viewerMenu = (items) => `<div class="va-lb-menu" role="menu">${items.map((x) => x
    ? `<button type="button" role="menuitem" data-act="${x[0]}">${icon(x[1])}<span>${x[2]}</span>${x[3] ? `<kbd>${x[3]}</kbd>` : ""}</button>`
    : "<hr>").join("")}</div>`;
  // 复制图片：剪贴板只认 PNG，JPEG 先画到画布上转一下；ClipboardItem 收 Promise，点击的那一下还算数（Safari 也行）
  function copyImage(url) {
    const png = (async () => {
      const img = new Image();
      img.src = url;
      await img.decode();
      const cv = Object.assign(document.createElement("canvas"), { width: img.naturalWidth, height: img.naturalHeight });
      cv.getContext("2d").drawImage(img, 0, 0);
      return new Promise((ok) => cv.toBlob(ok, "image/png"));
    })();
    return navigator.clipboard.write([new ClipboardItem({ "image/png": png })])
      .then(() => toast("图片已复制"), () => toast("这个浏览器不让复制图片：用「存到下载文件夹」吧", true));
  }
  const copyWords = (text, done) => navigator.clipboard.writeText(text)
    .then(() => toast(done, "info"), () => toast("复制没成功：浏览器不让写剪贴板", true));
  // 从某个时间开始放这个视频：在视频页就直接打开播放器，别的页面跳到视频页再打开
  function playAt(folder, at) {
    if (location.pathname === "/videos") dispatchEvent(new CustomEvent("cw:play", { detail: { folder, at } }));
    else location.href = `/videos?play=${encodeURIComponent(folder)}&t=${Math.floor(at)}`;
  }
  // 图片查看器：铺满整个页面、盖在助手窗上。单个分镜 = 大图 + 说的话 + 底下一排小图；网格图 = 所有分镜排成网格，点一格看它。
  // 右上角 ⋯ 是更多操作（viewerItems）
  function viewImages(c, mode, at) {
    // 只放不重复的分镜（和生成的网格图一样）：画面又回到之前某个镜头的那几段不再摆一格，序号 1、2、3……一直数下去
    const shots = (c.shots || []).filter((r) => r.image && !r.repeat);
    if (!shots.length) return;
    const box = el(`<div class="va-lb" role="dialog" aria-modal="true" aria-label="视频分析：${esc(c.title)}"></div>`);
    document.body.append(box);
    let i = Math.max(0, Math.min(at, shots.length - 1));
    // 回到网格图：停在离开时滚到的地方，标出刚才看的那一格（翻到看不见的地方就滚到它在中间）；只在这次打开期间记着
    let gridTop = null, viewed = mode === "one";
    let fromGrid = false;  // 从网格图点进的单个分镜：✕ / Esc 先回网格图，在网格图上再关
    let menuOpen = false;
    const thumb = (r, k, cls) => `<button type="button" class="va-pic ${cls} ${k === i && (mode === "one" || viewed) ? "on" : ""}" data-go="${k}">
      <img src="${briefUrl(r.image)}" alt="" loading="lazy"><span class="va-no">${esc(r.n)}</span><span class="va-tm">${clockOf(r.start || 0)}</span></button>`;
    const draw = () => {
      const r = shots[i];
      if (box.querySelector(".va-lb-grid")) gridTop = box.querySelector(".va-lb-main").scrollTop;
      const seg = `<span class="va-lb-seg">${[["grid", "网格图"], ["one", "单个分镜"]].map(([m, t]) =>
        `<button type="button" class="${m === mode ? "on" : ""}" data-mode="${m}">${t}</button>`).join("")}</span>`;
      // 网格图：所有分镜排成一格一格（角标和网格图文件里的一样），点一格看那个分镜
      const main = mode === "grid"
        ? `<div class="va-lb-grid" style="--cols:${Math.min(6, Math.ceil(Math.sqrt(shots.length)))}">${shots.map((x, k) => thumb(x, k, "")).join("")}</div>`
        : `<button type="button" class="va-lb-arrow l" data-step="-1" ${i ? "" : "disabled"} aria-label="上一个">${icon("chevron")}</button>
           <div class="va-lb-shot"><span class="va-pic big"><img src="${briefUrl(r.image)}" alt=""><span class="va-no">${esc(r.n)}</span><span class="va-tm">${clockOf(r.start || 0)}</span></span>
             <div class="va-lb-say">${shotSaid(r)}</div></div>
           <button type="button" class="va-lb-arrow r" data-step="1" ${i < shots.length - 1 ? "" : "disabled"} aria-label="下一个">${icon("chevron")}</button>`;
      const items = viewerItems(c, mode, r);
      const more = items.length ? `<span class="va-lb-more-wrap"><button type="button" class="va-lb-more ${menuOpen ? "on" : ""}" data-more aria-label="更多" aria-haspopup="menu" aria-expanded="${menuOpen}">${icon("more")}</button>
          ${menuOpen ? viewerMenu(items) : ""}</span>` : "";
      box.innerHTML = `<div class="va-lb-top"><b>${esc(c.title)}</b><small>${shots.length} 个分镜 · ${clockOf(c.seconds || 0)}</small>${seg}
          ${more}<button type="button" class="va-lb-x" data-close aria-label="关闭">${icon("x")}</button></div>
        <div class="va-lb-main">${main}</div>
        ${mode === "one" ? `<div class="va-lb-strip">${shots.map((x, k) => thumb(x, k, "")).join("")}</div>` : ""}`;
      box.querySelector(".va-lb-strip .on")?.scrollIntoView({ block: "nearest", inline: "center" });
      if (mode === "grid") {
        const main = box.querySelector(".va-lb-main"), on = box.querySelector(".va-lb-grid .on");
        main.scrollTop = gridTop ?? 0;
        if (on) {
          const a = on.getBoundingClientRect(), m = main.getBoundingClientRect();
          if (a.top < m.top || a.bottom > m.bottom) on.scrollIntoView({ block: "center" });
        }
      }
      const say = box.querySelector(".va-lb-say");  // 字超过三行：底部淡出，滚到底就不淡
      if (say) {
        const fade = () => say.classList.toggle("more", say.scrollTop + say.clientHeight < say.scrollHeight - 2);
        fade();
        say.addEventListener("scroll", fade, { passive: true });
      }
    };
    const close = () => { removeEventListener("keydown", onKey, true); box.remove(); };
    const setMenu = (on) => {
      if (menuOpen === on) return;
      menuOpen = on;
      const main = box.querySelector(".va-lb-main"), top = main.scrollTop;  // 开关菜单不让网格图跳回顶上
      draw();
      box.querySelector(".va-lb-main").scrollTop = top;
    };
    const post = (path, body, done) => api("POST", path, body).then((x) => { if (done) toast(done); return x; }, (e) => toast(e.message, true));
    const run = (act) => {
      const r = shots[i];
      const name = `${c.title} 分镜${r.n}`;
      if (act === "play") { close(); return playAt(c.folder, r.start || 0); }
      if (act === "copy-img") return copyImage(briefUrl(r.image));
      if (act === "copy-text") return copyWords(r.text, "这段话已复制");
      if (act === "copy-all") {
        return copyWords((c.shots || []).filter((x) => x.text).map((x) => `${clockOf(x.start || 0)} ${x.text}`).join("\n"), "文字稿已复制");
      }
      if (act === "cover") return post("/api/videos/cover", { file: r.image }, "封面换好了");
      if (act === "save") {
        return post("/api/videos/save-copy", { items: [{ file: r.image, name }] }).then((x) => x && toast(`已存到下载文件夹：${x.saved[0]}`));
      }
      if (act === "save-grids") {
        const many = c.grids.length > 1;
        return post("/api/videos/save-copy", { items: c.grids.map((g, k) => ({ file: g, name: `${c.title} 网格图${many ? k + 1 : ""}` })) })
          .then((x) => x && toast(many ? `${x.saved.length} 张网格图已存到下载文件夹` : `已存到下载文件夹：${x.saved[0]}`));
      }
      if (act === "open") return post("/api/videos/open-file", { file: r.image });
      if (act === "reveal") return post("/api/videos/reveal", { file: r.image });
      if (act === "reveal-grid") return post("/api/videos/reveal", c.grids?.length ? { file: c.grids[0] } : { folder: c.folder });
    };
    const back = () => {
      if (mode === "one" && fromGrid) { mode = "grid"; fromGrid = false; draw(); } else close();
    };
    const go = (k) => {
      if (mode === "grid") fromGrid = true;
      i = Math.max(0, Math.min(shots.length - 1, k)); mode = "one"; viewed = true; menuOpen = false; draw();
    };
    const onKey = (e) => {
      if (e.key === "Escape" && menuOpen) { e.preventDefault(); e.stopPropagation(); setMenu(false); }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); back(); }
      else if (e.key.toLowerCase() === "c" && (IS_MAC ? e.metaKey : e.ctrlKey) && mode === "one" && !String(getSelection())) {
        e.preventDefault(); run("copy-img");
      }
      else if (e.key === "ArrowLeft" && mode === "one") { e.preventDefault(); go(i - 1); }
      else if (e.key === "ArrowRight" && mode === "one") { e.preventDefault(); go(i + 1); }
    };
    addEventListener("keydown", onKey, true);
    box.addEventListener("click", (e) => {
      const a = e.target.closest("[data-more], .va-lb-menu [data-act]");
      if (a?.dataset.more !== undefined) return setMenu(!menuOpen);
      if (a) { setMenu(false); return run(a.dataset.act); }
      if (menuOpen && clickedOutside(e, ".va-lb-menu")) return setMenu(false);  // 点菜单外面先只收起菜单
      const t = e.target.closest("[data-close], [data-mode], [data-go], [data-step]");
      if (t?.dataset.close !== undefined) return back();
      if (t?.dataset.mode) {
        if (t.dataset.mode === "one" && mode === "grid") fromGrid = true;  // 用顶上的切换进单个分镜：也算从网格图来的
        if (t.dataset.mode === "grid") fromGrid = false;
        mode = t.dataset.mode;
        return draw();
      }
      if (t?.dataset.go) return go(Number(t.dataset.go));
      if (t?.dataset.step) return go(i + Number(t.dataset.step));
      // 点空白处什么都不做：只有右上角的 ✕ 和 Esc 能关（网格图、单个分镜都一样）
    });
    draw();
  }
  function cardOf(card, data) {
    const run = { id: data.id, card, tail: card, data, open: false, secAt: performance.now(), answered: answersOf(data).length };
    card.addEventListener("click", (e) => {  // 每张卡片管自己的展开，回看旧任务也行
      if (!e.target.closest("[data-toggle]")) return;
      run.open = !run.open;
      card.innerHTML = cardHtml(run);
    });
    card.innerHTML = cardHtml(run);
    return run;
  }
  // 你回答它的问题（在这一页点的、打的，还是别处回的：聊天软件、另一个标签页）：聊天里是「你的回答」，思考链从这里接一张新卡片
  function answersOf(d) { return (d?.talk || []).filter((t) => t.answer); }
  function answerTurn(run, text, at = run.data.steps.length, secrets = null) {
    body.querySelector(".assist-empty")?.remove();
    const yous = youLines({ shown: text, secrets });
    const card = el(`<div class="assist-card"></div>`);
    run.card.innerHTML = chainHtml({ ...run.data, status: "done", steps: run.data.steps.slice(run.base || 0, at) });
    run.base = at;
    for (const you of yous) you.dataset.run = run.id;
    card.dataset.run = run.id;
    if (run.tail?.isConnected) run.tail.after(...yous, card); else body.append(...yous, card);
    run.card = card;
    run.tail = card;
    card.addEventListener("click", (e) => {  // 回答以后接的新卡片也要能展开（原来只有第一张绑了）
      if (!e.target.closest("[data-toggle]") || run.card !== card) return;
      run.open = !run.open;
      card.innerHTML = cardHtml(run);
    });
    card.innerHTML = cardHtml(run);
    body.scrollTop = body.scrollHeight;
  }
  // 后台记着的回答里，这一页还没画的（不是在这一页回的）：照记录补上
  function drawAnswers(run, d) {
    const got = answersOf(d);
    for (let i = run.answered || 0; i < got.length; i++) answerTurn(run, got[i].shown || got[i].you, Math.min(got[i].at ?? d.steps.length, d.steps.length), got[i].secrets);
    run.answered = Math.max(run.answered || 0, got.length);
  }
  // 这次启动以来做完的一件事：你说的话、它问你的和你答的、收起的卡片、它的回答，照原样直接显示
  function pastRun(d) {
    body.querySelector(".assist-empty")?.remove();
    if (d.text) {
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = d.text;
      body.append(you);
    }
    if (d.hunch) note(d.hunch, "", null, true);
    for (const t of answersOf(d)) {
      if (t.q) note(t.q);
      body.append(...youLines(t));
    }
    const card = el(`<div class="assist-card"></div>`);
    body.append(card);
    const run = cardOf(card, d);
    run.hunchShown = !!d.hunch;
    return run;  // 结果由 restore 在它真正做完的位置放（tell）
  }
  // 聊天记录在后台留到程序重启：打开、刷新、换页都照着重画，和模型记得的一致
  let restoring = false;
  async function restore() {
    let items = [];
    try { items = (await (await fetch("/api/assistant/transcript")).json()).items || []; } catch { return; }
    restoring = true;
    // 问题和卡片按开始的先后放；结果等到它做完的那个时间点再放（几件同时干，先做完的结果排前面，和当时看到的一样）
    const pending = [];
    const flush = (until) => {
      pending.sort((a, b) => a.end - b.end);
      while (pending.length && (until === undefined || pending[0].end <= until)) {
        const { run, d } = pending.shift();
        run.tail = body.lastElementChild;
        tell(run, d);
      }
    };
    for (const e of items) {
      flush(e.at);
      if (e.kind === "active") body.append(el(`<div class="assist-slot" data-slot="${esc(e.id)}"></div>`));  // 还在干的：先占位
      else if (e.kind === "reach") note(e.text, "", null, true);
      else if (e.kind === "memo") body.append(memoCard(e.changes || []));
      else if (e.kind === "chat") {  // 帮手在干活时助手自己回的一句
        const you = el(`<div class="assist-you"></div>`);
        you.textContent = e.you;
        body.querySelector(".assist-empty")?.remove();
        body.append(you);
        if (e.options?.length) {  // 后面还有话：这道已经答过了，直接是一问一答的文字
          const b = choiceBlock(e.text, e.options);
          body.append(b);
          if (e !== items[items.length - 1]) settleChoice(b);
        }
        else if (e.text) note(e.text, "", null, true, e.sticker);
        else stickerAfter(e.sticker, null, null, true);
      } else pending.push({ run: pastRun(e.run), d: e.run, end: e.end ?? e.at ?? 0 });
    }
    flush();
    restoring = false;
    body.scrollTop = body.scrollHeight;
  }
  function addRun(id, text, data = null, look = true) {
    if (S.runs[id]) {  // 已经有这件事的卡片（状态推送和发消息的回复谁先到不一定）：不再加一份
      if (look && S.run !== S.runs[id]) switchTo(S.runs[id]);
      return;
    }
    body.querySelector(".assist-empty")?.remove();
    let resumed = false;
    const card = el(`<div class="assist-card"></div>`);
    // 排着队的那几句一起轮到了（后台合成一句交给它）：去掉「排队中」，卡片接在最后一句下面
    const all = S.queue.map((q) => q.text).join("\n");
    const one = S.queue.findIndex((q) => q.text === text);  // 视频的队：一个一个轮到，不一定排在最前
    const waited = S.queue.length && text === all ? S.queue.splice(0) : one >= 0 ? S.queue.splice(one, 1) : null;
    if (waited) {
      waited.forEach((q) => q.tag.remove());
      waited[waited.length - 1].you.after(card);
    } else {
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = text;
      const held = body.querySelector(`[data-slot="${CSS.escape(id)}"]`);  // 刷新、换页前就在干的：放回它原来的位置
      resumed = !!held;
      const slot = held || [...body.querySelectorAll(".assist-spot")].find((x) => x.dataset.text === text);  // 你说这句时占好的位置
      if (slot) slot.replaceWith(you, card); else body.append(you, card);
    }
    const keptLive = S.liveOpen && !!S.run?.data?.kept;  // 上一件留着虚拟显示器：直播窗不收，接着看
    const run = cardOf(card, data || { id, text, status: "running", steps: [], sec: 0 });
    run.opsSeen = data ? null : 0;  // 中途接上的（刷新、别的帮手）：已经做过的操作不补放声音
    run.resumed = resumed;  // 之前就在干的：它已经问过的那句直接摆出来，不重新打一遍
    run.joined = !!data;  // 中途接上的（全屏窗口、刷新）：光标直接停在最后的位置，不重播
    S.runs[id] = run;
    card.dataset.run = id;
    const mine = card.previousElementSibling;  // 你说的那句（排过队的是最后一句）：和卡片一起算这件事的
    if (mine?.classList.contains("assist-you")) mine.dataset.run = id;
    if (!look) { body.scrollTop = body.scrollHeight; renderStrip(); return; }  // 只添一张卡片，接着看现在这个
    S.run = run;
    resetFx();
    S.cursor = null;
    S.label = null;
    S.typed = null;
    if (!S.full && !keptLive) { S.image?.close?.(); S.image = null; }  // 接着看同一块屏（全屏、留着的）：旧画面留到新的一帧到，不黑一下
    body.scrollTop = body.scrollHeight;
    // 新任务先不开直播窗：真开了虚拟屏才出现（onState），只是聊天不开。全屏着、留着的就一直开着。
    // 换页、刷新时接手的任务虚拟屏早就开着了（onState 等不到「刚开出来」那一刻）：照你上次的选择直接开
    S.liveOpen = S.full || keptLive || (!!data?.live && !data.quiet && !S.liveClosedByUser && room() >= MIN_LIVE_W);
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
  // 全屏推出了聊天窗：回的话聊天记录里就有，不再从右上角的头像冒气泡
  function talkFace() {
    if (S.full) return S.chat ? [null, null] : [fsAva, () => setChat(true)];
    return S.open ? [assist.querySelector(".assist-me"), () => {}] : [fab.querySelector(".assist-face"), (spot) => enterChat(spot)];
  }
  // 模型读到插的话、想好下一步了：头像点一下头，把它回的那句冒在头顶（没回就说「收到」）
  function heard(run, d) {
    // 录像、直播用的场景页：你插的话是在你那一页发送时自己冒的，这里只能从记录里看到，照样冒出来，回的话排在它后面。
    // 刚打开时已经回完（或想完不回）的：你的话和它的回话都不再冒；还没回的照样先冒你的话，
    // 不然录像开始前说的那句没了，只剩它的回话，像它自己冒出来的
    if (SCENE) {
      const fresh = !run.mined;
      run.mined ||= new Set();
      run.bubbled ||= new Set();
      (d.talk || []).forEach((t, i) => {
        if (run.mined.has(i) || t.answer) return;
        run.mined.add(i);
        if (fresh && (t.reply || t.settled)) { run.bubbled.add(i); return; }
        mine(t.shown || t.you);
      });
    }
    // 排着队的那句被当成了回答（它想完接着问了个问题）：不再是「排队中」
    (d.talk || []).filter((t) => t.answer).forEach((t) => {
      const at = S.queue.findIndex((q) => q.text === t.you);
      if (at >= 0) { S.queue.splice(at, 1)[0].tag.remove(); run.answered = (run.answered || 0) + 1; }
    });
    let settled = false, replied = false;
    (d.talk || []).forEach((t, i) => {
      run.bubbled ||= new Set();
      if (run.bubbled.has(i) || !t.heard || t.answer) return;
      if (!t.reply && !t.settled && active(d)) return;  // 还在想怎么回：后台想完会标 settled
      run.bubbled.add(i);
      settled = true;
      if (!t.reply || !active(d) || !me()) return;  // 没回这句、活干完了（回答在聊天框的结果里）：不冒「收到」这种空话
      replied = true;
      const who = wkBusy().length >= 2 ? S.workers.find((w) => (w.run?.id || (w.focus && S.run?.id)) === run.id)?.icon : "";
      speaking.then(() => {  // 你的话还没说完，它不抢话
        const [face, open] = talkFace();
        if (face) Greet.ack(face, face, open, who ? `${who} ${t.reply}` : t.reply);  // 几个帮手在干：开头是哪个帮手
      });
    });
    // 你又说了、它还没想完的：「思考中」留着；回完上一句还有没想完的，等回的那句念完再冒「思考中」
    const pending = active(d) && (d.talk || []).some((t) => !t.answer && !t.settled && !t.reply);
    if (replied && pending) {
      const said = (d.talk || []).filter((t) => t.reply).pop()?.reply || "";
      speaking.then(() => setTimeout(ponder, ([...said].length * .05 + .2) * 1000 + REPLY_READ_MS));
    } else if ((settled || !active(d)) && !replied && !pending) speaking.then(() => Greet.unthink());  // 想完了没回话：收掉
  }
  const REPLY_READ_MS = 3000;  // 回的那句念完后留多久（和气泡的 SHOW_MS 一样）
  // 头像上的「思考中」：和窗口里那行一样，字一个个跳、亮光扫过、三个点闪
  function ponder() {
    const [face, open] = talkFace();
    if (!S.full || !face || !S.run || !active(S.run.data)) return;
    const now = performance.now() / 1000, ago = (period) => `${-(now % period).toFixed(3)}s`;
    Greet.think(face, open, `<span class="assist-wave" style="--hop-at:${ago(1.2)};--sweep-at:${ago(1.8)}">${
      [..."思考中"].map((c, i) => `<i style="--i:${i}">${c}</i>`).join("")}<span class="assist-dots">${
      [3, 4, 5].map((i) => `<b style="--i:${i}"></b>`).join("")}</span></span>`);
  }
  async function start(text, flow = "") {
    S.spokeAt = performance.now();  // 你又说话了：还没出来的表情包就不发了
    let r;
    clearSuggest();
    // 发出去这一刻它是不是在等你回答：回答要进聊天框。不能等后台回话再看——那时它多半已经接着干活了，会被当成插话
    const answering = !!S.run && S.run.data?.status === "waiting";
    const answered = answering ? S.run : null;
    if (answered) answered.answered = (answered.answered || 0) + 1;
    heardYou();
    S.sending = true;  // 发出去到显示之间，别让「跟上」抢先显示一遍
    setTimeout(() => { S.sending = false; }, FOLLOW_MS);
    // 按下发送就在聊天末尾占个位置：几句话同时在等后台判断，谁的回复先到都放回各自的位置，顺序跟你说话的先后一样
    const spot = el(`<div class="assist-spot" hidden></div>`);
    spot.dataset.text = text;
    if (!answering) body.append(spot);
    const put = (...nodes) => { body.querySelector(".assist-empty")?.remove(); if (spot.isConnected) spot.replaceWith(...nodes); else body.append(...nodes); };
    try {
      r = await fetch("/api/assistant/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, flow, persona: personaLine(), grit: Growth.load()?.grit ?? null }) });
    } catch (e) { spot.remove(); if (answered) answered.answered--; note("连不上工作室。确认它还开着，再试一次。", "stopped"); return; }
    const j = await r.json().catch(() => ({}));
    if (answered && r.ok && !j.steered) answered.answered--;  // 没当成回答（另开了一件事、排队了）：不算
    if (r.ok && S.full && !S.chat && !j.steered) mine(text);  // 全屏时聊天窗收着：你说的话从输入框上方冒出来（插话本来就冒）
    if (!r.ok) {
      if (answered) answered.answered--;
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = text;
      put(you);
      // 404：页面是新的，后端还在跑旧代码（后端不会自动更新）
      note(r.status === 404 ? "工作室还在运行旧版本。关掉它，再运行一次 uv run cyber-worker studio。" : j.detail || "没有开始，再试一次。", "stopped");
      return;
    }
    if (j.answer || j.sticker) {  // 帮手在干活时，助手自己回了一句（闲聊、常识，或者问你交给谁）：照聊天那样进聊天框
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = text;
      put(you);
      const after = { id: "", tail: you };  // 回答紧跟在你这句后面（后面已经有别的了也一样）
      if (j.options?.length) { place(choiceBlock(j.answer, j.options), after); body.scrollTop = body.scrollHeight; }
      else if (j.answer) note(j.answer, "", after, true, j.sticker);
      else stickerAfter(j.sticker, after, null, true);
      if (j.suggest) showSuggest(j.suggest);
      if (S.full && !S.chat) { const [face, open] = talkFace(); if (face) speaking.then(() => Greet.ack(face, face, open, j.answer)); }
      return;
    }
    if (j.queued) {  // 它还在想怎么回上一句：这句照常进聊天记录，标「排队中」，回完上一句接着回它
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = text;
      const tag = el(`<div class="assist-queued">排队中</div>`);
      put(you, tag);
      S.queue.push({ text: j.as || text, you, tag, video: !!j.place });
      body.scrollTop = body.scrollHeight;
      return;
    }
    if (j.steered) spot.remove();  // 插话、回答它的问题：不占这个位置
    if (j.steered && S.run && !answering) {  // 干活时插话：不进聊天记录、不切断思考链，用气泡对话
      mine(text).then(ponder);  // 不先回「等一下」：你的话收走后头像上「思考中」，想好了在原处换成回的那句（heard）
      return;
    }
    if (j.steered && S.run) {  // 回答它问的问题：它没在干活，照常进聊天框
      answerTurn(answered || S.run, j.shown || text);
      return;
    }
    if (j.dispatched && S.run && active(S.run.data)) { addRun(j.id, text, null, false); return; }  // 另派的帮手：画面不换，点帮手栏才换
    addRun(j.id, text);
  }
  assist.querySelector("form").addEventListener("submit", (e) => {
    e.preventDefault();
    if (SCENE) return;
    const text = input.value.trim();
    if (!text) {
      if (sendBtn.dataset.kind === "stop") { sendBtn.disabled = true; fetch("/api/assistant/stop", { method: "POST", headers: { "Content-Type": "application/json" }, body: stopBody() }).catch(() => {}); }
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
  const follow = () => fetch(`/api/assistant/state${ONLY}`).then((r) => r.json()).then(({ run }) => {
    if (active(run) && !S.sending && S.run?.id !== run.id) { S.open = true; S.openedAt = Date.now(); addRun(run.id, run.text, run); }
    else if (run?.kept && !active(run) && !S.run && !S.ws) {  // 刷新、换页时虚拟显示器还留着：直播窗接着放
      // 只为接着放画面：聊天记录里已经画过它的回答和结果，不再补画一遍（不然「你的回答」和卡片会重复）
      S.run = { id: run.id, data: run, card: document.createElement("div"), answered: answersOf(run).length, told: true, opsSeen: null };
      S.liveOpen = !S.liveClosedByUser && room() >= MIN_LIVE_W;
      openStream();
      sync();
    }
  }).catch(() => { /* 连不上时等你发指令再说 */ });
  if (!SCENE) sendReplyProfile();
  window.addEventListener("cw:persona", () => { if (!SCENE) sendReplyProfile(); });  // 助手改了人格：说话方式跟着换  // 人格设定改过（人格页改完换页、刷新）就送一次，自动拟回复照新的来
  (WORKER ? Promise.resolve() : restore()).finally(follow);
  if (!SCENE) connectEvents((ev) => { if (ev.type === "memo") showMemo(ev.changes); });  // 记忆改了：马上说  // 帮手自己的场景不放聊天记录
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
      over.hidden = true;
      ctx.fillStyle = "#fff"; ctx.font = `${14 * (W / 600)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      const d = S.run?.data;
      const say = !active(d) ? "开始干活后这里显示操作"
        : d.live || doing(d) && d.steps?.some((x) => x.at) ? "正在准备虚拟屏…" : "这个帮手在后台干活，没有画面";
      ctx.fillText(say, W / 2, H / 2);
      return;
    }
    // 不变形：按比例放进窗口。比例只差一点点（取整造成的）就铺满，免得边上露出一条细黑边
    const fit = Math.min(W / img.width, H / img.height), fill = Math.max(W / img.width, H / img.height);
    const k = fill / fit < 1.03 ? fill : fit;
    const iw = img.width * k, ih = img.height * k, ox = (W - iw) / 2, oy = (H - ih) / 2;
    ctx.imageSmoothingQuality = "high";  // 放大到全屏时字边更清楚
    ctx.drawImage(img, ox, oy, iw, ih);
    placeOver(ox, oy, iw, ih);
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
    S.hovers = S.hovers.filter((h) => now - h.t < h.ms + 300);
    for (const h of S.hovers) drawHover(ctx, X(h.x), Y(h.y), now - h.t, Math.min(1, (now - h.t) / 150, (h.t + h.ms + 300 - now) / 300), dpr);
    S.ripples = S.ripples.filter((r) => now - r.t < (r.double ? 600 : CLICK_MS));
    for (const r of S.ripples) drawClick(ctx, X(r.x), Y(r.y), (now - r.t) / (r.double ? 600 : CLICK_MS), dpr, r.color, r.double);
    // 按住不放（和执行时屏幕上的一样）：原地是长按（进度弧一秒一圈），挪开了就是拖动（起点一个点，沿光标走过的路画线，光标处一个圈）；松手后淡出
    const press = (p, a) => {
      const pts = p.path.map(([x, y]) => [X(x), Y(y)]);
      p.dragged ||= pts.some(([x, y]) => Math.hypot(x - pts[0][0], y - pts[0][1]) > DRAG_SLOP * dpr);
      if (p.dragged) drawDrag(ctx, pts, a, dpr, p.color);
      else drawHold(ctx, pts[0][0], pts[0][1], ((p.released ?? now) - p.t) / 1000, a, dpr, p.color);
    };
    if (S.press) {
      const last = S.press.path[S.press.path.length - 1];
      if (pos && Math.hypot(pos.x - last[0], pos.y - last[1]) > 0.0005) S.press.path.push([pos.x, pos.y]);
      press(S.press, 1);
    }
    S.presses = S.presses.filter((p) => now - p.released < PRESS_FADE_MS);
    for (const p of S.presses) press(p, 1 - (now - p.released) / PRESS_FADE_MS);
    if (running && pos && S.cursor.keys) {  // 绿色光标
      const c = S.cursor, px = X(pos.x), py = Y(pos.y);
      const sp = c.last ? Math.hypot(px - c.last[0], py - c.last[1]) : 0;  // 这一帧挪了多少（画布像素）
      // 朝向只跟够大的挪动转（TURN_MIN）：看着补的那一两个像素、往回拉一下不让它掉头
      if (!c.turnFrom) c.turnFrom = [px, py];
      if (pos.still < 0 && Math.hypot(px - c.turnFrom[0], py - c.turnFrom[1]) > TURN_MIN * dpr) {
        c.dir = Math.atan2(py - c.turnFrom[1], px - c.turnFrom[0]);
        c.turnFrom = [px, py];
      }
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
    const pill = (text, cx, cy, alpha, accent) => {  // 和操作效果的标签同一个样子（accent：左边一个彩色小圆点）
      const v = dpr, dot = accent ? 14 * v : 0;
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.font = `${13 * v}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      const tw = ctx.measureText(text).width + 24 * v + dot;
      const lx = cx ?? ox + iw / 2, ly = cy ?? oy + ih - 24 * v;
      ctx.fillStyle = "rgba(24,24,27,.88)"; ctx.strokeStyle = "rgba(255,255,255,.24)"; ctx.lineWidth = v;
      ctx.beginPath(); ctx.roundRect(lx - tw / 2, ly - 13 * v, tw, 26 * v, 13 * v); ctx.fill(); ctx.stroke();
      if (accent) { ctx.fillStyle = accent; ctx.beginPath(); ctx.arc(lx - tw / 2 + 16 * v, ly, 4 * v, 0, 7); ctx.fill(); }
      ctx.fillStyle = "#fff"; ctx.fillText(text, lx + dot / 2, ly);
      ctx.restore();
      return tw;
    };
    // 标签放在光标右下方（第一行鼠标的，第二行键盘的），出不了画面
    const beside = (text, x, y, row, accent) => {
      ctx.font = `${13 * dpr}px sans-serif`;
      const half = (ctx.measureText(text).width + 24 * dpr + (accent ? 14 * dpr : 0)) / 2, gap = 6 * dpr;
      return [Math.min(Math.max(X(x) + 20 * dpr + half, ox + half + gap), ox + iw - half - gap),
        Math.min(Y(y) + (14 + row * 30) * dpr, oy + ih - 19 * dpr)];
    };
    S.tags = S.tags.filter((g) => now < g.until + 300);
    for (const g of S.tags) {
      if (!g.text) continue;
      const [cx, cy] = beside(g.text, g.x, g.y, g.row, g.accent);
      pill(g.text, cx, cy, Math.max(0, Math.min(1, (now - g.t) / 100 + 0.2, (g.until + 300 - now) / 300)), g.accent);
    }
    const typing = running && typedAlive(now);
    if (running && labelAlive(now) && !typing && !S.full) pill(S.label.text, null, null, Math.min(1, (now - S.label.t) / 180, (S.label.t + LABEL_MS + LABEL_FADE - now) / LABEL_FADE));  // 步骤名放底部居中，不挡操作；换字时淡入，停一会儿淡出（全屏时在字幕里，不画）
    if (typing) {  // 打字的标签在鼠标右下方，和真实执行一样；没有鼠标位置就放底部。全屏（录像场景总是全屏）也画
      const text = typedText(S.typed.text);
      const [cx, cy] = pos ? beside(text, pos.x, pos.y, 1) : [null, null];
      pill(text, cx, cy, Math.min(1, (now - S.typed.t) / 100 + 0.2, (S.typed.last + TYPED_MS + TYPED_FADE - now) / TYPED_FADE));
    }
  }
  // 限帧：只在开着、在干活、页面在前台时才动
  let raf = 0, nextAt = 0;
  function frame(t) {
    raf = 0;
    const n = performance.now();  // 平时有新画面才重画，只有动画进行时才逐帧
    const moving = S.ripples.length || (S.cursor && n - S.cursor.t < CURSOR_MS) || (S.cursor?.keys && active(S.run?.data)) || labelAlive(n) || typedAlive(n) || fxAlive(n);  // 绿色光标停着也轻轻浮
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
  // ---------- 直播场景：你看到的样子（全屏没有、聊天开没开、输入框里的字）报给后台，场景页照着显示 ----------
  const view = { sent: "", timer: 0 };
  function reportView() {
    // 后台标签页、被全屏窗口盖住的这一页都不报：以你正看着的那一页为准（全屏窗口自己会报）
    if (SCENE || S.covered || (document.hidden && !COVER)) return;
    clearTimeout(view.timer);
    view.timer = setTimeout(() => {
      // 直播画面一律是全屏的样子：只有你在全屏里拉出了聊天窗，直播里才拉出来；不在全屏时打的字显示在底下的输入栏
      const v = JSON.stringify({ full: !!S.full, chat: !!S.full && !!S.chat, draft: (S.full && !S.chat ? fsInput : input).value });
      if (v === view.sent) return;
      view.sent = v;
      fetch("/api/assistant/view", { method: "POST", headers: { "Content-Type": "application/json" }, body: v }).catch(() => {});
    }, 100);
  }
  if (!SCENE) {
    input.addEventListener("input", reportView);
    fsInput.addEventListener("input", reportView);
    document.addEventListener("visibilitychange", () => { view.sent = ""; reportView(); });
    const syncThen = sync;
    sync = function () { syncThen(); reportView(); };  // 聊天窗开合、全屏进出都经过 sync
    try {  // 角色、主题这些存在浏览器里：场景页（网页视图，不共用存储）开的时候带上
      const storage = {};
      for (let i = 0; i < localStorage.length; i++) {
        const k = localStorage.key(i);
        if (k.startsWith("cw.")) storage[k] = localStorage.getItem(k);
      }
      fetch("/api/assistant/view", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ storage }) }).catch(() => {});
    } catch { /* 读不到：场景页用默认 */ }
  } else {
    const applyView = (v) => {
      if (!v) return;
      if (S.chat !== !!v.chat) setChat(!!v.chat);
      const box = S.chat ? input : fsInput;  // 聊天窗开着：字在聊天窗的输入框里；收着：在底下那条输入栏
      if (typeof v.draft === "string" && box.value !== v.draft) { box.value = v.draft; (box === input ? fsInput : input).value = ""; syncSend(); }
    };
    input.readOnly = fsInput.readOnly = true;
    goBtn.hidden = true;
    setFull(true);
    if (!WORKER) {  // 推流的场景照你页面上的样子；帮手录像的场景不跟（聊天收着、输入栏空着）
      fetch("/api/assistant/view").then((r) => r.json()).then(applyView).catch(() => {});
      connectEvents((ev) => { if (ev.type === "scene_view") applyView(ev); });
    }
  }
  if (COVER) {
    setFull(true);
    try { fsInput.value = localStorage.getItem(DRAFT_KEY) || ""; localStorage.removeItem(DRAFT_KEY); } catch { /* 没有就算了 */ }
    syncSend();
  }

  // 页面上的按钮叫助手（Assistant.open("提示语")），或者链接带 ?assistant=提示语：打开助手，提示语放进输入框
  function openWith(hint) {
    S.open = true;
    S.openedAt = Date.now();
    keepOpen(true);
    sync();
    input.placeholder = hint || input.placeholder;
    input.focus();
  }
  // 页面上的入口替你跟助手说一句（视频页 ⋯「自动剪辑」）：打开助手窗，照你自己打字发出去一样
  function sayFor(text) {
    openWith();
    start(text);
  }
  window.Assistant = { open: openWith, say: sayFor, sticker };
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
    if (SCENE) return;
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
