// 人格页：舞台和最近修炼、记忆弹窗、画面上的东西
"use strict";

// 平时的人格页：角色站在舞台中央，旁边是最近修炼，下面是设定
const LOG_KIND = { edit: "修改", no: "不像我", ok: "通过", talk: "你说" };  // talk：在聊天里叫助手改的
function editBody(p, key) {
  if (key === "who") return `<h4>名字</h4><input class="pn-name small" id="edit-name" maxlength="12" value="${esc(p.name)}" autocomplete="off"><h4>性别</h4>${picker(GENDERS, p.gender, "set-gender")}<h4>年龄段</h4>${picker(AGES, p.age, "set-age")}`;
  if (key === "voice") {
    const rows = (list) => list.map(([k, name]) => stat(k, name, statOf(p, k))).join("");
    return `<div class="pn-voice">${radar(p)}<div class="pn-stats"><h4>怎么说话</h4>${rows(STAT_ROWS.slice(0, 4))}<h4>怎么做事</h4>${rows(STAT_ROWS.slice(4))}</div></div><h4>口头禅</h4>${chips(p.quirks, "quirks")}`;
  }
  if (key === "like") return `<h4>爱看</h4>${pickGrid(LIKE_CHOICES, p.likes, "likes")}<h4>不看</h4>${pickGrid(SKIP_CHOICES, p.skips, "skips", "no")}`;
  if (key === "time") return `<h4>工作日（拖动选在线时段）</h4>${strip(p.work, "", "work")}<h4>周末</h4>${strip(p.rest, "", "rest")}<div class="pn-ticks"><span>0</span><span>6</span><span>12</span><span>18</span><span>24</span></div>`;
  return `<h4>不喜欢的事</h4>${slots(p.noTopics, "noTopics", "no", 5, true)}${pickRow(NO_CHOICES, p.noTopics, "noTopics")}<h4>不喜欢的人</h4>${slots(p.noPeople, "noPeople", "no")}`;
}
const EDIT_TITLE = { who: "你是谁", voice: "个性", like: "兴趣", time: "作息", line: "边界" };
function renderDaily(p) {
  const r = Growth.realm(p.xp);
  const left = Growth.pendingReviews();
  const today = Growth.todayGain(p);
  const ladder = [...Growth.REALMS.keys()].reverse().map((i) => `<div class="${i < r.i ? "d" : i === r.i ? "n" : ""}"><i></i>${Growth.REALMS[i][0]}</div>`).join("");
  const logs = (p.log || []).slice(0, 3).map((l) => `<div class="pn-log"><span class="${l.kind}">${LOG_KIND[l.kind]}</span><div><b>${esc(l.what)}</b><small>${esc(l.note)}</small></div><em>${l.plus ? `+${l.plus}` : ""}</em></div>`).join("") || `<p class="pn-empty">还没修炼过，去审核几条就有了。</p>`;
  const tile = (key, mark, tone, name, body) => `<button class="pn-tile" type="button" data-command="persona.dialog" data-args='{"dialog":"edit","edit":"${key}"}'><span class="sched-mark ${tone}">${mark}</span><b>${name}</b>${body}</button>`;
  const sub = (t) => `<small>${esc(t)}</small>`;
  const portrait = p.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : esc(p.portrait || "🤖");
  MAIN.innerHTML = `<div class="pn-top"><section class="pn-stage pn-s${r.i}"><b class="pn-rays"></b><i class="pn-stars"></i>
      <div class="pn-ladder" role="button" tabindex="0" data-command="persona.dialog" data-args='{"dialog":"moves"}' title="看招式">${ladder}</div>
      <button class="pn-badge" type="button" data-ui="toggle" data-log aria-expanded="${!!S.logOpen}">${today ? `<b>今天 +${today}</b>` : ""}<span>最近修炼</span>${icon("chevron", S.logOpen ? "pn-badge-arrow open" : "pn-badge-arrow")}</button>
      ${S.logOpen ? `<aside class="pn-side"><h3>最近修炼</h3>${logs}${left ? `<a class="btn pn-go" href="/review">${icon("check")}去审核 ${left} 条</a>` : ""}</aside>` : ""}
      <u></u><u></u><button class="pn-hero" type="button" data-command="persona.dialog" data-args='{"dialog":"portrait"}' title="换形象">${portrait}</button><em class="pn-floor"></em>
      <div class="pn-who"><span class="pn-realm">${r.label}</span><h1><button type="button" data-command="persona.dialog" data-args='{"dialog":"edit","edit":"who"}' title="改名字、性别、年龄">${esc(p.name)}</button></h1><span class="pn-title">${esc(titleOf(p))}</span><div class="pn-actions"><button type="button" data-command="persona.dialog" data-args='{"dialog":"portrait"}'>换形象</button><button type="button" data-command="persona.share">晒一下</button><button type="button" data-command="persona.retest" data-confirm="${esc(QUIPS.retest.confirm)}">${QUIPS.retest.button}</button></div></div>
      <div class="pn-xp"><div class="pn-xp-top"><b>${r.label}</b><span>${r.next === null ? "已到最高境界" : `修为 ${p.xp.toLocaleString()} / ${r.next.toLocaleString()}`}</span></div><div class="pn-track"><b style="width:${r.pct}%"></b></div>${r.nextName ? `<small>再 +${(r.next - p.xp).toLocaleString()} 突破${r.nextName}</small>` : ""}</div>
    </section>
</div>
    <div class="pn-tiles">
      ${tile("voice", "性", "t1", "个性", sub(voiceText(p)))}
      ${tile("line", "界", "t2", "边界", sub(lineText(p)))}
      <button class="pn-tile" type="button" data-command="persona.dialog" data-args='{"dialog":"memory"}'><span class="sched-mark t1">忆</span><b>记忆</b>${sub(memSummary())}</button>
      ${tile("like", "趣", "t3", "兴趣", sub(p.likes.join("、") || "还没选"))}
      ${tile("time", "时", "t4", "作息", strip(p.work, "pn-mini"))}
      <button class="pn-tile" type="button" data-command="persona.dialog" data-args='{"dialog":"moves"}'><span class="sched-mark t2">招</span><b>招式</b>${sub(QUIPS.moves[Growth.moveOf(p)].name)}</button>
    </div>
    ${TEST_TOOLS ? `<div class="pn-testbar"><span>测试用</span><button class="btn sm" type="button" data-ui="nav" data-test="up" ${r.next === null ? "disabled" : ""}>升一级</button><button class="btn sm" type="button" data-ui="nav" data-test="down" ${r.i === 0 ? "disabled" : ""}>降一级</button><button class="btn sm ghost" type="button" data-ui="nav" data-test="reset" ${r.i === 0 ? "disabled" : ""}>回到炼气</button></div>` : ""}
    ${dialogHtml(p, r)}`;
  document.getElementById("slot-input")?.focus();
}
function moveTag(i, using, picked) { return i === using ? "使用中" : i === picked ? "选中" : "已解锁"; }
function movesDialog(p, r) {
  const using = Growth.moveOf(p), picked = S.movePick ?? using;
  const cells = QUIPS.moves.map((m, i) => {
    const realm = Growth.REALMS[i][0];
    if (i > r.i + 1) return `<div class="pn-move lock"><em>未解锁</em><b>${realm} · ？？？</b><small>继续修炼才能揭晓。</small><div class="pic">？</div></div>`;
    const body = `<b>${realm} · ${esc(m.name)}</b><small>${esc(m.say)}</small><div class="pic">${Greet.route(i)}</div>`;
    if (i > r.i) return `<div class="pn-move lock" data-ui="view" data-play="${i}" role="button" tabindex="0" title="还没解锁，点一下看演示"><em>还差 ${(Growth.REALMS[i][1] - p.xp).toLocaleString()} 修为</em>${body}</div>`;
    return `<div class="pn-move ${i === picked ? "now" : ""}" data-ui="pick" data-pick-move="${i}" role="button" tabindex="0" title="点一下看演示"><em>${moveTag(i, using, picked)}</em>${body}</div>`;
  }).join("");
  return `<div class="pn-dialog" data-ui="close" data-close><div class="pn-panel moves"><h2>招式</h2><p>打招呼、按住头像、打开聊天窗，都用现在这一招。点一招看演示，点“好了”才换上。</p><div class="pn-moves">${cells}</div>
    <div class="pn-foot"><span class="grow"></span><button class="btn" type="button" data-ui="close" data-close>取消</button><button class="btn primary" type="button" data-command="persona.move">好了</button></div></div></div>`;
}
// ---------- 记忆：它记得的关于你的事、它用软件学会的（/api/memory，存在 state.db） ----------
function memSummary() {
  const m = S.mem;
  if (!m) return "…";
  const learned = m.lessons.length + m.kept.length + (m.things || []).length;
  const parts = [m.about.length ? `记得 ${m.about.length} 件事` : "还没记住什么", learned ? `学会 ${learned} 条` : ""];
  return parts.filter(Boolean).join(" · ") + (m.pending.length ? ` · 新 ${m.pending.length}` : "");
}
async function loadMem() {
  try { S.mem = await api("GET", "/api/memory"); } catch { S.mem = null; }
  if (S.openMem && S.mem) { S.dialog = "memory"; S.memTab = S.openMem; S.openMem = null; }
  render();
}
async function memDo(method, url, body) {
  try { S.mem = await api(method, url, body); render(); }
  catch (e) { toast(advise(e) || "没改成，再试一次", true); }
}
const KIND_MARK = { "social-chat": "聊", "content-community": "帖", shopping: "购", "office-docs": "文", tools: "工",
  "system-settings": "设", browser: "网", media: "影", games: "游", finance: "钱" };  // 大类的经验用一个字标出是哪一类
