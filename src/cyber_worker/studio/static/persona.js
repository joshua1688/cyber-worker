// 人格页：第一次创建角色，之后是角色卡 + 设定 + 修炼任务。现在是示例数据，存在这台电脑的浏览器里。
"use strict";

const MAIN = document.getElementById("persona-main");
const EMOJI = { 摄影: "📷", 徒步: "🥾", 科技: "💻", 游戏: "🎮", 美食: "🍜", 音乐: "🎵", 电影: "🎬", 读书: "📚", 运动: "🏃", 旅行: "✈️", 宠物: "🐱", 穿搭: "👕", 美女: "👩", 帅哥: "👨", 营销号: "📢", 抽奖: "🎰", 鸡汤: "🥣", 微商: "🛒", 晒娃: "👶", 炫富: "💎", 催生: "🍼", 借钱: "💸", 问工资: "💰", 前任: "💔", 身材外貌: "⚖️", 宗教: "🙏", 砍一刀: "🔪", 推销: "📞", 深夜消息: "🌙", 劝酒: "🍺", 加班: "💼", 催婚: "💍", 广告: "📢", 八卦: "🍉", 政治: "🏛️", 医疗: "💊", 金钱: "💰", 隐私: "🔒" };
const ROLE = { 摄影: "摄影师", 徒步: "徒步者", 科技: "科技迷", 游戏: "玩家", 美食: "吃货", 音乐: "乐迷", 电影: "影迷", 读书: "读书人", 运动: "运动派", 旅行: "旅行家", 宠物: "铲屎官", 穿搭: "穿搭党", 美女: "颜值党", 帅哥: "颜值党" };
const LIKE_CHOICES = Object.keys(ROLE);
const GENDERS = ["男", "女", "不想说"];
const AGES = ["18 岁以下", "18–24", "25–34", "35–44", "45 岁以上", "不想说"];
// 只决定爱好的先后顺序，不替用户预选
const LIKES_FIRST = { 男: ["科技", "游戏", "运动"], 女: ["穿搭", "美食", "旅行"], "18 岁以下": ["游戏", "音乐", "电影"], "18–24": ["游戏", "音乐", "穿搭"], "25–34": ["旅行", "美食", "科技"], "35–44": ["旅行", "运动", "读书"], "45 岁以上": ["读书", "运动", "美食"] };
// 现代人常见的边界：不想被聊、不想被打扰的事
const NO_CHOICES = ["加班", "催婚", "催生", "借钱", "问工资", "前任", "身材外貌", "八卦", "政治", "宗教", "砍一刀", "推销", "深夜消息", "劝酒", "医疗", "隐私"];
const SKIP_CHOICES = ["营销号", "抽奖", "广告", "鸡汤", "微商", "晒娃", "炫富", "八卦"];  // 兴趣 › 不看
const hoursOf = (...r) => r.flatMap(([a, b]) => Array.from({ length: b - a }, (_, i) => a + i));
const RHYTHM = [
  ["上班族", "早上、中午和晚上有空", hoursOf([8, 9], [12, 14], [21, 24]), hoursOf([9, 11], [13, 15], [21, 24])],
  ["夜猫子", "晚上才上线，睡得晚", hoursOf([20, 24], [0, 2]), hoursOf([14, 18], [20, 24], [0, 2])],
  ["早起派", "早上精神好，晚上睡得早", hoursOf([6, 9], [12, 13], [19, 21]), hoursOf([6, 11], [15, 18])],
];
// 在线时间跟「几点睡」那题走：[工作日, 周末]。上班族是标准的工作日 9-18 点、周末 7-24 点。用户还能在作息设定里手动改
const SLEEP_HOURS = [
  [hoursOf([9, 18]), hoursOf([7, 24])],  // 上班族
  [hoursOf([9, 18], [21, 24], [0, 2]), hoursOf([11, 24], [0, 2])],  // 夜猫子
  [hoursOf([6, 18]), hoursOf([6, 21])],  // 早起派
];
// 形象库。现在是表情占位，正式形象定为抽象搞笑风，之后整套替换。
// 头像是用户挑的；分类参考 Unicode 的表情分组，每类按全球使用频率排（Unicode 2019 榜单，榜上没有的在最后）
const PORTRAIT_LIB = {
  笑脸: ["😂", "😍", "🤣", "😭", "😘", "🤔", "🙄", "🤗", "😎", "😇", "😱", "😏", "🤩", "🙈", "😒", "🤭", "😜", "😡", "🤪", "🤤", "😝", "😴", "😬", "🙃", "😈", "🙊", "💀", "😤", "🤫", "😶", "🤬", "🤓", "😵", "🤠", "🤧", "🤑", "🤯", "🤢", "💩", "👻", "🤐", "🤮", "☠️", "👿", "👽", "🤡", "🙉", "🙀", "👹", "👾", "🤖", "🥴", "🫠", "🥸", "🥰", "🥺", "🥱", "🥳", "🥶", "🥵"],
  人物: ["🤦", "🤦‍♀️", "🤦‍♂️", "🤷", "🙋", "💃", "🙆", "💁", "👶", "🕺", "👼", "👁️", "🧚", "👸", "👩", "👧", "👦", "🤴", "🧜", "🧟", "🧞", "🥷", "🧌"],
  "动物与自然": ["🌹", "🌸", "🍀", "🌻", "🐶", "🦋", "🐷", "🐸", "🐱", "🐝", "🦄", "🐼", "🐻", "🐥", "🍄", "🐰", "🐍", "🦁", "🐣", "🐒", "🐴", "🐳", "🦅", "🦖", "🐉", "🐲", "🦠"],
  "天气与物品": ["🔥", "☀️", "🌟", "⭐", "🌈", "⚡", "🌞", "🎈", "🍺", "💎", "🌚", "🌙", "🌝", "⛄"],
};
// 「推荐给你」：每个人格 12 个，按全球热度排。头 2 个看性别（一个动作、一个人物），其余符合这个人格，机器人永远在
const PERSONA_PICKS = {
  HJBK: "🐶 🤪 🔥 😤 🤣 😜 ⚡ 🤯 😈 🤡 💥 🤖",  // 电子哈士奇
  HJBT: "😤 🤬 🔥 🙄 😏 🤡 💀 🐸 😈 🤪 🥱 🤖",  // 嘴强王者
  HJWK: "😘 😏 😎 🌹 😍 🤩 🦊 ✨ 🌟 🥰 💎 🤖",  // 撩人祖师爷
  HJWT: "🤪 🥳 🎈 🐷 😜 🤣 🐥 🌈 🍺 🤡 🥱 🤖",  // 豆包本包
  HSBK: "😤 📢 ⏰ 🔥 ⚡ 😡 🤯 🐝 💥 🙄 😠 🤖",  // 消息轰炸机
  HSBT: "🙄 😏 🤓 🧐 😤 🐍 🤷 😒 🥱 💀 🌚 🤖",  // 杠精本精
  HSWK: "😇 🤗 🌻 🍀 🙏 🐼 🌟 ☀️ 🥰 🐝 💎 🤖",  // 赛博活菩萨
  HSWT: "🍵 🤔 😴 🐢 🌞 🍀 😇 🤓 🧓 🥱 🌻 🤖",  // 枸杞战神
  CJBK: "😠 🙄 😤 💀 🔥 😈 ⚡ 🐍 🤬 😒 🥷 🤖",  // 暴躁老哥
  CJBT: "😏 🙄 🌚 🥱 💀 🐸 😒 🤐 👻 😶 🛌 🤖",  // 弹幕成精
  CJWK: "🐴 😐 🤓 🐝 😶 👾 🐂 🌚 😴 🤐 🙃 🤖",  // 电子牛马
  CJWT: "🙃 🤪 🌚 😶 🐸 👻 🥱 🫠 🤡 😵 🙈 🤖",  // 已读乱回
  CSBK: "😐 📊 😠 💀 🙄 😤 ☠️ 🥶 🐍 🧊 ⚡ 🤖",  // 人形 KPI
  CSBT: "😡 🥵 😴 🛌 💀 😤 🌚 🥱 🤬 😶 🫠 🤖",  // 红温躺尸人
  CSWK: "😐 🐝 💎 🦾 🐴 😶 🤐 ⭐ 🐂 🌙 🧠 🤖",  // 无敌卷王
  CSWT: "🧘 😌 🍵 🐢 🌙 😴 🍃 🥱 🫠 ☁️ 🐼 🤖",  // 佛系躺平
};
const GENDER_PICKS = { 女: ["🤦‍♀️", "💃"], 男: ["🤦‍♂️", "🕺"] };
const OTHER_GENDER = { 女: ["🕺"], 男: ["💃"] };
const HOT_PICKS = "😂 😍 😎 😭 😈 💀 👻 🤷 🐶 🐱 🔥";  // 还没有人格（没做测试的老角色）
function recommended(gender, type) {
  const head = GENDER_PICKS[gender] || [];
  const skip = [...head, ...(OTHER_GENDER[gender] || [])];
  const rest = (PERSONA_PICKS[type] || HOT_PICKS).split(" ").filter((e) => !skip.includes(e));
  const list = [...head, ...rest].slice(0, 12);
  return list.includes("🤖") ? list : [...list.slice(0, 11), "🤖"];
}
const SAMPLE = {
  name: "小张", portrait: "🤖", xp: 1240, talk: 2, lively: 4, emoji: 1, humor: 7, reach: 8, grit: 7, temper: 7, quirks: ["哈哈哈", "确实"],
  likes: ["摄影", "徒步", "科技"], skips: ["营销号", "抽奖"], noTopics: ["政治", "医疗"], noPeople: ["李四"],
  title: "人形 KPI · 摄影师", typeName: "人形 KPI", type: "CSBK", voice: "QN", summary: "话少脸冷，出错就炸，只认结果。", verdict: "同事看到你，就像看到了绩效考核。", reportMarks: [["熬夜修仙", 5], ["卷度", 4], ["表情包浓度", 1]], rhythm: 1, work: SLEEP_HOURS[1][0], rest: SLEEP_HOURS[1][1],
  learned: ["不用感叹号", "对家人不说「您」", "评论很少超过 15 个字"], tasks: { tour: true },
  today: 35, day: new Date().toLocaleDateString("sv"),
  log: [
    { kind: "edit", what: "你改了给张三的评论", note: "学到：不用感叹号", plus: 20 },
    { kind: "no", what: "家庭群那句没发", note: "学到：对家人不说「您」", plus: 10 },
    { kind: "ok", what: "给王五的回复直接发了", note: "这种说法没问题", plus: 5 },
  ],
};

const S = { adding: null, dialog: null, portraitTab: "推荐给你", wiz: null, hasFlow: false, mem: null,
  memFold: new Set(), memTreeFold: new Set(), memSort: { by: "n", dir: -1 }, thingOpen: new Set(), thingPick: null, thingView: null };  // 记忆弹窗里收起的组、收起的分类
const esc = escapeHtml;
const iconOf = (t) => EMOJI[t] || "✦";

