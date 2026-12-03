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
// 时间条一格的悬停提示
const hourTip = (h, on) => `${h}:00–${h + 1}:00 ${on ? "在线" : "不在线"}`;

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
  if (step.kind === "who") return `<h1>先认识一下你</h1><p class="pn-wiz-note">${esc(QUIPS.wizNote)}</p><input class="pn-name" id="wiz-name" maxlength="12" placeholder="给角色起个名字，比如：小张" value="${esc(w.name)}" autocomplete="off">
    <h4 class="pn-q-label">性别</h4>${picker(GENDERS, w.gender, "wiz-gender")}
    <h4 class="pn-q-label">年龄段</h4>${picker(AGES, w.age, "wiz-age")}`;
  if (step.kind === "look") return `<h1>给${esc(w.name.trim() || "它")}挑个形象</h1>${portraitChooser({ type: Object.keys(w.answers || {}).length ? typeOf(w).code : undefined, portrait: wizPortrait(w), gender: w.gender, age: w.age })}
    ${wizPortrait(w).startsWith("data:") ? `<button class="btn pn-upload" type="button" data-ui="pick" data-portrait-undo>取消上传</button>` : ""}`;
  if (step.kind === "likes") return `<h1>你平时爱看什么？</h1><div class="pn-slots wide">${likeOrder(w).map((t) => `<button class="pn-slot ${w.likes.includes(t) ? "picked" : ""}" type="button" data-ui="pick" data-wiz-like="${esc(t)}"><span>${iconOf(t)}</span><small>${esc(t)}</small></button>`).join("")}${addSlot(w, "likes")}</div>`;
  if (step.kind === "limits") return `<h1>你的雷区是什么？</h1><h4 class="pn-q-label">不喜欢的事</h4><div class="pn-slots wide">${[...new Set([...NO_CHOICES, ...w.noTopics])].map((t) => `<button class="pn-slot no ${w.noTopics.includes(t) ? "picked" : ""}" type="button" data-ui="pick" data-wiz-no="${esc(t)}"><span>${iconOf(t)}</span><small>${esc(t)}</small></button>`).join("")}${addSlot(w, "noTopics")}</div>
    <input class="pn-name small" id="wiz-people" maxlength="40" placeholder="不喜欢的人，比如：李四（可以不填）" value="${esc(w.people)}" autocomplete="off">`;
  const q = questionOf(w, step.id);
  return `<h1>${esc(q.q)}</h1><div class="pn-choices">${q.options.map((o, i) => `<button class="pn-choice ${w.answers[step.id] === i ? "on" : ""}" type="button" data-ui="pick" data-wiz-answer="${i}"><b>${esc(o.tag)}</b><p>${esc(o.text)}</p></button>`).join("")}</div>`;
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
      <div class="pn-foot"><button class="btn ghost" type="button" data-ui="nav" data-wiz-steps>一步步来</button><span class="grow"></span><button class="btn primary" type="button" data-ui="nav" data-wiz-done ${a.lines ? "" : "disabled"}>就是它</button></div></section></div>`;
    document.getElementById("wiz-paste").focus();
    return;
  }
  const at = GROUPS.indexOf(STEPS[w.step].group);
  const last = w.step === STEPS.length - 1;
  MAIN.innerHTML = `<div class="pn-wiz">${wizCard(w)}<section class="pn-q"><div class="pn-steps"><div class="pn-dots">${GROUPS.map((n, i) => `<span class="${i < at ? "done" : i === at ? "now" : ""}"><i></i>${n}</span>`).join("")}</div><small>第 ${w.step + 1} / ${STEPS.length} 题</small></div>
    ${wizQuestion(w)}
    <div class="pn-foot">${w.step ? `<button class="btn ghost" type="button" data-ui="nav" data-wiz-back>上一步</button>` : w.retest ? `<button class="btn ghost" type="button" data-ui="close" data-wiz-cancel>${QUIPS.retest.cancel}</button>` : `<a class="btn ghost" href="/apps" data-wiz-skip>以后再说</a>`}<span class="grow"></span>
      ${w.step ? "" : `<button class="pn-link" type="button" data-ui="nav" data-wiz-paste>${icon("spark")}贴几句我说过的话，直接填好</button>`}
      <button class="btn primary" type="button" data-ui="nav" data-wiz-next ${wizOk(w) ? "" : "disabled"}>${last ? "出鉴定报告" : "下一步"}</button></div></section></div>`;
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
    <div class="pn-foot"><button class="btn ghost" type="button" data-ui="nav" data-wiz-edit>${QUIPS.reportNo}</button><span class="grow"></span><button class="btn" type="button" data-command="persona.share">${icon("spark")}晒一下</button><button class="btn primary" type="button" data-ui="pick" data-wiz-yes>${QUIPS.reportYes}</button></div></section></div>${S.dialog === "share" ? shareDialog() : ""}`;
}
function renderReveal() {
  const p = Growth.load();
  const retest = S.wiz?.retest;
  const realm = Growth.realm(p.xp);
  MAIN.innerHTML = `<div class="pn-reveal" style="--music:${Growth.soundSec("born")}s"><span class="pn-eyebrow">${QUIPS.pick(retest ? QUIPS.retest.born : QUIPS.born)}</span><article class="pn-card pn-l${realm.i}">${Growth.portrait(p)}<div class="pn-plate"><span class="pn-realm">${realm.label}</span><h1>${esc(p.name)}</h1><span class="pn-title">${esc(titleOf(p))}</span>${p.likes.length ? `<div class="pn-tags">${p.likes.slice(0, 3).map((t) => `<span>${esc(t)}</span>`).join("")}</div>` : ""}</div></article>
    <button class="btn primary" type="button" data-ui="nav" data-wiz-start>${retest ? QUIPS.retest.start : "开始修炼"}</button></div>`;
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
  return `<div class="pn-strip ${cls}" ${hours ? `data-hours="${hours}"` : ""}>${Array.from({ length: 24 }, (_, h) => `<i class="${on.includes(h) ? "on" : ""}" data-h="${h}" data-tip="${hourTip(h, on.includes(h))}"></i>`).join("")}</div>`;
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
  return `<div class="pn-stat"><b>${name}</b><div class="pn-pips">${Array.from({ length: 10 }, (_, i) => `<button type="button" class="${i < v ? "on" : ""}" data-command="persona.stat" data-args='{"field":"${key}","value":${i + 1}}' aria-label="${name} ${i + 1}"></button>`).join("")}</div><span>${tierOf(key, v)}</span></div>`;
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
    : `<span class="pn-chip" data-slot-edit="${key}#${i}" title="点一下改"><b>${esc(t)}</b><button type="button" data-command="persona.remove" data-args="${esc(JSON.stringify({ field: key, value: t }))}" aria-label="去掉${esc(t)}">×</button></span>`)).join("");
  const add = S.adding === key
    ? `<span class="pn-chip editing"><input id="slot-input" data-add="${key}" maxlength="8" placeholder="写一个" autocomplete="off"></span>`
    : list.length < total ? `<button class="pn-chip add" type="button" data-ui="input" data-adding="${key}">＋ 加一个</button>` : "";
  return `<div class="pn-chips">${items}${add}</div>`;
}
function slots(list, key, cls = "", total = 5, custom = false) {
  // 点字就地改（回车或点别处保存，Esc 不改），× 删掉
  const items = list.map((t, i) => (S.slotEdit === `${key}#${i}`
    ? `<div class="pn-slot ${cls} editing"><span>${iconOf(t)}</span><input id="slot-edit" data-key="${key}" data-i="${i}" maxlength="8" value="${esc(t)}" autocomplete="off"></div>`
    : `<div class="pn-slot ${cls}" data-slot-edit="${key}#${i}" title="点一下改"><span>${iconOf(t)}</span><small>${esc(t)}</small><button type="button" data-command="persona.remove" data-args="${esc(JSON.stringify({ field: key, value: t }))}" aria-label="去掉${esc(t)}">×</button></div>`)).join("");
  const blank = Math.max(1, total - list.length);
  const adding = S.adding === key ? `<div class="pn-slot blank"><input id="slot-input" data-add="${key}" maxlength="8" placeholder="写一个"></div>` : "";
  if (custom) return `<div class="pn-slots">${items}${adding || customSlot(key)}</div>`;
  return `<div class="pn-slots">${items}${adding}${Array.from({ length: S.adding === key ? blank - 1 : blank }, () => `<button class="pn-slot blank" type="button" data-ui="input" data-adding="${key}" aria-label="添加">＋</button>`).join("")}</div>`;
}
const customSlot = (key) => `<button class="pn-slot blank" type="button" data-ui="input" data-adding="${key}"><span>＋</span><small>自定义</small></button>`;
// 兴趣：常见的全摆出来，点一下选上、再点取消（和人格测试里一样）；最后一格自定义
function pickGrid(choices, list, key, cls = "") {
  const all = [...new Set([...choices, ...list])];
  const cells = all.map((t) => `<button class="pn-slot ${cls} ${list.includes(t) ? "picked" : ""}" type="button" data-command="persona.${list.includes(t) ? "remove" : "add"}" data-args="${esc(JSON.stringify({ field: key, value: t }))}"><span>${iconOf(t)}</span><small>${esc(t)}</small></button>`).join("");
  const add = S.adding === key ? `<div class="pn-slot blank"><input id="slot-input" data-add="${key}" maxlength="8" placeholder="写一个"></div>` : customSlot(key);
  return `<div class="pn-slots wide">${cells}${add}</div>`;
}
// 边界：平时只看已经设了的；常见的排成一排小标签，点一下加上
function pickRow(choices, list, key) {
  const left = choices.filter((t) => !list.includes(t));
  return left.length ? `<div class="pn-chips pn-pickrow"><span>点一下加上：</span>${left.map((t) => `<button class="pn-chip add" type="button" data-command="persona.add" data-args="${esc(JSON.stringify({ field: key, value: t }))}">${iconOf(t)} ${esc(t)}</button>`).join("")}</div>` : "";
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