// 记忆弹窗：两个标签「关于你 / 学会的本事」。本事：左边分类树（大类 › 小类 › 应用），右边是选中那一项的表格
// （遇到什么 → 怎么做 · 踩过 · 学会；按「哪方面」分组，组内踩过多的在前）。点字就地改，行尾 🗑 点两次才删。
const ABOUT_KINDS = [["fact", "你的情况"], ["preference", "喜好"], ["procedure", "做事习惯"]];
const OTHER_FIELD = "其他";
function memGroups(m) {
  const apps = {};
  (m.apps || []).forEach((a) => { if (!a.fixed) apps[a.program] = []; });
  m.lessons.forEach((l) => (apps[l.program] = apps[l.program] || []).push(l));
  const things = {};
  (m.things || []).forEach((x) => { apps[x.program] = apps[x.program] || []; (things[x.program] = things[x.program] || []).push(x); });
  const cats = {};
  m.kept.forEach((k) => (cats[k.category] = cats[k.category] || []).push(k));
  return { apps, cats, things };
}
function memCats(m) {
  const by = {};
  (m.categories || []).forEach((c) => { by[c.key] = c; });
  return by;
}
function memPath(by, key) {  // 从大类到这一类：[游戏, 益智解谜]
  const out = [];
  for (let k = key, n = 0; k && by[k] && n < 10; k = by[k].parent, n++) out.unshift(by[k]);
  return out;
}
function memFields(by, key) {  // 本事的分组顺序：离它最近、定了分组的那一层
  for (const c of memPath(by, key).reverse()) if (c.fields?.length) return c.fields;
  return [];
}
function memAppKind(m, program) { return (m.apps || []).find((a) => a.program === program); }
function memTree(m, g, by) {  // 分类树：只留下面有东西的分类；应用挂在自己的分类下，未分类的放最后
  const kids = {}, apps = {};
  Object.keys(g.apps).forEach((n) => {
    const k = by[memAppKind(m, n)?.category] ? memAppKind(m, n).category : "";
    (apps[k] = apps[k] || []).push(n);
  });
  (m.categories || []).forEach((c) => { (kids[c.parent] = kids[c.parent] || []).push(c.key); });
  const has = (k) => g.cats[k]?.length || apps[k]?.length || (kids[k] || []).some(has);
  return { kids, apps, has };
}
function memSelected(m, g) {  // 选中的那一项；没了（删光了）就回到第一项
  const ok = (k) => (k === "new" && m.pending.length) || (k?.startsWith("cat:") && g.cats[k.slice(4)]?.length)
    || (k?.startsWith("app:") && g.apps[k.slice(4)]);
  if (ok(S.memSel)) return S.memSel;
  if (m.pending.length) return "new";
  const first = Object.keys(g.apps)[0];
  if (first) return `app:${first}`;
  const cat = Object.keys(g.cats).find((k) => g.cats[k].length);
  return cat ? `cat:${cat}` : null;
}
function memMark(name, big = false) {
  const n = String(name || "").replace(/^练习/, "").trim();
  return `<span class="pn-mm${big ? " lg" : ""}" style="--h:${hueOf(n)}">${esc([...n][0] || "?")}</span>`;
}
function memShort(n) {  // 名字前面的「练习」不显示；去掉以后和另一个应用撞名（练习贪吃蛇 / 贪吃蛇）就保留原名
  const s = String(n).replace(/^练习/, "");
  if (s === String(n)) return s;
  const m = S.mem || {};
  return [...(m.lessons || []), ...(m.things || [])].some((x) => x.program === s) ? String(n) : s;
}
const memName = (c) => String(c?.title || c?.key || "").split(" › ").pop();  // 小类的名字不带大类前缀
function memDay(s) {  // 2026-11-07 → 11月7日
  const d = String(s || "").match(/^\d{4}-(\d{2})-(\d{2})/);
  return d ? `${+d[1]}月${+d[2]}日` : "";
}
// 行尾的日期：只显示最近改过的那天（没改过就是记下那天），鼠标停上去写全「记下 · 改过」
function memWhen(made, changed) {
  const a = memDay(made), b = memDay(changed);
  const shown = b || a, tip = a && b && a !== b ? `记下：${a} · 改过：${b}` : a ? `记下：${a}` : "";
  return `<span class="when"${tip ? ` title="${tip}"` : ""}>${shown}</span>`;
}
function memHit(text) {  // 搜索时把搜到的字标出来
  const q = (S.memQ || "").trim();
  const t = esc(text);
  return q ? t.split(esc(q)).join(`<mark>${esc(q)}</mark>`) : t;
}
function memCell(key, field, text, cls) {
  const editing = S.memEdit === `${key}#${field}`;
  const inner = editing ? `<textarea class="pn-mt-ed" data-mem-field="${field}" rows="1">${esc(text)}</textarea>` : memHit(text);
  return `<td class="${cls}${editing ? " editing" : ""}" data-mem-cell="${field}"${editing ? "" : ` title="${esc(text)}"`}>${inner}</td>`;  // 一行放不下就省略，停上去看整句
}
function memDel(key) {  // 关于你 → memory.delete；~程序 → thing.delete；其余是学会的本事 → lesson.delete
  const cut = key.lastIndexOf("|"), store = key.slice(0, cut), i = key.slice(cut + 1);
  const [id, args] = store === "about" ? ["memory.delete", { i: Number(i) }]
    : store.startsWith("~") ? ["thing.delete", { program: store.slice(1), id: i }]
    : ["lesson.delete", { program: store, i: Number(i) }];
  return `<button type="button" class="pn-mt-del" data-command="${id}" data-args="${esc(JSON.stringify(args))}" data-confirm="再点一下删除" aria-label="删除">${icon("trash")}</button>`;
}
function lessonRows(sel) {  // 表格内容（搜索时只换这一块，不重画输入框）
  const m = S.mem, g = memGroups(m), by = memCats(m);
  const q = (S.memQ || "").trim();
  let store, items, fields;
  if (sel === "new") {
    const rows = m.pending.filter((d) => !q || `${d.situation}${d.action}`.includes(q)).map((d) => `<tr>
      <td class="s">${memHit(d.situation)}<small>${esc((d.programs || []).map(memShort).join("、"))}都遇到过</small></td><td class="ar">→</td><td class="a">${memHit(d.action)}</td><td class="n"></td>
      <td class="d"><span class="pn-mt-pick"><button type="button" class="btn" data-command="lesson.reject" data-args="${esc(JSON.stringify({ category: d.category, i: d.i }))}">不要</button><button type="button" class="btn primary" data-command="lesson.keep" data-args="${esc(JSON.stringify({ category: d.category, i: d.i }))}">留下</button></span></td></tr>`);
    return rows.join("") || memNone(q);
  }
  if (sel.startsWith("cat:")) {
    const k = sel.slice(4);
    store = `@${k}`; items = g.cats[k] || []; fields = memFields(by, k);
  } else {
    const n = sel.slice(4);
    store = n; items = g.apps[n] || []; fields = memFields(by, memAppKind(m, n)?.category);
  }
  const seen = sel.startsWith("app:") ? recordRows(sel, sel.slice(4), q) + thingRows(sel, sel.slice(4)) : "";
  items = items.filter((l) => !q || `${l.situation}${l.action}`.includes(q));
  if (!items.length) return seen || memNone(q);
  const groups = {};
  items.forEach((l) => {
    const f = fields.includes(l.field) ? l.field : OTHER_FIELD;
    (groups[f] = groups[f] || []).push(l);
  });
  const order = [...fields, OTHER_FIELD].filter((f) => groups[f]);
  const titled = order.length > 1 || order[0] !== OTHER_FIELD;  // 全都没分组的，就不画组名
  return seen + order.map((f) => {
    const fold = S.memFold.has(`${sel}|${f}`) && !q;
    const head = titled ? `<tr class="pn-mt-g"><td colspan="5"><button type="button" data-ui="toggle" data-mem-fold="${esc(`${sel}|${f}`)}">${icon("chevron", fold ? "" : "open")}${esc(f)}<i>${groups[f].length}</i></button></td></tr>` : "";
    if (fold) return head;
    const rows = groups[f].slice().sort(memOrder).map((l) => {
      const key = `${store}|${l.i}`, n = l.confirmed || 1;
      return `<tr data-mem-row="${esc(key)}">${memCell(key, "situation", l.situation, "s")}<td class="ar">→</td>${memCell(key, "action", l.action, "a")}
        <td class="n${n >= 3 ? " many" : ""}">${n} 回</td><td class="d"><div class="pn-mt-end">${memWhen(l.created || l.last_seen, l.updated || l.last_seen)}${memDel(key)}</div></td></tr>`;
    }).join("");
    return head + rows;
  }).join("");
}
function memOrder(a, b) {  // 点栏头换排序：踩过（默认多的在前）或学会的日期
  const { by, dir } = S.memSort;
  const v = (l) => (by === "day" ? String(l.updated || l.last_seen || l.created || "") : l.confirmed || 1);  // 按显示的那个日期（最近改过）排
  const x = v(a), y = v(b);
  return (x < y ? -1 : x > y ? 1 : 0) * dir;
}
function memSortHead(by, label) {
  const on = S.memSort.by === by;
  return `<th class="sortable${on ? " on" : ""}${by === "n" ? " num" : ""}"><button type="button" data-ui="nav" data-mem-sort="${by}">${label}${on ? icon("chevron", S.memSort.dir < 0 ? "" : "up") : ""}</button></th>`;
}
const memCount = (g, n) => (g.apps[n] || []).length + (g.things[n] || []).length;
// ---------- 画面上的东西（打游戏时认出来的）：按类别分小组，同一家一行，点类别标签改它是什么 ----------
const THING_ORDER = ["危险", "敌人", "奖励", "障碍", "没用的"];
const THING_ROOT = "画面上的东西";
function thingFolded(key, kind) {  // 「没用的」默认收着，点一下展开；别的默认展开
  const flip = S.memFold.has(key);
  return kind === "没用的" ? !flip : flip;
}
function thingPic(lk, big, view) {  // view：「程序|id|第几种」，给了就能点开看大图
  const sz = big === "lg" ? 240 : big ? 36 : 24, cls = `pn-th-pic${big === "lg" ? " lg" : big ? " big" : ""}`;
  const rgb = String(lk?.sig || "").match(/^\((\d+),\s*(\d+),\s*(\d+)\)$/);  // 只有颜色的（纯色方块）：画一个色块
  const pic = lk?.pic ? `<img class="${cls}" src="${esc(lk.pic)}" alt="" width="${sz}" height="${sz}">`
    : `<span class="${cls}" style="${rgb ? `background:rgb(${rgb[1]},${rgb[2]},${rgb[3]})` : ""}"></span>`;
  return view ? `<button type="button" class="pn-th-view" data-ui="view" data-thing-view="${esc(view)}" aria-label="看大图">${pic}</button>` : pic;
}
// 看大图（lightbox）：页面中间一张大图，背景变暗；一家有好几种样子时左右翻，下面一排能直接点；拆成单独一类的按钮也在这里
function thingLightbox() {
  const v = S.thingView;
  if (!v || !S.mem) return "";
  const x = (S.mem.things || []).find((t) => t.program === v.program && t.id === v.id);
  if (!x) { S.thingView = null; return ""; }
  const looks = x.looks || [], i = Math.min(v.i, looks.length - 1), lk = looks[i], many = looks.length > 1;
  const strip = many ? `<div class="pn-lb-strip">${looks.map((l, n) => `<button type="button" class="${n === i ? "on" : ""}" data-ui="view" data-thing-go="${n}" aria-label="第 ${n + 1} 种">${thingPic(l)}</button>`).join("")}</div>` : "";
  const nav = (d, ic, label) => many ? `<button type="button" class="pn-lb-nav ${d < 0 ? "prev" : "next"}" data-ui="view" data-thing-step="${d}" aria-label="${label}">${icon("chevron", ic)}</button>` : "";
  return `<div class="pn-lb" role="dialog" aria-label="看大图"><div class="pn-lb-box">
    <button type="button" class="pn-lb-x" data-ui="close" data-thing-close aria-label="关掉">${icon("x")}</button>
    <div class="pn-lb-stage">${nav(-1, "", "上一种")}${thingPic(lk, "lg")}${nav(1, "", "下一种")}</div>
    <div class="pn-lb-cap"><b>${esc(x.name || "没起名的东西")}</b><span>${esc(x.kind)}</span><span>${many ? `第 ${i + 1} / ${looks.length} 种 · ` : ""}碰过 ${lk.n || 0} 回</span></div>
    ${strip}${many ? `<button type="button" class="btn" data-command="thing.split" data-args="${esc(JSON.stringify({ program: x.program, id: String(x.id), sig: lk.sig }))}">把这一种单独拿出来</button>` : ""}
  </div></div>`;
}
function thingHow(text) {  // 「（和你说的不一样：…）」标成提醒色
  const i = text.indexOf("（和你说的不一样");
  return i < 0 ? esc(text) : `${esc(text.slice(0, i))}<span class="pn-th-warn">${esc(text.slice(i))}</span>`;
}
function thingRows(sel, program) {
  const all = (memGroups(S.mem).things[program] || []);
  const q = (S.memQ || "").trim();
  const list = all.filter((x) => !q || `${x.name}${x.kind}${x.how}`.includes(q));
  if (!list.length) return "";
  const rootKey = `${sel}|${THING_ROOT}`, rootFold = S.memFold.has(rootKey) && !q;
  let html = `<tr class="pn-mt-g"><td colspan="5"><button type="button" data-ui="toggle" data-mem-fold="${esc(rootKey)}">${icon("chevron", rootFold ? "" : "open")}${THING_ROOT}<i>${list.length}</i></button></td></tr>`;
  if (rootFold) return html;
  const kinds = (S.mem.thing_kinds || []);
  const howOf = (k) => kinds.find((x) => x.kind === k)?.how || "";
  for (const kind of THING_ORDER) {
    const rows = list.filter((x) => x.kind === kind).sort((a, b) => (b.touched || 0) - (a.touched || 0));
    if (!rows.length) continue;
    const key = `${sel}|thing:${kind}`, fold = thingFolded(key, kind) && !q;
    html += `<tr class="pn-mt-g sub"><td colspan="5"><button type="button" data-ui="toggle" data-mem-fold="${esc(key)}">${icon("chevron", fold ? "" : "open")}${esc(kind)}<i>${rows.length}</i></button></td></tr>`;
    if (fold) continue;
    html += rows.map((x) => {
      const key2 = `~${program}|${x.id}`, looks = x.looks || [], fam = looks.length > 1, open = fam && S.thingOpen.has(key2);
      const editing = S.memEdit === `${key2}#name`;
      const name = x.name || "没起名的东西";
      const nameHtml = editing ? `<textarea class="pn-mt-ed" data-mem-field="name" rows="1">${esc(x.name || "")}</textarea>`
        : `<span class="pn-th-name" data-mem-cell="name" title="${esc(name)}">${memHit(name)}</span>`;
      const caret = fam ? `<button type="button" class="pn-th-car" data-ui="toggle" data-thing-open="${esc(key2)}" aria-label="${open ? "收起" : "展开"}">${icon("chevron", open ? "open" : "")}</button>` : `<span class="pn-th-car"></span>`;
      const pics = `<span class="pn-th-pics">${looks.slice(0, 3).map((lk, n) => thingPic(lk, false, `${program}|${x.id}|${n}`)).join("")}${looks.length > 3 ? `<i>+${looks.length - 3}</i>` : ""}</span>`;  // 等距叠三张，最前面是碰得最多的那种；多的写 +N，点开看全部
      const picking = S.thingPick === key2;
      const menu = picking ? `<div class="menu pn-th-menu" role="listbox">${kinds.map((k) => `<button type="button" class="ctx-item dd-item ${k.kind === x.kind ? "on" : ""}" role="option" data-command="thing.kind" data-args="${esc(JSON.stringify({ program, id: String(x.id), kind: k.kind }))}"><span><b>${esc(k.kind)}</b><small>${esc(k.how)}</small></span>${k.kind === x.kind ? icon("check") : ""}</button>`).join("")}</div>` : "";
      const chip = `<span class="pn-th-k"><button type="button" class="pn-th-chip${picking ? " on" : ""}" data-ui="toggle" data-thing-kind="${esc(key2)}">${esc(x.kind)}${icon("chevron", "open")}</button>${menu}</span>`;
      const n = x.touched || 0;
      let tr = `<tr class="pn-th-r${editing ? " editing" : ""}" data-mem-row="${esc(key2)}"><td class="s th${editing ? " editing" : ""}">${caret}${pics}${nameHtml}</td><td class="ar">→</td>
        <td class="a th"><div class="pn-th-a">${chip}<span class="pn-th-how" title="${esc(x.how || howOf(x.kind))}">${thingHow(x.how || howOf(x.kind))}</span></div></td>
        <td class="n${n >= 3 ? " many" : ""}">${n ? `${n} 回` : "—"}</td><td class="d"><div class="pn-mt-end">${memWhen(x.created || x.last_seen, x.last_seen)}${memDel(key2)}</div></td></tr>`;
      if (open) {
        tr += `<tr class="pn-th-x"><td colspan="5"><div class="pn-th-tiles">${looks.map((lk, n) => `<button type="button" class="pn-th-tile" data-ui="view" data-thing-view="${esc(`${program}|${x.id}|${n}`)}">${thingPic(lk, true)}<span>${lk.n || 0} 回</span></button>`).join("")}</div><p>点图看大图，某一种特殊可以在大图下面把它单独拿出来</p></td></tr>`;
      }
      return tr;
    }).join("");
  }
  return html;
}
function recordRows(sel, program, q) {  // 游戏的纪录（最高纪录、一局最久……）：表格最上面一组，一样一行（游戏控制器每局打完存的）
  const rows = (S.mem.records?.[program] || []).filter((r) => !q || r.label.includes(q) || r.value.includes(q));
  if (!rows.length) return "";
  const key = `${sel}|纪录`, fold = S.memFold.has(key) && !q;
  const head = `<tr class="pn-mt-g"><td colspan="5"><button type="button" data-ui="toggle" data-mem-fold="${esc(key)}">${icon("chevron", fold ? "" : "open")}纪录<i>${rows.length}</i></button></td></tr>`;
  return fold ? head : head + rows.map((r) => `<tr class="pn-rec"><td class="s">${memHit(r.label)}</td><td class="ar">→</td><td class="a">${memHit(r.value)}</td><td class="n">—</td>
    <td class="d"><div class="pn-mt-end"><span class="when">${memDay(r.at)}</span></div></td></tr>`).join("");
}
function memNone(q) {
  return `<tr class="pn-mt-none"><td colspan="5">${q ? `没有带「${esc(q)}」的本事` : "这里还没学到什么"}</td></tr>`;
}
function aboutRows() {
  const m = S.mem, q = (S.memQ || "").trim();
  const items = m.about.filter((a) => !q || a.content.includes(q));
  if (!m.about.length && !S.memAdding) return "";
  const known = ABOUT_KINDS.map(([k]) => k);
  const groups = ABOUT_KINDS.map(([k, title]) => [title, items.filter((a) => (known.includes(a.kind) ? a.kind : "fact") === k)]).filter(([, x]) => x.length);
  const rows = groups.map(([title, list]) => `<div class="pn-ab-g">${esc(title)}<i>${list.length}</i></div>` + list.slice().reverse().map((a) => {
    const key = `about|${a.i}`, text = a.content.replace(/^用户/, "");
    const editing = S.memEdit === `${key}#content`;
    const body = editing ? `<textarea class="pn-mt-ed" data-mem-field="content" rows="1">${esc(text)}</textarea>` : memHit(text);
    return `<div class="pn-ab-r${editing ? " editing" : ""}" data-mem-row="${key}"><span class="t" data-mem-cell="content"${editing ? "" : ` title="${esc(text)}"`}>${body}</span><span class="d">${memWhen(a.at, a.updated)}${memDel(key)}</span></div>`;
  }).join("")).join("") || (q ? `<p class="pn-ab-none">没有带「${esc(q)}」的事</p>` : "");
  const add = S.memAdding
    ? `<div class="pn-ab-r editing"><input id="mem-input" class="pn-mt-ed" maxlength="200" placeholder="比如：我家在徐汇"></div>`
    : `<button type="button" class="pn-ab-add" data-ui="input" data-mem-adding>＋ 告诉它一件事</button>`;
  return rows + (q ? "" : add);
}
function memSearch(ph) {
  return `<label class="pn-mt-q">${icon("search")}<input id="mem-q" type="text" placeholder="${ph}" value="${esc(S.memQ || "")}" autocomplete="off">
    <button type="button" class="pn-mt-clr" data-ui="input" data-mem-clear ${S.memQ ? "" : "hidden"} aria-label="清空">${icon("x")}</button></label>`;
}
function treeHtml(m, g, by, sel) {
  const t = memTree(m, g, by), aq = (S.memAppQ || "").trim();
  const item = (key, mark, label, count, depth, caret = "") => `<div class="pn-ms-it ${sel === key ? "on" : ""}" style="--d:${depth}">${caret}<button type="button" data-ui="nav" data-mem-sel="${esc(key)}">${mark}<span>${esc(label)}</span>${count ? `<i>${count}</i>` : ""}</button></div>`;
  if (aq) {  // 搜应用：只列名字里带这几个字的应用
    const hits = Object.keys(g.apps).filter((n) => memShort(n).includes(aq));
    return hits.map((n) => item(`app:${n}`, memMark(n), memShort(n), memCount(g, n), 0)).join("") || `<p class="pn-ms-none">没有叫「${esc(aq)}」的应用</p>`;
  }
  const node = (k, depth) => {
    if (!t.has(k)) return "";
    const c = by[k], open = !S.memTreeFold.has(k);
    const caret = `<button type="button" class="pn-ms-car" data-ui="toggle" data-mem-tree="${esc(k)}" aria-label="${open ? "收起" : "展开"}">${icon("chevron", open ? "open" : "")}</button>`;
    const own = g.cats[k]?.length || 0;
    const head = own
      ? item(`cat:${k}`, "", memName(c), own, depth, caret)
      : `<div class="pn-ms-it plain" style="--d:${depth}">${caret}<button type="button" data-ui="toggle" data-mem-tree="${esc(k)}"><span>${esc(memName(c))}</span></button></div>`;
    if (!open) return head;
    return head + (t.kids[k] || []).map((x) => node(x, depth + 1)).join("")
      + (t.apps[k] || []).map((n) => item(`app:${n}`, memMark(n), memShort(n), memCount(g, n), depth + 1, `<span class="pn-ms-car"></span>`)).join("");
  };
  const roots = (t.kids[""] || []).map((k) => node(k, 0)).join("");
  const loose = (t.apps[""] || []).map((n) => item(`app:${n}`, memMark(n), memShort(n), memCount(g, n), 0, `<span class="pn-ms-car"></span>`)).join("");
  const fresh = m.pending.length ? item("new", `<span class="pn-mm new">新</span>`, "新学到的", m.pending.length, 0, `<span class="pn-ms-car"></span>`) : "";
  return fresh + roots + (loose ? `<div class="pn-ms-sec">未分类</div>${loose}` : "")
    || `<p class="pn-ms-none">用软件时走过弯路，会自己记在这里</p>`;
}
function memHeadHtml(m, g, by, sel) {
  if (sel === "new") return `<span class="pn-mm new lg">新</span><div><h3>新学到的</h3><small>好几个同类软件都遇到过，留下以后这一类软件都照着做</small></div>`;
  if (sel.startsWith("cat:")) {
    const k = sel.slice(4);
    return `<span class="pn-mm kind lg">${esc(KIND_MARK[memPath(by, k)[0]?.key] || "类")}</span><div><h3>${esc(memName(by[k]) || k)}</h3><small>通用</small></div>`;
  }
  const n = sel.slice(4), kind = memAppKind(m, n);
  const path = (k) => memPath(by, k).map(memName).join(" › ") || "未分类";
  return `${memMark(n, true)}<div><h3>${esc(memShort(n))}</h3><small>${esc(path(kind?.category))}</small></div>`;  // 分类只显示在名字下面，不让选
}
const MEM_COLS = '<colgroup><col class="c-s"><col class="c-ar"><col><col class="c-n"><col class="c-d"></colgroup>';  // 表头和内容是两张表，列宽一样
const HAND_ICON = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 11V5a2 2 0 0 1 4 0v5M13 10V4a2 2 0 0 1 4 0v7M17 8a2 2 0 0 1 4 0v6a8 8 0 0 1-8 8h-1a8 8 0 0 1-6.6-3.5L3 15a2 2 0 0 1 3.4-2L9 15V7"/></svg>';
function memoryDialog() {
  const m = S.mem || { about: [], lessons: [], kept: [], pending: [], apps: [], categories: [] };
  const tab = S.memTab = S.memTab || (m.about.length || !(m.lessons.length + m.kept.length + m.pending.length) ? "about" : "skill");  // 记住上次看的标签
  const tabs = `<div class="pn-mem-tabs" role="tablist"><button type="button" role="tab" class="${tab === "about" ? "on" : ""}" data-ui="nav" data-mem-tab="about">关于你</button>
    <button type="button" role="tab" class="${tab === "skill" ? "on" : ""}" data-ui="nav" data-mem-tab="skill">学会的本事${m.pending.length ? `<i class="pn-mem-dot"></i>` : ""}</button></div>`;
  let body;
  if (tab === "about") {
    const rows = aboutRows();
    body = rows
      ? `<div class="pn-mem-main full">${memSearch("搜你说过的事")}<div class="pn-ab" id="mem-rows">${rows}</div></div>`
      : `<div class="pn-mem-main full"><div class="pn-ab-empty">${icon("chat")}<b>还没记住你的事</b><p>跟它聊天时说的喜好、习惯、身边的人，会记在这里。<br>比如「回复别太长」「给张三发消息前先问我」。</p><button type="button" class="btn" data-ui="input" data-mem-adding>＋ 告诉它一件事</button></div></div>`;
    if (!rows && S.memAdding) body = `<div class="pn-mem-main full"><div class="pn-ab" id="mem-rows">${`<div class="pn-ab-r editing"><input id="mem-input" class="pn-mt-ed" maxlength="200" placeholder="比如：我家在徐汇"></div>`}</div></div>`;
  } else {
    const g = memGroups(m), by = memCats(m), sel = memSelected(m, g);
    const side = `<nav class="pn-ms"><label class="pn-ms-q">${icon("search")}<input id="mem-appq" type="text" placeholder="搜应用" value="${esc(S.memAppQ || "")}" autocomplete="off"></label><div class="pn-ms-tree" id="mem-tree">${treeHtml(m, g, by, sel)}</div></nav>`;
    const main = sel
      ? `<div class="pn-mem-main"><div class="pn-mem-head">${memHeadHtml(m, g, by, sel)}${memMore(g, sel)}</div>${memSearch("搜「遇到什么」或「怎么做」里的字")}
        <div class="pn-mt"><div class="pn-mt-hw"><table>${MEM_COLS}<thead><tr><th>${icon("eye")}遇到什么</th><th></th><th>${HAND_ICON}怎么做</th>${memSortHead("n", "踩过")}${memSortHead("day", "学会")}</tr></thead></table></div>
        <div class="pn-mt-b"><table>${MEM_COLS}<tbody id="mem-rows">${lessonRows(sel)}</tbody></table></div></div></div>`
      : `<div class="pn-mem-main"><p class="pn-mt-empty">用软件时走过弯路，会自己记在这里</p></div>`;
    body = `<div class="pn-mem-wrap">${side}${main}</div>`;
  }
  return `<div class="pn-dialog" data-ui="close" data-close><div class="pn-panel pn-edit pn-mem-panel"><div class="pn-mem-top"><h2>记忆</h2>${tabs}</div>
    ${body}
    <div class="pn-foot"><span class="grow"></span><button class="btn primary" type="button" data-ui="close" data-close>好了</button></div></div>${thingLightbox()}</div>`;
}
function memMore(g, sel) {  // 标题右边的「⋯」：点开是菜单，里面删除这个应用的全部记忆（只有选中的是应用才有）
  if (!sel?.startsWith("app:")) return "";
  const n = sel.slice(4);
  const menu = S.memMenu === n
    ? `<div class="menu pn-mem-menu" role="menu"><button type="button" class="ctx-item danger" role="menuitem" data-command="memory.forget_app" data-args="${esc(JSON.stringify({ program: n }))}" data-confirm="确认删除这个应用的 ${memCount(g, n)} 条记忆？">${icon("trash")}<span>删除</span><i></i></button></div>`
    : "";
  return `<span class="pn-mem-more"><button type="button" class="icon-btn" data-ui="toggle" data-mem-more="${esc(n)}" title="更多" aria-label="更多" aria-expanded="${S.memMenu === n}">${icon("more")}</button>${menu}</span>`;
}
function memRefreshRows() {  // 搜索时只换表格内容，不碰输入框（输入法打字时重画输入框会吞字）
  const box = document.getElementById("mem-rows");
  if (!box || !S.mem) return;
  if (box.classList.contains("pn-ab")) box.innerHTML = aboutRows();
  else { const g = memGroups(S.mem), sel = memSelected(S.mem, g); if (sel) box.innerHTML = lessonRows(sel); }
  const clr = document.querySelector("[data-mem-clear]");
  if (clr) clr.hidden = !S.memQ;
}
function memRefreshTree() {
  const box = document.getElementById("mem-tree");
  if (!box || !S.mem) return;
  const g = memGroups(S.mem);
  box.innerHTML = treeHtml(S.mem, g, memCats(S.mem), memSelected(S.mem, g));
}
function memItem(store, i) {
  const m = S.mem;
  if (store === "about") return m.about.find((a) => a.i === +i);
  if (store.startsWith("@")) return m.kept.find((k) => k.category === store.slice(1) && k.i === +i);
  if (store.startsWith("~")) return (m.things || []).find((x) => x.program === store.slice(1) && x.id === i);
  return m.lessons.find((l) => l.program === store && l.i === +i);
}
function memSaveRow(row) {  // 回车：只改点开的那一格，另一格照旧
  const key = row.dataset.memRow;
  const [store, i] = [key.slice(0, key.lastIndexOf("|")), key.slice(key.lastIndexOf("|") + 1)];
  const ed = row.querySelector("[data-mem-field]");
  if (!ed) return;
  const value = ed.value.trim(), field = ed.dataset.memField, old = memItem(store, i);
  S.memEdit = null;
  if (!value) { render(); return toast("写点什么再保存", true); }
  if (store === "about") return memDo("PUT", `/api/memory/about/${i}`, { content: value });
  if (store.startsWith("~")) return memDo("PUT", `/api/memory/things/${encodeURIComponent(store.slice(1))}/${encodeURIComponent(i)}`, { name: value });
  const next = { situation: old?.situation || "", action: old?.action || "", [field]: value };
  memDo("PUT", `/api/memory/lessons/${encodeURIComponent(store)}/${i}`, next);
}
function memFocusEdit() {
  const el = document.querySelector(".pn-mem-panel .pn-mt-ed");
  if (!el) return;
  el.focus();
  if (el.setSelectionRange) el.setSelectionRange(el.value.length, el.value.length);
  memGrow(el);
}
function memGrow(el) {  // 输入框随字长高，整句都看得见
  if (el.tagName !== "TEXTAREA") return;
  el.style.height = "auto";
  el.style.height = `${el.scrollHeight}px`;
}