function titleOf(p) {
  return p.title || "赛博打工人";
}
// 个性卡上的一行：每条各自的档名，再带一个口头禅
// 表情的档名单独看不懂（「不用」什么？），卡片上带上「表情」
const EMOJI_SHORT = ["不用表情", "少用表情", "有时用表情", "常用表情", "狂用表情"];
// 边界卡片下面那一行：事情直接列（「不聊」放在「深夜消息」「砍一刀」前面不通），人另起「不理张三」
function lineText(p) {
  const parts = [p.noTopics.join("、"), p.noPeople.length ? `不理${p.noPeople.join("、")}` : ""].filter(Boolean);
  return parts.join(" · ") || "还没设";
}
// 个性卡片下面那一行：人格名 + 最突出的两项（离中间最远、不是「正常」的）；七项都正常就只写人格名
function voiceText(p) {
  const odd = STAT_ROWS.map(([k]) => [k, statOf(p, k)]).filter(([, v]) => Math.ceil(v / 2) !== 3)
    .sort((a, b) => Math.abs(b[1] - 5.5) - Math.abs(a[1] - 5.5)).slice(0, 2).map(([k, v]) => (k === "emoji" ? EMOJI_SHORT[Math.ceil(v / 2) - 1] : tierOf(k, v)));
  return [p.typeName, ...odd].filter(Boolean).join(" · ") || "七项都正常";
}

/* ---------- 第一次：创建角色 ---------- */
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
  { kind: "limits", group: "雷区" },
];
const GROUPS = ["你是谁", "长啥样", "怎么说话", "怎么做事", "爱看啥", "几点睡", "雷区"];
function newWiz() { return { step: 0, name: "", gender: "", age: "", portrait: null, portraitSet: false, answers: {}, likes: [], noTopics: [], people: "", paste: null }; }

