// 角色成长：境界、修为、顶栏进度、突破。每个页面都加载。
// 修为在后台默默记，页面上只露出境界和进度条，不显示分数。
// 现在是示例数据，存在这台电脑的浏览器里；等级只代表自动化程度，不会改变任何发送规则。
"use strict";

const Growth = (() => {
  const KEY = "cw.persona";
  const REALMS = [["炼气", 0], ["筑基", 200], ["金丹", 800], ["元婴", 2000], ["化神", 4000], ["飞升", 8000]];
  const REVIEW_CAP = 100;  // 审核每天最多涨这么多，连着点通过刷不上去

  const dayKey = () => new Date().toLocaleDateString("sv");
  const load = () => {
    try { return JSON.parse(localStorage.getItem(KEY)); } catch (e) { return null; }
  };
  const save = (p) => {
    localStorage.setItem(KEY, JSON.stringify(p));
    renderPill();
  };

  function realm(xp) {
    let i = 0;
    REALMS.forEach(([, from], k) => { if (xp >= from) i = k; });
    const next = REALMS[i + 1]?.[1] ?? null;
    const part = next === null ? 1 : (xp - REALMS[i][1]) / (next - REALMS[i][1]);
    const stage = next === null ? "" : part < 1 / 3 ? "初期" : part < 2 / 3 ? "中期" : "后期";
    return {
      i, next, stage, name: REALMS[i][0], nextName: REALMS[i + 1]?.[0] ?? null,
      label: stage ? `${REALMS[i][0]} · ${stage}` : REALMS[i][0],
      pct: next === null ? 100 : Math.min(100, xp / next * 100),
    };
  }

  // 加修为；跨过境界就庆祝
  function earn(p, points) {
    const before = realm(p.xp).i;
    p.xp += points;
    save(p);
    if (realm(p.xp).i > before) celebrate(p, before);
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
  function reviewed(draft, final) {
    const p = load();
    if (!p) return;
    const size = final === null ? 1 : editSize(draft, final);
    const points = size === 0 ? 10 : size <= 0.3 ? 3 : 0;
    // 改过的原话先留着，等学习逻辑做好再总结成习惯（p.learned 才会显示给用户）
    if (size > 0) p.edits = [{ draft, final }, ...(p.edits || [])].slice(0, 50);
    if (p.day !== dayKey()) { p.day = dayKey(); p.reviewToday = 0; }
    const got = Math.min(points, Math.max(0, REVIEW_CAP - (p.reviewToday || 0)));
    p.reviewToday = (p.reviewToday || 0) + got;
    earn(p, got);
  }

  function portrait(p, cls = "") {
    const img = p?.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : `<span class="pn-bot">${escapeHtml(p?.portrait || "🤖")}</span>`;
    return `<div class="pn-art ${cls}"><i></i><i></i><i></i><u></u><u></u>${img}<em></em></div>`;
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

  function celebrate(p, from) {
    const to = realm(p.xp);
    const learned = (p.learned || []).slice(0, 3);
    const box = document.createElement("div");
    box.className = "pn-up";
    box.setAttribute("role", "dialog");
    box.innerHTML = `<div class="pn-up-art">${portrait(p)}</div>
      <span class="pn-up-from">${REALMS[from][0]} → ${to.name}</span><h1>${escapeHtml(p.name)}突破了</h1>
      ${learned.length ? `<p>这一境界里，它从你这儿学到了</p><ul>${learned.map((t) => `<li>${escapeHtml(t)}</li>`).join("")}</ul>` : ""}
      <button class="btn primary" type="button">继续修炼</button>`;
    const close = () => { box.remove(); document.removeEventListener("keydown", onKey); };
    const onKey = (e) => { if (e.key === "Escape" || e.key === "Enter") close(); };
    box.querySelector("button").addEventListener("click", close);
    document.addEventListener("keydown", onKey);
    document.body.append(box);
    box.querySelector("button").focus();
  }

  // 第一次用软件：从应用页带去初始设定；跳过过就不再带
  if (location.pathname === "/apps" && !location.search && !load() && !localStorage.getItem("cw.persona.skip")) location.replace("/persona");

  renderPill();
  return { REALMS, load, save, realm, earn, reviewed, portrait, celebrate, renderPill };
})();
