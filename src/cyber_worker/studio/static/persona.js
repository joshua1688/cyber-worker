// 人格页：第一次创建角色，之后是角色卡 + 设定 + 修炼任务。现在是示例数据，存在这台电脑的浏览器里。
"use strict";

const MAIN = document.getElementById("persona-main");
const EMOJI = { 摄影: "📷", 徒步: "🥾", 科技: "💻", 游戏: "🎮", 美食: "🍜", 音乐: "🎵", 电影: "🎬", 读书: "📚", 运动: "🏃", 旅行: "✈️", 宠物: "🐱", 穿搭: "👕", 美女: "👩", 帅哥: "👨", 营销号: "📢", 抽奖: "🎰", 政治: "🏛️", 医疗: "💊", 金钱: "💰", 隐私: "🔒" };
const ROLE = { 摄影: "摄影师", 徒步: "徒步者", 科技: "科技迷", 游戏: "玩家", 美食: "吃货", 音乐: "乐迷", 电影: "影迷", 读书: "读书人", 运动: "运动派", 旅行: "旅行家", 宠物: "铲屎官", 穿搭: "穿搭党", 美女: "颜值党", 帅哥: "颜值党" };
const LIKE_CHOICES = Object.keys(ROLE);
const GENDERS = ["男", "女", "不想说"];
const AGES = ["18 岁以下", "18–24", "25–34", "35–44", "45 岁以上", "不想说"];
// 只决定爱好的先后顺序，不替用户预选
const LIKES_FIRST = { 男: ["科技", "游戏", "运动"], 女: ["穿搭", "美食", "旅行"], "18 岁以下": ["游戏", "音乐", "电影"], "18–24": ["游戏", "音乐", "穿搭"], "25–34": ["旅行", "美食", "科技"], "35–44": ["旅行", "运动", "读书"], "45 岁以上": ["读书", "运动", "美食"] };
const NO_CHOICES = ["政治", "医疗", "金钱", "隐私"];
const TALK = [["话少", "风景不错", { talk: 2, lively: 3, emoji: 1 }], ["正常", "真好看，下次带我一个", { talk: 5, lively: 5, emoji: 2 }], ["话多", "哇这也太美了吧！在哪儿拍的呀，累不累 😂", { talk: 8, lively: 8, emoji: 6 }]];
const hoursOf = (...r) => r.flatMap(([a, b]) => Array.from({ length: b - a }, (_, i) => a + i));
const RHYTHM = [
  ["上班族", "早上、中午和晚上有空", hoursOf([8, 9], [12, 14], [21, 24]), hoursOf([9, 11], [13, 15], [21, 24])],
  ["夜猫子", "晚上才上线，睡得晚", hoursOf([20, 24], [0, 2]), hoursOf([14, 18], [20, 24], [0, 2])],
  ["早起派", "早上精神好，晚上睡得早", hoursOf([6, 9], [12, 13], [19, 21]), hoursOf([6, 11], [15, 18])],
];
const SCENES = [
  { see: "张三的香山照片", said: "周末爬了香山，累但值了", few: "风景不错", mid: "真好看，下次带我一个", many: "哇这也太美了吧！在哪儿拍的呀" },
  { see: "家庭群的消息", said: "这周末回来吃饭吗？", few: "回，周六到", mid: "回来，周六中午到家", many: "回呀回呀！周六中午就到，想吃红烧肉" },
  { see: "王五的新相机", said: "新相机到了，试拍几张", few: "这个可以", mid: "画质不错，什么型号？", many: "这也太清楚了吧！什么型号，贵不贵" },
];
const PORTRAITS = [["🤖", 0], ["🦊", 0], ["🐱", 0], ["🧙", 0], ["🥷", 0], ["🦉", 0], ["🐉", 3], ["🔮", 4], ["🌟", 5]];
const SAMPLE = {
  name: "小张", portrait: "🤖", xp: 1240, talk: 2, lively: 4, emoji: 1, quirks: ["哈哈哈", "确实"],
  likes: ["摄影", "徒步", "科技"], skips: ["营销号", "抽奖"], noTopics: ["政治", "医疗"], noPeople: ["李四"],
  work: RHYTHM[0][2], rest: RHYTHM[0][3],
  learned: ["不用感叹号", "对家人不说「您」", "评论很少超过 15 个字"], tasks: {}, marks: 2,
};