function dialogHtml(p, r) {
  if (S.dialog === "memory") return memoryDialog();
  if (S.dialog === "share") return shareDialog();
  if (S.dialog === "edit") return `<div class="pn-dialog" data-ui="close" data-close><div class="pn-panel pn-edit ${S.edit === "voice" ? "voice" : ""}"><h2>${EDIT_TITLE[S.edit]}</h2><div class="pn-edit-body">${editBody(p, S.edit)}</div><div class="pn-foot"><span class="grow"></span><button class="btn primary" type="button" data-ui="close" data-close>好了</button></div></div></div>`;
  if (S.dialog === "moves") return movesDialog(p, r);
  if (S.dialog !== "portrait") return "";
  return `<div class="pn-dialog" data-ui="close" data-close><div class="pn-panel wide"><article class="pn-card pn-l${r.i} small">${Growth.portrait(p)}${CARD_UPLOAD}<div class="pn-plate"><span class="pn-realm">${r.label}</span><h1>${esc(p.name)}</h1></div></article>
    <section><h2>换形象</h2>${portraitChooser(p)}
      <div class="pn-foot"><span class="grow"></span><button class="btn" type="button" data-ui="close" data-close>取消</button><button class="btn primary" type="button" data-ui="close" data-portrait-ok>好了</button></div></section></div></div>`;
}
function render() {
  if (S.wiz) return renderWizard();
  if (S.dialog === "memory") return memKeep(renderPage);
  renderPage();
}
function memKeep(draw) {  // 重画记忆弹窗时留住表格、侧栏滚到的位置和搜索框里的光标
  const top = (sel) => document.querySelector(sel)?.scrollTop || 0;
  const rows = top(".pn-mt-b, .pn-ab"), tree = top(".pn-ms-tree");
  const focus = document.activeElement?.id, caret = document.activeElement?.selectionStart;
  draw();
  const set = (sel, v) => { const el = document.querySelector(sel); if (el) el.scrollTop = v; };
  set(".pn-mt-b, .pn-ab", rows); set(".pn-ms-tree", tree);
  if (focus === "mem-q" || focus === "mem-appq") {
    const el = document.getElementById(focus);
    if (el) { el.focus(); el.setSelectionRange(caret ?? el.value.length, caret ?? el.value.length); }
  }
}
function renderPage() {
  const p = Growth.load();
  if (!p) {
    S.wiz = S.wiz || newWiz();
    renderWizard();
    return;
  }
  settleTasks(p);
  renderDaily(Growth.load());
}
function update(fn) {
  const p = Growth.load();
  fn(p);
  Growth.save(p);
  render();
}

/* ---------- 晒一下：生成分享图，只放角色名、人格、一句评语和趣味评分 ---------- */
function shareData() {
  if (S.wiz) {
    const c = characterOf(S.wiz), rep = S.wiz.report;
    return { name: c.name, portrait: c.portrait, type: rep.type, summary: rep.summary, verdict: rep.verdict, marks: rep.marks };
  }
  const p = Growth.load();
  const type = p.typeName || titleOf(p).split(" · ")[0];
  const summary = p.summary || (p.type && QUIPS.types[p.type]?.[1]) || "";
  const level = Growth.realm(p.xp).i;
  return { name: p.name, portrait: p.portrait, type, summary, verdict: QUIPS.shareCard.verdicts[level], marks: p.reportMarks || [], level };
}
function wrapText(ctx, text, width) {
  const lines = [];
  let line = "";
  for (const ch of text) {
    if (ctx.measureText(line + ch).width > width) { lines.push(line); line = ch; } else line += ch;
  }
  if (line) lines.push(line);
  return lines;
}
