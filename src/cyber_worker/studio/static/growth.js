// 角色成长：境界、修为、顶栏进度、突破。每个页面都加载。
// 现在是示例数据，存在这台电脑的浏览器里；等级只代表自动化程度，不会改变任何发送规则。
"use strict";

const Growth = (() => {
  const KEY = "cw.persona";
  const REALMS = [["炼气", 0], ["筑基", 200], ["金丹", 800], ["元婴", 2000], ["化神", 4000], ["飞升", 8000]];
  const SAMPLE_REVIEWS = 36;
  const REVIEW_CAP = 100;  // 审核每天最多涨这么多，连着点通过刷不上去
  const TEST_BOOST = 30;   // 测试阶段审核修为放大，不设每日上限，几十条就能看完所有境界。正式发布前改成 1

  const dayKey = () => new Date().toLocaleDateString("sv");
  const load = () => {
    try { return JSON.parse(localStorage.getItem(KEY)); } catch (e) { return null; }
  };
  // 存不下（多半是上传的图太大）时说清楚，不让页面没反应；返回有没有存上
  const save = (p) => {
    try {
      localStorage.setItem(KEY, JSON.stringify(p));
    } catch (e) {
      toast("这张图太大，存不下：换一张小一点的", true);
      return false;
    }
    renderPill();
    return true;
  };

  function realm(xp) {
    let i = 0;
    REALMS.forEach(([, from], k) => { if (xp >= from) i = k; });
    const next = REALMS[i + 1]?.[1] ?? null;
    const part = next === null ? 1 : (xp - REALMS[i][1]) / (next - REALMS[i][1]);
    const stage = next === null ? "" : part < 1 / 3 ? "初期" : part < 2 / 3 ? "中期" : "后期";
    return {
      i, next, stage, name: REALMS[i][0], almost: next !== null && next - xp <= REVIEW_CAP, nextName: REALMS[i + 1]?.[0] ?? null,
      label: stage ? `${REALMS[i][0]} · ${stage}` : REALMS[i][0],
      pct: next === null ? 100 : Math.min(100, xp / next * 100),
    };
  }

  // 现在用哪一招：换过就用换的，没换过或者比现在的境界高，就用这个境界的招式
  const moveOf = (p) => {
    const top = realm(p.xp).i;
    return Number.isInteger(p.move) && p.move <= top ? p.move : top;
  };

  // 加修为；跨过境界就庆祝
  // 示例阶段：待审核条数。审核页打开过就用它记下的，否则是示例总数
  const pendingReviews = () => Number(sessionStorage.getItem("cw.sample.review") ?? SAMPLE_REVIEWS);
  const todayGain = (p) => (p.day === dayKey() ? p.today || 0 : 0);
  function earn(p, points) {
    if (p.day !== dayKey()) { p.day = dayKey(); p.today = 0; p.reviewToday = 0; }
    p.today = (p.today || 0) + points;
    const before = realm(p.xp).i;
    p.xp += points;
    const up = realm(p.xp).i > before;
    if (up) delete p.move;  // 突破了就用新招式，想用旧的再换回去
    save(p);
    if (up) celebrate(p, before);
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

  // 一条审核的结果：没改最多，小改一点，大改或不像我不加分但会学
  function reviewed(draft, final, who = "") {
    const p = load();
    if (!p) return;
    const size = final === null ? 1 : editSize(draft, final);
    const points = size === 0 ? 10 : size <= 0.3 ? 3 : 0;
    // 改过的原话先留着，等学习逻辑做好再总结成习惯（p.learned 才会显示给用户）
    if (size > 0) p.edits = [{ draft, final }, ...(p.edits || [])].slice(0, 50);
    if (p.day !== dayKey()) { p.day = dayKey(); p.reviewToday = 0; }
    const got = TEST_BOOST > 1 ? points * TEST_BOOST : Math.min(points, Math.max(0, REVIEW_CAP - (p.reviewToday || 0)));
    p.reviewToday = (p.reviewToday || 0) + got;
    const line = final === null
      ? { kind: "no", what: `${who}那句没发`, note: "记下了：这种说法不像你" }
      : size === 0
        ? { kind: "ok", what: `给${who}的回复直接发了`, note: "这种说法没问题" }
        : { kind: "edit", what: `你改了给${who}的回复`, note: "记下了你的改法" };
    p.log = [{ ...line, plus: got }, ...(p.log || [])].slice(0, 20);
    earn(p, got);
  }

  function portrait(p, cls = "") {
    const img = p?.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : `<span class="pn-bot">${escapeHtml(p?.portrait || "🤖")}</span>`;
    return `<div class="pn-art ${cls}"><i></i><i></i><i></i><b class="pn-rays"></b><u></u><u></u>${img}<em></em></div>`;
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
    }
    const r = realm(p.xp);
    pill.title = `${p.name} · ${r.label}`;
    pill.innerHTML = `<span>${r.name}</span><div><b style="width:${r.pct}%"></b></div>`;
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
    try {
      const ctx = new AudioContext();
      const out = ctx.createDynamicsCompressor();
      out.connect(ctx.destination);
      SOUNDS[name].play(ctx, out);
      setTimeout(() => ctx.close(), SOUNDS[name].sec * 1000 + 500);
    } catch (e) { /* 浏览器不让出声就不出声 */ }
  }

  function celebrate(p, from) {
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
      <div class="pn-up-move"><i>✦</i><b>解锁新招式：${escapeHtml(QUIPS.moves[to.i].name)}</b></div>
      ${learned.length ? `<p>这一境界里，它从你这儿学到了</p><ul>${learned.map((t) => `<li>${escapeHtml(t)}</li>`).join("")}</ul>` : ""}
      <button class="btn primary" type="button" data-done>${to.next === null ? "功德圆满" : "继续修炼"}</button>`;
    const ring = p.portrait?.startsWith("data:") ? `<img src="${escapeHtml(p.portrait)}" alt="">` : escapeHtml(p.portrait || "🤖");
    const close = () => { box.remove(); document.removeEventListener("keydown", onKey); Greet.stop(); };
    const onKey = (e) => { if (e.key === "Escape" || e.key === "Enter") close(); };
    box.querySelector("[data-done]").addEventListener("click", close);
    document.addEventListener("keydown", onKey);
    document.body.append(box);
    box.querySelector("[data-done]").focus();
    // 声音真的响了动画才开始，两边同一时刻起步；声音迟迟不来也不让画面干等
    const go = () => {
      box.querySelector(".pn-evo").classList.add("go");
      setTimeout(() => { if (box.isConnected) Greet.unlock(to.i, ring, QUIPS.moves[to.i].name); }, SOUNDS.breakthrough.sec * 1000);  // 进化完，光打到头像上
    };
    Promise.race([sound("breakthrough"), new Promise((ok) => setTimeout(ok, 300))]).then(go);
  }

  renderPill();
  return { REALMS, load, save, realm, moveOf, earn, reviewed, portrait, celebrate, pendingReviews, sound, soundSec: (name) => SOUNDS[name].sec, todayGain, renderPill };
})();
