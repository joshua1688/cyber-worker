// 人格页：鉴定报告（同样的选择永远同样的报告）、每题的锐评、揭晓角色卡
"use strict";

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
