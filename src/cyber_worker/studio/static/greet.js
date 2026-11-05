// 助手打招呼：进应用页时头像按当前境界的招式跳出圆圈再回来，然后冒气泡说一句。
// 招式只是样子，和发送规则没有关系。突破画面、人格页的图鉴也用这里演示（Greet.demo）。
"use strict";

const Greet = (() => {
  const LAST = "cw.greet.last";       // 上次说话的时间
  const BAD = "cw.greet.bad";         // 失败已经说过了：今天 + 次数，没变就不再说
  const QUIET_MS = 10 * 60 * 1000;    // 这么久内再进来只跳不说
  const STILL_MS = 30 * 1000;         // 这么久内再进来（点进应用又退回来）跳也不跳
  const AWAY_MS = 3 * 24 * 3600 * 1000;  // 这么久没来算「很久没来」
  const SHOW_MS = 7000;               // 气泡留多久（跳的时间不算）
  const FIRST_MS = 11000;             // 第一次的气泡字多，留久一点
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

  const state = { timers: [], parts: [], fab: null, demo: null, off: [] };

  const later = (fn, ms) => { state.timers.push(setTimeout(fn, ms)); };
  const pickOne = (list) => list[Math.floor(Math.random() * list.length)];
  const per = (table, level) => table[level] ?? table.default;
  const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const fits = (level) => innerHeight >= per(NEED_H, level) && innerWidth >= per(NEED_W, level);

  // 说哪句：失败优先（要说正经话）；第一次自我介绍；很久没来；否则看现在几点。
  function line(now, last, failed) {
    if (failed) return { title: `${failed.title}今天失败了 ${failed.bad} 次`, sub: "点这里看看是哪一步。", href: `/apps?app=${encodeURIComponent(failed.platform)}`, plain: true };
    const g = QUIPS.assistant.greet;
    if (!last) return g.first;
    if (now - last > AWAY_MS) return pickOne(g.back);
    const h = new Date(now).getHours();
    return pickOne(h < 6 || h >= 23 ? g.night : h < 10 ? g.morning : g.day);
  }

  // 今天有失败、而且这个次数还没说过：取第一个。只在总览页说（进了应用，失败就在眼前）。
  async function failure() {
    if (new URLSearchParams(location.search).has("app")) return null;
    try {
      const bad = (await api("GET", "/api/apps")).find((a) => a.today?.bad);
      if (!bad) return null;
      const key = `${new Date().toLocaleDateString("sv")}/${bad.platform}/${bad.today.bad}`;
      if (localStorage.getItem(BAD) === key) return null;
      localStorage.setItem(BAD, key);
      return { platform: bad.platform, title: bad.title, bad: bad.today.bad };
    } catch { return null; }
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
    if (!say.plain) {  // 报错不挥手
      const hi = document.createElement("span");
      hi.className = "greet-hi";
      hi.textContent = "👋";
      hi.style.animationDelay = `${after + .2}s`;
      title.append(hi);
    }
    const sub = document.createElement("small");
    sub.textContent = say.sub;
    sub.style.animationDelay = `${after + .1}s`;
    b.append(title, sub);
    b.addEventListener("click", () => {
      if (say.href) { location.href = say.href; return; }
      open(b.getBoundingClientRect());
    });
    document.body.append(b);
    state.parts.push(b);
    return b;
  }

  // fab：右下角的圆圈按钮；open(气泡的位置)：打开聊天窗。已经开着窗、正在干活、在看引导时不打招呼。
  async function play(fab, level, open) {
    if (document.hidden || document.querySelector(".tour-pop")) return;
    const now = Date.now();
    const last = Number(localStorage.getItem(LAST)) || 0;
    const since = now - last;
    if (last && since < STILL_MS) return;
    const talk = !last || since >= QUIET_MS;
    const moves = fab.classList.contains("is-me") && !calm() && fits(level);
    const failed = talk ? await failure() : null;
    if (fab.hidden) return;  // 等数据的时候窗口被打开了
    stop();
    localStorage.setItem(LAST, String(now));
    if (moves) leap(fab, level);
    if (!talk) { later(stop, per(DEMO_MS, level)); return; }
    const wait = moves ? per(LEAP_S, level) : 0;
    const b = bubble(line(now, last, failed), wait, open);
    const show = last ? SHOW_MS : FIRST_MS;
    let timer;
    const leave = () => { b.classList.add("greet-bye"); later(stop, 400); };
    const arm = (ms) => { clearTimeout(timer); timer = setTimeout(leave, ms); state.timers.push(timer); };
    arm(wait * 1000 + show);
    b.addEventListener("mouseenter", () => clearTimeout(timer));  // 正在看就不走
    b.addEventListener("mouseleave", () => arm(CLEAR_MS));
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

  // 应用页的头像：按住放当前招式。
  function bind(fab, level) {
    hold(fab, () => fab.classList.contains("is-me") && !calm() && fits(level()), () => {
      clear();
      leap(fab, level());
      later(clear, per(DEMO_MS, level()));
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
    hold(fab, () => true, release);
    later(release, TRY_WAIT);
    return true;
  }

  // 图鉴里的路线小图（往左多少, 往上多少）
  const arc = (x0, x1, h) => Array.from({ length: 10 }, (_, i) => { const u = i / 9; return [x0 + (x1 - x0) * u, 4 * h * u * (1 - u)]; });
  const PATHS = {
    0: [...arc(0, 62, 30), ...arc(62, 0, 22)],
    1: [...arc(0, 124, 88), ...arc(124, 0, 60)],
    2: [...arc(0, 58, 42), ...arc(58, 122, 50), ...arc(122, 0, 82)],
    3: [...arc(0, 140, 120), ...arc(140, 0, 84)],
    4: [[0, 0], [136, 46], [136, 52], [0, 0]],
    5: [[0, 0], ...ASCEND, [0, 0]],
  };
  function route(level) {
    const path = PATHS[level];
    const W = Math.max(...path.map((q) => q[0])) + 70, H = Math.max(...path.map((q) => q[1])) + 60;
    const w = Math.max(W, 190), h = Math.max(H, 130), ox = w - 40, oy = h - 30;
    const pts = path.map(([x, y]) => `${ox - x},${oy - y}`).join(" ");
    const line = w > 300 ? 6 : 4;
    return `<svg viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="${line}" stroke-linejoin="round" stroke-linecap="round"${level === 4 ? ` stroke-dasharray="2 ${line * 3}"` : ""}/><circle cx="${ox}" cy="${oy}" r="${w > 300 ? 22 : 14}" fill="var(--bg)" stroke="currentColor" stroke-width="${line}"/></svg>`;
  }

  return { play, stop, demo, route, bind, unlock };
})();
