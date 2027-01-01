// 人格页：第一次创建角色：一道道题、选形象、做题进度存本机、重测
"use strict";

// 每答一题就更新一次对用户的推测，最后给出鉴定和初始设定
// 选形象时，点卡片上的头像就能传自己的图
const CARD_UPLOAD = `<label class="pn-card-upload" title="本地上传"><span>本地上传</span><input type="file" accept="image/*" class="portrait-file" hidden></label>`;
const STEPS = [
  { kind: "who", group: "你是谁" },
  { kind: "look", group: "长啥样" },
  ...["reply", "msg", "joke", "awkward", "news"].map((id) => ({ kind: "quiz", id, group: "怎么说话" })),
  ...["contact", "heart", "temper", "takeout", "grit", "boss"].map((id) => ({ kind: "quiz", id, group: "怎么做事" })),
  { kind: "likes", group: "爱看啥" },
  { kind: "quiz", id: "sleep", group: "几点睡" },
  { kind: "quiz", id: "wake", group: "几点睡", ages: ["25–34", "35–44", "45 岁以上"] },
  { kind: "limits", group: "雷区" },
];
// 有的题只问某些年龄段的人
const shown = (w, st) => !st.ages || st.ages.includes(w.age);
const hint = (why) => `<p class="pn-why">${icon("spark")}<span>${QUIPS.wizHint}<b>${esc(why)}</b></span></p>`;
const GROUPS = ["你是谁", "长啥样", "怎么说话", "怎么做事", "爱看啥", "几点睡", "雷区"];
function newWiz() { return { step: 0, name: "", gender: "", age: "", portrait: null, portraitSet: false, answers: {}, likes: [], noTopics: [], people: "", paste: null }; }
const wizPortrait = (w) => w.portrait || "🤖";
// 重测时卡片还是当前境界，第一次创建是炼气
const wizRealm = (w) => { const r = Growth.realm(w.xp || 0); return { cls: `pn-l${r.i}`, label: r.label }; };
// 没手动选过时，卡片跟着性别和年龄换成最推荐的形象
function followProfile(w) {
}
function wizCard(w) {
  const answered = Object.keys(w.answers).length;
  const tags = [...w.likes.slice(0, 3)];
  const realm = wizRealm(w);
  return `<div class="pn-wiz-side">${w.quip ? `<div class="pn-quip" role="status">${esc(w.quip)}</div>` : ""}<article class="pn-card ${realm.cls} pn-wiz-card">${Growth.portrait({ portrait: wizPortrait(w) })}${STEPS[w.step]?.kind === "look" && !w.view ? CARD_UPLOAD : ""}<div class="pn-plate"><span class="pn-realm">${realm.label}</span>
    <h1>${esc(w.name || "你的角色")}</h1>${answered ? `<span class="pn-title">疑似：${esc(typeOf(w).name)}</span>` : ""}<div class="pn-tags">${tags.map((t) => `<span>${esc(t)}</span>`).join("")}</div></div></article></div>`;
}
function portraitChooser(p) {
  const tabs = ["推荐给你", ...Object.keys(PORTRAIT_LIB)];
  const tab = S.portraitTab;
  const list = tab === "推荐给你" ? recommended(p.gender, p.type) : PORTRAIT_LIB[tab] || [];
  return `<div class="pn-ptabs">${tabs.map((t) => `<button class="${t === tab ? "on" : ""}" type="button" data-ui="nav" data-ptab="${t}">${t}</button>`).join("")}</div>
    <div class="pn-picks">${list.map((e) => `<button class="pn-pick ${p.portrait === e ? "on" : ""}" type="button" data-ui="pick" data-portrait="${e}"><span>${e}</span></button>`).join("")}</div>`;
}
function picker(list, cur, attr) {
  return `<div class="pn-picker">${list.map((t) => `<button class="${t === cur ? "on" : ""}" type="button" ${attr.startsWith("set-") ? `data-command="persona.who" data-args='{"field":"${attr.slice(4)}","value":"${t}"}'` : `data-ui="pick"`} data-${attr}="${t}">${t}</button>`).join("")}</div>`;
}
function likeOrder(w) {
  const first = [...(LIKES_FIRST[w.gender] || []), ...(LIKES_FIRST[w.age] || [])];
  return [...new Set([...first, ...LIKE_CHOICES, ...w.likes])];
}
// 列表里没有的，自定义一个
function addSlot(w, key) {
  return w.adding === key
    ? `<div class="pn-slot blank"><input id="wiz-add" data-key="${key}" maxlength="8" placeholder="写一个" autocomplete="off"></div>`
    : `<button class="pn-slot blank" type="button" data-ui="input" data-wiz-add="${key}"><span>＋</span><small>自定义</small></button>`;
}
function wizQuestion(w) {
  const step = STEPS[w.step];
  if (step.kind === "who") return `<h1>嗨，我是你的新助手</h1><div class="pn-wiz-note">${icon("spark")}<div><b>${esc(QUIPS.wizNote[0])}</b><span>${esc(QUIPS.wizNote[1])}</span></div></div><input class="pn-name" id="wiz-name" maxlength="12" placeholder="给我起个名字，比如：小张" value="${esc(w.name)}" autocomplete="off">
    <h4 class="pn-q-label">你的性别</h4>${picker(GENDERS, w.gender, "wiz-gender")}
    <h4 class="pn-q-label">你的年龄段</h4>${picker(AGES, w.age, "wiz-age")}`;
  if (step.kind === "look") return `<h1>给${esc(w.name.trim() || "我")}挑个形象</h1>${portraitChooser({ type: Object.keys(w.answers || {}).length ? typeOf(w).code : undefined, portrait: wizPortrait(w), gender: w.gender, age: w.age })}
    ${wizPortrait(w).startsWith("data:") ? `<button class="btn pn-upload" type="button" data-ui="pick" data-portrait-undo>取消上传</button>` : ""}`;
  if (step.kind === "likes") return `<h1>你平时爱看什么？</h1>${hint(QUIPS.likesWhy)}<div class="pn-slots wide">${likeOrder(w).map((t) => `<button class="pn-slot ${w.likes.includes(t) ? "picked" : ""}" type="button" data-ui="pick" data-wiz-like="${esc(t)}"><span>${iconOf(t)}</span><small>${esc(t)}</small></button>`).join("")}${addSlot(w, "likes")}</div>`;
  if (step.kind === "limits") return `<h1>你的雷区是什么？</h1>${hint(QUIPS.limitsWhy)}<h4 class="pn-q-label">不喜欢的事</h4><div class="pn-slots wide">${[...new Set([...NO_CHOICES, ...w.noTopics])].map((t) => `<button class="pn-slot no ${w.noTopics.includes(t) ? "picked" : ""}" type="button" data-ui="pick" data-wiz-no="${esc(t)}"><span>${iconOf(t)}</span><small>${esc(t)}</small></button>`).join("")}${addSlot(w, "noTopics")}</div>
    <input class="pn-name small" id="wiz-people" maxlength="40" placeholder="不喜欢的人，比如：李四（可以不填）" value="${esc(w.people)}" autocomplete="off">`;
  const q = questionOf(w, step.id);
  return `<h1>${esc(q.q)}</h1>${hint(q.why)}<div class="pn-choices">${q.options.map((o, i) => `<button class="pn-choice ${w.answers[step.id] === i ? "on" : ""}" type="button" data-ui="pick" data-wiz-answer="${i}"><b>${esc(o.tag)}</b><p>${esc(o.text)}</p></button>`).join("")}</div>`;
}
// 下一步 / 上一步。贴过自己说的话：「怎么说话」那几题已经看出来了，跳过
function stepFrom(w, dir) {
  let i = w.step + dir;
  while (STEPS[i] && ((w.pasted && STEPS[i].group === "怎么说话") || !shown(w, STEPS[i]))) i += dir;
  return Math.max(0, Math.min(STEPS.length - 1, i));
}
function wizOk(w) {
  const step = STEPS[w.step];
  return step.kind === "who" ? !!w.name.trim() : step.kind === "quiz" ? w.answers[step.id] !== undefined : step.kind === "likes" ? w.likes.length > 0 : true;
}
// 做题进度存本机，刷新或软件更新后接着做；确认、取消或重新开始时清掉
const DRAFT_KEY = "cw.persona.draft";
// 记住停在哪道题（不是第几步），以后加题、挪题，恢复时也落在同一道题上
const stepKey = (st) => st?.id || st?.kind;
function saveDraft() {
  try { localStorage.setItem(DRAFT_KEY, JSON.stringify({ ...S.wiz, reading: undefined, at: stepKey(STEPS[S.wiz.step]) })); } catch (e) { /* 存不下就算了，不影响做题 */ }
}
function loadDraft(retest) {
  try {
    const d = JSON.parse(localStorage.getItem(DRAFT_KEY));
    if (!d || !!d.retest !== !!retest || d.view === "card") return null;
    const at = STEPS.findIndex((st) => stepKey(st) === d.at);
    if (at >= 0) d.step = at;
    else {
      // 以前存的草稿只记了步数：后来加的题没答、又已经走过它的位置，就回到第一道这样的题
      const miss = STEPS.findIndex((st, i) => i <= (d.step || 0) && st.kind === "quiz" && shown(d, st) && d.answers?.[st.id] === undefined);
      if (miss >= 0) { d.step = miss; d.view = null; }
    }
    d.step = Math.max(0, Math.min(STEPS.length - 1, d.step || 0));
    return { ...d, adding: null };
  } catch (e) { return null; }
}
const clearDraft = () => localStorage.removeItem(DRAFT_KEY);
function renderWizard() {
  const w = S.wiz;
  document.body.classList.add("pn-setting-up");
  if (w.view !== "card") saveDraft();
  if (w.view === "profile") return renderProfile(w);
  if (w.view === "card") return renderReveal();
  if (w.paste !== null && !w.pasted) {
    const a = analyze(w.paste);
    MAIN.innerHTML = `<div class="pn-wiz">${wizCard({ ...w, name: w.name || "小张" })}<section class="pn-q"><h1>贴几句你平时说过的话</h1>
      <textarea class="pn-paste" id="wiz-paste" rows="5" placeholder="一行一句，比如：&#10;风景不错，哈哈哈&#10;回，周六到">${esc(w.paste)}</textarea>
      <div class="pn-found"><span>看出来了</span>${a.found.map((t) => `<b>${esc(t)}</b>`).join("") || "<em>贴几句就有</em>"}</div>
      <p class="pn-paste-tip">会发给你接的模型看一遍，只用来认出你的个性</p>
      <div class="pn-foot"><button class="btn ghost" type="button" data-ui="nav" data-wiz-steps>一步步来</button><span class="grow"></span><button class="btn primary" type="button" data-ui="nav" data-wiz-done ${a.lines ? "" : "disabled"}>就是它</button></div></section></div>`;
    document.getElementById("wiz-paste").focus();
    return;
  }
  const at = GROUPS.indexOf(STEPS[w.step].group);
  const last = w.step === STEPS.length - 1, mine = STEPS.filter((st) => shown(w, st));
  MAIN.innerHTML = `<div class="pn-wiz">${wizCard(w)}<section class="pn-q"><div class="pn-steps"><div class="pn-dots">${GROUPS.map((n, i) => `<span class="${i < at ? "done" : i === at ? "now" : ""}"><i></i>${n}</span>`).join("")}</div><small>第 ${mine.indexOf(STEPS[w.step]) + 1} / ${mine.length} 题</small></div>
    ${wizQuestion(w)}
    <div class="pn-foot">${w.step ? `<button class="btn ghost" type="button" data-ui="nav" data-wiz-back>上一步</button>` : w.retest ? `<button class="btn ghost" type="button" data-ui="close" data-wiz-cancel>${QUIPS.retest.cancel}</button>` : `<a class="btn ghost" href="/apps" data-wiz-skip>以后再说</a>`}<span class="grow"></span>
      ${w.step ? "" : `<button class="pn-link" type="button" data-ui="nav" data-wiz-paste>${icon("spark")}贴几句你说过的话，直接填好</button>`}
      <button class="btn primary" type="button" data-ui="nav" data-wiz-next ${wizOk(w) ? "" : "disabled"}>${last ? "出鉴定报告" : "下一步"}</button></div></section></div>`;
  document.getElementById("wiz-name")?.focus();
  document.getElementById("wiz-add")?.focus();
}
// 贴完点「就是它」：模型看一遍，再出结果。等的时候点了「一步步来」、退出去了，看完的就不要了
async function finishPaste(w) {
  if (w.reading) return;
  w.reading = true;
  const box = document.getElementById("wiz-paste"), go = document.querySelector("[data-wiz-done]");
  box.readOnly = true;
  go.disabled = true;
  go.textContent = "正在看你说的话…";
  const read = await readWords(w);
  delete w.reading;
  if (S.wiz !== w || w.paste === null || w.pasted) return;
  w.pasted = true;
  fillFromWords(w, read);
  w.view = "profile";
  w.report = null;
  w.quip = "";
  renderWizard();
}
// 重测：之前的设定全部清空，从头选；境界和修炼进度不丢。确认之前点取消，什么都不变
function startRetest() {
  S.wiz = { ...newWiz(), retest: true, xp: Growth.load().xp };
  S.adding = null;
  S.portraitTab = "推荐给你";
  renderWizard();
}
function finishRetest(w) {
  const old = Growth.load();
  const now = characterOf(w);
  return Growth.save({ ...now, kids: (w.auto && now.kids === "没有" && old.kids) || now.kids || old.kids, xp: old.xp, move: old.move, tasks: old.tasks, learned: old.learned, edits: old.edits, day: old.day, today: old.today });
}
function wizClick(t) {
  const w = S.wiz, d = t.dataset;
  const step = STEPS[w.step];
  if (d.wizGender) { w.gender = d.wizGender; followProfile(w); w.quip = react(w, QUIPS.gender[d.wizGender], d.wizGender); }
  else if (d.wizAge) { w.age = d.wizAge; followProfile(w); w.quip = react(w, QUIPS.age[d.wizAge], d.wizAge); }
  else if (d.wizAnswer) {
    w.answers = { ...w.answers, [step.id]: +d.wizAnswer };
    w.quip = react(w, questionOf(w, step.id).options[+d.wizAnswer].quip, step.id);
  } else if (d.wizLike) {
    const on = !w.likes.includes(d.wizLike);
    w.likes = on ? [...w.likes, d.wizLike] : w.likes.filter((x) => x !== d.wizLike);
    w.quip = !on ? "" : react(w, w.likes.length > 5 ? QUIPS.likeTooMany : (w.age === "18 岁以下" && QUIPS.likeMinor[d.wizLike]) || QUIPS.like[d.wizLike] || QUIPS.customLike, d.wizLike);
  } else if (d.wizNo) {
    const on = !w.noTopics.includes(d.wizNo);
    w.noTopics = on ? [...w.noTopics, d.wizNo] : w.noTopics.filter((x) => x !== d.wizNo);
    w.quip = on ? react(w, QUIPS.limit[d.wizNo] || QUIPS.customLimit, d.wizNo) : "";
  } else if (d.wizAdd) { w.adding = d.wizAdd; }
  else if ("wizBack" in d) { w.step = stepFrom(w, -1); w.quip = ""; }
  else if ("wizPaste" in d) { w.pasted = false; w.paste ??= ""; w.quip = ""; }  // 贴过一次又退回来的：上次贴的还在，接着改
  else if ("wizSteps" in d) { w.paste = null; w.pasted = false; }
  else if ("wizDone" in d) { finishPaste(w); return; }  // 直接出结果，没答的题替他填好
  else if ("wizNext" in d) { if (w.step === STEPS.length - 1) w.view = "profile"; else w.step = stepFrom(w, 1); w.quip = ""; S.portraitTab = "推荐给你"; }
  else if ("wizEdit" in d) { w.view = null; w.step = 0; w.quip = ""; w.report = null; }
  else if ("wizYes" in d) {
    if (!(w.retest ? finishRetest(w) : Growth.save(characterOf(w)))) return;
    w.view = "card"; clearDraft(); Growth.sound("born");
  }
  else if ("wizCancel" in d) { clearDraft(); location.href = "/persona"; return; }
  else if ("wizStart" in d) {
    location.replace("/persona");
    return;
  } else return;
  renderWizard();
}
Commands.on("persona.retest", (args, el) => {
  clearDraft();
  const go = () => { location.href = "/init?reset=1"; };
  if (el) go(); else Commands.after = go;  // 助手叫的：先回执再跳
  return "去重新测了";
});

