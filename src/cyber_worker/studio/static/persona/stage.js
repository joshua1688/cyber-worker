// 人格页：平时的人格页：舞台、最近修炼、招式、设定弹窗，整页重画
"use strict";

// 熟悉软件的一次性加分：看过引导、建过工作流，各发一次修为
function settleTasks(p) {
  const done = [["tour", 50, Tour.seen("cw.tour.persona")], ["workflow", 100, S.hasWorkflow]].filter(([id, , ok]) => ok && !p.tasks?.[id]);
  if (!done.length) return;
  done.forEach(([id]) => { p.tasks = { ...p.tasks, [id]: true }; });
  Growth.earn(p, done.reduce((sum, [, plus]) => sum + plus, 0));
}
// 平时的人格页：角色站在舞台中央，旁边是最近修炼，下面是设定
const LOG_KIND = { task: "做成", edit: "修改", no: "不像我", ok: "通过", talk: "你说" };  // task：做成一件事（修为从这儿来）；talk：在聊天里叫助手改的
function editBody(p, key) {
  if (key === "who") return `<h4>名字</h4><input class="pn-name small" id="edit-name" maxlength="12" value="${esc(p.name)}" autocomplete="off"><h4>性别</h4>${picker(GENDERS, p.gender, "set-gender")}<h4>年龄段</h4>${picker(AGES, p.age, "set-age")}<h4>有没有孩子</h4>${picker(KIDS, p.kids, "set-kids")}`;
  if (key === "voice") {
    const rows = (list) => list.map(([k, name]) => stat(k, name, statOf(p, k))).join("");
    return `<div class="pn-voice">${radar(p)}<div class="pn-stats"><h4>怎么说话</h4>${rows(STAT_ROWS.slice(0, 4))}<h4>怎么做事</h4>${rows(STAT_ROWS.slice(4))}</div></div><h4>口头禅</h4>${chips(p.quirks, "quirks")}`;
  }
  if (key === "like") return `<h4>爱看</h4>${pickGrid(LIKE_CHOICES, p.likes, "likes")}<h4>不看</h4>${pickGrid(SKIP_CHOICES, p.skips, "skips", "no")}`;
  if (key === "time") return `<h4>工作日（拖动选在线时段）</h4>${strip(p.work, "", "work")}<h4>周末</h4>${strip(p.rest, "", "rest")}<div class="pn-ticks"><span>0</span><span>6</span><span>12</span><span>18</span><span>24</span></div>`;
  return `<h4>不喜欢的事</h4>${slots(p.noTopics, "noTopics", "no", 5, true)}${pickRow(NO_CHOICES, p.noTopics, "noTopics")}<h4>不喜欢的人</h4>${slots(p.noPeople, "noPeople", "no")}`;
}
// 离突破还要做几件事：按最近做成的事平均给多少修为估（还没做成过就按一件 TASK_GUESS 算）
const TASK_GUESS = 25;
function tasksLeft(p, need) {
  const got = (p.log || []).filter((l) => l.kind === "task" && l.plus > 0).map((l) => l.plus);
  const each = got.length ? got.reduce((a, b) => a + b, 0) / got.length : TASK_GUESS;
  return Math.max(1, Math.ceil(need / each));
}
// 修为条：和顶栏一样按这一境界里走了多少画；涨修为的动画见 gain.js
// 数字也按这一境界算：进了筑基从 0 起，到金丹要 600（和进度条对得上）
const xpTop = (r, xp, coming = 0) => {  // coming：这次要涨、还没结进来的
  if (r.next === null) return "已到最高境界";
  const base = Growth.REALMS[r.i][1];
  return `修为 ${Math.round(xp - base)}${coming >= 0.5 ? ` <em>+${Math.round(coming)}</em>` : ""} / ${(r.next - base)}`;
};
const xpLeft = (p, r, xp) => !r.nextName ? "" : r.next - xp < 1 ? `突破${r.nextName}！` : `再 +${Math.round(r.next - xp)} 突破${r.nextName} · 大约再做 ${tasksLeft(p, r.next - xp)} 件事`;
function xpHtml(p, r) {
  const left = xpLeft(p, r, p.xp);
  return `<div class="pn-xp"><div class="pn-xp-top"><b>${r.label}</b><span>${xpTop(r, p.xp)}</span></div><div class="pn-track"><b style="width:${r.levelPct}%"></b></div>${left ? `<small>${left}</small>` : ""}</div>`;
}
const EDIT_TITLE = { who: "你是谁", voice: "个性", like: "兴趣", time: "作息", line: "边界" };
function renderDaily(p) {
  const r = Growth.realm(p.xp);
  const left = Growth.pendingReviews();
  const today = Growth.todayGain(p);
  const ladder = [...Growth.REALMS.keys()].reverse().map((i) => `<div class="${i < r.i ? "d" : i === r.i ? "n" : ""}"><i></i>${Growth.REALMS[i][0]}</div>`).join("");
  const logs = (p.log || []).slice(0, 3).map((l) => `<div class="pn-log"><span class="${l.kind}">${LOG_KIND[l.kind]}</span><div><b>${esc(l.what)}</b><small>${esc(l.note)}</small></div><em>${l.plus ? `+${l.plus}` : ""}</em></div>`).join("") || `<p class="pn-empty">还没修炼过，让助手做成一件事就有了。</p>`;
  const tile = (key, mark, tone, name, body) => `<button class="pn-tile" type="button" data-command="persona.dialog" data-args='{"dialog":"edit","edit":"${key}"}'><span class="sched-mark ${tone}">${mark}</span><b>${name}</b>${body}</button>`;
  const sub = (t) => `<small>${esc(t)}</small>`;
  const portrait = p.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : esc(p.portrait || "🤖");
  MAIN.innerHTML = `<div class="pn-top"><section class="pn-stage pn-s${r.i}"><b class="pn-rays"></b><i class="pn-stars"></i>
      <div class="pn-ladder" role="button" tabindex="0" data-command="persona.dialog" data-args='{"dialog":"moves"}' title="看招式">${ladder}</div>
      <button class="pn-badge" type="button" data-ui="toggle" data-log aria-expanded="${!!S.logOpen}">${today ? `<b>今天 +${today}</b>` : ""}<span>最近修炼</span>${icon("chevron", S.logOpen ? "pn-badge-arrow open" : "pn-badge-arrow")}</button>
      ${S.logOpen ? `<aside class="pn-side"><h3>最近修炼</h3>${logs}${left ? `<a class="btn pn-go" href="/review">${icon("check")}去审核 ${left} 条</a>` : ""}</aside>` : ""}
      <u></u><u></u><button class="pn-hero" type="button" data-command="persona.dialog" data-args='{"dialog":"portrait"}' title="换形象">${portrait}</button><em class="pn-floor"></em>
      <div class="pn-who"><span class="pn-realm">${r.label}</span><h1><button type="button" data-command="persona.dialog" data-args='{"dialog":"edit","edit":"who"}' title="改名字、性别、年龄、有没有孩子">${esc(p.name)}</button></h1><span class="pn-title">${esc(titleOf(p))}</span><div class="pn-actions"><button type="button" data-command="persona.dialog" data-args='{"dialog":"portrait"}'>换形象</button><button type="button" data-command="persona.share">晒一下</button><button type="button" data-command="persona.retest" data-confirm="${esc(QUIPS.retest.confirm)}">${QUIPS.retest.button}</button></div></div>
      ${xpHtml(p, r)}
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
    if (i > r.i) return `<div class="pn-move lock" data-ui="view" data-play="${i}" role="button" tabindex="0" title="还没解锁，点一下看演示"><em>还差 ${(Growth.REALMS[i][1] - p.xp)} 修为</em>${body}</div>`;
    return `<div class="pn-move ${i === picked ? "now" : ""}" data-ui="pick" data-pick-move="${i}" role="button" tabindex="0" title="点一下看演示"><em>${moveTag(i, using, picked)}</em>${body}</div>`;
  }).join("");
  return `<div class="pn-dialog" data-ui="close" data-close><div class="pn-panel moves"><h2>招式</h2><p>打招呼、按住头像、打开聊天窗，都用现在这一招。点一招看演示，点“好了”才换上。</p><div class="pn-moves">${cells}</div>
    <div class="pn-foot"><span class="grow"></span><button class="btn" type="button" data-ui="close" data-close>取消</button><button class="btn primary" type="button" data-command="persona.move">好了</button></div></div></div>`;
}

function dialogHtml(p, r) {
  if (S.dialog === "memory") return memoryDialog();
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

// ---------- 命令：按钮和助手说的走同一条（docs/commands.md） ----------
Commands.on("persona.dialog", ({ dialog, edit }) => {
  if (S.wiz) throw new Error("先做完人格测试");
  S.movePick = null;
  if (dialog === "edit") {
    S.dialog = "edit"; S.edit = edit || "who"; S.adding = null; S.slotEdit = null; render();
    document.getElementById("edit-name")?.focus();
    return "";
  }
  if (dialog === "memory") { S.memEdit = null; S.memAdding = false; S.memQ = ""; S.memAppQ = ""; }
  S.dialog = dialog;
  S.portraitOpen = dialog === "portrait" ? Growth.load().portrait : null;
  S.portraitTab = "推荐给你";
  render();
  return "";
});
// 换招式：按钮上是招式窗里选中的那一招；助手说的写 move
Commands.on("persona.move", ({ move } = {}) => {
  const i = move ?? S.movePick;
  if (move != null && !(move >= 0 && move <= Growth.realm(Growth.load().xp).i)) throw new Error("那一招还没解锁");
  S.dialog = null;
  S.movePick = null;
  if (i === null || i === undefined) render();
  else update((p) => { p.move = i; });
  return "";
});
// 点别处收起最近修炼
document.addEventListener("click", (e) => {
  if (S.logOpen && !S.dialog && clickedOutside(e, ".pn-side, [data-log]")) { S.logOpen = false; render(); }
});