const BAND = { "18 岁以下": "minor", "18–24": "student", "35–44": "mid", "45 岁以上": "senior" };
// 这道题对这个用户长什么样：先看年龄段，再看性别，都没有就用通用题。分数不变，所以人格类型一样算
function questionOf(w, id) {
  const base = QUIPS.quiz[id];
  const scene = QUIPS.scenes[id]?.[BAND[w.age]] || QUIPS.scenes[id]?.[w.gender];
  if (!scene) return base;
  return { ...base, q: scene.q, options: base.options.map((o, i) => {
    const [tag, text, quip, does] = scene.o[i];
    return { ...o, tag, text, quip, does };
  }) };
}
const STAT_KEYS = ["talk", "lively", "emoji", "humor", "reach", "grit", "temper"];
function scoresOf(w) {
  const s = Object.fromEntries(STAT_KEYS.map((k) => [k, 0]));
  Object.entries(w.answers).forEach(([id, i]) => {  // 以前的题（已经去掉的）不算
    Object.entries(QUIPS.quiz[id]?.options[i]?.score || {}).forEach(([k, v]) => { if (k in s) s[k] += v; });
  });
  return s;
}
const clamp10 = (n) => Math.max(1, Math.min(10, n));
function statsOf(w) {
  const s = scoresOf(w);
  return Object.fromEntries(STAT_KEYS.map((k) => [k, clamp10(5 + s[k])]));
}
const rhythmOf = (w) => (w.answers.sleep === undefined ? null : QUIPS.quiz.sleep.options[w.answers.sleep]?.rhythm ?? null);
// 四个维度，过了中间才算前一个：热乎 H / 高冷 C（话量、主动、活泼），逗 J / 正经 S（幽默、表情），爆 B / 温 W（脾气），卷 K / 躺 T（勤奋）
function codeOf(v) {
  const avg = (...keys) => keys.reduce((a, k) => a + (v[k] ?? 5), 0) / keys.length;
  return `${avg("talk", "reach", "lively") > 5 ? "H" : "C"}${avg("humor", "emoji") > 5 ? "J" : "S"}${(v.temper ?? 5) > 5 ? "B" : "W"}${(v.grit ?? 5) > 5 ? "K" : "T"}`;
}
// 有的名字跟性别走（撩妹祖师爷 / 撩汉祖师奶）
const typeName = (code, gender) => { const t = QUIPS.types[code]; return t ? t[2]?.[gender] || t[0] : ""; };
// 贴过自己说的话：话量、活泼、表情按贴的话来
function statsWith(w) {
  const a = w.paste !== null && w.paste !== undefined ? analyze(w.paste) : null;
  return { ...statsOf(w), ...(a?.lines ? { talk: a.talk, lively: a.talk, emoji: a.emoji } : {}) };
}
function typeOf(w) {
  const code = codeOf(statsWith(w));
  return { code, name: typeName(code, w.gender), line: QUIPS.types[code][1] };
}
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
  return `<div class="pn-ptabs">${tabs.map((t) => `<button class="${t === tab ? "on" : ""}" type="button" data-ptab="${t}">${t}</button>`).join("")}</div>
    <div class="pn-picks">${list.map((e) => `<button class="pn-pick ${p.portrait === e ? "on" : ""}" type="button" data-portrait="${e}"><span>${e}</span></button>`).join("")}</div>`;
}
function picker(list, cur, attr) {
  return `<div class="pn-picker">${list.map((t) => `<button class="${t === cur ? "on" : ""}" type="button" data-${attr}="${t}">${t}</button>`).join("")}</div>`;
}
function likeOrder(w) {
  const first = [...(LIKES_FIRST[w.gender] || []), ...(LIKES_FIRST[w.age] || [])];
  return [...new Set([...first, ...LIKE_CHOICES, ...w.likes])];
}
// 列表里没有的，自定义一个
function addSlot(w, key) {
  return w.adding === key
    ? `<div class="pn-slot blank"><input id="wiz-add" data-key="${key}" maxlength="8" placeholder="写一个" autocomplete="off"></div>`
    : `<button class="pn-slot blank" type="button" data-wiz-add="${key}"><span>＋</span><small>自定义</small></button>`;
}
function wizQuestion(w) {
  const step = STEPS[w.step];
  if (step.kind === "who") return `<h1>先认识一下你</h1><p class="pn-wiz-note">${esc(QUIPS.wizNote)}</p><input class="pn-name" id="wiz-name" maxlength="12" placeholder="给角色起个名字，比如：小张" value="${esc(w.name)}" autocomplete="off">
    <h4 class="pn-q-label">性别</h4>${picker(GENDERS, w.gender, "wiz-gender")}
    <h4 class="pn-q-label">年龄段</h4>${picker(AGES, w.age, "wiz-age")}`;
  if (step.kind === "look") return `<h1>给${esc(w.name.trim() || "它")}挑个形象</h1>${portraitChooser({ type: Object.keys(w.answers || {}).length ? typeOf(w).code : undefined, portrait: wizPortrait(w), gender: w.gender, age: w.age })}
    ${wizPortrait(w).startsWith("data:") ? `<button class="btn pn-upload" type="button" data-portrait-undo>取消上传</button>` : ""}`;
  if (step.kind === "likes") return `<h1>你平时爱看什么？</h1><div class="pn-slots wide">${likeOrder(w).map((t) => `<button class="pn-slot ${w.likes.includes(t) ? "picked" : ""}" type="button" data-wiz-like="${esc(t)}"><span>${iconOf(t)}</span><small>${esc(t)}</small></button>`).join("")}${addSlot(w, "likes")}</div>`;
  if (step.kind === "limits") return `<h1>你的雷区是什么？</h1><h4 class="pn-q-label">不喜欢的事</h4><div class="pn-slots wide">${[...new Set([...NO_CHOICES, ...w.noTopics])].map((t) => `<button class="pn-slot no ${w.noTopics.includes(t) ? "picked" : ""}" type="button" data-wiz-no="${esc(t)}"><span>${iconOf(t)}</span><small>${esc(t)}</small></button>`).join("")}${addSlot(w, "noTopics")}</div>
    <input class="pn-name small" id="wiz-people" maxlength="40" placeholder="不喜欢的人，比如：李四（可以不填）" value="${esc(w.people)}" autocomplete="off">`;
  const q = questionOf(w, step.id);
  return `<h1>${esc(q.q)}</h1><div class="pn-choices">${q.options.map((o, i) => `<button class="pn-choice ${w.answers[step.id] === i ? "on" : ""}" type="button" data-wiz-answer="${i}"><b>${esc(o.tag)}</b><p>${esc(o.text)}</p></button>`).join("")}</div>`;
}
// 下一步 / 上一步。贴过自己说的话：「怎么说话」那几题已经看出来了，跳过
function stepFrom(w, dir) {
  let i = w.step + dir;
  while (w.pasted && STEPS[i]?.group === "怎么说话") i += dir;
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
  try { localStorage.setItem(DRAFT_KEY, JSON.stringify({ ...S.wiz, at: stepKey(STEPS[S.wiz.step]) })); } catch (e) { /* 存不下就算了，不影响做题 */ }
}
function loadDraft(retest) {
  try {
    const d = JSON.parse(localStorage.getItem(DRAFT_KEY));
    if (!d || !!d.retest !== !!retest || d.view === "card") return null;
    const at = STEPS.findIndex((st) => stepKey(st) === d.at);
    if (at >= 0) d.step = at;
    else {
      // 以前存的草稿只记了步数：后来加的题没答、又已经走过它的位置，就回到第一道这样的题
      const miss = STEPS.findIndex((st, i) => i <= (d.step || 0) && st.kind === "quiz" && d.answers?.[st.id] === undefined);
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
      <div class="pn-foot"><button class="btn ghost" type="button" data-wiz-steps>一步步来</button><span class="grow"></span><button class="btn primary" type="button" data-wiz-done ${a.lines ? "" : "disabled"}>就是它</button></div></section></div>`;
    document.getElementById("wiz-paste").focus();
    return;
  }
  const at = GROUPS.indexOf(STEPS[w.step].group);
  const last = w.step === STEPS.length - 1;
  MAIN.innerHTML = `<div class="pn-wiz">${wizCard(w)}<section class="pn-q"><div class="pn-steps"><div class="pn-dots">${GROUPS.map((n, i) => `<span class="${i < at ? "done" : i === at ? "now" : ""}"><i></i>${n}</span>`).join("")}</div><small>第 ${w.step + 1} / ${STEPS.length} 题</small></div>
    ${wizQuestion(w)}
    <div class="pn-foot">${w.step ? `<button class="btn ghost" type="button" data-wiz-back>上一步</button>` : w.retest ? `<button class="btn ghost" type="button" data-wiz-cancel>${QUIPS.retest.cancel}</button>` : `<a class="btn ghost" href="/apps" data-wiz-skip>以后再说</a>`}<span class="grow"></span>
      ${w.step ? "" : `<button class="pn-link" type="button" data-wiz-paste>${icon("spark")}贴几句我说过的话，直接填好</button>`}
      <button class="btn primary" type="button" data-wiz-next ${wizOk(w) ? "" : "disabled"}>${last ? "出鉴定报告" : "下一步"}</button></div></section></div>`;
  document.getElementById("wiz-name")?.focus();
  document.getElementById("wiz-add")?.focus();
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
  const stats = statsWith(w);
  const rhythm = rhythmOf(w);
  const [work, rest] = SLEEP_HOURS[rhythm ?? 0];
  // 打招呼的口气：话多话少 × 早睡晚睡（QD / QN / LD / LN）
  const voice = `${codeOf(stats)[0] === "H" ? "L" : "Q"}${rhythm === 1 ? "N" : "D"}`;
  return {
    name: w.name.trim() || "小张", gender: w.gender, age: w.age, portrait: wizPortrait(w), xp: 0, ...stats, voice, quirks: a?.quirks || [], likes: [...w.likes].sort((x, y) => x.localeCompare(y, "zh")), skips: [], noTopics: w.noTopics,
    noPeople: w.people.split(/[,，、\s]+/).filter(Boolean), rhythm, answers: w.answers, people: w.people, title: w.report?.title, type: w.report?.code, typeName: w.report?.type, summary: w.report?.summary, verdict: w.report?.verdict, reportMarks: w.report?.marks, work, rest, learned: [], tasks: {},
  };
}
// 鉴定报告：结果只由选项决定，同样的选择永远得到同样的报告，选得不一样结果就不一样
function hashOf(text) {
  let h = 2166136261;
  for (const ch of text) { h ^= ch.codePointAt(0); h = Math.imul(h, 16777619); }
  return h >>> 0;
}
function seeded(text) {
  let a = hashOf(text);
  return () => {
    a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
function answerKey(w) {
  const answers = Object.keys(w.answers).sort().map((k) => [k, w.answers[k]]);
  return JSON.stringify([w.gender, w.age, answers, [...w.likes].sort(), [...w.noTopics].sort(), w.people.trim(), w.paste]);
}
let rand = Math.random;
const pick = (list) => list[Math.floor(rand() * list.length)];
// 选一项时的那句锐评：同样的选择组合，说同样的话
function react(w, list, option) {
  rand = seeded(`${answerKey(w)}|${option}`);
  return pick(list);
}
function pairLine(likes, minor) {
  for (let i = 0; i < likes.length; i++) {
    for (let j = i + 1; j < likes.length; j++) {
      const key = [likes[i], likes[j]].sort((a, b) => a.localeCompare(b, "zh")).join("|");
      const line = QUIPS.pair[key] || QUIPS.pair[key.split("|").reverse().join("|")];
      const adult = !minor || !/美女|帅哥/.test(key);
      if (line && adult) return pick(line);
    }
  }
  return "";
}
function reportMarks(w, c) {
  const has = (...names) => c.likes.some((t) => names.includes(t));
  const star5 = (n) => Math.max(1, Math.min(5, Math.round(n)));
  const pct = (base) => star5((base + Math.floor(rand() * 13) - 6) / 20);
  const grade = (n) => star5(n + 1);
  const stars = (v) => star5(Math.ceil(v / 2));
  const all = [["社交电量", stars((c.talk + c.reach + c.lively) / 3)], ["整活指数", stars(c.humor)], ["暴躁指数", stars(c.temper)], ["卷度", stars(c.grit)],
    ["已读不回概率", stars(11 - c.reach)], ["表情包浓度", stars(c.emoji)], ["熬夜修仙", c.rhythm === 1 ? 5 : c.rhythm === 2 ? 1 : 3]];
  if (has("徒步", "运动")) all.push(["膝盖寿命", pct(35)]);
  if (has("美食")) all.push(["体重秤恐惧", pct(82)]);
  if (has("游戏")) all.push(["血压水平", grade(3)]);
  if (has("美女", "帅哥") && w.age !== "18 岁以下") all.push(["颜值执念", grade(4)]);
  if (has("读书", "电影")) all.push(["收藏夹吃灰率", pct(90)]);
  return all.map((m) => [rand(), m]).sort((a, b) => a[0] - b[0]).slice(0, 3).map((x) => x[1]);
}
function buildReport(w) {
  rand = seeded(answerKey(w));
  const c = characterOf(w);
  const minor = w.age === "18 岁以下";
  const likes = c.likes.slice(0, 3);
  const pair = pairLine(c.likes, minor) || (likes.length === 1 ? pick(QUIPS.likeSolo) : likes.length ? "" : pick(QUIPS.likeNone));
  const r = c.rhythm;
  const clash = r !== null ? QUIPS.ageRhythm[`${w.age}|${r}`] : null;
  const type = w.paste !== null && !Object.keys(w.answers).length ? { code: codeOf(c), name: "", line: "" } : typeOf(w);
  if (!type.name) { type.name = typeName(type.code, w.gender); type.line = QUIPS.types[type.code][1]; }
  // 金色吐槽：人格、爱好、选项撞在一起才有的话，从里面定下一句
  const looks = (t) => t === "美女" || t === "帅哥";
  const roastPool = [
    ...QUIPS.typeRoast[type.code],
    ...c.likes.filter((t) => !minor || !looks(t)).flatMap((t) => QUIPS.likeRoast[t] || []),
    ...(pair ? [pair] : []),
    ...(clash ? clash : []),
  ];
  const verdict = pick(roastPool);
  const roles = c.likes.filter((t) => !minor || (t !== "美女" && t !== "帅哥"));  // 未成年不用颜值党这类称号
  const role = ROLE[roles[Math.floor(rand() * Math.max(1, roles.length))]];
  const marks = reportMarks(w, c);
  return { code: type.code, type: type.name, summary: type.line, title: role ? `${type.name} · ${role}` : type.name, head: QUIPS.reportTitle, verdict: `${verdict.replace(/。$/, "")}。`, marks };
}
function renderProfile(w) {
  w.report = w.report || buildReport(w);
  const c = characterOf(w);
  const rep = w.report;
  MAIN.innerHTML = `<div class="pn-wiz pn-result"><div class="pn-wiz-side"><article class="pn-card ${wizRealm(w).cls} pn-wiz-card">${Growth.portrait(c)}<div class="pn-plate"><span class="pn-realm">${wizRealm(w).label}</span><h1>${esc(c.name)}</h1><span class="pn-title">${esc(titleOf(c))}</span></div></article></div>
    <section class="pn-q"><span class="pn-eyebrow">${esc(rep.head)}</span><h2 class="pn-type">${esc(rep.type)}</h2><p class="pn-summary">${esc(rep.summary)}</p><p class="pn-verdict">${esc(rep.verdict)}</p>
    <div class="pn-report-radar">${radar(c)}</div>
    <div class="pn-foot"><button class="btn ghost" type="button" data-wiz-edit>${QUIPS.reportNo}</button><span class="grow"></span><button class="btn" type="button" data-share>${icon("spark")}晒一下</button><button class="btn primary" type="button" data-wiz-yes>${QUIPS.reportYes}</button></div></section></div>${S.dialog === "share" ? shareDialog() : ""}`;
}
function renderReveal() {
  const p = Growth.load();
  const retest = S.wiz?.retest;
  const realm = Growth.realm(p.xp);
  MAIN.innerHTML = `<div class="pn-reveal" style="--music:${Growth.soundSec("born")}s"><span class="pn-eyebrow">${QUIPS.pick(retest ? QUIPS.retest.born : QUIPS.born)}</span><article class="pn-card pn-l${realm.i}">${Growth.portrait(p)}<div class="pn-plate"><span class="pn-realm">${realm.label}</span><h1>${esc(p.name)}</h1><span class="pn-title">${esc(titleOf(p))}</span>${p.likes.length ? `<div class="pn-tags">${p.likes.slice(0, 3).map((t) => `<span>${esc(t)}</span>`).join("")}</div>` : ""}</div></article>
    <button class="btn primary" type="button" data-wiz-start>${retest ? QUIPS.retest.start : "开始修炼"}</button></div>`;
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
  return Growth.save({ ...characterOf(w), xp: old.xp, move: old.move, tasks: old.tasks, learned: old.learned, edits: old.edits, day: old.day, reviewToday: old.reviewToday });
}

/* ---------- 平时：角色卡 + 设定 ---------- */
function strip(on, cls = "", hours = "") {
  return `<div class="pn-strip ${cls}" ${hours ? `data-hours="${hours}"` : ""}>${Array.from({ length: 24 }, (_, h) => `<i class="${on.includes(h) ? "on" : ""}" data-h="${h}" data-t="${h}:00–${h + 1}:00"></i>`).join("")}</div>`;
}
// 个性的每一条都是 10 格，每两格一档，右边的字跟着换。没设过的那条（老角色）算中间那档
const STAT_TIERS = {
  talk: ["寡言", "话少", "正常", "话多", "话痨"],
  lively: ["冷淡", "平淡", "正常", "活泼", "闹腾"],
  emoji: ["不用", "偶尔", "有时", "常用", "狂用"],
  humor: ["正经", "少逗", "正常", "风趣", "逗比"],
  reach: ["高冷", "被动", "正常", "主动", "黏人"],
  grit: ["躺平", "偷懒", "正常", "勤快", "死磕"],
  temper: ["温顺", "温和", "正常", "急躁", "暴躁"],
};
const STAT_ROWS = [["talk", "话量"], ["lively", "活泼"], ["emoji", "表情"], ["humor", "幽默"], ["reach", "主动"], ["grit", "勤奋"], ["temper", "脾气"]];
const statOf = (p, key) => clamp10(p[key] ?? 5);
const tierOf = (key, v) => STAT_TIERS[key][Math.ceil(clamp10(v) / 2) - 1];
function stat(key, name, v) {
  return `<div class="pn-stat"><b>${name}</b><div class="pn-pips">${Array.from({ length: 10 }, (_, i) => `<button type="button" class="${i < v ? "on" : ""}" data-stat="${key}" data-v="${i + 1}" aria-label="${name} ${i + 1}"></button>`).join("")}</div><span>${tierOf(key, v)}</span></div>`;
}
// 七条个性的属性图：一眼看出它是什么样的人。个性弹窗和鉴定报告共用
function radar(p) {
  const R = 110, C = 150, n = STAT_ROWS.length;
  const pt = (i, r) => { const a = -Math.PI / 2 + i * 2 * Math.PI / n; return [(C + r * Math.cos(a)).toFixed(1), (C + r * Math.sin(a)).toFixed(1)]; };
  const ring = (f) => STAT_ROWS.map((_, i) => pt(i, R * f).join(",")).join(" ");
  const at = (i, key) => pt(i, R * statOf(p, key) / 10);
  return `<svg class="pn-radar" viewBox="-44 0 388 300" role="img" aria-label="个性图">
    ${[0.2, 0.4, 0.6, 0.8, 1].map((f) => `<polygon class="ring" points="${ring(f)}"/>`).join("")}
    ${STAT_ROWS.map((_, i) => { const [x, y] = pt(i, R); return `<line x1="${C}" y1="${C}" x2="${x}" y2="${y}"/>`; }).join("")}
    <polygon class="shape" points="${STAT_ROWS.map(([k], i) => at(i, k).join(",")).join(" ")}"/>
    ${STAT_ROWS.map(([k], i) => { const [x, y] = at(i, k); return `<circle cx="${x}" cy="${y}" r="3.5"/>`; }).join("")}
    ${STAT_ROWS.map(([k, name], i) => { const [x, y] = pt(i, R + 26); return `<text x="${x}" y="${y}">${name}<tspan dx="4">${tierOf(k, statOf(p, k))}</tspan></text>`; }).join("")}
  </svg>`;
}
// 口头禅这类短词：小标签，点字就地改，× 删掉
function chips(list, key, total = 5) {
  const items = list.map((t, i) => (S.slotEdit === `${key}#${i}`
    ? `<span class="pn-chip editing"><input id="slot-edit" data-key="${key}" data-i="${i}" maxlength="8" value="${esc(t)}" autocomplete="off"></span>`
    : `<span class="pn-chip" data-slot-edit="${key}#${i}" title="点一下改"><b>${esc(t)}</b><button type="button" data-remove="${key}" data-i="${i}" aria-label="去掉${esc(t)}">×</button></span>`)).join("");
  const add = S.adding === key
    ? `<span class="pn-chip editing"><input id="slot-input" data-add="${key}" maxlength="8" placeholder="写一个" autocomplete="off"></span>`
    : list.length < total ? `<button class="pn-chip add" type="button" data-adding="${key}">＋ 加一个</button>` : "";
  return `<div class="pn-chips">${items}${add}</div>`;
}
function slots(list, key, cls = "", total = 5, custom = false) {
  // 点字就地改（回车或点别处保存，Esc 不改），× 删掉
  const items = list.map((t, i) => (S.slotEdit === `${key}#${i}`
    ? `<div class="pn-slot ${cls} editing"><span>${iconOf(t)}</span><input id="slot-edit" data-key="${key}" data-i="${i}" maxlength="8" value="${esc(t)}" autocomplete="off"></div>`
    : `<div class="pn-slot ${cls}" data-slot-edit="${key}#${i}" title="点一下改"><span>${iconOf(t)}</span><small>${esc(t)}</small><button type="button" data-remove="${key}" data-i="${i}" aria-label="去掉${esc(t)}">×</button></div>`)).join("");
  const blank = Math.max(1, total - list.length);
  const adding = S.adding === key ? `<div class="pn-slot blank"><input id="slot-input" data-add="${key}" maxlength="8" placeholder="写一个"></div>` : "";
  if (custom) return `<div class="pn-slots">${items}${adding || customSlot(key)}</div>`;
  return `<div class="pn-slots">${items}${adding}${Array.from({ length: S.adding === key ? blank - 1 : blank }, () => `<button class="pn-slot blank" type="button" data-adding="${key}" aria-label="添加">＋</button>`).join("")}</div>`;
}
const customSlot = (key) => `<button class="pn-slot blank" type="button" data-adding="${key}"><span>＋</span><small>自定义</small></button>`;
// 兴趣：常见的全摆出来，点一下选上、再点取消（和人格测试里一样）；最后一格自定义
function pickGrid(choices, list, key, cls = "") {
  const all = [...new Set([...choices, ...list])];
  const cells = all.map((t) => `<button class="pn-slot ${cls} ${list.includes(t) ? "picked" : ""}" type="button" data-toggle="${key}" data-v="${esc(t)}"><span>${iconOf(t)}</span><small>${esc(t)}</small></button>`).join("");
  const add = S.adding === key ? `<div class="pn-slot blank"><input id="slot-input" data-add="${key}" maxlength="8" placeholder="写一个"></div>` : customSlot(key);
  return `<div class="pn-slots wide">${cells}${add}</div>`;
}
// 边界：平时只看已经设了的；常见的排成一排小标签，点一下加上
function pickRow(choices, list, key) {
  const left = choices.filter((t) => !list.includes(t));
  return left.length ? `<div class="pn-chips pn-pickrow"><span>点一下加上：</span>${left.map((t) => `<button class="pn-chip add" type="button" data-pick="${key}" data-v="${esc(t)}">${iconOf(t)} ${esc(t)}</button>`).join("")}</div>` : "";
}
// 熟悉软件的一次性加分：看过引导、建过流程，各发一次修为
function settleTasks(p) {
  const done = [["tour", 50, Tour.seen("cw.tour.persona")], ["flow", 100, S.hasFlow]].filter(([id, , ok]) => ok && !p.tasks?.[id]);
  if (!done.length) return;
  done.forEach(([id]) => { p.tasks = { ...p.tasks, [id]: true }; });
  Growth.earn(p, done.reduce((sum, [, plus]) => sum + plus, 0));
}
// 测试阶段的工具：一键升级，看每个境界的效果。正式发布前把 TEST_TOOLS 改成 false
const TEST_TOOLS = true;
function testLevel(step) {
  const p = Growth.load();
  const now = Growth.realm(p.xp).i;
  const to = Math.max(0, Math.min(Growth.REALMS.length - 1, step === "reset" ? 0 : now + step));
  if (to === now) return;
  p.xp = Growth.REALMS[to][1];
  if (to > now) delete p.move;  // 和真的突破一样：用上新招式
  Growth.save(p);
  render();
  if (to > now) Growth.celebrate(p, now);
}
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
  const tile = (key, mark, tone, name, body) => `<button class="pn-tile" type="button" data-edit="${key}"><span class="sched-mark ${tone}">${mark}</span><b>${name}</b>${body}</button>`;
  const sub = (t) => `<small>${esc(t)}</small>`;
  const portrait = p.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : esc(p.portrait || "🤖");
  MAIN.innerHTML = `<div class="pn-top"><section class="pn-stage pn-s${r.i}"><b class="pn-rays"></b><i class="pn-stars"></i>
      <div class="pn-ladder" role="button" tabindex="0" data-dialog="moves" title="看招式">${ladder}</div>
      <button class="pn-badge" type="button" data-log aria-expanded="${!!S.logOpen}">${today ? `<b>今天 +${today}</b>` : ""}<span>最近修炼</span>${icon("chevron", S.logOpen ? "pn-badge-arrow open" : "pn-badge-arrow")}</button>
      ${S.logOpen ? `<aside class="pn-side"><h3>最近修炼</h3>${logs}${left ? `<a class="btn pn-go" href="/review">${icon("check")}去审核 ${left} 条</a>` : ""}</aside>` : ""}
      <u></u><u></u><button class="pn-hero" type="button" data-dialog="portrait" title="换形象">${portrait}</button><em class="pn-floor"></em>
      <div class="pn-who"><span class="pn-realm">${r.label}</span><h1><button type="button" data-edit="who" title="改名字、性别、年龄">${esc(p.name)}</button></h1><span class="pn-title">${esc(titleOf(p))}</span><div class="pn-actions"><button type="button" data-dialog="portrait">换形象</button><button type="button" data-share>晒一下</button><button type="button" data-retest>${QUIPS.retest.button}</button></div></div>
      <div class="pn-xp"><div class="pn-xp-top"><b>${r.label}</b><span>${r.next === null ? "已到最高境界" : `修为 ${p.xp.toLocaleString()} / ${r.next.toLocaleString()}`}</span></div><div class="pn-track"><b style="width:${r.pct}%"></b></div>${r.nextName ? `<small>再 +${(r.next - p.xp).toLocaleString()} 突破${r.nextName}</small>` : ""}</div>
    </section>
</div>
    <div class="pn-tiles">
      ${tile("voice", "性", "t1", "个性", sub(voiceText(p)))}
      ${tile("line", "界", "t2", "边界", sub(lineText(p)))}
      <button class="pn-tile" type="button" data-dialog="memory"><span class="sched-mark t1">忆</span><b>记忆</b>${sub(memSummary())}</button>
      ${tile("like", "趣", "t3", "兴趣", sub(p.likes.join("、") || "还没选"))}
      ${tile("time", "时", "t4", "作息", strip(p.work, "pn-mini"))}
      <button class="pn-tile" type="button" data-dialog="moves"><span class="sched-mark t2">招</span><b>招式</b>${sub(QUIPS.moves[Growth.moveOf(p)].name)}</button>
    </div>
    ${TEST_TOOLS ? `<div class="pn-testbar"><span>测试用</span><button class="btn sm" type="button" data-test="up" ${r.next === null ? "disabled" : ""}>升一级</button><button class="btn sm" type="button" data-test="down" ${r.i === 0 ? "disabled" : ""}>降一级</button><button class="btn sm ghost" type="button" data-test="reset" ${r.i === 0 ? "disabled" : ""}>回到炼气</button></div>` : ""}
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
    if (i > r.i) return `<div class="pn-move lock" data-play="${i}" role="button" tabindex="0" title="还没解锁，点一下看演示"><em>还差 ${(Growth.REALMS[i][1] - p.xp).toLocaleString()} 修为</em>${body}</div>`;
    return `<div class="pn-move ${i === picked ? "now" : ""}" data-pick-move="${i}" role="button" tabindex="0" title="点一下看演示"><em>${moveTag(i, using, picked)}</em>${body}</div>`;
  }).join("");
  return `<div class="pn-dialog" data-close><div class="pn-panel moves"><h2>招式</h2><p>打招呼、按住头像、打开聊天窗，都用现在这一招。点一招看演示，点“好了”才换上。</p><div class="pn-moves">${cells}</div>
    <div class="pn-foot"><span class="grow"></span><button class="btn" type="button" data-close>取消</button><button class="btn primary" type="button" data-move-ok>好了</button></div></div></div>`;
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
function memDel(key) {
  return `<button type="button" class="pn-mt-del" data-mem-del="${esc(key)}" aria-label="删除">${icon("trash")}</button>`;
}
function lessonRows(sel) {  // 表格内容（搜索时只换这一块，不重画输入框）
  const m = S.mem, g = memGroups(m), by = memCats(m);
  const q = (S.memQ || "").trim();
  let store, items, fields;
  if (sel === "new") {
    const rows = m.pending.filter((d) => !q || `${d.situation}${d.action}`.includes(q)).map((d) => `<tr>
      <td class="s">${memHit(d.situation)}<small>${esc((d.programs || []).map(memShort).join("、"))}都遇到过</small></td><td class="ar">→</td><td class="a">${memHit(d.action)}</td><td class="n"></td>
      <td class="d"><span class="pn-mt-pick"><button type="button" class="btn" data-mem-reject="${esc(d.category)}" data-i="${d.i}">不要</button><button type="button" class="btn primary" data-mem-keep="${esc(d.category)}" data-i="${d.i}">留下</button></span></td></tr>`);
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
    const head = titled ? `<tr class="pn-mt-g"><td colspan="5"><button type="button" data-mem-fold="${esc(`${sel}|${f}`)}">${icon("chevron", fold ? "" : "open")}${esc(f)}<i>${groups[f].length}</i></button></td></tr>` : "";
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
  return `<th class="sortable${on ? " on" : ""}${by === "n" ? " num" : ""}"><button type="button" data-mem-sort="${by}">${label}${on ? icon("chevron", S.memSort.dir < 0 ? "" : "up") : ""}</button></th>`;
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
  return view ? `<button type="button" class="pn-th-view" data-thing-view="${esc(view)}" aria-label="看大图">${pic}</button>` : pic;
}
// 看大图（lightbox）：页面中间一张大图，背景变暗；一家有好几种样子时左右翻，下面一排能直接点；拆成单独一类的按钮也在这里
function thingLightbox() {
  const v = S.thingView;
  if (!v || !S.mem) return "";
  const x = (S.mem.things || []).find((t) => t.program === v.program && t.id === v.id);
  if (!x) { S.thingView = null; return ""; }
  const looks = x.looks || [], i = Math.min(v.i, looks.length - 1), lk = looks[i], many = looks.length > 1;
  const strip = many ? `<div class="pn-lb-strip">${looks.map((l, n) => `<button type="button" class="${n === i ? "on" : ""}" data-thing-go="${n}" aria-label="第 ${n + 1} 种">${thingPic(l)}</button>`).join("")}</div>` : "";
  const nav = (d, ic, label) => many ? `<button type="button" class="pn-lb-nav ${d < 0 ? "prev" : "next"}" data-thing-step="${d}" aria-label="${label}">${icon("chevron", ic)}</button>` : "";
  return `<div class="pn-lb" role="dialog" aria-label="看大图"><div class="pn-lb-box">
    <button type="button" class="pn-lb-x" data-thing-close aria-label="关掉">${icon("x")}</button>
    <div class="pn-lb-stage">${nav(-1, "", "上一种")}${thingPic(lk, "lg")}${nav(1, "", "下一种")}</div>
    <div class="pn-lb-cap"><b>${esc(x.name || "没起名的东西")}</b><span>${esc(x.kind)}</span><span>${many ? `第 ${i + 1} / ${looks.length} 种 · ` : ""}碰过 ${lk.n || 0} 回</span></div>
    ${strip}${many ? `<button type="button" class="btn" data-thing-split="${esc(`${x.program}|${x.id}|${lk.sig}`)}">把这一种单独拿出来</button>` : ""}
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
  let html = `<tr class="pn-mt-g"><td colspan="5"><button type="button" data-mem-fold="${esc(rootKey)}">${icon("chevron", rootFold ? "" : "open")}${THING_ROOT}<i>${list.length}</i></button></td></tr>`;
  if (rootFold) return html;
  const kinds = (S.mem.thing_kinds || []);
  const howOf = (k) => kinds.find((x) => x.kind === k)?.how || "";
  for (const kind of THING_ORDER) {
    const rows = list.filter((x) => x.kind === kind).sort((a, b) => (b.touched || 0) - (a.touched || 0));
    if (!rows.length) continue;
    const key = `${sel}|thing:${kind}`, fold = thingFolded(key, kind) && !q;
    html += `<tr class="pn-mt-g sub"><td colspan="5"><button type="button" data-mem-fold="${esc(key)}">${icon("chevron", fold ? "" : "open")}${esc(kind)}<i>${rows.length}</i></button></td></tr>`;
    if (fold) continue;
    html += rows.map((x) => {
      const key2 = `~${program}|${x.id}`, looks = x.looks || [], fam = looks.length > 1, open = fam && S.thingOpen.has(key2);
      const editing = S.memEdit === `${key2}#name`;
      const name = x.name || "没起名的东西";
      const nameHtml = editing ? `<textarea class="pn-mt-ed" data-mem-field="name" rows="1">${esc(x.name || "")}</textarea>`
        : `<span class="pn-th-name" data-mem-cell="name" title="${esc(name)}">${memHit(name)}</span>`;
      const caret = fam ? `<button type="button" class="pn-th-car" data-thing-open="${esc(key2)}" aria-label="${open ? "收起" : "展开"}">${icon("chevron", open ? "open" : "")}</button>` : `<span class="pn-th-car"></span>`;
      const pics = `<span class="pn-th-pics">${looks.slice(0, 3).map((lk, n) => thingPic(lk, false, `${program}|${x.id}|${n}`)).join("")}${looks.length > 3 ? `<i>+${looks.length - 3}</i>` : ""}</span>`;  // 等距叠三张，最前面是碰得最多的那种；多的写 +N，点开看全部
      const picking = S.thingPick === key2;
      const menu = picking ? `<div class="menu pn-th-menu" role="listbox">${kinds.map((k) => `<button type="button" class="ctx-item dd-item ${k.kind === x.kind ? "on" : ""}" role="option" data-thing-set="${esc(k.kind)}"><span><b>${esc(k.kind)}</b><small>${esc(k.how)}</small></span>${k.kind === x.kind ? icon("check") : ""}</button>`).join("")}</div>` : "";
      const chip = `<span class="pn-th-k"><button type="button" class="pn-th-chip${picking ? " on" : ""}" data-thing-kind="${esc(key2)}">${esc(x.kind)}${icon("chevron", "open")}</button>${menu}</span>`;
      const n = x.touched || 0;
      let tr = `<tr class="pn-th-r${editing ? " editing" : ""}" data-mem-row="${esc(key2)}"><td class="s th${editing ? " editing" : ""}">${caret}${pics}${nameHtml}</td><td class="ar">→</td>
        <td class="a th"><div class="pn-th-a">${chip}<span class="pn-th-how" title="${esc(x.how || howOf(x.kind))}">${thingHow(x.how || howOf(x.kind))}</span></div></td>
        <td class="n${n >= 3 ? " many" : ""}">${n ? `${n} 回` : "—"}</td><td class="d"><div class="pn-mt-end">${memWhen(x.created || x.last_seen, x.last_seen)}${memDel(key2)}</div></td></tr>`;
      if (open) {
        tr += `<tr class="pn-th-x"><td colspan="5"><div class="pn-th-tiles">${looks.map((lk, n) => `<button type="button" class="pn-th-tile" data-thing-view="${esc(`${program}|${x.id}|${n}`)}">${thingPic(lk, true)}<span>${lk.n || 0} 回</span></button>`).join("")}</div><p>点图看大图，某一种特殊可以在大图下面把它单独拿出来</p></td></tr>`;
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
  const head = `<tr class="pn-mt-g"><td colspan="5"><button type="button" data-mem-fold="${esc(key)}">${icon("chevron", fold ? "" : "open")}纪录<i>${rows.length}</i></button></td></tr>`;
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
    : `<button type="button" class="pn-ab-add" data-mem-adding>＋ 告诉它一件事</button>`;
  return rows + (q ? "" : add);
}
function memSearch(ph) {
  return `<label class="pn-mt-q">${icon("search")}<input id="mem-q" type="text" placeholder="${ph}" value="${esc(S.memQ || "")}" autocomplete="off">
    <button type="button" class="pn-mt-clr" data-mem-clear ${S.memQ ? "" : "hidden"} aria-label="清空">${icon("x")}</button></label>`;
}
function treeHtml(m, g, by, sel) {
  const t = memTree(m, g, by), aq = (S.memAppQ || "").trim();
  const item = (key, mark, label, count, depth, caret = "") => `<div class="pn-ms-it ${sel === key ? "on" : ""}" style="--d:${depth}">${caret}<button type="button" data-mem-sel="${esc(key)}">${mark}<span>${esc(label)}</span>${count ? `<i>${count}</i>` : ""}</button></div>`;
  if (aq) {  // 搜应用：只列名字里带这几个字的应用
    const hits = Object.keys(g.apps).filter((n) => memShort(n).includes(aq));
    return hits.map((n) => item(`app:${n}`, memMark(n), memShort(n), memCount(g, n), 0)).join("") || `<p class="pn-ms-none">没有叫「${esc(aq)}」的应用</p>`;
  }
  const node = (k, depth) => {
    if (!t.has(k)) return "";
    const c = by[k], open = !S.memTreeFold.has(k);
    const caret = `<button type="button" class="pn-ms-car" data-mem-tree="${esc(k)}" aria-label="${open ? "收起" : "展开"}">${icon("chevron", open ? "open" : "")}</button>`;
    const own = g.cats[k]?.length || 0;
    const head = own
      ? item(`cat:${k}`, "", memName(c), own, depth, caret)
      : `<div class="pn-ms-it plain" style="--d:${depth}">${caret}<button type="button" data-mem-tree="${esc(k)}"><span>${esc(memName(c))}</span></button></div>`;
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
  const tabs = `<div class="pn-mem-tabs" role="tablist"><button type="button" role="tab" class="${tab === "about" ? "on" : ""}" data-mem-tab="about">关于你</button>
    <button type="button" role="tab" class="${tab === "skill" ? "on" : ""}" data-mem-tab="skill">学会的本事${m.pending.length ? `<i class="pn-mem-dot"></i>` : ""}</button></div>`;
  let body;
  if (tab === "about") {
    const rows = aboutRows();
    body = rows
      ? `<div class="pn-mem-main full">${memSearch("搜你说过的事")}<div class="pn-ab" id="mem-rows">${rows}</div></div>`
      : `<div class="pn-mem-main full"><div class="pn-ab-empty">${icon("chat")}<b>还没记住你的事</b><p>跟它聊天时说的喜好、习惯、身边的人，会记在这里。<br>比如「回复别太长」「给张三发消息前先问我」。</p><button type="button" class="btn" data-mem-adding>＋ 告诉它一件事</button></div></div>`;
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
  return `<div class="pn-dialog" data-close><div class="pn-panel pn-edit pn-mem-panel"><div class="pn-mem-top"><h2>记忆</h2>${tabs}</div>
    ${body}
    <div class="pn-foot"><span class="grow"></span><button class="btn primary" type="button" data-close>好了</button></div></div>${thingLightbox()}</div>`;
}
function memMore(g, sel) {  // 标题右边的「⋯」：点开是菜单，里面删除这个应用的全部记忆（只有选中的是应用才有）
  if (!sel?.startsWith("app:")) return "";
  const n = sel.slice(4);
  const menu = S.memMenu === n
    ? `<div class="menu pn-mem-menu" role="menu"><button type="button" class="ctx-item danger" role="menuitem" data-mem-forget="${esc(n)}" data-count="${memCount(g, n)}">${icon("trash")}<span>删除</span><i></i></button></div>`
    : "";
  return `<span class="pn-mem-more"><button type="button" class="icon-btn" data-mem-more="${esc(n)}" title="更多" aria-label="更多" aria-expanded="${S.memMenu === n}">${icon("more")}</button>${menu}</span>`;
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
  if (S.dialog === "edit") return `<div class="pn-dialog" data-close><div class="pn-panel pn-edit ${S.edit === "voice" ? "voice" : ""}"><h2>${EDIT_TITLE[S.edit]}</h2><div class="pn-edit-body">${editBody(p, S.edit)}</div><div class="pn-foot"><span class="grow"></span><button class="btn primary" type="button" data-close>好了</button></div></div></div>`;
  if (S.dialog === "moves") return movesDialog(p, r);
  if (S.dialog !== "portrait") return "";
  return `<div class="pn-dialog" data-close><div class="pn-panel wide"><article class="pn-card pn-l${r.i} small">${Growth.portrait(p)}${CARD_UPLOAD}<div class="pn-plate"><span class="pn-realm">${r.label}</span><h1>${esc(p.name)}</h1></div></article>
    <section><h2>换形象</h2>${portraitChooser(p)}
      <div class="pn-foot"><span class="grow"></span><button class="btn" type="button" data-close>取消</button><button class="btn primary" type="button" data-portrait-ok>好了</button></div></section></div></div>`;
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
// 二维码占位：样子像，但扫不出东西。有了公开页面再换成真的
function drawFakeQr(g, x, y, size) {
  const n = 25, cell = (size - 12) / n, r = seeded("赛博打工人");
  g.fillStyle = "#fff"; g.fillRect(x, y, size, size);
  g.fillStyle = "#111";
  const finder = (cx, cy) => (cx < 8 && cy < 8) || (cx > n - 9 && cy < 8) || (cx < 8 && cy > n - 9);
  for (let cy = 0; cy < n; cy++) {
    for (let cx = 0; cx < n; cx++) {
      if (!finder(cx, cy) && r() < 0.48) g.fillRect(x + 6 + cx * cell, y + 6 + cy * cell, cell + 0.3, cell + 0.3);
    }
  }
  [[0, 0], [n - 7, 0], [0, n - 7]].forEach(([cx, cy]) => {
    const px = x + 6 + cx * cell, py = y + 6 + cy * cell;
    g.fillStyle = "#111"; g.fillRect(px, py, cell * 7, cell * 7);
    g.fillStyle = "#fff"; g.fillRect(px + cell, py + cell, cell * 5, cell * 5);
    g.fillStyle = "#111"; g.fillRect(px + cell * 2, py + cell * 2, cell * 3, cell * 3);
  });
}
// 晒图的画面，每个境界照人设页的舞台画，只有头像不变灰（晒图要好看，人设页的炼气才是灰的）：炼气素净；筑基绿光；金丹一道、元婴两道金环；化神金圈，光芒在圈里；飞升长光和翅膀
// 晒图 1080×1440（3:4）：小红书竖图的标准比例，朋友圈、微博也不变形。下面的坐标都按 750×1000 写，画的时候放大
const SHARE_PX = 1080, SHARE_W = 750, SHARE_H = 1000;
const SHARE_X = 375, SHARE_Y = 270;
function shareGlow(g, x, y, rx, ry, rgb, alpha) {
  g.save();
  g.translate(x, y);
  g.scale(1, ry / rx);
  const r = g.createRadialGradient(0, 0, 0, 0, 0, rx);
  r.addColorStop(0, `rgba(${rgb},${alpha})`);
  r.addColorStop(1, `rgba(${rgb},0)`);
  g.fillStyle = r;
  g.fillRect(-rx, -rx, rx * 2, rx * 2);
  g.restore();
}
function shareOrbit(g, rx, ry, color) {
  g.save();
  g.lineWidth = 2.5;
  g.strokeStyle = color;
  g.shadowBlur = 14;
  g.shadowColor = color;
  g.beginPath();
  g.ellipse(SHARE_X, SHARE_Y + 6, rx, ry, 0, 0, Math.PI * 2);
  g.stroke();
  g.restore();
}
// 光芒从头像往外射，在标题之前淡完：单独画一层再盖上去，不然会漏到下面的字上
function shareRays(g, rgb, alpha) {
  const R = 470, n = 24;
  const o = document.createElement("canvas");
  o.width = g.canvas.width;
  o.height = g.canvas.height;
  const k = o.getContext("2d");
  const zoom = SHARE_PX / SHARE_W;
  k.scale(zoom, zoom);
  const wedge = (r, t, w) => {
    k.beginPath();
    k.moveTo(0, 0);
    k.lineTo(r * Math.cos(t - w), r * Math.sin(t - w));
    k.lineTo(r * Math.cos(t + w), r * Math.sin(t + w));
    k.closePath();
    k.fill();
  };
  k.translate(SHARE_X, SHARE_Y);
  const body = k.createRadialGradient(0, 0, 150, 0, 0, R);
  body.addColorStop(0, `rgba(${rgb},${alpha})`);
  body.addColorStop(0.55, `rgba(${rgb},${alpha * 0.55})`);
  body.addColorStop(1, `rgba(${rgb},0)`);
  k.fillStyle = body;
  for (let i = 0; i < n; i += 2) wedge(R, i / n * Math.PI * 2, Math.PI / n);
  k.setTransform(zoom, 0, 0, zoom, 0, 0);
  k.globalCompositeOperation = "destination-in";
  const mask = k.createLinearGradient(0, 400, 0, 500);
  mask.addColorStop(0, "#000");
  mask.addColorStop(1, "transparent");
  k.fillStyle = mask;
  k.fillRect(0, 0, SHARE_W, SHARE_H);
  g.drawImage(o, 0, 0, SHARE_W, SHARE_H);
}
function shareWing(g, side) {
  g.save();
  g.translate(SHARE_X + side * 57, SHARE_Y + 6);
  g.scale(side * 5.2, 5.2);
  g.shadowBlur = 14;
  g.shadowColor = "rgba(150,180,255,.7)";
  [[40, 35, 6], [26, 33, 6.5], [11, 29, 6.5], [-5, 24, 6], [-22, 17, 5]].forEach(([a, l, r]) => {
    g.save();
    g.rotate(-a * Math.PI / 180);
    const f = g.createLinearGradient(0, 0, l, 0);
    f.addColorStop(0, "#fff");
    f.addColorStop(0.7, "#e6f0ff");
    f.addColorStop(1, "#c4bcff");
    g.fillStyle = f;
    g.beginPath();
    g.ellipse(l / 2, 0, l / 2, r, 0, 0, Math.PI * 2);
    g.fill();
    g.restore();
  });
  g.restore();
}
function shareStage(g, level, light) {
  const gold = light ? "#c9920f" : "#e8b64c";
  const violet = light ? "170,130,255" : "150,100,255", blue = light ? "110,180,255" : "70,130,240", green = light ? "47,201,142" : "52,211,153";
  if (level >= 2) shareGlow(g, 90, 60, 430, 300, violet, [0, 0, 0.28, 0.5, 0.5, 0.6][level]);
  if (level >= 3) shareGlow(g, 690, 160, 400, 280, blue, [0, 0, 0, 0.42, 0.2, 0.5][level]);
  if (level === 1) shareGlow(g, SHARE_X, 280, 310, 230, green, 0.3);
  if (level >= 1 && level <= 3) shareGlow(g, SHARE_X, 400, 156, 31, green, level === 1 ? 0.55 : 0.4);
  if (level === 2) shareOrbit(g, 185, 44, gold);
  if (level === 3) { shareOrbit(g, 262, 70, gold); shareOrbit(g, 189, 46, gold); }
  if (level === 4) {  // 和人设页一样：光芒都在金圈里面
    const r = 170, step = 20, wide = 8;  // 和舞台一样：每 20 度一道，每道 8 度
    g.save();
    g.beginPath();
    g.arc(SHARE_X, SHARE_Y, r, 0, Math.PI * 2);
    g.clip();
    g.fillStyle = light ? "rgba(214,150,20,.5)" : "rgba(232,182,76,.5)";
    for (let d = 0; d < 360; d += step) {
      const t = d * Math.PI / 180, w = wide / 2 * Math.PI / 180;
      g.beginPath();
      g.moveTo(SHARE_X, SHARE_Y);
      g.lineTo(SHARE_X + r * Math.cos(t - w), SHARE_Y + r * Math.sin(t - w));
      g.lineTo(SHARE_X + r * Math.cos(t + w), SHARE_Y + r * Math.sin(t + w));
      g.closePath();
      g.fill();
    }
    g.restore();
    g.save();
    g.lineWidth = 6;
    g.strokeStyle = gold;
    g.shadowBlur = 40;
    g.shadowColor = gold;
    g.beginPath();
    g.arc(SHARE_X, SHARE_Y, r, 0, Math.PI * 2);
    g.stroke();
    g.restore();
  }
  if (level === 5) {
    shareRays(g, light ? "165,125,245" : "255,235,170", light ? 0.36 : 0.34);
    shareWing(g, -1);
    shareWing(g, 1);
  }
}
// 深色、浅色都适配。d.level：人设页的晒图，跟境界变；新手测试结束那张没有 level，内容始终是最初的样子
async function drawShare(d) {
  const level = d.level ?? null, light = document.documentElement.dataset.theme === "light";
  const ink = light ? "33,29,22" : "255,255,255";
  const W = SHARE_W, H = SHARE_H, gold = light ? "#a97b12" : "#e8b64c", font = '"PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
  const c = document.createElement("canvas");
  c.width = SHARE_PX; c.height = SHARE_PX * H / W;
  const g = c.getContext("2d");
  g.scale(SHARE_PX / W, SHARE_PX / W);
  const bg = g.createLinearGradient(0, 0, W * 0.4, H);
  bg.addColorStop(0, light ? "#fff4d9" : "#2c1f4d"); bg.addColorStop(0.72, light ? "#f8f6f1" : "#0d0e10");
  g.fillStyle = bg; g.fillRect(0, 0, W, H);
  const glow = g.createRadialGradient(W / 2, SHARE_Y + 10, 20, W / 2, SHARE_Y + 10, 310);
  glow.addColorStop(0, `rgba(232,182,76,${level === null ? 0.38 : [0, 0, 0.26, 0.3, 0.4, 0.4][level]})`); glow.addColorStop(1, "rgba(232,182,76,0)");
  g.fillStyle = glow; g.fillRect(0, 0, W, 660);
  if (level !== null) shareStage(g, level, light);
  g.textBaseline = "alphabetic";
  g.fillStyle = `rgba(${ink},.8)`; g.font = `30px ${font}`; g.textAlign = "left";
  g.fillText("🤖 赛博打工人", 54, 66);
  g.textAlign = "center";
  if (d.portrait?.startsWith("data:")) {
    const img = await new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = no; i.src = d.portrait; });
    g.save(); g.beginPath(); g.arc(W / 2, SHARE_Y, 138, 0, Math.PI * 2); g.clip();
    const s = Math.max(276 / img.width, 276 / img.height);
    g.drawImage(img, W / 2 - img.width * s / 2, SHARE_Y - img.height * s / 2, img.width * s, img.height * s);
    g.restore();
  } else {
    g.font = `210px "Apple Color Emoji", "Segoe UI Emoji", "Noto Color Emoji", ${font}`;
    g.fillStyle = "#fff"; g.fillText(d.portrait || "🤖", W / 2, SHARE_Y + 74);
  }
  g.fillStyle = gold; g.font = `bold 78px ${font}`;
  let size = 78;
  while (g.measureText(d.type).width > W - 90 && size > 40) { size -= 4; g.font = `bold ${size}px ${font}`; }
  g.fillText(d.type, W / 2, 520);
  g.fillStyle = `rgb(${ink})`; g.font = `33px ${font}`;
  let y = 586;
  wrapText(g, d.summary, W - 120).slice(0, 3).forEach((t) => { g.fillText(t, W / 2, y); y += 44; });
  if (d.verdict) {
    g.fillStyle = gold; g.font = `29px ${font}`;
    y += 2;
    wrapText(g, d.verdict, W - 120).slice(0, 2).forEach((t) => { g.fillText(t, W / 2, y); y += 38; });
  }
  y = Math.max(y + 16, 690);
  d.marks.slice(0, 3).forEach(([name, n]) => {
    g.textAlign = "left"; g.fillStyle = `rgba(${ink},.85)`; g.font = `31px ${font}`; g.fillText(name, 70, y);
    g.textAlign = "right"; g.font = `33px ${font}`;
    g.fillStyle = `rgba(${ink},.22)`; g.fillText("★★★★★", W - 70, y);
    const full = g.measureText("★★★★★").width, part = full * n / 5;
    g.save(); g.beginPath(); g.rect(W - 70 - full, y - 40, part, 56); g.clip();
    g.fillStyle = gold; g.fillText("★★★★★", W - 70, y); g.restore();
    y += 44;
  });
  g.textAlign = "left"; g.fillStyle = `rgb(${ink})`; g.font = `bold ${level === null ? 36 : 34}px ${font}`; g.fillText(level === null ? "快来领取你的赛博牛马" : QUIPS.shareCard.lines[level], 70, H - 92);
  g.fillStyle = `rgba(${ink},.65)`; g.font = `27px ${font}`; g.fillText(level === null ? "扫码看看你是哪种牛马" : QUIPS.shareCard.invite, 70, H - 48);
  drawFakeQr(g, W - 70 - 124, H - 164, 124);
  return c;
}
function shareDialog() {
  return `<div class="pn-dialog" data-close><div class="pn-panel pn-share"><h2>晒一下</h2><div class="pn-share-pic">${S.shareUrl ? `<img src="${S.shareUrl}" alt="分享图">` : ""}</div>
    <div class="pn-foot"><button class="btn ghost" type="button" data-close>算了</button><span class="grow"></span><button class="btn" type="button" data-share-copy>复制图片</button><button class="btn primary" type="button" data-share-save>保存图片</button></div></div></div>`;
}
async function openShare() {
  S.dialog = "share";
  try {
    S.shareCanvas = await drawShare(shareData());
    S.shareUrl = S.shareCanvas.toDataURL("image/png");
  } catch (e) {
    S.dialog = null;
    toast("分享图没做出来：换一张形象再试试", true);
  }
  render();
}
function saveShare() {
  const a = document.createElement("a");
  a.href = S.shareUrl;
  a.download = `赛博打工人-${shareData().type}.png`;
  a.click();
  toast("图片已保存，去发朋友圈吧", "info");
}
async function copyShare() {
  try {
    const blob = await new Promise((ok) => S.shareCanvas.toBlob(ok, "image/png"));
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    toast("图片已复制，快去分享吧", "info");
  } catch (e) {
    toast("这个浏览器不让复制图片：点「保存图片」吧", true);
  }
}

/* ---------- 操作 ---------- */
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
  else if ("wizPaste" in d) { w.paste = ""; w.quip = ""; }
  else if ("wizSteps" in d) { w.paste = null; w.pasted = false; }
  else if ("wizDone" in d) { w.pasted = true; w.step = STEPS.findIndex((st) => st.group === "怎么做事"); w.quip = ""; }  // 贴的话看得出怎么说话，怎么做事还得答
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
MAIN.addEventListener("click", (e) => {
  if (e.target.closest("[data-wiz-skip]")) localStorage.setItem("cw.persona.skip", "1");
  const cell = e.target.closest("[data-mem-cell]");
  if (cell && !cell.querySelector(".pn-mt-ed")) {  // 点那段字 = 就地改这一格
    const row = cell.closest("[data-mem-row]");
    if (row) { S.memEdit = `${row.dataset.memRow}#${cell.dataset.memCell}`; render(); memFocusEdit(); return; }
  }
  const t = e.target.closest("button, [data-slot-edit], [data-close], [data-play], [data-pick-move], .pn-ladder");
  if (S.thingPick && clickedOutside(e, ".pn-th-k")) { S.thingPick = null; memRefreshRows(); }  // 点别处：收起类别菜单
  if (S.thingView && e.target.classList?.contains("pn-lb") && backdropClick(e, e.target)) { S.thingView = null; render(); return; }  // 点大图外面的暗处：关掉
  if (S.memMenu && clickedOutside(e, ".pn-mem-more")) {  // 点别处：收起「⋯」菜单；点的是按钮就接着做那个按钮的事
    S.memMenu = null;
    render();
    if (!t?.matches("button")) return;
  }
  if (!t) return;
  const d = t.dataset;
  if (d.thingKind !== undefined) { S.thingPick = S.thingPick === d.thingKind ? null : d.thingKind; memRefreshRows(); return; }
  if (d.thingSet !== undefined && S.thingPick) {
    const key = S.thingPick, cut = key.lastIndexOf("|");
    S.thingPick = null;
    memDo("PUT", `/api/memory/things/${encodeURIComponent(key.slice(1, cut))}/${encodeURIComponent(key.slice(cut + 1))}`, { kind: d.thingSet });
    return;
  }
  if (d.thingView !== undefined) {
    const [program, id, i] = d.thingView.split("|");
    S.thingView = { program, id, i: Number(i) || 0 }; render(); return;
  }
  if (S.thingView && d.thingStep !== undefined) { thingStep(Number(d.thingStep)); return; }
  if (S.thingView && d.thingGo !== undefined) { S.thingView.i = Number(d.thingGo); render(); return; }
  if ("thingClose" in d) { S.thingView = null; render(); return; }
  if (d.thingOpen !== undefined) { S.thingOpen.has(d.thingOpen) ? S.thingOpen.delete(d.thingOpen) : S.thingOpen.add(d.thingOpen); memRefreshRows(); return; }
  if (d.thingSplit !== undefined) {
    const [program, id, ...sig] = d.thingSplit.split("|");
    S.thingView = null;
    memDo("POST", `/api/memory/things/${encodeURIComponent(program)}/${encodeURIComponent(id)}/split?sig=${encodeURIComponent(sig.join("|"))}`);
    return;
  }
  if ("close" in d) {
    if (t.classList.contains("pn-dialog") && !backdropClick(e, t)) return;  // 遮罩：按下和松开都在暗处才关
    dropPortraitChange();
    S.dialog = null; S.movePick = null; render();
    return;
  }
  if ("share" in d) { openShare(); return; }
  if (d.memTab !== undefined) { S.memTab = d.memTab; S.memQ = ""; S.memEdit = null; S.memAdding = false; render(); return; }
  if (d.memSel !== undefined) { S.memSel = d.memSel; S.memQ = ""; S.memEdit = null; S.memMenu = null; render(); document.querySelector(".pn-mt-b")?.scrollTo(0, 0); return; }
  if (d.memTree !== undefined) { S.memTreeFold.has(d.memTree) ? S.memTreeFold.delete(d.memTree) : S.memTreeFold.add(d.memTree); memRefreshTree(); return; }
  if (d.memSort !== undefined) {
    S.memSort = S.memSort.by === d.memSort ? { by: d.memSort, dir: -S.memSort.dir } : { by: d.memSort, dir: -1 };
    render(); return;
  }
  if (d.memFold !== undefined) { S.memFold.has(d.memFold) ? S.memFold.delete(d.memFold) : S.memFold.add(d.memFold); memRefreshRows(); return; }
  if ("memClear" in d) { S.memQ = ""; const q = document.getElementById("mem-q"); if (q) { q.value = ""; q.focus(); } memRefreshRows(); return; }
  if (d.memDel !== undefined) {
    const [store, i] = [d.memDel.slice(0, d.memDel.lastIndexOf("|")), d.memDel.slice(d.memDel.lastIndexOf("|") + 1)];
    const url = store === "about" ? `/api/memory/about/${i}`
      : store.startsWith("~") ? `/api/memory/things/${encodeURIComponent(store.slice(1))}/${encodeURIComponent(i)}`
      : `/api/memory/lessons/${encodeURIComponent(store)}/${i}`;
    confirmClick(t, "再点一下删除", () => memDo("DELETE", url));
    return;
  }
  if (d.memMore !== undefined) { S.memMenu = S.memMenu === d.memMore ? null : d.memMore; render(); return; }
  if (d.memForget !== undefined) {
    confirmClick(t, `确认删除这个应用的 ${d.count} 条记忆？`, () => (S.memMenu = null, memDo("DELETE", `/api/memory/apps/${encodeURIComponent(d.memForget)}`)));
    return;
  }
  if ("memAdding" in d) { S.memAdding = true; render(); document.getElementById("mem-input")?.focus(); return; }
  if (d.memKeep !== undefined) { memDo("POST", `/api/memory/pending/${encodeURIComponent(d.memKeep)}/${d.i}/keep`); return; }
  if (d.memReject !== undefined) { memDo("DELETE", `/api/memory/pending/${encodeURIComponent(d.memReject)}/${d.i}`); return; }
  if ("shareSave" in d) { saveShare(); return; }
  if ("shareCopy" in d) { copyShare(); return; }
  if (d.test) { testLevel(d.test === "up" ? 1 : d.test === "down" ? -1 : "reset"); return; }
  if ("log" in d) { S.logOpen = !S.logOpen; render(); return; }
  if (d.ptab) { S.portraitTab = d.ptab; render(); return; }
  if ("portraitUndo" in d) { undoUpload(); return; }
  if ("portraitOk" in d) { S.portraitOpen = null; S.dialog = null; render(); return; }
  if (d.portrait) { setPortrait(d.portrait); return; }
  if (d.play !== undefined) {
    const p = Growth.load();
    Greet.demo(Number(d.play), p.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : esc(p.portrait || "🤖"));
    return;
  }
  if (d.pickMove !== undefined) {  // 只是试：点「好了」才换上，所以直接改样子，不存
    S.movePick = Number(d.pickMove);
    const p = Growth.load(), using = Growth.moveOf(p);
    document.querySelectorAll("[data-pick-move]").forEach((n) => {
      const i = Number(n.dataset.pickMove);
      n.classList.toggle("now", i === S.movePick);
      n.querySelector("em").textContent = moveTag(i, using, S.movePick);
    });
    Greet.demo(S.movePick, p.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : esc(p.portrait || "🤖"));
    return;
  }
  if ("moveOk" in d) {
    const i = S.movePick;
    S.dialog = null;
    S.movePick = null;
    if (i === null || i === undefined) render();
    else update((p) => { p.move = i; });
    return;
  }
  if (d.dialog) { if (d.dialog === "memory") { S.memEdit = null; S.memAdding = false; S.memQ = ""; S.memAppQ = ""; } S.dialog = d.dialog; S.movePick = null; S.portraitOpen = d.dialog === "portrait" ? Growth.load().portrait : null; S.portraitTab = "推荐给你"; render(); return; }
  if (S.wiz) return wizClick(t);
  if ("retest" in d) { confirmClick(t, QUIPS.retest.confirm, () => { clearDraft(); location.href = "/init?reset=1"; }); return; }
  if (d.setGender) { update((p) => { p.gender = d.setGender; }); return; }
  if (d.setAge) { update((p) => { p.age = d.setAge; }); return; }
  if (d.slotEdit) { S.slotEdit = d.slotEdit; S.adding = null; render(); const box = document.getElementById("slot-edit"); fitInput(box); box?.focus(); box?.select(); return; }
  if (d.edit) { S.dialog = "edit"; S.edit = d.edit; S.adding = null; S.slotEdit = null; render(); document.getElementById("edit-name")?.focus(); return; }
  if (d.stat) update((p) => { p[d.stat] = +d.v; });
  else if (d.remove) update((p) => { p[d.remove].splice(+d.i, 1); });
  else if (d.toggle) update((p) => { const l = p[d.toggle] || (p[d.toggle] = []); const i = l.indexOf(d.v); if (i >= 0) l.splice(i, 1); else l.push(d.v); });
  else if (d.pick) update((p) => { const l = p[d.pick] || (p[d.pick] = []); if (!l.includes(d.v)) l.push(d.v); });
  else if (d.adding) { S.adding = d.adding; S.slotEdit = null; render(); }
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
MAIN.addEventListener("input", (e) => {
  const t = e.target;
  if (S.wiz) queueMicrotask(saveDraft);
  if (t.id === "edit-name") { const v = t.value.trim(); if (v) { const c = Growth.load(); c.name = v; Growth.save(c); document.querySelector(".pn-who h1 button").textContent = v; } return; }
  if (t.id === "wiz-name") { S.wiz.name = t.value; document.querySelector("[data-wiz-next]").disabled = !wizOk(S.wiz); document.querySelector(".pn-wiz-card h1").textContent = t.value || "你的角色"; }
  else if (t.id === "wiz-people") S.wiz.people = t.value;
  else if (t.id === "wiz-paste") { S.wiz.paste = t.value; if (!e.isComposing) refreshPaste(); }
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
// 换形象的框：选了马上看到效果，点「取消」、按 Esc 或点框外面，回到打开时的形象
function dropPortraitChange() {
  if (S.dialog === "portrait" && S.portraitOpen) {
    const p = Growth.load();
    p.portrait = S.portraitOpen;
    Growth.save(p);
  }
  S.portraitOpen = null;
}
function setPortrait(value) {
  if (S.wiz) {
    if (value.startsWith("data:") && !S.wiz.portrait?.startsWith("data:")) S.wiz.portraitBefore = S.wiz.portrait;
    S.wiz.portrait = value;
    S.wiz.portraitSet = true;
    S.wiz.quip = QUIPS.lookOf[value] || react(S.wiz, QUIPS.look, value.slice(0, 40));  // 说的是点中的这个头像；自己传的图用通用那几句
    renderWizard();
  } else update((p) => { p.portrait = value; });
}
// 方块里改字时，下面那条线跟着字的长短走：输入框宽度量出来的字宽
const measure = document.createElement("canvas").getContext("2d");
function fitInput(box) {
  if (!box) return;
  const s = getComputedStyle(box);
  measure.font = `${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
  box.style.width = `${Math.ceil(measure.measureText(box.value || box.placeholder || " ").width) + 4}px`;
}
MAIN.addEventListener("input", (e) => { if (e.target.id === "slot-edit" && e.target.closest(".pn-slot")) fitInput(e.target); });
// 改一个已有的：空着、没改、和别的重了就收起，不动原来的
function commitSlotEdit(input) {
  const key = input.dataset.key, i = +input.dataset.i, v = input.value.trim();
  S.slotEdit = null;
  const list = Growth.load()[key] || [];
  if (v && v !== list[i] && !list.includes(v)) update((p) => { p[key][i] = v; });
  else render();
}
function commitSlot(input) {
  const key = input.dataset.add, v = input.value.trim();
  S.adding = null;
  if (v) update((p) => { if (!p[key].includes(v)) p[key].push(v); });
  else render();
}
MAIN.addEventListener("keydown", (e) => {
  const t = e.target;
  if (e.isComposing) return;
  if (t.id === "wiz-add") {
    if (e.key === "Enter") commitWizAdd(t);
    if (e.key === "Escape") { S.wiz.adding = null; renderWizard(); }
    return;
  }
  if (t.id === "slot-edit") {
    if (e.key === "Enter") commitSlotEdit(t);
    if (e.key === "Escape") { S.slotEdit = null; render(); }
    return;
  }
  if (t.id === "slot-input") {
    if (e.key === "Enter") commitSlot(t);
    if (e.key === "Escape") { S.adding = null; render(); }
  } else if (S.wiz && e.key === "Enter" && t.tagName === "INPUT" && wizOk(S.wiz)) {
    if (S.wiz.step === STEPS.length - 1) S.wiz.view = "profile";
    else S.wiz.step = stepFrom(S.wiz, 1);
    S.wiz.quip = "";
    renderWizard();
  }
});
// 点输入框以外的地方 = 保存（全站规矩：回车和点外面都算数，Esc 才是不改）；空着或者没改就收起
MAIN.addEventListener("focusout", (e) => {
  const t = e.target;
  if (t.id === "wiz-add" && S.wiz?.adding) { commitWizAdd(t); return; }
  if (t.id === "slot-input" && S.adding) commitSlot(t);
  if (t.id === "slot-edit" && S.slotEdit) commitSlotEdit(t);
  if (t.id === "mem-input" && S.memAdding) {
    const text = t.value.trim();
    S.memAdding = false;
    if (text) memDo("POST", "/api/memory/about", { content: text }); else render();
  }
  if (t.classList?.contains("pn-mt-ed") && t.id !== "mem-input" && S.memEdit) {
    const row = t.closest("[data-mem-row]");
    if (row && t.value.trim() && t.value !== t.defaultValue) memSaveRow(row);
    else { S.memEdit = null; render(); }
  }
});
function thingStep(d) {  // 大图里左右翻，到头了从另一头接上
  const x = (S.mem?.things || []).find((t) => t.program === S.thingView.program && t.id === S.thingView.id);
  const n = x?.looks?.length || 1;
  S.thingView.i = (S.thingView.i + d + n) % n; render();
}
document.addEventListener("keydown", (e) => {
  if (S.thingView && S.dialog === "memory") {  // 看大图时：Esc 先关大图，← → 翻
    if (e.key === "Escape") { S.thingView = null; render(); return; }
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); thingStep(e.key === "ArrowLeft" ? -1 : 1); return; }
  }
  if (e.key === "Escape" && S.dialog === "memory" && S.memMenu) { S.memMenu = null; render(); return; }  // 先收起「⋯」菜单
  if (e.key === "Escape" && S.dialog === "memory" && (S.memEdit || e.target.id === "mem-input")) {  // 先收起菜单 / 取消新增、改字，再按一次才关窗
    S.memEdit = null; S.memAdding = false; render(); return;
  }
  if (e.key === "Escape" && S.dialog) { dropPortraitChange(); S.dialog = null; S.movePick = null; render(); }
  if ((e.key === "Enter" || e.key === " ") && e.target.matches?.(".pn-move[role=button], .pn-ladder")) { e.preventDefault(); e.target.click(); }
  else if (e.key === "Escape" && S.logOpen) { S.logOpen = false; render(); }
});
// 点别处收起最近修炼
document.addEventListener("click", (e) => {
  if (S.logOpen && !S.dialog && clickedOutside(e, ".pn-side, [data-log]")) { S.logOpen = false; render(); }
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
const MAX_PORTRAIT = 1500000;
// 上传形象：缩小后存本机
MAIN.addEventListener("change", (e) => {
  if (!e.target.classList?.contains("portrait-file") || !e.target.files[0]) return;
  const img = new Image();
  img.onload = () => {
    const scale = Math.min(1, 640 / Math.max(img.width, img.height));
    const c = document.createElement("canvas");
    c.width = img.width * scale; c.height = img.height * scale;
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    URL.revokeObjectURL(img.src);
    const url = c.toDataURL("image/jpeg", 0.85);
    if (url.length > MAX_PORTRAIT) { toast("这张图太大，存不下：换一张小一点的", true); return; }
    setPortrait(url);
  };
  img.onerror = () => toast("这个文件打不开：换一张 PNG 或 JPG 图片", true);
  img.src = URL.createObjectURL(e.target.files[0]);
});

function startTour() {
  Tour.start([
    { el: ".pn-stage", title: "这是你的角色", body: "点形象可以换图，点名字可以改名字。进度条走满就能突破到下一个境界。" },
    { el: ".pn-ladder", title: "境界", body: "修为涨够就突破，每个境界解锁一招，点这里看。招式只是样子不同，能做的事不变。" },
    { el: ".pn-badge", title: "最近修炼", body: "点开看它最近学到了什么。你审核得越多，它学得越多。" },
    { el: ".pn-tiles", title: "角色设定", body: "点一块就能改，改完马上保存。「记忆」里是它记得的你和它学会的本事，解锁的招式也在这里换。" },
  ], "cw.tour.persona", () => render());
}

// 地址：/init 是初始化，只有测试；测完才进 /persona。还没有角色就进不了人格页
const params = new URLSearchParams(location.search);
const preview = params.get("preview");
if (preview === "gold") {
  const xp = Number(params.get("xp"));
  Growth.save({ ...structuredClone(SAMPLE), xp: Number.isFinite(xp) && xp > 0 ? xp : SAMPLE.xp });
}
if (preview === "new") { localStorage.removeItem(DRAFT_KEY); localStorage.removeItem("cw.persona"); localStorage.removeItem("cw.persona.skip"); Growth.renderPill(); }

const onInit = location.pathname === "/init";
const retesting = onInit && params.has("reset");
// 这个浏览器里还没有角色（换了浏览器、清过数据）：先问工作室要，有就不用重做测试
if (!Growth.load() && !preview) {
  try {
    const x = new XMLHttpRequest();
    x.open("GET", "/api/persona", false);  // 决定去哪个页面之前要知道：同步问一下，只在副本是空的时候
    x.send();
    const got = JSON.parse(x.responseText).persona;
    if (got) localStorage.setItem("cw.persona", JSON.stringify(got));
  } catch (e) { /* 问不到就当没有 */ }
}
const hasCharacter = !!Growth.load();
let goTo = null;
if (onInit) {
  if (hasCharacter && !retesting) goTo = "/persona";
  else if (retesting && !hasCharacter) goTo = "/init";
} else if (!hasCharacter) {
  goTo = params.has("home") && localStorage.getItem("cw.persona.skip") ? "/apps" : "/init";
} else if (preview || params.has("home")) {
  history.replaceState(null, "", "/persona");
}

if (goTo) {
  location.replace(goTo);
} else {
  connectEvents((ev) => { if (ev.type === "settings") Settings.applyRemote(ev); });
  hydrateIcons();
  if (onInit) document.title = "初始设定 · 赛博打工人";
  if (onInit) S.wiz = loadDraft(retesting);
  if (retesting && !S.wiz) startRetest();
  else render();
  // 助手改了人格（「换个温和点的语气」）：工作室推过来，页面跟着变；正在做测试、正在改一格字时不打断
  window.addEventListener("cw:persona", () => { if (!S.wiz && !S.slotEdit && !document.activeElement?.matches("input, textarea")) render(); });
  if (!onInit) {
    if (preview === "up") Growth.celebrate(Growth.load(), Math.max(0, Growth.realm(Growth.load().xp).i - 1));
    api("GET", "/api/apps").then((a) => {
      const apps = Array.isArray(a) ? a : a.apps || [];
      S.hasFlow = apps.some((x) => x.flows?.length);
      if (S.hasFlow && !S.dialog && !S.adding) render();
    }).catch(() => {});
    document.getElementById("btn-tour").addEventListener("click", startTour);
    const memTab = params.get("memory");  // 从助手的「记忆更新」点「管理记忆」过来：直接打开记忆
    if (memTab) {
      history.replaceState(null, "", "/persona");
      S.openMem = memTab === "skill" ? "skill" : "about";  // 记忆读回来再打开（loadMem）
    } else if (!Tour.seen("cw.tour.persona")) startTour();
  }
}
loadMem();
MAIN.addEventListener("keydown", (e) => {
  if (e.isComposing) return;
  if (e.target.id === "mem-input" && e.key === "Enter") {
    const text = e.target.value.trim();
    S.memAdding = false;
    if (text) memDo("POST", "/api/memory/about", { content: text }); else render();
    return;
  }
  const row = e.target.classList?.contains("pn-mt-ed") && e.target.closest("[data-mem-row]");
  if (row && e.key === "Enter" && !e.shiftKey) { e.preventDefault(); memSaveRow(row); }  // 回车保存，Shift+回车换行
});
MAIN.addEventListener("input", (e) => {
  if (e.target.classList?.contains("pn-mt-ed")) memGrow(e.target);
  if (e.isComposing) return;  // 输入法还在拼字：等 compositionend
  if (e.target.id === "mem-q") { S.memQ = e.target.value; memRefreshRows(); }
  if (e.target.id === "mem-appq") { S.memAppQ = e.target.value; memRefreshTree(); }
});
MAIN.addEventListener("compositionend", (e) => {
  if (e.target.id === "mem-q") { S.memQ = e.target.value; memRefreshRows(); }
  if (e.target.id === "mem-appq") { S.memAppQ = e.target.value; memRefreshTree(); }
});