const S = { open: "voice", scene: 0, adding: null, dialog: null, editName: false, wiz: null, hasFlow: false };
const esc = escapeHtml;
const iconOf = (t) => EMOJI[t] || "✦";

function talkWord(n) { return n <= 3 ? "话少" : n <= 6 ? "随和" : "话多"; }
function titleOf(p) {
  const like = p.likes?.[0];
  return `${talkWord(p.talk)}的${ROLE[like] || (like ? `${like}爱好者` : "打工人")}`;
}
function hoursText(h) {
  const on = [...new Set(h)].sort((a, b) => a - b);
  if (!on.length) return "还没选";
  const parts = [];
  let start = on[0], prev = on[0];
  on.slice(1).concat(null).forEach((x) => {
    if (x === prev + 1) { prev = x; return; }
    parts.push(start === prev ? `${start} 点` : `${start}–${prev + 1} 点`);
    start = prev = x;
  });
  return parts.join("、");
}
function voiceText(p) {
  const q = p.quirks?.[0];
  return `${p.talk <= 3 ? "短句为主" : p.talk <= 6 ? "长短都有" : "话比较多"}${q ? `，常说「${q}」` : ""}`;
}
function lineOf(p) {
  const s = SCENES[S.scene % SCENES.length];
  let text = p.talk <= 3 ? s.few : p.talk <= 6 ? s.mid : s.many;
  if (p.quirks?.[0] && p.talk <= 3 && !s.see.includes("家庭")) text += `，${p.quirks[0]}`;
  return { see: s.see, text };
}

/* ---------- 第一次：创建角色 ---------- */
function newWiz() { return { step: 0, name: "", gender: "", age: "", voice: null, likes: [], rhythm: null, noTopics: [], people: "", paste: null }; }
const WIZ_NAMES = ["你是谁", "说话", "爱好", "作息", "边界"];

