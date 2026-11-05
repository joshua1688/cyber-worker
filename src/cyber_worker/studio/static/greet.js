// 助手打招呼：进应用页时头像按当前境界的招式跳出圆圈再回来，然后冒气泡说一句。
// 招式只是样子，和发送规则没有关系。突破画面、人格页的图鉴也用这里演示（Greet.demo）。
"use strict";

const Greet = (() => {
  const LAST = "cw.greet.last";       // 上次说话的时间
  const BAD = "cw.greet.bad";         // 失败已经说过了：今天 + 次数，没变就不再说
  const QUIET_MS = 10 * 60 * 1000;    // 这么久内再进来，什么都不做
  const WAVED = "cw.greet.waved";     // 上次挥手的时间；这次打开程序挥过没有
  const WAVE_GAP_MS = 2 * 3600 * 1000;  // 隔这么久没挥，再挥一次
  const SIGNATURE_RATE = .2;          // 有人格的角色，这么高的机会说自己那句
  const SAID = "cw.greet.said";       // 每类台词还没说过的：说完一轮才重复
  const TRIED = "cw.greet.tried";     // 亲手放过的最高境界的招式
  const AWAY_MS = 3 * 24 * 3600 * 1000;  // 这么久没来算「很久没来」
  const SHOW_MS = 3000;               // 气泡留多久（跳的时间不算）
  const LONG_MS = 7000;               // 第一次的自我介绍、失败提醒：字多，留久一点
  const PLAY_RESET = 60 * 1000;       // 停手这么久，连续玩的次数重新算
  const PLAY_TIERS = [3, 6, 10];      // 第几下开始换一种态度
  const CLEAR_MS = 2000;
  const DUST = [[-32, -5], [-18, -18], [0, -24], [18, -18], [32, -5]];
  const RING = 43;                    // 圆圈中心离右边、下边多远
  const SPARK = ["#ff6ec7", "#ffd86e", "#6effa8", "#6ec8ff", "#b86eff"];
  // 飞升的路线：大开大合，每一笔都长，到顶一闪落回。（往左多少, 往上多少）
  const ASCEND = [[155, 6], [55, 80], [215, 105], [115, 180], [285, 205], [0, 315]];
  const ASCEND_SEC = 2.4, ASCEND_FROM = 22, ASCEND_GAP = 6.6, ASCEND_DROP = 70, ASCEND_LAND = 1.82;
  const NEED_H = { 5: 470, default: 300 };  // 窗口放不下就不跳，只出气泡
  const NEED_W = { 5: 500, default: 300 };
  const LEAP_S = { 5: 2.02, default: 1.42 };  // 跳完多久气泡才出来
  const DEMO_MS = { 5: 3200, default: 2300 };

  const HOLD_SHOW = 200, HOLD_FULL = 700;  // 按下多久开始走圈、多久走满；还没开始走就松手算单击
  const TRY_WAIT = 6000;                   // 突破时这么久没按就自己放一次，不卡住
  const SPOT = { 0: 170, 1: 250, 2: 260, 3: 280, 4: 250, 5: 470 };  // 放招时光圈开多大：刚好装下动作
  const SPOT_WAIT = 120;

  const state = { timers: [], parts: [], fab: null, demo: null, off: [], plays: 0, playedAt: 0 };

  const later = (fn, ms) => { state.timers.push(setTimeout(fn, ms)); };
  const pickOne = (list) => list[Math.floor(Math.random() * list.length)];
  const per = (table, level) => table[level] ?? table.default;
  const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const fits = (level) => innerHeight >= per(NEED_H, level) && innerWidth >= per(NEED_W, level);

  // 每类台词洗一遍牌，说完一轮才重复，也不会连着两次说同一句。存下来：进页面是新页面，也要接着上次。
  function pick(key, list) {
    let said = {};
    try { said = JSON.parse(localStorage.getItem(SAID)) || {}; } catch { /* 坏了就从头来 */ }
    let bag = (said[key]?.bag || []).filter((i) => i < list.length);
    if (!bag.length) bag = list.map((_, i) => i).filter((i) => list.length < 2 || i !== said[key]?.last);
    const at = bag[Math.floor(Math.random() * bag.length)];
    said[key] = { bag: bag.filter((i) => i !== at), last: at };
    try { localStorage.setItem(SAID, JSON.stringify(said)); } catch { /* 存不下也能说话 */ }
    return list[at];
  }

  // 角色的名字、境界、这会儿的真实情况填进台词
  const moveName = (level) => QUIPS.moves[level]?.name || "";
  function voiced(line, extra = {}) {
    const p = Growth.load();
    const fill = (text) => text?.replaceAll("{name}", p?.name || "我").replaceAll("{realm}", p ? Growth.realm(p.xp).name : "")
      .replaceAll("{n}", extra.n ?? "").replaceAll("{move}", extra.move ?? "").replaceAll("{next}", extra.next ?? "");
    return { ...line, title: fill(line.title), sub: fill(line.sub) };
  }

  // 把玩时的台词是一句话：合成一行，不分标题和小字
  const oneLine = (line) => (line.sub ? { ...line, title: `${line.title}${/[？！。…]$/.test(line.title) ? "" : "，"}${line.sub}`, sub: undefined } : line);

  // 进应用页说哪句：失败优先（说正经话）；第一次自我介绍；很久没来；有待审核就提一句；否则看现在几点。
  function line(now, last, failed, level, ranOk) {
    if (failed) return { title: `${failed.title}今天失败了 ${failed.bad} 次`, sub: "点这里看看是哪一步。", href: `/apps?app=${encodeURIComponent(failed.platform)}`, plain: true };
    const g = QUIPS.assistant.greet;
    if (!last) return voiced(g.first);
    if (now - last > AWAY_MS) {
      const code = Growth.load()?.type?.slice(0, 2);
      const voice = QUIPS.assistant.voices[code];
      return voice ? voiced(pick(`${code}-back`, voice.back)) : voiced(pick("back", g.back));
    }
    // 这会儿真发生的事：有就约三成机会提一句，多了也只说一件
    const waiting = Growth.pendingReviews?.() || 0;
    const p = Growth.load();
    const r = p && Growth.realm(p.xp);
    const news = [
      untried(level) && ["fresh", { move: moveName(level) }],
      r?.almost && waiting && ["almost", { next: r.nextName }],
      ranOk && ["done", {}],
      waiting && ["pending", { n: waiting }],
    ].filter(Boolean);
    if (news.length && Math.random() < .3) {
      const [key, extra] = pickOne(news);
      return voiced(pick(key, g[key]), extra);
    }
    const type = p?.type;
    const voice = QUIPS.assistant.voices[type?.slice(0, 2)];
    if (voice && Math.random() < SIGNATURE_RATE) return voiced({ title: QUIPS.assistant.signature[type] });
    const h = new Date(now).getHours();
    const when = h < 6 || h >= 23 ? "night" : h < 10 ? "morning" : "day";
    return voice ? voiced(pick(`${type.slice(0, 2)}-${when}`, voice[when])) : voiced(pick(when, g[when]));
  }

  // 从某个应用退回总览：不打招呼，来回点才不烦。进了应用里面也不打招呼。
  function walkingAround() {
    if (new URLSearchParams(location.search).has("app")) return true;
    try {
      const from = new URL(document.referrer);
      return from.origin === location.origin && from.pathname === "/apps" && from.searchParams.has("app");
    } catch { return false; }
  }

  // 挥手是见面礼：这次打开程序第一次见，或者隔了很久才挥。来回点、刷新都不挥
  function shouldWave(now) {
    const fresh = !sessionStorage.getItem(WAVED);
    const away = now - (Number(localStorage.getItem(WAVED)) || 0) > WAVE_GAP_MS;
    if (!fresh && !away) return false;
    sessionStorage.setItem(WAVED, "1");
    localStorage.setItem(WAVED, String(now));
    return true;
  }

  // 新招式放过没有。第一次见到的角色不算「新」：只有之后突破的才提醒
  function untried(level) {
    const seen = localStorage.getItem(TRIED);
    if (seen === null) { localStorage.setItem(TRIED, String(level)); return false; }
    return level > Number(seen);
  }
  const markTried = (level) => {
    if (level > Number(localStorage.getItem(TRIED) || 0) || localStorage.getItem(TRIED) === null) localStorage.setItem(TRIED, String(level));
  };

  // 今天的情况。failed：有失败、而且这个次数还没说过，取第一个。ranOk：今天真跑完过活，一次失败也没有。
  async function today() {
    try {
      const apps = await api("GET", "/api/apps");
      const bad = apps.find((a) => a.today?.bad);
      if (!bad) return { failed: null, ranOk: apps.some((a) => a.today?.done) };
      const key = `${new Date().toLocaleDateString("sv")}/${bad.platform}/${bad.today.bad}`;
      if (localStorage.getItem(BAD) === key) return { failed: null, ranOk: false };
      localStorage.setItem(BAD, key);
      return { failed: { platform: bad.platform, title: bad.title, bad: bad.today.bad }, ranOk: false };
    } catch { return { failed: null, ranOk: false }; }
  }

  function clear() {
    MoveSound.stop();
    state.timers.splice(0).forEach(clearTimeout);
    state.parts.splice(0).forEach((n) => n.remove());
    state.fab?.classList.remove("greet-hop", ...[0, 1, 2, 3, 4, 5].map((i) => `greet-l${i}`));
    state.fab = null;
  }

  function stop() {
    clear();
    state.off.splice(0).forEach((fn) => fn());
    state.demo?.remove();
    state.demo = null;
  }

  function part(cls, css = "", host = document.body, text = "") {
    const n = document.createElement("div");
    n.className = cls;
    n.style.cssText = css;
    n.textContent = text;
    host.append(n);
    state.parts.push(n);
    return n;
  }
  const spark = (right, bottom, delay, cls = "") => DUST.forEach(([dx, dy]) =>
    part(`greet-dust ${cls}`, `right:${right}px;bottom:${bottom}px;--dx:${dx}px;--dy:${dy}px;animation-delay:${delay}s`));
  const flash = (cls, x, y, delay) => part(cls, `right:${16 + x}px;bottom:${16 + y}px;animation-delay:${delay}s`);

  // 从 a 划到 b 的一道光。元素从右端往左长，转到方向上。
  function ray(cls, [ax, ay], [bx, by], delay, more = "") {
    const dx = ax - bx, dy = ay - by;
    part(cls, `right:${RING + ax}px;bottom:${RING + ay}px;width:${Math.hypot(dx, dy)}px;rotate:${Math.atan2(dy, dx) - Math.PI}rad;animation-delay:${delay}s;${more}`);
  }

  const WING = (id) => `<svg viewBox="0 0 36 40" aria-hidden="true"><defs><linearGradient id="${id}" x1="1" y1="0.6" x2="0" y2="0.2"><stop offset="0" stop-color="#fff"/><stop offset=".7" stop-color="#e6f0ff"/><stop offset="1" stop-color="#c4bcff"/></linearGradient></defs>${
    [[40, 35, 6], [26, 33, 6.5], [11, 29, 6.5], [-5, 24, 6], [-22, 17, 5]].map(([a, l, r]) => `<ellipse cx="${36 - l / 2}" cy="25" rx="${l / 2}" ry="${r}" transform="rotate(${a} 36 25)" fill="url(#${id})"/>`).join("")}</svg>`;

  function ascend(fab) {
    const face = fab.querySelector(".assist-face");
    for (const side of ["l", "r"]) {
      const w = part(`greet-wing ${side}`, "", face);
      w.innerHTML = `<i>${WING(`greet-wing-${side}`)}</i>`;
    }
    const stops = [...ASCEND.map((_, i) => ASCEND_FROM + i * ASCEND_GAP), ASCEND_DROP];
    const route = [...ASCEND, [0, 0]];
    let from = [0, 0];
    route.forEach((to, i) => {
      const at = stops[i] / 100 * ASCEND_SEC;
      const hue = (u) => 290 - (i + u) / route.length * 110;
      flash("greet-glint", from[0], from[1], at);
      ray("greet-streak", from, to, at + .05, `--a:hsl(${hue(0)} 78% 74%);--b:hsl(${hue(1)} 78% 74%)`);
      flash("greet-glint", to[0], to[1], at + .09);
      if (i === route.length - 2) {  // 到顶：飘几片羽毛
        for (let k = 0; k < 6; k++) {
          part("greet-feather", `right:${38 + to[0] + (k - 2.5) * 12}px;bottom:${38 + to[1] + ((k * 7) % 5) * 6 - 12}px;--dx:${(k - 2.5) * 13}px;--r:${(k - 2.5) * 50}deg;animation-delay:${at + .2 + k * .04}s`);
        }
      }
      from = to;
    });
    part("greet-ripple grand", `animation-delay:${ASCEND_LAND}s`);
    part("greet-halo", `animation-delay:${ASCEND_LAND}s`);
    for (let i = 0; i < 14; i++) {
      const a = i / 14 * Math.PI * 2, r = 62 + (i % 3) * 22, c = SPARK[i % 5];
      part("greet-spark", `background:${c};color:${c};--dx:${Math.cos(a) * r}px;--dy:${Math.sin(a) * r}px;animation-delay:${ASCEND_LAND + .06}s`);
    }
  }

  // 这个境界的招式：头像飞，圆圈有反应，其他光效都是一次性的小元素。
  function leap(fab, level) {
    fab.classList.remove("greet-hop", ...[0, 1, 2, 3, 4, 5].map((i) => `greet-l${i}`));
    void fab.offsetWidth;  // 重新播
    fab.classList.add("greet-hop", `greet-l${level}`);
    state.fab = fab;
    MoveSound.move(level);
    if (level === 5) { ascend(fab); return; }
    if (level === 4) {  // 金光瞬移：化作金光，闪过去悬停，再闪回来
      flash("greet-flash", 0, 0, .2);
      ray("greet-line", [0, 15], [136, 15], .24);
      flash("greet-flash", 136, 46, .58);
      flash("greet-flash", 136, 52, 1.0);
      ray("greet-line", [136, 15], [0, 15], 1.06);
      flash("greet-flash", 0, 0, 1.28);
      part("greet-ripple gold", "");
      return;
    }
    const gold = level >= 2 ? "gold" : "";
    if (level === 2) spark(99, 26, .41, `${gold} quick`);  // 两次落地只隔 0.3 秒：灰尘要短，不然连成一片
    spark(RING - 2 + { 0: 62, 1: 124, 2: 122, 3: 140 }[level], 26, .714, `${gold} ${level === 0 ? "small" : ""} ${level === 2 ? "quick" : ""}`);
    spark(40, 14, 1.35, `${gold} ${level === 0 ? "small" : ""}`);
    part(`greet-ripple ${gold} ${level === 0 ? "dim" : ""}`, "");
    if (level === 3) {  // 元神出窍：圈里留一个虚影，回来时合二为一
      const box = fab.querySelector(".assist-me-sm");
      const ghost = part("greet-ghost", "", box);
      ghost.innerHTML = fab.querySelector(".assist-face").innerHTML;
    }
  }

  function bubble(say, wait, open) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "greet-bubble";
    b.setAttribute("role", "status");
    b.style.animationDelay = `${wait}s`;
    const title = document.createElement("b");
    [...say.title].forEach((ch, i) => {
      const c = document.createElement("span");
      c.className = "greet-c";
      c.textContent = ch;
      c.style.animationDelay = `${wait + .08 + i * .05}s`;
      title.append(c);
    });
    const after = wait + .08 + [...say.title].length * .05;
    if (say.wave) {  // 只有打招呼才挥手：把玩时、报错时都不挥
      const hi = document.createElement("span");
      hi.className = "greet-hi";
      hi.textContent = "👋";
      hi.style.animationDelay = `${after + .2}s`;
      title.append(hi);
    }
    b.append(title);
    if (say.sub) {
      const sub = document.createElement("small");
      sub.textContent = say.sub;
      sub.style.animationDelay = `${after + .1}s`;
      b.append(sub);
    }
    b.addEventListener("click", () => {
      if (say.href) { location.href = say.href; return; }
      open(b.getBoundingClientRect());
    });
    document.body.append(b);
    state.parts.push(b);
    return b;
  }

  // 放完招说话。气泡留一会儿；鼠标放上去就不走。
  function talk(say, wait, open, show) {
    const b = bubble(say, wait, open);
    let timer;
    const leave = () => { b.classList.add("greet-bye"); later(() => b.remove(), 400); };
    const arm = (ms) => { clearTimeout(timer); timer = setTimeout(leave, ms); state.timers.push(timer); };
    arm(wait * 1000 + show);
    b.addEventListener("mouseenter", () => clearTimeout(timer));
    b.addEventListener("mouseleave", () => arm(CLEAR_MS));
  }

  // 进应用页：放招，放完冒泡提醒「我在这儿」。fab：右下角的圆圈按钮；open(气泡的位置)：打开聊天窗。
  // 已经开着窗、正在干活、在看引导时不打招呼。
  async function play(fab, level, open) {
    if (document.hidden || document.querySelector(".tour-pop") || walkingAround()) return;
    const now = Date.now();
    const last = Number(localStorage.getItem(LAST)) || 0;
    const moves = fab.classList.contains("is-me") && !calm() && fits(level);
    const { failed, ranOk } = await today();
    if (fab.hidden) return;  // 等数据的时候窗口被打开了
    // 刚打过招呼就安静：来回点、刷新不打扰。新失败要说，这次打开程序第一次见也要有
    if (!failed && sessionStorage.getItem(WAVED) && now - last < QUIET_MS) return;
    stop();
    localStorage.setItem(LAST, String(now));
    if (moves && !failed) leap(fab, level);
    const say = { ...line(now, last, failed, level, ranOk), wave: !failed && shouldWave(now) };
    talk(say, moves && !failed ? per(LEAP_S, level) : 0, open, !last || failed ? LONG_MS : SHOW_MS);
    later(() => { if (!state.parts.some((n) => n.classList.contains("greet-bubble") && n.isConnected)) clear(); }, per(DEMO_MS, level) + (!last || failed ? LONG_MS : SHOW_MS));
  }

  // 突破画面、图鉴：在右下角真的演示一遍，位置和以后看到的一样。ring：圆圈里放什么（HTML）。
  function demo(level, ring) {
    stop();
    if (calm() || !fits(level)) return;
    const fab = document.createElement("div");
    const frame = Growth.realm(Growth.load()?.xp ?? 0).i;  // 头像框是修炼出来的，只看真实境界；招式才换
    fab.className = `assist-fab is-me me-l${frame} greet-demo`;
    fab.innerHTML = `<span class="assist-me-sm"><span class="assist-face">${ring}</span></span>`;
    document.body.append(fab);
    state.demo = fab;
    leap(fab, level);
    later(stop, per(DEMO_MS, level));
  }

  // 单击照常（进入助手），按住放招。走圈开始之后松手就是取消，不算单击。ready：现在能不能放（干活时不能）。
  function hold(fab, ready, full) {
    let timers = [], swallow = false;
    const ring = () => {
      const r = part("greet-hold");
      r.innerHTML = '<svg viewBox="0 0 76 76" aria-hidden="true"><circle cx="38" cy="38" r="34" pathLength="1"/></svg>';
      return r;
    };
    let shown = null;
    const cancel = () => {
      timers.forEach(clearTimeout);
      timers = [];
      shown?.remove();
      shown = null;
    };
    fab.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || !ready()) return;
      cancel();
      swallow = false;
      timers.push(setTimeout(() => { swallow = true; shown = ring(); }, HOLD_SHOW));
      timers.push(setTimeout(() => { cancel(); swallow = true; full(); }, HOLD_FULL));
    });
    for (const ev of ["pointerup", "pointerleave", "pointercancel"]) fab.addEventListener(ev, cancel);
    fab.addEventListener("click", (e) => {
      if (swallow) { e.stopImmediatePropagation(); e.preventDefault(); swallow = false; }
    }, true);
  }

  // 应用页的头像：按住放当前招式，放完说一句；连着玩，态度越来越不一样。
  function bind(fab, level, open) {
    hold(fab, () => fab.classList.contains("is-me") && !calm() && fits(level()), () => {
      const now = Date.now();
      state.plays = now - state.playedAt > PLAY_RESET ? 1 : state.plays + 1;
      state.playedAt = now;
      clear();
      leap(fab, level());
      const tier = PLAY_TIERS.filter((n) => state.plays >= n).length;
      const lv = level();
      markTried(lv);
      const own = tier < 2 && Math.random() < .5;  // 刚开始玩：一半是这个境界的语气（换了旧招式，语气还是现在的境界）
      const tone = Growth.realm(Growth.load()?.xp ?? 0).i;
      const said = own ? pick(`realm${tone}`, QUIPS.assistant.playRealm[tone]) : pick(`play${tier}`, QUIPS.assistant.play[tier]);
      talk(oneLine(voiced(said, { move: moveName(lv) })), per(LEAP_S, lv), open, SHOW_MS);
    });
  }

  // 突破：全屏变黑，光打到头像上，引导用户按住试招；放完亮回来。放不下或减弱动态效果时什么也不做。
  function unlock(level, ring, name) {
    stop();
    if (calm() || !fits(level)) return false;
    const fab = document.createElement("div");
    fab.className = `assist-fab is-me me-l${level} greet-try`;
    fab.innerHTML = `<span class="assist-me-sm"><span class="assist-face">${ring}</span></span>`;
    document.body.append(fab);
    state.demo = fab;
    const dark = document.createElement("div");
    dark.className = "greet-dark";
    dark.style.setProperty("--greet-r", `${SPOT_WAIT}px`);
    const words = document.createElement("div");
    words.className = "greet-words";
    words.style.setProperty("--room", `${SPOT_WAIT}px`);
    words.innerHTML = '<em>解锁新招式</em><b></b><span></span>';
    words.querySelector("b").textContent = name;
    words.querySelector("span").textContent = QUIPS.assistant.tryMove;
    const arrow = document.createElement("i");
    arrow.className = "greet-arrow";
    arrow.textContent = "↘";
    const pulse = document.createElement("div");
    pulse.className = "greet-pulse";
    document.body.append(dark, words, arrow, pulse);
    let played = false;
    const lightsUp = () => {
      [dark, words, arrow, pulse].forEach((n) => n.remove());
      document.removeEventListener("keydown", onKey, true);
    };
    const onKey = (e) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();  // 只跳过这一段，突破画面还在
      clear();
      lightsUp();
    };
    state.off.push(lightsUp);
    document.addEventListener("keydown", onKey, true);
    dark.addEventListener("click", () => { clear(); lightsUp(); });
    const release = () => {
      clear();
      if (!played && dark.isConnected) {
        played = true;
        [arrow, pulse].forEach((n) => n.remove());
        words.querySelector("span").remove();
        dark.style.setProperty("--greet-r", `${SPOT[level]}px`);
        words.style.setProperty("--room", `${SPOT[level]}px`);
        leap(fab, level);
        later(() => { clear(); lightsUp(); }, per(DEMO_MS, level));
        return;
      }
      leap(fab, level);
      later(clear, per(DEMO_MS, level));
    };
    hold(fab, () => true, () => { markTried(level); release(); });
    later(release, TRY_WAIT);
    return true;
  }

  // 图鉴的示意图：简约线条画真实路线。圆圈一样大，线一样粗，每张都按实际范围放在正中。
  const SKETCH_W = 370, SKETCH_H = 190, HOME = 13;
  const arc = (x0, x1, h) => Array.from({ length: 48 }, (_, i) => { const u = i / 47; return [x0 + (x1 - x0) * u, 4 * h * u * (1 - u)]; });
  const LINES = {
    0: [...arc(0, 62, 30), ...arc(62, 0, 22)],
    1: [...arc(0, 124, 88), ...arc(124, 0, 60)],
    2: [...arc(0, 58, 42), ...arc(58, 122, 50), ...arc(122, 0, 82)],
    3: arc(0, 140, 120),
    5: [[0, 0], ...ASCEND, [0, 0]],
  };
  const WIDTH = { 0: 150, 1: 175, 2: 175, 3: 158 };  // 看起来协调的大小；鲤鱼打挺本来就该最小
  const sparkle = (x, y, r) => `<path class="fill" d="M${x} ${y - r}Q${x} ${y} ${x + r} ${y}Q${x} ${y} ${x} ${y + r}Q${x} ${y} ${x - r} ${y}Q${x} ${y} ${x} ${y - r}Z"/>`;
  const sketch = (body) => `<svg class="greet-sketch" viewBox="0 0 ${SKETCH_W} ${SKETCH_H}" aria-hidden="true">${body}</svg>`;
  const home = (x, y) => `<circle class="home" cx="${x}" cy="${y}" r="${HOME}"/>`;
  function route(level) {
    if (level === 4) {  // 这里一闪消失，那里一闪出现，路上没有身影
      // 星星到点、点到点、点到圆圈的空隙都一样：先定点数和空隙，再倒推星星放多远
      const star = 21, dash = 9, gap = 8, dots = 8, slope = 54 / 144;  // dash 含线头
      const starEdge = star * .76, homeEdge = HOME + 1.8;  // 沿这个方向，星星和圆圈各占多长
      const long = homeEdge + (dots + 1) * gap + dots * dash + starEdge;
      const unitX = 1 / Math.hypot(1, slope), unitY = slope * unitX;
      const dx = long * unitX, dy = long * unitY;
      const ox = (SKETCH_W + dx + star - HOME) / 2, oy = (SKETCH_H + dy + star - HOME) / 2;
      const marks = Array.from({ length: dots }, (_, i) => {
        const from = homeEdge + gap + i * (dash + gap) + 2, to = from + dash - 4;  // 线头各占 2
        return `M${(ox - from * unitX).toFixed(1)} ${(oy - from * unitY).toFixed(1)}L${(ox - to * unitX).toFixed(1)} ${(oy - to * unitY).toFixed(1)}`;
      }).join("");
      return sketch(`<path class="beads" d="${marks}"/>${sparkle(ox - dx, oy - dy, star)}${home(ox, oy)}${sparkle(ox, oy, 7.5)}`);
    }
    const pts = LINES[level];
    const maxX = Math.max(...pts.map((q) => q[0])), maxY = Math.max(...pts.map((q) => q[1]));
    const k = level === 5 ? (128 - HOME) / maxY : (WIDTH[level] - HOME) / maxX;
    const left = level === 3 ? HOME : 0;  // 元神出窍：左边的真身也有大小
    const ox = (SKETCH_W + maxX * k + left - HOME) / 2, oy = (SKETCH_H + maxY * k - HOME) / 2;
    const line = (list) => list.map(([x, y]) => `${(ox - x * k).toFixed(1)},${(oy - y * k).toFixed(1)}`).join(" ");
    const out = `<polyline points="${line(pts)}"/>`;
    if (level !== 3) return sketch(out + home(ox, oy));
    // 元神出窍：实线飞出去，虚线回来，外面是真身，圈里留虚影
    return sketch(`${out}<polyline class="dash" points="${line(arc(140, 0, 84))}"/><circle class="fill" cx="${ox - 140 * k}" cy="${oy}" r="${HOME}"/>${home(ox, oy)}<circle class="dash" cx="${ox}" cy="${oy}" r="7"/>`);
  }


  const ENTER_FADE = 1700;  // 落座后光效还要放多久
  // 打开聊天窗时头像怎么飞进座位：每个境界是自己招式的短版（都在 0.9 秒内，这是最常用的操作）。
  // from / to 是中心点，end 是落座时的大小。返回一个函数，中途要收掉就调它。
  function enter(level, html, from, to, end, head, done) {
    const parts = [];
    let over = false;
    // 头像到了就算结束，光效放完自己再收：不然辉光、尘土会被切掉
    const finish = () => { if (over) return; over = true; fly.remove(); done(); setTimeout(() => parts.forEach((n) => n.remove()), ENTER_FADE); };
    const add = (cls, [x, y], css = "") => {
      const n = document.createElement("div");
      n.className = cls;
      n.style.cssText = `left:${x}px;top:${y}px;${css}`;
      document.body.append(n);
      parts.push(n);
      return n;
    };
    const fly = add("assist-fly", [0, 0]);
    fly.innerHTML = html;
    MoveSound.enter(level);
    const size = (s) => (s <= 1 ? s : 1 + (s - 1) * (end - 1) / .4);  // 动作按落座 1.4 倍设计，实际大小按比例；比原来小的不换算，不然会变成负的
    const lerp = (a, b, u) => a + (b - a) * u;
    const mix = (p, q, u) => [lerp(p[0], q[0], u), lerp(p[1], q[1], u)];
    const at = ([x, y], o = {}) => ({ x, y, sx: size(o.s ?? o.sx ?? 1), sy: size(o.s ?? o.sy ?? 1), r: o.r || 0, o: o.o ?? 1 });
    const jump = (p, q, h, ms, s0, s1, ease = (u) => u) => ({ ms, pts: Array.from({ length: 15 }, (_, i) => {
      const e = ease(i / 14), a = mix(p, q, e);
      return at([a[0], a[1] - h * 4 * e * (1 - e)], { s: lerp(s0, s1, e) });
    }) });
    const stay = (ms, pt) => ({ ms, pts: [pt] });
    const go = (segs) => {
      const total = segs.reduce((n, s) => n + s.ms, 0);
      let t = 0;
      const frames = [];
      if (segs[0].pts.length === 1) segs[0].pts = [segs[0].pts[0], segs[0].pts[0]];  // 开头先停着：不然会从第一帧一路滑过去
      for (const s of segs) {
        s.pts.forEach((p, i) => frames.push({
          offset: (t + s.ms * (s.pts.length > 1 ? i / (s.pts.length - 1) : 1)) / total,
          opacity: p.o,
          transform: `translate(${p.x - 27}px, ${p.y - 27}px) rotate(${p.r}deg) scale(${p.sx}, ${p.sy})`,
        }));
        t += s.ms;
      }
      frames[0].offset = 0;
      frames[frames.length - 1].offset = 1;
      fly.animate(frames, { duration: total, fill: "both" }).onfinish = finish;
    };
    const effect = (cls, spot, delay, frames, ms, css) => add(`assist-enter ${cls}`, spot, css).animate(frames, { duration: ms, delay, fill: "forwards", easing: "ease-out" });
    const ripple = (spot, delay, css = "") => effect("rip", spot, delay, [{ opacity: .9, transform: "scale(.4)" }, { opacity: 0, transform: "scale(1.5)" }], 420, css);
    const glint = (spot, delay, ms = 240) => effect("glint", spot, delay, [{ opacity: 0, transform: "scale(.3)" }, { opacity: 1, transform: "scale(1)", offset: .3 }, { opacity: 0, transform: "scale(1.3)" }], ms);
    const dust = (spot, delay, n = 6) => {
      for (let k = 0; k < n; k++) {
        const a = Math.PI * (k / (n - 1));
        effect("dust", spot, delay, [{ opacity: 1, transform: "none" }, { opacity: 0, transform: `translate(${Math.cos(a) * 30}px, ${-Math.sin(a) * 18}px) scale(.3)` }], 380);
      }
    };
    const streak = (p, q, delay, color) => {
      const len = Math.hypot(q[0] - p[0], q[1] - p[1]), turn = Math.atan2(q[1] - p[1], q[0] - p[0]);
      effect("streak", p, delay, [
        { opacity: 0, transform: `rotate(${turn}rad) scaleX(0)` },
        { opacity: 1, transform: `rotate(${turn}rad) scaleX(1)`, offset: .35 },
        { opacity: 0, transform: `rotate(${turn}rad) scaleX(1)` },
      ], 260, `width:${len}px;background:linear-gradient(90deg,transparent,${color});color:${color}`);
    };
    // 窗口盖住右下角时，圆圈先留着，人走了再淡去。圆圈只看真实境界，和用哪一招无关
    const ring = (ms) => {
      const n = add(`assist-fab is-me me-l${Growth.realm(Growth.load()?.xp ?? 0).i} assist-enter-ring`, [0, 0], "left:auto;top:auto;");
      n.innerHTML = '<span class="assist-me-sm"></span>';
      n.animate({ opacity: [1, 1, 0], offset: [0, ms / (ms + 60), 1] }, { duration: ms + 60, fill: "both" });
    };
    if (level === 0) {  // 鲤鱼打挺：笨拙地蹦两下，落座摇晃
      const mid = mix(from, to, .45);
      go([jump(from, mid, 44, 230, 1, 1.15), stay(50, at(mid, { sx: 1.35, sy: .85 })), jump(mid, to, 64, 300, 1.15, 1.4),
        stay(70, at(to, { sx: 1.75, sy: 1.05 })), stay(90, at(to, { s: 1.4, r: 14 })), stay(90, at(to, { s: 1.4, r: -10 })), stay(80, at(to, { s: 1.4, r: 6 })), stay(70, at(to, { s: 1.4 }))]);
    } else if (level === 1) {  // 泰山压顶：跃起悬一下，砸进座位，标题栏跟着震
      const top = [to[0], Math.max(34, to[1] - 78)];
      go([jump(from, top, 40, 330, 1, 1.65, (u) => 1 - (1 - u) * (1 - u)), stay(70, at(top, { s: 1.65 })),
        { ms: 90, pts: [at(top, { s: 1.65 }), at(to, { sx: 1.3, sy: 1.9 })] }, stay(60, at(to, { sx: 2, sy: .95 })), stay(60, at(to, { sx: 1.28, sy: 1.5 })), stay(60, at(to, { s: 1.4 }))]);
      ripple(to, 490);
      head?.animate([{ transform: "none" }, { transform: "translateY(5px)" }, { transform: "translateY(-3px)" }, { transform: "translateY(1px)" }, { transform: "none" }], { duration: 240, delay: 490 });
    } else if (level === 2) {  // 蜻蜓点水：小跳、小跳、大跳，落地扬尘
      const a = mix(from, to, .17), b = mix(from, to, .34);
      go([jump(from, a, 26, 170, 1, 1.05), jump(a, b, 26, 170, 1.05, 1.1), jump(b, to, 86, 350, 1.1, 1.4), stay(60, at(to, { sx: 1.7, sy: 1.1 })), stay(80, at(to, { s: 1.4 }))]);
      dust(a, 170);
      dust(b, 340);
      dust(to, 690, 8);
    } else if (level === 3) {  // 元神出窍：窗口到位后座位上浮现虚影，实体在圆圈里蓄力，瞬身过去，慢慢合体
      const BLINK = 540;
      ring(BLINK);
      fly.style.zIndex = 160;
      const soul = add("assist-fly assist-soul", [0, 0]);
      soul.innerHTML = html;
      const seated = (s) => `translate(${to[0] - 27}px, ${to[1] - 27}px) scale(${size(s)})`;
      soul.animate([
        { opacity: 0, transform: seated(1.3) },
        { opacity: .32, transform: seated(1.4), offset: .35 },
        { opacity: .32, transform: seated(1.4), offset: .7 },
        { opacity: 0, transform: seated(1.48) },
      ], { duration: 520, delay: 290, fill: "both", easing: "ease-out" });
      fly.animate({ filter: ["none", "drop-shadow(0 0 8px var(--gold))", "drop-shadow(0 0 8px var(--gold))", "none"], offset: [0, .55, .68, 1] }, { duration: 850, fill: "both" });
      const charge = Array.from({ length: 9 }, (_, i) => at(from, { s: lerp(1, 1.15, i / 8) }));
      go([{ ms: BLINK, pts: charge }, stay(60, at(from, { s: .3, o: 0 })), stay(1, at(to, { s: 1, o: 0 })), stay(100, at(to, { s: 1.5 })), stay(160, at(to, { s: 1.4 }))]);
      effect("gold-glow", from, BLINK + 5, [{ opacity: 0, transform: "scale(.5)" }, { opacity: .8, transform: "scale(1)", offset: .3 }, { opacity: 0, transform: "scale(1.3)" }], 240);
      ripple(to, BLINK + 70, "border-color:var(--gold)");
    } else if (level === 4) {  // 金光瞬移：和招式同一套，压一下、收成一道竖光消失，一道金线，闪光里现身
      const seat = (k) => at(to, { s: 1 + (end * k - 1) * .4 / (end - 1) });
      go([stay(1, at(from)), stay(90, at(from, { sx: 1.2, sy: .76 })), stay(70, at(from, { sx: .15, sy: 1.7, o: 0 })), stay(300, at(from, { sx: .15, sy: 1.7, o: 0 })),
        stay(1, at(to, { sx: .15, sy: 1.7, o: 0 })), stay(60, seat(1.34)), stay(90, seat(.94)), stay(70, seat(1.04)), stay(70, seat(1))]);
      const spot = ([x, y]) => `left:auto;top:auto;z-index:161;right:${innerWidth - x - 27}px;bottom:${innerHeight - y - 27}px;`;
      // 传送门：一条线一扇门，和招式里线与头像的位置一模一样。
      // 粗细、颜色都不改：和招式是同一条线
      // 出发：线从头像中心往左，高出中心 15。到达：头像在线的左端，线比中心低 31（招式里落点在线左端上方 46-15）。
      const LINE = 136;
      const line = (rightX, y) => add("greet-line", [0, 0], `left:auto;top:auto;z-index:161;right:${innerWidth - rightX}px;bottom:${innerHeight - y}px;width:${LINE}px;animation-delay:.18s;`);
      line(from[0], from[1] - 15);
      line(to[0] + LINE, to[1] + 31);
      ring(170);  // 人一走圆圈就淡去：这边不再留光，光都在落地那边
      add("greet-flash", [0, 0], `left:auto;top:auto;z-index:161;width:88px;height:88px;right:${innerWidth - to[0] - 44}px;bottom:${innerHeight - to[1] - 44}px;animation-delay:.44s;`);
      add("greet-ripple gold", [0, 0], `${spot(to)}animation-delay:.47s;`);
    } else {  // 羽化登仙：展翅，冲上天，横闪一下，从天上落进座位，落座收翅
      // 和招式一样闪够六下，左右折返往上，最后一闪到座位正上方，再落下来
      // 和招式一样的双 Z，越往后越舒展：最后一笔冲到座位左外侧，折回座位正上方，再笔直砸下。落差要够，重击才配得上
      const dx = from[0] - to[0], top = Math.max(50, to[1] - 250), rise = from[1] - top;
      const route = [from, ...[[.18, .02], [.04, .14], [.6, .26], [.2, .5], [1.4, .75], [1, 1]].map(([u, v]) => [Math.max(40, from[0] - dx * u), from[1] - rise * v]), to];  // 窗口窄时不飞出页面
      const each = 110, land = 130 + each * 5 + 180;
      // 和长按一样：落地后翅膀还展开着，停一下才收起
      const WING_HOLD = land + 200, WING_ALL = WING_HOLD + 160;
      for (const side of ["l", "r"]) {
        const w = document.createElement("div");
        w.className = `greet-wing ${side}`;
        w.style.animation = "none";
        w.innerHTML = `<i>${WING(`enter-wing-${side}`)}</i>`;
        fly.append(w);
        w.animate([{ opacity: 0, transform: "scale(.2)" }, { opacity: 1, transform: "scale(1.1)", offset: .1 }, { opacity: 1, transform: "scale(1)", offset: .15 }, { opacity: 1, transform: "scale(1)", offset: WING_HOLD / WING_ALL }, { opacity: 0, transform: "scale(.2)" }], { duration: WING_ALL, fill: "both" });
      }
      // 每一闪和招式一样：连人带翅膀收成一道竖光消失，到那边弹出来。闪的时刻不变，声音才对得上
      const BLINK_OUT = 25, POP = 30, SETTLE = 20;
      const gone = { sx: .3, sy: 1.4, o: 0 };
      const segs = [stay(130 - BLINK_OUT, at(from, { s: 1.1 }))];
      route.slice(1).forEach((q, i) => {
        const s = lerp(1.1, 1.5, (i + 1) / 7);
        segs.push(stay(BLINK_OUT, at(route[i], gone)), stay(1, at(q, gone)), stay(POP, at(q, { s: s * 1.1 })));
        if (i < 6) segs.push(stay(SETTLE, at(q, { s })), stay((i === 5 ? 180 : each) - BLINK_OUT - 1 - POP - SETTLE, at(q, { s })));
      });
      go([...segs, stay(70, at(to, { sx: 1.75, sy: 1.15 })), stay(90, at(to, { s: 1.4 })), stay(WING_ALL - land - 160 - POP, at(to, { s: 1.4 }))]);
      // 辉光和招式是同一套：闪光、彩色光痕、羽毛、落地的光晕和火星
      const above = "z-index:161;";
      const centred = ([x, y]) => `right:${innerWidth - x - 27}px;bottom:${innerHeight - y - 27}px;`;
      const late = (ms) => `animation-delay:${ms / 1000}s;`;
      route.slice(1).forEach((q, i) => {
        const p = route[i], delay = 130 + each * Math.min(i, 5) + (i === 6 ? 180 : 0);
        const hue = (u) => 290 - (i + u) / 7 * 110;
        add("greet-glint", [0, 0], `left:auto;top:auto;${above}${centred(p)}${late(delay)}`);
        add("greet-streak", [0, 0], `left:auto;top:auto;${above}right:${innerWidth - p[0]}px;bottom:${innerHeight - p[1]}px;width:${Math.hypot(q[0] - p[0], q[1] - p[1])}px;rotate:${Math.atan2(q[1] - p[1], q[0] - p[0]) - Math.PI}rad;${late(delay + 50)}--a:hsl(${hue(0)} 78% 74%);--b:hsl(${hue(1)} 78% 74%);`);
        add("greet-glint", [0, 0], `left:auto;top:auto;${above}${centred(q)}${late(delay + 90)}`);
      });
      for (let k = 0; k < 6; k++) {
        add("greet-feather", [0, 0], `left:auto;top:auto;${above}right:${innerWidth - to[0] + (k - 2.5) * 12}px;bottom:${innerHeight - to[1] + ((k * 7) % 5) * 6 - 12}px;--dx:${(k - 2.5) * 13}px;--r:${(k - 2.5) * 50}deg;${late(land)}`);
      }
      add("greet-ripple grand", [0, 0], `left:auto;top:auto;${above}${centred(to)}${late(land)}`);
      add("greet-halo", [0, 0], `left:auto;top:auto;${above}${centred(to)}${late(land)}`);
      for (let i = 0; i < 14; i++) {
        const a = i / 14 * Math.PI * 2, r = 62 + (i % 3) * 22, c = SPARK[i % 5];
        add("greet-spark", [0, 0], `left:auto;top:auto;${above}right:${innerWidth - to[0] - 1.5}px;bottom:${innerHeight - to[1] - 1.5}px;background:${c};color:${c};--dx:${Math.cos(a) * r}px;--dy:${Math.sin(a) * r}px;${late(land + 60)}`);
      }
    }
    return finish;
  }

  return { enter, play, stop, demo, route, bind, unlock };
})();
