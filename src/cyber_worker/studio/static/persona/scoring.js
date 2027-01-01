// 人格页：测试题怎么算成七条个性和人格类型（题目按年龄、性别换，分数不变）
"use strict";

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
// 有没有孩子：只从「谁把你叫醒」看出来；没看出来是空的，不当成没有。贴几句话就出结果的（w.auto）：话里没提就是没有
function kidsOf(w) {
  const kids = QUIPS.quiz.wake.options[w.answers.wake]?.kids || "";
  if (w.auto) return kids || "没有";
  return STEPS.find((st) => st.id === "wake").ages.includes(w.age) ? kids : "";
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
// 贴几句话就出结果：没答的题填年轻人最常见的那个选项（QUIPS.quiz 里第几个），话里看得出来的照话里的填。自己答过的不动。
// 话由接着的模型看（engine/own_words.py）；没接模型、太慢、出错时才用下面 WORD_SIGNS 认词
const COMMON = { joke: 1, awkward: 1, contact: 1, heart: 2, temper: 1, takeout: 2, grit: 1, boss: 1, sleep: 1, wake: 3 };
const COMMON_LIKES = ["游戏", "音乐", "电影"];
const WORD_SIGNS = [
  [/笑死|绝了|离谱|抽象|hhh|233/i, { joke: 0 }],                    // 爱玩梗：接梗
  [/烦死|气死|无语|滚|闭嘴|别磨叽|有病/, { takeout: 1 }],             // 有火气：催
  [/在吗|最近(怎么样|还好)|想你|出来(玩|吃)/, { heart: 1 }],            // 会主动找人
  [/早八|早点睡|明天(还要)?上班/, { sleep: 0 }],
  [/早起|晨跑/, { sleep: 2 }],
  [/带娃|遛娃|我家(娃|孩子|宝宝)|我(儿子|女儿)|接孩子/, { wake: 1 }],
];
// 话量、活泼、表情是数出来的（analyze），只问模型看意思才知道的
const ASK_MODEL = ["joke", "awkward", "contact", "heart", "temper", "takeout", "grit", "boss", "sleep"];
const READ_MS = 12000;
async function readWords(w) {
  const questions = ASK_MODEL.map((id) => { const q = questionOf(w, id); return { id, q: q.q, options: q.options.map((o) => `${o.tag}：${o.text}`) }; });
  try {
    const r = await fetch("/api/persona/own-words", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: w.paste, questions, likes: LIKE_CHOICES }), signal: AbortSignal.timeout(READ_MS) });
    return r.ok ? (await r.json()).seen : null;
  } catch { return null; }
}
// read：模型看出来的；null = 没看成，认词
function fillFromWords(w, read = null) {
  const had = w.auto || { answers: {}, likes: [] };  // 上次替他填的：重新贴了就重新填
  const own = Object.fromEntries(Object.entries(w.answers).filter(([id, i]) => had.answers[id] !== i));
  const seen = read ? { ...read.answers, ...(read.child ? { wake: 1 } : {}) } : Object.assign({}, ...WORD_SIGNS.filter(([re]) => re.test(w.paste)).map(([, a]) => a));
  const filled = { ...COMMON, ...seen };
  const said = read ? read.likes : LIKE_CHOICES.filter((t) => w.paste.includes(t));
  const ownLikes = w.likes.join() === had.likes.join() ? [] : w.likes;
  const likes = said.length ? said : COMMON_LIKES;
  w.auto = { answers: filled, likes };
  w.answers = { ...filled, ...own };
  w.likes = ownLikes.length ? ownLikes : [...likes];
}
function characterOf(w) {
  const a = w.paste !== null ? analyze(w.paste) : null;
  const stats = statsWith(w);
  const rhythm = rhythmOf(w);
  const [work, rest] = SLEEP_HOURS[rhythm ?? 0];
  // 打招呼的口气：话多话少 × 早睡晚睡（QD / QN / LD / LN）
  const voice = `${codeOf(stats)[0] === "H" ? "L" : "Q"}${rhythm === 1 ? "N" : "D"}`;
  return {
    name: w.name.trim() || "小张", gender: w.gender, age: w.age, kids: kidsOf(w), portrait: wizPortrait(w), xp: 0, ...stats, voice, quirks: a?.quirks || [], likes: [...w.likes].sort((x, y) => x.localeCompare(y, "zh")), skips: [], noTopics: w.noTopics,
    noPeople: w.people.split(/[,，、\s]+/).filter(Boolean), rhythm, answers: w.answers, people: w.people, title: w.report?.title, type: w.report?.code, typeName: w.report?.type, summary: w.report?.summary, verdict: w.report?.verdict, reportMarks: w.report?.marks, work, rest, learned: [], tasks: {},
  };
}