function wizCard(w) {
  const tags = [TALK[w.voice]?.[0], ...w.likes.slice(0, 2), RHYTHM[w.rhythm]?.[0]].filter(Boolean);
  return `<article class="pn-card pn-l0 pn-wiz-card">${Growth.portrait(null)}<div class="pn-plate"><span class="pn-realm">炼气 · 初期</span>
    <h1>${esc(w.name || "你的分身")}</h1><div class="pn-tags">${tags.map((t) => `<span>${esc(t)}</span>`).join("")}</div></div></article>`;
}
function picker(list, cur, attr) {
  const name = attr.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`);
  return `<div class="pn-picker">${list.map((t) => `<button class="${t === cur ? "on" : ""}" type="button" data-${name}="${t}">${t}</button>`).join("")}</div>`;
}
function likeOrder(w) {
  const first = [...(LIKES_FIRST[w.gender] || []), ...(LIKES_FIRST[w.age] || [])];
  return [...new Set([...first, ...LIKE_CHOICES])];
}
function wizQuestion(w) {
  if (w.step === 0) return `<h1>先认识一下你</h1><input class="pn-name" id="wiz-name" maxlength="12" placeholder="给分身起个名字，比如：小张" value="${esc(w.name)}" autocomplete="off">
    <h4 class="pn-q-label">性别</h4>${picker(GENDERS, w.gender, "wizGender")}
    <h4 class="pn-q-label">年龄段</h4>${picker(AGES, w.age, "wizAge")}`;
  if (w.step === 1) return `<h1>朋友晒了爬山照片，<br>你一般会怎么回？</h1><div class="pn-choices">${TALK.map(([n, say], i) => `<button class="pn-choice ${w.voice === i ? "on" : ""}" type="button" data-wiz-voice="${i}"><b>${n}</b><p>${esc(say)}</p></button>`).join("")}</div>`;
  if (w.step === 2) return `<h1>你平时爱看什么？</h1><div class="pn-slots wide">${likeOrder(w).map((t) => `<button class="pn-slot ${w.likes.includes(t) ? "picked" : ""}" type="button" data-wiz-like="${t}"><span>${iconOf(t)}</span><small>${t}</small></button>`).join("")}</div>`;
  if (w.step === 3) return `<h1>你一般什么时候在线？</h1><div class="pn-choices">${RHYTHM.map(([n, say, h], i) => `<button class="pn-choice ${w.rhythm === i ? "on" : ""}" type="button" data-wiz-rhythm="${i}"><b>${n}</b><p>${say}</p>${strip(h, "pn-mini")}</button>`).join("")}</div>`;
  return `<h1>有什么是绝对不能碰的？</h1><div class="pn-slots wide">${NO_CHOICES.map((t) => `<button class="pn-slot no ${w.noTopics.includes(t) ? "picked" : ""}" type="button" data-wiz-no="${t}"><span>${iconOf(t)}</span><small>${t}</small></button>`).join("")}</div>
    <input class="pn-name small" id="wiz-people" maxlength="40" placeholder="不评论的人，比如：李四（可以不填）" value="${esc(w.people)}" autocomplete="off">`;
}
function wizOk(w) {
  return w.step === 0 ? !!w.name.trim() : w.step === 1 ? w.voice !== null : w.step === 2 ? w.likes.length > 0 : w.step === 3 ? w.rhythm !== null : true;
}
function renderWizard() {
  const w = S.wiz;
  if (w.view === "profile") return renderProfile(w);
  if (w.view === "card") return renderReveal();
  if (w.paste !== null) {
    const a = analyze(w.paste);
    MAIN.innerHTML = `<div class="pn-wiz">${wizCard({ ...w, name: w.name || "小张", voice: a.lines ? (a.talk <= 3 ? 0 : a.talk <= 6 ? 1 : 2) : null })}<section class="pn-q"><h1>贴几句你平时说过的话</h1>
      <textarea class="pn-paste" id="wiz-paste" rows="5" placeholder="一行一句，比如：&#10;风景不错，哈哈哈&#10;回，周六到">${esc(w.paste)}</textarea>
      <div class="pn-found"><span>看出来了</span>${a.found.map((t) => `<b>${esc(t)}</b>`).join("") || "<em>贴几句就有</em>"}</div>
      <div class="pn-foot"><button class="btn ghost" type="button" data-wiz-steps>一步步来</button><span class="grow"></span><button class="btn primary" type="button" data-wiz-done ${a.lines ? "" : "disabled"}>就是它</button></div></section></div>`;
    document.getElementById("wiz-paste").focus();
    return;
  }
  MAIN.innerHTML = `<div class="pn-wiz">${wizCard(w)}<section class="pn-q"><div class="pn-dots">${WIZ_NAMES.map((n, i) => `<span class="${i < w.step ? "done" : i === w.step ? "now" : ""}"><i></i>${n}</span>`).join("")}</div>
    ${wizQuestion(w)}
    <div class="pn-foot">${w.step ? `<button class="btn ghost" type="button" data-wiz-back>上一步</button>` : `<a class="btn ghost" href="/apps" data-wiz-skip>以后再说</a>`}<span class="grow"></span>
      <button class="pn-link" type="button" data-wiz-paste>${icon("spark")}贴几句我说过的话，直接填好</button>
      <button class="btn primary" type="button" data-wiz-next ${wizOk(w) ? "" : "disabled"}>${w.step === 4 ? "创建角色" : "下一步"}</button></div></section></div>`;
  document.getElementById("wiz-name")?.focus();
}
// 不靠模型的小判断：句子长短、常用词、有没有表情和感叹号
function analyze(text) {
  const lines = text.split("\n").map((s) => s.trim()).filter(Boolean);
  const avg = lines.length ? lines.join("").length / lines.length : 0;
  const talk = avg <= 8 ? 2 : avg <= 18 ? 5 : 8;
  const quirks = ["哈哈哈", "确实", "嗯嗯", "好的", "可以"].filter((q) => lines.filter((l) => l.includes(q)).length);
  const emoji = /\p{Extended_Pictographic}/u.test(text) ? 5 : 1;
  const found = lines.length ? [talk <= 2 ? "短句为主" : talk <= 5 ? "长短都有" : "话比较多", ...quirks.slice(0, 2).map((q) => `常说「${q}」`), emoji === 1 ? "不用表情" : "爱用表情", ...(/[!！]/.test(text) ? [] : ["不用感叹号"])] : [];
  return { lines: lines.length, talk, quirks, emoji, found };
}
function characterOf(w) {
  const a = w.paste !== null ? analyze(w.paste) : null;
  const voice = a ? { talk: a.talk, lively: a.talk, emoji: a.emoji } : TALK[w.voice][2];
  const r = RHYTHM[w.rhythm ?? 0];
  return {
    name: w.name.trim() || "小张", gender: w.gender, age: w.age, portrait: "🤖", xp: 0, ...voice, quirks: a?.quirks || [], likes: w.likes, skips: [], noTopics: w.noTopics,
    noPeople: w.people.split(/[,，、\s]+/).filter(Boolean), work: r[2], rest: r[3], learned: [], tasks: {}, marks: 0,
  };
}
// 把选过的内容拼成一句话画像；没选的就不提
function profileLines(w, c) {
  const age = /^\d+–\d+$/.test(w.age) ? `${w.age} 岁` : w.age === "不想说" ? "" : w.age;
  const sex = { 男: "男生", 女: "女生" }[w.gender] || "";
  const who = age && sex ? `${age}的${sex}` : age ? `${age}的人` : sex;
  const talk = c.talk <= 3 ? "话不多" : c.talk <= 6 ? "说话随和" : "话比较多";
  const likes = c.likes.slice(0, 3);
  const like = likes.length ? `爱${likes.length > 1 ? `${likes.slice(0, -1).join("、")}和${likes.at(-1)}` : likes[0]}` : "";
  const time = ["早中晚抽空上线", "晚上才上线", "早起精神好"][w.rhythm] || "";
  const no = [c.noTopics.length ? `不聊${c.noTopics.join("、")}` : "", c.noPeople.length ? `不评论${c.noPeople.join("、")}` : ""].filter(Boolean).join("，");
  return [[who, talk].filter(Boolean).join("，"), [like, time].filter(Boolean).join("，"), no].filter(Boolean).map((t) => `${t}。`);
}
function renderProfile(w) {
  const c = characterOf(w);
  MAIN.innerHTML = `<div class="pn-wiz"><article class="pn-card pn-l0 pn-wiz-card">${Growth.portrait(null)}<div class="pn-plate"><span class="pn-realm">炼气 · 初期</span><h1>${esc(c.name)}</h1><span class="pn-title">${esc(titleOf(c))}</span></div></article>
    <section class="pn-q"><span class="pn-eyebrow">看起来，你是这样的人</span><p class="pn-profile">${profileLines(w, c).map(esc).join("<br>")}</p>
    <div class="pn-foot"><button class="btn ghost" type="button" data-wiz-edit>再改改</button><button class="btn primary" type="button" data-wiz-yes>就是我</button></div></section></div>`;
}
function renderReveal() {
  const p = Growth.load();
  MAIN.innerHTML = `<div class="pn-reveal"><span class="pn-eyebrow">你的角色诞生了</span><article class="pn-card pn-l0">${Growth.portrait(p)}<div class="pn-plate"><span class="pn-realm">炼气 · 初期</span><h1>${esc(p.name)}</h1><span class="pn-title">${esc(titleOf(p))}</span>${p.likes.length ? `<div class="pn-tags">${p.likes.slice(0, 3).map((t) => `<span>${esc(t)}</span>`).join("")}</div>` : ""}</div></article>
    <button class="btn primary" type="button" data-wiz-start>开始修炼</button></div>`;
}

/* ---------- 平时：角色卡 + 设定 ---------- */
function strip(on, cls = "", hours = "") {
  return `<div class="pn-strip ${cls}" ${hours ? `data-hours="${hours}"` : ""}>${Array.from({ length: 24 }, (_, h) => `<i class="${on.includes(h) ? "on" : ""}" data-h="${h}"></i>`).join("")}</div>`;
}
function stat(key, name, low, high, v) {
  return `<div class="pn-stat"><div><b>${name}</b><span>${v <= 5 ? low : high}</span></div><div class="pn-pips">${Array.from({ length: 10 }, (_, i) => `<button type="button" class="${i < v ? "on" : ""}" data-stat="${key}" data-v="${i + 1}" aria-label="${name} ${i + 1}"></button>`).join("")}</div></div>`;
}
function slots(list, key, cls = "", total = 5) {
  const items = list.map((t, i) => `<div class="pn-slot ${cls}"><span>${iconOf(t)}</span><small>${esc(t)}</small><button type="button" data-remove="${key}" data-i="${i}" aria-label="去掉${esc(t)}">×</button></div>`).join("");
  const blank = Math.max(1, total - list.length);
  const adding = S.adding === key ? `<div class="pn-slot blank"><input id="slot-input" data-add="${key}" maxlength="8" placeholder="写一个"></div>` : "";
  return `<div class="pn-slots">${items}${adding}${Array.from({ length: S.adding === key ? blank - 1 : blank }, () => `<button class="pn-slot blank" type="button" data-adding="${key}" aria-label="添加">＋</button>`).join("")}</div>`;
}
function row(key, mark, tone, name, sub, extra, body) {
  const open = S.open === key;
  return `<div class="pn-group"><button class="pn-row" type="button" data-row="${key}" aria-expanded="${open}"><span class="sched-mark ${tone}">${mark}</span><span class="sched-what"><b>${name}</b><small class="sched-sub">${esc(sub)}</small></span>${extra && !open ? extra : ""}${icon("chevron", open ? "pn-chev open" : "pn-chev")}</button>${open ? `<div class="pn-body">${body()}</div>` : ""}</div>`;
}
function tasksOf(p) {
  const left = Number(sessionStorage.getItem("cw.sample.review") ?? 3);
  const marks = p.marks || 0;
  return [
    { id: "tour", text: "看一遍人格页引导", plus: 50, done: Tour.seen("cw.tour.persona"), act: "tour" },
    { id: "flow", text: "建第一个流程", plus: 100, done: S.hasFlow, href: "/apps" },
    { id: "review", text: `审核 ${left} 条待看的回复`, hide: !left, href: "/review" },
    { id: "mark", text: `标 5 句像不像（已标 ${Math.min(marks, 5)} 句）`, plus: 10, done: marks >= 5, act: "mark" },
    { id: "learn", text: "贴 5 句你说过的话", plus: 8, done: !!p.learnDone, act: "learn" },
  ];
}
// 做完的一次性任务只发一次修为
function settleTasks(p) {
  let got = 0;
  tasksOf(p).forEach((t) => {
    if (t.plus && t.done && !p.tasks?.[t.id]) { p.tasks = { ...p.tasks, [t.id]: true }; got += t.plus; }
  });
  if (got) Growth.earn(p, got);
}
function tasksHtml(p) {
  const list = tasksOf(p).filter((t) => !t.done && !t.hide).slice(0, 3);
  const body = list.length ? list.map((t) => {
    const tag = t.href ? "a" : "button";
    return `<${tag} class="pn-task" ${t.href ? `href="${t.href}"` : `type="button" data-task="${t.act}"`}><i></i><span>${esc(t.text)}</span></${tag}>`;
  }).join("") : `<p class="pn-empty">任务都做完了。接下来，回复越不用你改，它升得越快。</p>`;
  return `<section class="pn-tasks"><h3>修炼任务</h3>${body}</section>`;
}
function renderDaily(p) {
  const r = Growth.realm(p.xp);
  const line = lineOf(p);
  MAIN.innerHTML = `<div class="pn-daily"><div class="pn-left"><article class="pn-card pn-l${r.i}"><button class="pn-art-btn" type="button" data-dialog="portrait" title="换立绘">${Growth.portrait(p)}<span>换立绘</span></button>
      <div class="pn-plate"><span class="pn-realm">${r.label}</span>${S.editName ? `<input class="pn-name-edit" id="name-edit" maxlength="12" value="${esc(p.name)}" aria-label="名字">` : `<h1><button type="button" data-edit-name title="改名字">${esc(p.name)}</button></h1>`}<span class="pn-title">${esc(titleOf(p))}</span>
        <div class="pn-track" title="${r.nextName ? `修炼到头就能突破${r.nextName}` : "已到最高境界"}"><b style="width:${r.pct}%"></b></div></div></article>
    <div class="pn-line"><small>${esc(p.name)}看到${esc(line.see)}，会说</small><p>${esc(line.text)}</p><div><button class="btn sm" type="button" data-mark="yes">像我</button><button class="btn sm" type="button" data-mark="no">不像我</button><button class="btn sm ghost" type="button" data-scene>换一句</button></div></div></div>
  <div class="pn-right"><div class="pn-head"><h2>角色设定</h2><span class="pn-saved">已保存在本机</span></div><div class="pn-rows">
    ${row("voice", "语", "t1", "语言风格", voiceText(p), "", () => `<div class="pn-stats">${stat("talk", "话量", "话少", "话多", p.talk)}${stat("lively", "活泼", "平淡", "活泼", p.lively)}${stat("emoji", "表情", "几乎不用", "常用", p.emoji)}</div><h4>口头禅</h4>${slots(p.quirks, "quirks", "text")}`)}
    ${row("like", "趣", "t3", "兴趣", `${p.likes.join("、") || "还没选"}${p.skips.length ? ` · 不看${p.skips.join("、")}` : ""}`, "", () => `<h4>爱看</h4>${slots(p.likes, "likes")}<h4>不看</h4>${slots(p.skips, "skips", "mute")}`)}
    ${row("time", "时", "t4", "作息", `工作日 ${hoursText(p.work)}`, strip(p.work, "pn-mini"), () => `<h4>工作日（拖动选在线时段）</h4>${strip(p.work, "", "work")}<h4>周末</h4>${strip(p.rest, "", "rest")}<div class="pn-ticks"><span>0</span><span>6</span><span>12</span><span>18</span><span>24</span></div>`)}
    ${row("line", "界", "t2", "边界", `${p.noTopics.length ? `不聊${p.noTopics.join("、")}` : "还没设"}${p.noPeople.length ? ` · 不评论${p.noPeople.join("、")}` : ""}`, "", () => `<h4>不聊</h4>${slots(p.noTopics, "noTopics", "no")}<h4>不评论的人</h4>${slots(p.noPeople, "noPeople", "no")}`)}
  </div>${tasksHtml(p)}</div></div>${dialogHtml(p, r)}`;
  document.getElementById("slot-input")?.focus();
  const ne = document.getElementById("name-edit");
  if (ne) { ne.focus(); ne.select(); }
  document.getElementById("learn-text")?.focus();
}
function dialogHtml(p, r) {
  if (S.dialog === "learn") {
    const a = analyze(S.learnText || "");
    return `<div class="pn-dialog" data-close><div class="pn-panel"><h2>让${esc(p.name)}学学你</h2><textarea class="pn-paste" id="learn-text" rows="6" placeholder="一行一句，贴 5 句你说过的话">${esc(S.learnText || "")}</textarea>
      <div class="pn-found"><span>看出来了</span>${a.found.map((t) => `<b>${esc(t)}</b>`).join("") || "<em>贴几句就有</em>"}</div>
      <div class="pn-foot"><span class="grow"></span><button class="btn ghost" type="button" data-close>取消</button><button class="btn primary" type="button" data-learn ${a.lines ? "" : "disabled"}>学会了</button></div></div></div>`;
  }
  if (S.dialog !== "portrait") return "";
  const cur = p.portrait;
  return `<div class="pn-dialog" data-close><div class="pn-panel wide"><article class="pn-card pn-l${r.i} small">${Growth.portrait(p)}<div class="pn-plate"><span class="pn-realm">${r.label}</span><h1>${esc(p.name)}</h1></div></article>
    <section><h2>换立绘</h2><div class="pn-picks">${PORTRAITS.map(([e, need]) => need > r.i
      ? `<div class="pn-pick lock"><span>🔒</span><small>${Growth.REALMS[need][0]}解锁</small></div>`
      : `<button class="pn-pick ${cur === e ? "on" : ""}" type="button" data-portrait="${e}"><span>${e}</span></button>`).join("")}</div>
      <label class="btn pn-upload">${icon("spark")}上传我自己的图<input type="file" accept="image/*" id="portrait-file" hidden></label>
      <div class="pn-foot"><span class="grow"></span><button class="btn primary" type="button" data-close>好了</button></div></section></div></div>`;
}
function render() {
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

/* ---------- 操作 ---------- */
function wizClick(t) {
  const w = S.wiz, d = t.dataset;
  if (d.wizGender) w.gender = d.wizGender;
  else if (d.wizAge) w.age = d.wizAge;
  else if (d.wizVoice) w.voice = +d.wizVoice;
  else if (d.wizRhythm) w.rhythm = +d.wizRhythm;
  else if (d.wizLike) w.likes = w.likes.includes(d.wizLike) ? w.likes.filter((x) => x !== d.wizLike) : [...w.likes, d.wizLike];
  else if (d.wizNo) w.noTopics = w.noTopics.includes(d.wizNo) ? w.noTopics.filter((x) => x !== d.wizNo) : [...w.noTopics, d.wizNo];
  else if ("wizBack" in d) w.step--;
  else if ("wizPaste" in d) w.paste = "";
  else if ("wizSteps" in d) w.paste = null;
  else if ("wizDone" in d) w.view = "profile";
  else if ("wizNext" in d) { if (w.step === 4) w.view = "profile"; else w.step++; }
  else if ("wizEdit" in d) { w.view = null; w.step = 0; }
  else if ("wizYes" in d) { Growth.save(characterOf(w)); w.view = "card"; }
  else if ("wizStart" in d) {
    S.wiz = null;
    render();
    if (!Tour.seen("cw.tour.persona")) startTour();
    return;
  }
  else return;
  renderWizard();
}
MAIN.addEventListener("click", (e) => {
  if (e.target.closest("[data-wiz-skip]")) localStorage.setItem("cw.persona.skip", "1");
  const t = e.target.closest("button, [data-close]");
  if (!t) return;
  if (S.wiz) return wizClick(t);
  const d = t.dataset;
  if ("close" in d) {
    if (t.classList.contains("pn-dialog") && e.target !== t) return;
    S.dialog = null; render();
  } else if (d.row) { S.open = S.open === d.row ? null : d.row; S.adding = null; render(); }
  else if (d.stat) update((p) => { p[d.stat] = +d.v; });
  else if (d.remove) update((p) => { p[d.remove].splice(+d.i, 1); });
  else if (d.adding) { S.adding = d.adding; render(); }
  else if (d.dialog) { S.dialog = d.dialog; render(); }
  else if (d.portrait) update((p) => { p.portrait = d.portrait; });
  else if ("editName" in d) { S.editName = true; render(); }
  else if ("scene" in d) { S.scene++; render(); }
  else if (d.mark) {
    update((p) => { p.marks = (p.marks || 0) + 1; });
    if (d.mark === "no") toast("记下了，以后少这样说", "info");
    S.scene++; render();
  } else if (d.task === "tour") startTour();
  else if (d.task === "mark") document.querySelector("[data-mark]").focus();
  else if (d.task === "learn") { S.dialog = "learn"; S.learnText = ""; render(); }
  else if ("learn" in d) {
    const a = analyze(S.learnText || "");
    update((p) => {
      p.talk = a.talk; p.emoji = a.emoji;
      p.quirks = [...new Set([...p.quirks, ...a.quirks])];
      if (a.lines >= 5) p.learnDone = true;
    });
    S.dialog = null;
    render();
  }
});
MAIN.addEventListener("input", (e) => {
  const t = e.target;
  if (t.id === "wiz-name") { S.wiz.name = t.value; document.querySelector("[data-wiz-next]").disabled = !wizOk(S.wiz); document.querySelector(".pn-wiz-card h1").textContent = t.value || "你的分身"; }
  else if (t.id === "wiz-people") S.wiz.people = t.value;
  else if (t.id === "wiz-paste") { S.wiz.paste = t.value; const at = t.selectionStart; renderWizard(); const n = document.getElementById("wiz-paste"); n.setSelectionRange(at, at); }
  else if (t.id === "learn-text") {
    S.learnText = t.value;
    const a = analyze(t.value);
    document.querySelector(".pn-dialog .pn-found").innerHTML = `<span>看出来了</span>${a.found.map((x) => `<b>${esc(x)}</b>`).join("") || "<em>贴几句就有</em>"}`;
    document.querySelector("[data-learn]").disabled = !a.lines;
  }
});
function commitSlot(input) {
  const key = input.dataset.add, v = input.value.trim();
  S.adding = null;
  if (v) update((p) => { if (!p[key].includes(v)) p[key].push(v); });
  else render();
}
function commitName(input) {
  S.editName = false;
  const v = input.value.trim();
  if (v) update((p) => { p.name = v; });
  else render();
}
MAIN.addEventListener("keydown", (e) => {
  const t = e.target;
  if (e.isComposing) return;
  if (t.id === "slot-input") {
    if (e.key === "Enter") commitSlot(t);
    if (e.key === "Escape") { S.adding = null; render(); }
  } else if (t.id === "name-edit") {
    if (e.key === "Enter") commitName(t);
    if (e.key === "Escape") { S.editName = false; render(); }
  } else if (S.wiz && e.key === "Enter" && t.tagName === "INPUT" && wizOk(S.wiz)) {
    if (S.wiz.step === 4) S.wiz.view = "profile";
    else S.wiz.step++;
    renderWizard();
  }
});
MAIN.addEventListener("focusout", (e) => {
  if (e.target.id === "slot-input" && S.adding) commitSlot(e.target);
  if (e.target.id === "name-edit" && S.editName) commitName(e.target);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && S.dialog) { S.dialog = null; render(); }
});
// 拖动时间条选时段
let drag = null;
MAIN.addEventListener("pointerdown", (e) => {
  const cell = e.target.closest("[data-hours] i");
  if (!cell) return;
  e.preventDefault();
  const value = !cell.classList.contains("on");
  drag = { key: cell.parentElement.dataset.hours, value };
  cell.classList.toggle("on", value);
});
MAIN.addEventListener("pointerover", (e) => {
  const cell = e.target.closest("[data-hours] i");
  if (drag && cell && cell.parentElement.dataset.hours === drag.key) cell.classList.toggle("on", drag.value);
});
document.addEventListener("pointerup", () => {
  if (!drag) return;
  const key = drag.key;
  drag = null;
  const on = [...document.querySelectorAll(`[data-hours="${key}"] i.on`)].map((i) => +i.dataset.h);
  update((p) => { p[key] = on; });
});
// 上传立绘：缩小后存本机
MAIN.addEventListener("change", (e) => {
  if (e.target.id !== "portrait-file" || !e.target.files[0]) return;
  const img = new Image();
  img.onload = () => {
    const scale = Math.min(1, 640 / Math.max(img.width, img.height));
    const c = document.createElement("canvas");
    c.width = img.width * scale; c.height = img.height * scale;
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    URL.revokeObjectURL(img.src);
    update((p) => { p.portrait = c.toDataURL("image/jpeg", 0.85); });
  };
  img.onerror = () => toast("这个文件打不开：换一张 PNG 或 JPG 图片", true);
  img.src = URL.createObjectURL(e.target.files[0]);
});

function startTour() {
  Tour.start([
    { el: ".pn-card", title: "这是你的角色", body: "点立绘可以换图，点名字可以改名。进度条走满就能突破到下一个境界。" },
    { el: ".pn-rows", title: "角色设定", body: "点开一行就能改，改完马上保存。" },
    { el: ".pn-tasks", title: "修炼任务", body: "做任务能帮它成长。之后回复越不用你改，它升得越快。" },
  ], "cw.tour.persona", () => render());
}

// 预览：?preview=gold 示例角色，new 重新创建，up 看突破
const preview = new URLSearchParams(location.search).get("preview");
if (preview === "gold") Growth.save(structuredClone(SAMPLE));
if (preview === "new") { localStorage.removeItem("cw.persona"); Growth.renderPill(); }
if (preview) history.replaceState(null, "", "/persona");
connectEvents((ev) => { if (ev.type === "settings") Settings.applyRemote(ev); });
hydrateIcons();
render();
if (preview === "up" && Growth.load()) Growth.celebrate(Growth.load(), Math.max(0, Growth.realm(Growth.load().xp).i - 1));
api("GET", "/api/apps").then((a) => {
  const apps = Array.isArray(a) ? a : a.apps || [];
  S.hasFlow = apps.some((x) => x.flows?.length);
  if (S.hasFlow && Growth.load() && !S.wiz && !S.dialog && !S.adding) render();
}).catch(() => {});
document.getElementById("btn-tour").addEventListener("click", () => { if (Growth.load()) startTour(); else toast("先创建角色，再看引导", "info"); });
if (Growth.load() && !Tour.seen("cw.tour.persona")) startTour();
