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
function characterOf(w) {
  const a = w.paste !== null ? analyze(w.paste) : null;
  const stats = statsWith(w);
  const rhythm = rhythmOf(w);
  const [work, rest] = SLEEP_HOURS[rhythm ?? 0];
  // 打招呼的口气：话多话少 × 早睡晚睡（QD / QN / LD / LN）
  const voice = `${codeOf(stats)[0] === "H" ? "L" : "Q"}${rhythm === 1 ? "N" : "D"}`;
  return {
    name: w.name.trim() || "小张", gender: w.gender, age: w.age, kids: w.kids, portrait: wizPortrait(w), xp: 0, ...stats, voice, quirks: a?.quirks || [], likes: [...w.likes].sort((x, y) => x.localeCompare(y, "zh")), skips: [], noTopics: w.noTopics,
    noPeople: w.people.split(/[,，、\s]+/).filter(Boolean), rhythm, answers: w.answers, people: w.people, title: w.report?.title, type: w.report?.code, typeName: w.report?.type, summary: w.report?.summary, verdict: w.report?.verdict, reportMarks: w.report?.marks, work, rest, learned: [], tasks: {},
  };
}