// 输入时不能重画输入框，否则拼音会被打断、打不了中文。只更新下面的结果
function refreshPaste() {
  const a = analyze(S.wiz.paste);
  document.querySelector(".pn-found").innerHTML = `<span>看出来了</span>${a.found.map((t) => `<b>${esc(t)}</b>`).join("") || "<em>贴几句就有</em>"}`;
  document.querySelector("[data-wiz-done]").disabled = !a.lines;
}
MAIN.addEventListener("compositionend", (e) => {
  if (e.target.id !== "wiz-paste") return;
  S.wiz.paste = e.target.value;
  saveDraft();
  refreshPaste();
});
function commitWizAdd(input) {
  const w = S.wiz, key = input.dataset.key, v = input.value.trim();
  w.adding = null;
  if (v && !w[key].includes(v)) {
    w[key] = [...w[key], v];
    w.quip = react(w, key === "likes" ? QUIPS.customLike : QUIPS.customLimit, v);
  }
  renderWizard();
}
// 新手测试这一步没有「取消」：传过图就多一个「取消上传」，回到传图之前选的形象
function undoUpload() {
  S.wiz.portrait = S.wiz.portraitBefore || null;
  S.wiz.portraitBefore = null;
  S.wiz.quip = "";
  renderWizard();
}
