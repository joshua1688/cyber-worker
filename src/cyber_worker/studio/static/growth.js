// 角色成长：境界、修为、顶栏进度、突破。每个页面都加载。
// 现在是示例数据，存在这台电脑的浏览器里；等级只代表自动化程度，不会改变任何发送规则。
"use strict";

const Growth = (() => {
  const KEY = "cw.persona";
  const REALMS = [["炼气", 0], ["筑基", 200], ["金丹", 800], ["元婴", 2000], ["化神", 4000], ["飞升", 8000]];
  const ALMOST = 100;  // 离下一境界这么近：问候里说「快突破了」
  // 吃经验的时间表（从经验珠打到头像那一刻算起）：先亮出这次要涨的一整段，等 wait 毫秒再用 ms 毫秒慢慢填实。
  // 顶栏、头像外圈、人格主页、音效都照这一份走；人格主页要等角色运功落地，所以等得久一点
  const FILL = { wait: 450, ms: 1100 }, STAGE_FILL = { wait: 1150, ms: 1100 };
  const UP_WAIT = 900;  // 涨满以后隔这么久放全屏突破：先让头上的 LEVEL UP 看得见
  const fillAt = (t, { wait, ms }) => 1 - (1 - Math.max(0, Math.min(1, (t - wait) / ms))) ** 0.75;

  const dayKey = () => new Date().toLocaleDateString("sv");
  // 人格存在工作室（state.db），这里是浏览器里的一份副本：页面同步读它，打开页面时和工作室对一遍，
  // 存的时候两边都写；助手改了人格，工作室推 persona 事件，所有打开着的页面再拉一次
  const TAB = Math.random().toString(36).slice(2);
  // 人格页的 ?preview= 是看样子用的示例角色：只放在这个浏览器里，不交给工作室，也不被工作室的覆盖
  const PREVIEW = new URLSearchParams(location.search).has("preview");
  // 能领修为、弹突破的页面：手机改不了人格；录像和直播用的场景页、拍卡片的页面没有人在看，领走了你就看不到；测试页不打断
  const WATCHED = !PREVIEW && !["/m", "/scene", "/snap", "/chat-shot", "/init"].includes(location.pathname);
  const load = () => {
    try { return JSON.parse(localStorage.getItem(KEY)); } catch (e) { return null; }
  };
  let pushTimer = 0, unsent = null;
  const flush = () => {
    clearTimeout(pushTimer);
    if (unsent === null) return;
    const body = unsent;
    unsent = null;
    fetch("/api/persona", { method: "PUT", headers: { "Content-Type": "application/json" }, body, keepalive: body.length < 20000 })  // 关页面也发得完；太大的浏览器不给 keepalive
      .catch(() => {});
  };
  const push = (p) => {
    if (PREVIEW) return;
    clearTimeout(pushTimer);
    unsent = JSON.stringify({ persona: p, origin: TAB });
    pushTimer = setTimeout(flush, 300);
  };
  addEventListener("pagehide", flush);  // 换页、关页时还没交上去的马上交，不然下一页会拿旧的那份盖掉
  // 存不下（多半是上传的图太大）时说清楚，不让页面没反应；返回有没有存上
  const save = (p) => {
    try {
      if (p == null) localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, JSON.stringify(p));
    } catch (e) {
      toast("这张图太大，存不下：换一张小一点的", true);
      return false;
    }
    push(p ?? null);
    renderPill();
    return true;
  };
  // 和工作室对一遍：工作室有就以它为准（不一样就换掉副本，告诉页面重画）；工作室还没有、这里有，就交上去（以前只存在浏览器里的）
  async function sync() {
    if (PREVIEW) return;
    let got;
    try { got = await (await fetch("/api/persona")).json(); } catch (e) { return; }
    const here = localStorage.getItem(KEY);
    if (got.persona) {
      const there = JSON.stringify(got.persona);
      if (there === here) { renderPill(); return; }
      try { localStorage.setItem(KEY, there); } catch (e) { return; }
      renderPill();
      if (got.persona.up == null) closeUp?.();  // 突破画面在别的标签页看过了
      window.dispatchEvent(new CustomEvent("cw:persona"));
    } else if (here) push(JSON.parse(here));
  }
  // 做成的事给的修为在工作室排着：看得见的页面领走（只给一个页面，见 WATCHED），加进人格，告诉助手窗放吃经验的动画
  let claiming = false, muteGain = false;
  async function claim() {
    if (!WATCHED || claiming || document.visibilityState !== "visible" || !load()) return;
    claiming = true;
    let gains = [], rang = false;
    const sound = typeof MoveSound !== "undefined" && MoveSound.canSound();  // 放得出声就由动画来响，放不出工作室替它响
    try { ({ gains = [], rang = false } = await (await fetch(`/api/growth/claim?sound=${sound}`, { method: "POST" })).json()); } catch (e) { /* 工作室没开 */ }
    claiming = false;
    if (!gains.length) { showBreakthrough(); return; }
    const p = load();
    const points = gains.reduce((sum, g) => sum + (g.points || 0), 0);
    const from = realm(p.xp);
    for (const g of gains) {
      p.log = [{ kind: "task", what: `做成：${g.what}`, note: g.first ? "第一次用这个程序做成事" : "", plus: g.points, at: Date.now() }, ...(p.log || [])].slice(0, 20);
    }
    muteGain = rang || !sound;
    holdPill(p.xp);
    earn(p, points);
    flush();  // 工作室那边已经算领走了，马上存回去
    window.dispatchEvent(new CustomEvent("cw:xp", { detail: { points, first: gains.some((g) => g.first), run: gains.at(-1).run, from, to: realm(p.xp) } }));
  }
  if (typeof connectEvents === "function") {
    connectEvents((ev) => {
      if (ev.type === "persona" && ev.origin !== TAB) sync();
      if (ev.type === "task_done" && WATCHED && mediaPlaying()) fetch("/api/growth/quiet", { method: "POST" }).catch(() => {});
      if (ev.type === "xp") setTimeout(claim, 600);  // 等做完那一行（「+N 修为」）先画出来，经验珠从那儿飞
    }, () => sync().then(claim));  // 先对完再领：反过来，刚加上的修为会被旧的那份盖掉
  }
  document.addEventListener("visibilitychange", claim);

  function realm(xp) {
    let i = 0;
    REALMS.forEach(([, from], k) => { if (xp >= from) i = k; });
    const next = REALMS[i + 1]?.[1] ?? null;
    const part = next === null ? 1 : (xp - REALMS[i][1]) / (next - REALMS[i][1]);
    const stage = next === null ? "" : part < 1 / 3 ? "初期" : part < 2 / 3 ? "中期" : "后期";
    return {
      i, next, stage, name: REALMS[i][0], almost: next !== null && next - xp <= ALMOST, nextName: REALMS[i + 1]?.[0] ?? null,
      label: stage ? `${REALMS[i][0]} · ${stage}` : REALMS[i][0],
      pct: next === null ? 100 : Math.min(100, xp / next * 100),
      levelPct: next === null ? 100 : Math.min(100, part * 100),  // 这一境界里走了多少：头像外圈、顶栏、人格主页的修为条用
    };
  }

  // 现在用哪一招：换过就用换的，没换过或者比现在的境界高，就用这个境界的招式
  const moveOf = (p) => {
    const top = realm(p.xp).i;
    return Number.isInteger(p.move) && p.move <= top ? p.move : top;
  };

  // 加修为；跨过境界就记下从哪一级升上来的（up），看过突破画面才清掉：动画中途换了页、关了窗，下次打开页面时补放
  // 示例阶段：待审核条数。审核页打开过就用它记下的，否则是示例总数
  const pendingReviews = () => Number(sessionStorage.getItem("cw.sample.review") ?? 0);
  const todayGain = (p) => (p.day === dayKey() ? p.today || 0 : 0);
  function earn(p, points) {
    if (p.day !== dayKey()) { p.day = dayKey(); p.today = 0; }
    p.today = (p.today || 0) + points;
    const before = realm(p.xp).i;
    p.xp += points;
    const up = realm(p.xp).i > before;
    if (up) {
      delete p.move;  // 突破了就用新招式，想用旧的再换回去
      p.up ??= before;
    }
    save(p);
  }

  // 改了多少：去掉头尾相同的部分，看中间变了几成
  function editSize(a, b) {
    if (a === b) return 0;
    let head = 0;
    while (head < a.length && head < b.length && a[head] === b[head]) head++;
    let tail = 0;
    while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
    const long = Math.max(a.length, b.length);
    return (long - head - tail) / long;
  }

  // 从审核里学个性：你改了它写的话，看改的方向；同一条往同一边攒够 STYLE_STEP 次，个性才动一格，
  // 反方向的一次就把攒的清掉。动了就在修炼记录里写一句，个性那一格你也能自己拖回去
  const STYLE_STEP = 3;
  const SWEAR = /我靠|卧槽|我操|他妈|妈的|tmd|尼玛|傻[逼比]|艹|特么|滚蛋|操蛋/gi;
  const EMOJI = /\p{Extended_Pictographic}|\[[^\]\s]{1,4}\]/gu;  // 表情符号，或者「[捂脸]」这种
  const LIVELY = /[！!~～]|哈哈|嘿嘿/g;
  const STYLE_WORDS = {
    talk: ["话量", "话少一点", "话多一点"], lively: ["活泼", "语气平一点", "语气活泼一点"],
    emoji: ["表情", "少用表情", "多用表情"], temper: ["脾气", "脾气收一收", "脾气冲一点"],
    humor: ["幽默", "少开玩笑", "多开玩笑"],
  };
  const tally = (t, re) => (t.match(re) || []).length;
  // 改前改后比一比：每条个性往哪边动（-1 / 1）
  function styleSignals(draft, final) {
    const out = [];
    const cmp = (key, a, b) => { if (b !== a) out.push([key, b < a ? -1 : 1]); };
    cmp("temper", tally(draft, SWEAR), tally(final, SWEAR));
    cmp("emoji", tally(draft, EMOJI), tally(final, EMOJI));
    cmp("lively", tally(draft, LIVELY), tally(final, LIVELY));
    const r = final.length / Math.max(1, draft.length);
    if (r < 0.7) out.push(["talk", -1]); else if (r > 1.4) out.push(["talk", 1]);
    return out;
  }
  // 记一票；攒够了就动一格。返回学到的话（没动就是空的）
  function vote(p, key, dir) {
    if (key === "quirk") return [];
    const votes = p.styleVotes || (p.styleVotes = {});
    votes[key] = Math.sign(votes[key] || 0) === dir ? votes[key] + dir : dir;
    if (Math.abs(votes[key]) < STYLE_STEP) return [];
    votes[key] = 0;
    const before = p[key] ?? 5, after = Math.max(1, Math.min(10, before + dir));
    if (after === before) return [];
    p[key] = after;
    const [name, less, more] = STYLE_WORDS[key];
    return [`${dir < 0 ? less : more}，${name} ${dir < 0 ? "-1" : "+1"}`];
  }
  // 口头禅：它说了、你删了，攒够次数就不再用这个口头禅；你留着就减一次
  function quirkVotes(p, draft, final) {
    const miss = p.quirkMiss || (p.quirkMiss = {});
    const out = [];
    for (const q of [...(p.quirks || [])]) {
      if (!draft.includes(q)) continue;
      miss[q] = final !== null && final.includes(q) ? Math.max(0, (miss[q] || 0) - 1) : (miss[q] || 0) + 1;
      if (miss[q] >= STYLE_STEP) {
        p.quirks = p.quirks.filter((x) => x !== q);
        delete miss[q];
        out.push(`不说「${q}」了`);
      }
    }
    return out;
  }
  // 学你的说法：你改稿时自己加进去的短说法（口头禅、骂人的话），在不同的稿子里加到 STYLE_STEP 次就放进口头禅
  const QUIRK_MAX = 5;
  const BREAK = /[\s，。！？、；：,.!?;:~～…“”"'「」（）()]+/;
  function added(draft, final) {
    let head = 0;
    while (head < draft.length && head < final.length && draft[head] === final[head]) head++;
    let tail = 0;
    while (tail < draft.length - head && tail < final.length - head && draft[draft.length - 1 - tail] === final[final.length - 1 - tail]) tail++;
    const mid = final.slice(head, final.length - tail);
    return [...new Set(mid.split(BREAK).filter((w) => w.length >= 2 && w.length <= 6 && !/\d/.test(w) && !draft.includes(w)))];
  }
  function quirkLearn(p, draft, final) {
    if (final === null) return [];
    const seen = p.quirkSeen || (p.quirkSeen = {});
    const got = [];
    for (const w of added(draft, final)) {
      if ((p.quirks || []).includes(w)) continue;
      seen[w] = (seen[w] || 0) + 1;
      if (seen[w] < STYLE_STEP) continue;
      delete seen[w];
      p.quirks = [...(p.quirks || []), w].slice(-QUIRK_MAX);
      got.push(w);
    }
    const keep = Object.entries(seen).sort((a, b) => b[1] - a[1]).slice(0, 200);  // 只记最常见的，不无限长
    p.quirkSeen = Object.fromEntries(keep);
    return got;
  }
  const learnedNote = (notes) => `学到：${notes.join("；")}`;
  // 点了「不像我」没改字：问模型是哪一条不对，回来再记一票（问不到就算了）
  async function guessStyle(draft, at) {
    const p0 = load();
    if (!p0) return;
    let got = null;
    try {
      got = await api("POST", "/api/review/style-guess", { draft, style: { talk: p0.talk, lively: p0.lively, emoji: p0.emoji, humor: p0.humor ?? 5, temper: p0.temper ?? 5, quirks: p0.quirks || [] } });
    } catch (e) { return; }
    if (!got?.row) return;
    const p = load();
    if (!p) return;
    const notes = got.row === "quirk" ? [] : vote(p, got.row, got.dir);
    const line = (p.log || []).find((l) => l.at === at);
    if (notes.length && line) line.note = learnedNote(notes);
    save(p);
  }

  // 一条审核的结果：不加修为（修为只从做成的事来），只学你的说法：改了什么、哪句不像你
  function reviewed(draft, final, who = "") {
    const p = load();
    if (!p) return;
    const size = final === null ? 1 : editSize(draft, final);
    // 改过的原话先留着，等学习逻辑做好再总结成习惯（p.learned 才会显示给用户）
    if (size > 0) p.edits = [{ draft, final }, ...(p.edits || [])].slice(0, 50);
    const line = final === null
      ? { kind: "no", what: `${who}那句没发`, note: "记下了：这种说法不像你" }
      : size === 0
        ? { kind: "ok", what: `给${who}的回复直接发了`, note: "这种说法没问题" }
        : { kind: "edit", what: `你改了给${who}的回复`, note: "记下了你的改法" };
    const learned = quirkLearn(p, draft, final);
    const notes = [...(final === null ? [] : styleSignals(draft, final).flatMap(([k, d]) => vote(p, k, d))), ...quirkVotes(p, draft, final), ...learned.map((w) => `会说「${w}」了`)];
    if (notes.length) line.note = learnedNote(notes);
    const at = Date.now();
    p.log = [{ ...line, at }, ...(p.log || [])].slice(0, 20);
    save(p);
    if (final === null) guessStyle(draft, at);
    for (const w of learned) toast(`学到你的说法：「${w}」，放进了口头禅`, "done", { label: "撤销", command: "persona.remove", args: { field: "quirks", value: w } });
  }

  function portrait(p, cls = "") {
    const img = p?.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : `<span class="pn-bot">${escapeHtml(p?.portrait || "🤖")}</span>`;
    return `<div class="pn-art ${cls}"><i></i><i></i><i></i><b class="pn-rays"></b><u></u><u></u>${img}<em></em></div>`;
  }

  // 经验珠还在飞时顶栏和人格主页的修为条先不动，打到头像时一起开始（assistant/xp.js 调 releasePill，
  // 发 cw:xp-landed 给人格主页）；动画没放成也不会一直卡着
  let pillHeld = 0, pillTimer = 0, heldFrom = null, fillEnd = 0;
  function holdPill(fromXp, ms = 4000) {
    if (!pillHeld) heldFrom = fromXp;  // 连着领两次：从最早那次的修为涨起
    pillHeld = Date.now() + ms;
    clearTimeout(pillTimer);
    pillTimer = setTimeout(releasePill, ms);
  }
  function releasePill() {
    const fill = document.querySelector(".pn-stage") ? STAGE_FILL : FILL;
    if (!pillHeld) return fill;
    pillHeld = 0;
    clearTimeout(pillTimer);
    const p = load();
    if (!p) return fill;
    const from = heldFrom ?? p.xp, to = p.xp, end = fill.wait + fill.ms;
    heldFrom = null;
    fillEnd = Date.now() + end;
    fillPill(from, to, fill);
    if (!muteGain) MoveSound.gain(to - from, fill);
    window.dispatchEvent(new CustomEvent("cw:xp-landed", { detail: { from, to, fill } }));
    if (p.up != null) setTimeout(showBreakthrough, end + UP_WAIT);
    return fill;
  }
  // 顶栏那条：先亮出要涨的一段，再慢慢填实；突破时先填满旧境界，填完换成新境界
  function fillPill(from, to, fill) {
    const pill = document.getElementById("realm-pill"), bar = pill?.querySelector("b");
    if (!bar) return;
    const a = realm(from), b = realm(to), target = b.i > a.i ? 100 : b.levelPct;
    const ghost = document.createElement("i");
    ghost.style.width = `${target}%`;
    bar.before(ghost);
    ghost.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 200 });
    bar.style.transition = "none";
    const began = performance.now();
    const step = (now) => {
      if (!bar.isConnected) return;
      const t = now - began;
      bar.style.width = `${a.levelPct + (target - a.levelPct) * fillAt(t, fill)}%`;
      if (t < fill.wait + fill.ms) { requestAnimationFrame(step); return; }
      ghost.remove();
      bar.style.transition = "";
      fillEnd = 0;
      renderPill();
    };
    requestAnimationFrame(step);
    pill.animate([{ boxShadow: "0 0 0 0 transparent" }, { boxShadow: "0 0 14px 2px var(--gold)", offset: 0.35 }, { boxShadow: "0 0 0 0 transparent" }], { duration: fill.ms, delay: fill.wait, easing: "ease-out" });
  }

  function renderPill() {
    const grow = document.querySelector(".topbar > .grow");
    if (!grow) return;
    let pill = document.getElementById("realm-pill");
    const p = load();
    if (!p) { pill?.remove(); return; }
    if (!pill) {
      pill = document.createElement("a");
      pill.id = "realm-pill";
      pill.className = "realm-pill";
      pill.href = "/persona";
      grow.after(pill);
    } else if (Math.max(pillHeld, fillEnd) > Date.now()) return;
    const r = realm(p.xp);
    pill.title = `${p.name} · ${r.label}`;
    const bar = pill.querySelector("b");
    if (bar && pill.querySelector("span")?.textContent === r.name) bar.style.width = `${r.levelPct}%`;  // 同一境界就地改宽度，好有过渡
    else pill.innerHTML = `<span>${r.name}</span><div><b style="width:${r.levelPct}%"></b></div>`;
  }

  // 两段音乐，次数很少又是奖励，不受开关影响：突破是一串明亮的上行音，测完进新手村是一段暖和的小旋律
  function tone(ctx, out, f, at, len, { wave = "sine", vol = 0.2, attack = 0.012, vib = 0 } = {}) {
    const t = ctx.currentTime + at, osc = ctx.createOscillator(), env = ctx.createGain();
    osc.type = wave;
    osc.frequency.value = f;
    if (vib) {
      const lfo = ctx.createOscillator(), depth = ctx.createGain();
      lfo.frequency.value = 5.2;
      depth.gain.value = vib;
      lfo.connect(depth).connect(osc.frequency);
      lfo.start(t);
      lfo.stop(t + len + 0.05);
    }
    env.gain.setValueAtTime(0.0001, t);
    env.gain.exponentialRampToValueAtTime(vol, t + attack);
    env.gain.exponentialRampToValueAtTime(0.0001, t + len);
    osc.connect(env).connect(out);
    osc.start(t);
    osc.stop(t + len + 0.03);
  }
  function pad(ctx, out, freqs, at, len, vol) {
    const t = ctx.currentTime + at;
    freqs.forEach((f) => [-3, 3].forEach((detune) => {
      const osc = ctx.createOscillator(), env = ctx.createGain();
      osc.type = "triangle";
      osc.frequency.value = f;
      osc.detune.value = detune;
      env.gain.setValueAtTime(0.0001, t);
      env.gain.exponentialRampToValueAtTime(vol, t + 0.25);
      env.gain.setValueAtTime(vol, t + Math.max(0.26, len - 0.6));
      env.gain.exponentialRampToValueAtTime(0.0001, t + len);
      osc.connect(env).connect(out);
      osc.start(t);
      osc.stop(t + len + 0.03);
    }));
  }
  const SOUNDS = {
    breakthrough: { sec: 1.6, play(ctx, out) {
      [523.25, 659.25, 783.99, 1046.5, 1318.5].forEach((f, i) => tone(ctx, out, f, i * 0.11, i === 4 ? 1.1 : 0.32, { wave: "triangle", vol: 0.16, attack: 0.02 }));
    } },
    born: { sec: 2.9, play(ctx, out) {
      pad(ctx, out, [130.81, 196, 329.63], 0, 0.95, 0.05);
      pad(ctx, out, [174.61, 220, 261.63], 0.95, 0.5, 0.05);
      pad(ctx, out, [130.81, 196, 329.63], 1.42, 1.5, 0.055);
      [[659.25, 0, 0.32], [783.99, 0.24, 0.32], [523.25, 0.48, 0.32], [659.25, 0.72, 0.34], [587.33, 0.96, 0.34], [440, 1.2, 0.3], [523.25, 1.44, 1.3]]
        .forEach(([f, at, len]) => tone(ctx, out, f, at, len, { vol: 0.2, vib: len > 1 ? 3 : 0 }));
      tone(ctx, out, 261.63, 1.44, 1.1, { vol: 0.14, attack: 0.006 });
      tone(ctx, out, 523.25, 1.44, 0.55, { vol: 0.03, attack: 0.006 });
    } },
  };
  async function sound(name) {
    if (!assistantSoundOn()) return;
    try {
      const ctx = new AudioContext();
      const out = ctx.createDynamicsCompressor();
      out.connect(ctx.destination);
      SOUNDS[name].play(ctx, out);
      setTimeout(() => ctx.close(), SOUNDS[name].sec * 1000 + 500);
    } catch (e) { /* 浏览器不让出声就不出声 */ }
  }

  // 还没看过的突破：动画放完时、打开页面时、切回前台时都来看一眼；点了「继续修炼」才算看过
  let closeUp = null;
  function showBreakthrough() {
    const p = load();
    if (!WATCHED || p?.up == null || document.visibilityState !== "visible" || Math.max(pillHeld, fillEnd) > Date.now() || document.querySelector(".pn-up")) return;
    const seen = () => {
      const now = load();
      if (now?.up == null) return;
      delete now.up;
      save(now);
    };
    if (p.up >= realm(p.xp).i) seen();
    else celebrate(p, p.up, seen);
  }

  function celebrate(p, from, seen = () => {}) {
    const to = realm(p.xp);
    const learned = (p.learned || []).slice(0, 3);
    const box = document.createElement("div");
    box.className = "pn-up";
    box.setAttribute("role", "dialog");
    const card = (i, label, cls) => `<article class="pn-card pn-l${i} ${cls}">${portrait(p)}<div class="pn-plate"><span class="pn-realm">${label}</span></div></article>`;
    // 旧卡片进化成新卡片，和突破音乐一起结束
    box.innerHTML = `<div class="pn-evo" style="--music:${SOUNDS.breakthrough.sec}s">${card(from, REALMS[from][0], "old")}${card(to.i, to.name, "new")}</div>
      <span class="pn-up-from">${REALMS[from][0]} → ${to.name}</span><h1>${escapeHtml(p.name)}悟了！</h1>
      <p class="pn-up-quip">${escapeHtml(QUIPS.pick(QUIPS.up[to.i]))}</p>
      <div class="pn-later"><div class="pn-up-move"><i>✦</i><b>解锁新招式：${escapeHtml(QUIPS.moves[to.i].name)}</b></div>
      ${learned.length ? `<p>这一境界里，它从你这儿学到了</p><ul>${learned.map((t) => `<li>${escapeHtml(t)}</li>`).join("")}</ul>` : ""}
      <button class="btn primary" type="button" data-ui="close" data-done>${to.next === null ? "功德圆满" : "继续修炼"}</button></div>`;
    const ring = p.portrait?.startsWith("data:") ? `<img src="${escapeHtml(p.portrait)}" alt="">` : escapeHtml(p.portrait || "🤖");
    // 顺序：进化动画 → 聚光灯请你试新招式 → 试完才弹出「解锁新招式」卡片和「继续修炼」
    let shown = false;
    const had = document.activeElement;  // 打字打到一半的：关了以后光标回去
    const close = () => { closeUp = null; box.remove(); had?.focus?.({ preventScroll: true }); document.removeEventListener("keydown", onKey); Greet.stop(true); seen(); };
    const onKey = (e) => { if (shown && (e.key === "Escape" || e.key === "Enter")) close(); };  // 卡片出来前按键不关掉突破画面
    const reveal = () => {
      if (shown || !box.isConnected) return;
      shown = true;
      box.querySelector(".pn-later").classList.add("on");
      box.querySelector("[data-done]").focus();
    };
    box.querySelector("[data-done]").addEventListener("click", close);
    document.addEventListener("keydown", onKey);
    document.body.append(box);
    closeUp = close;
    // 声音真的响了动画才开始，两边同一时刻起步；声音迟迟不来也不让画面干等
    const go = () => {
      box.querySelector(".pn-evo").classList.add("go");
      setTimeout(() => {  // 进化完，光打到头像上；放不了聚光灯（减少动效、窗口太小）就直接弹卡片
        if (box.isConnected && !Greet.unlock(to.i, ring, QUIPS.moves[to.i].name, reveal)) reveal();
      }, SOUNDS.breakthrough.sec * 1000);
    };
    Promise.race([sound("breakthrough"), new Promise((ok) => setTimeout(ok, 300))]).then(go);
  }

  renderPill();
  // 打招呼的口气（QD / QN / LD / LN：话少话多 × 早睡晚睡）。老角色没存，从旧的人格代号前两位来
  const voiceOf = (p) => p?.voice || p?.type?.slice(0, 2);
  // 头像气泡用哪套个性台词：最突出的一两项（不是「正常」那档）里挑一项，两头各一套（"temper+" / "grit-"）；都在中间就是 null
  const MOOD_KEYS = ["temper", "humor", "grit", "reach", "lively", "talk"];  // 一样突出时，越靠前越先
  const moodOf = (p) => {
    if (!p) return null;
    const far = (v) => Math.abs(v - 5.5);
    const odd = MOOD_KEYS.map((k) => [k, p[k] ?? 5]).filter(([, v]) => Math.ceil(v / 2) !== 3).sort((a, b) => far(b[1]) - far(a[1]));
    if (!odd.length) return null;
    const top = odd.filter(([, v]) => far(v) >= far(odd[0][1]) - 1).slice(0, 2);
    const [k, v] = top[Math.floor(Math.random() * top.length)];
    return `${k}${v > 5 ? "+" : "-"}`;
  };
  return { REALMS, voiceOf, moodOf, load, save, realm, moveOf, earn, reviewed, portrait, celebrate, pendingReviews, releasePill, fillAt, sound, soundSec: (name) => SOUNDS[name].sec, todayGain, renderPill };
})();
