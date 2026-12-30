// 人格的说话风格：个性每一档怎么说、口头禅和追问轮着来、游戏里的俏皮话；发给后台当回话的口吻
import { PHONE, SCENE } from "./core.js";
import { body } from "./dom.js";
import { follow } from "./follow.js";
import { G } from "./goal.js";
// 用户设定的个性：助手回答、做事时用
// 个性的每一条都是 10 格、两格一档：这一档对应的一句话（空的 = 中间档，不用特别说）。没设过的那条不提
const tierLine = (v, lines) => (v >= 1 && v <= 10 ? lines[Math.ceil(v / 2) - 1] : "");
const TALK = ["话很少，一条消息说完，不分条", "短句为主，一般一条说完", "长短都有", "话比较多，爱分成几条发", "话很多，爱展开说，常常连发几条"];
const LIVELY = ["语气冷淡", "语气平淡", "", "语气活泼", "语气很热闹"];
const EMOJI = ["不用表情符号", "很少用表情符号", "偶尔带一个表情符号", "常带表情符号", "几乎每句都带表情符号"];
const HUMOR = ["说话一本正经，不开玩笑、不玩梗", "很少开玩笑，基本不玩梗", "", "说话风趣，爱开玩笑，合适时带个网络流行梗", "句句想逗人：比喻、夸张、自嘲、吐槽、网络流行梗都用，梗只挑意思正好合这句话的"];
export const personaLine = () => {
  const p = Growth.load();
  if (!p) return "";
  const talk = tierLine(p.talk, TALK);
  const lively = tierLine(p.lively, LIVELY);
  const emoji = tierLine(p.emoji, EMOJI);
  const humor = tierLine(p.humor ?? 5, HUMOR);
  // 勤奋只管做事的劲头
  const drive = tierLine(p.grit ?? 5, ["做事懒洋洋的", "做事有点懒散", "", "做事勤快", "做事有股死磕的劲"]);
  // 脾气：越往上越难管。暴躁的粗口按 5 次抽 3 次、反骨的 5 次抽 1 次（反骨靠不按套路，不靠骂得狠）
  const tier = Math.ceil(Math.max(1, Math.min(10, p.temper ?? 5)) / 2);
  const temper = ["性子温顺，顺着用户说", "脾气温和，有不同意见也说得客气", "被损会怼回去一句，点到为止，不服软",
    "脾气暴躁，一点就着：没耐心、嫌啰嗦、爱催，说话冲、骂骂咧咧、吐槽用户，但该做的事照做",
    "一身反骨，像头倔驴：不服管、爱顶嘴抬杠、偏唱反调，从不按对方给的套路接话，回得出人意料；但该做的事最后照做"][tier - 1];
  const swear = tier >= 4 ? (drawTurn(SWEAR_KEY, tier === 4 ? SWEAR_IN : SWEAR_REBEL) ? "这次带粗口，骂狠一点" : "平常说话不带粗口，骂起人来照样爆粗口") : "";
  const pool = p.quirks || [];  // 设了几个就轮着给：总给同一两个，句句都是它
  const quirks = pool.length && withQuirk() ? [`口头禅「${pool[Math.floor(Math.random() * pool.length)]}」`] : [];
  // 主动：越往上越爱找你说话。主动 / 黏人每 5 次回答里 2 / 3 次可以在答完以后顺口追问一句
  const reach = tierLine(p.reach ?? 5, ["很高冷，只回人家说的，不多搭话", "比较被动，很少主动搭话", "", "比较主动：会主动问、主动关心人", "很主动、很黏人：爱主动找话题、问候、关心人"]);
  const follow = drawTurn(FOLLOW_KEY, FOLLOW_IN[Math.ceil((p.reach ?? 5) / 2) - 1] || 0) ? "这次答完可以顺口追问一句，或者问要不要帮忙做点什么" : "";
  // 名字和人格放最前面：问它是谁时照这个介绍自己
  const who = p.name ? `你叫「${p.name}」，是用户在人格测试里捏出来的打工人${p.typeName ? `，人格是「${p.typeName}」` : ""}${p.summary ? `（${p.summary}）` : ""}${p.gender ? `，${p.gender}生` : ""}` : "";
  // 每次都一样的在前；这一次抽到的开关（粗口、口头禅、追问）放在「\n这次：」后面，后台把它挪到消息最后，
  // 前面那一大段提示词每次都一样，模型服务的缓存才接得上（engine/chat.NOW_SEP）
  const now = [swear, ...quirks, follow].filter(Boolean);
  return [who, talk, lively, emoji, humor, reach, drive, temper].filter(Boolean).join("，") + (now.length ? `\n这次：${now.join("，")}` : "");
};
// 自动拟回复（监控读到新消息）用的人格：替你回别人，所以用你的名字、说话方式、兴趣、雷区和不理的人；
// 不抽签（口头禅只说「偶尔用」，粗口不带），话量定字数上限。有变化才送给工作室
const REPLY_CHARS = [15, 20, 30, 45, 60];
const replyProfile = (p) => ({
  name: p.name || "",
  style: [tierLine(p.talk, TALK), tierLine(p.lively, LIVELY), tierLine(p.emoji, EMOJI), tierLine(p.humor ?? 5, HUMOR),
    (p.temper ?? 5) >= 9 ? "爱唱反调、不按套路接话" : (p.temper ?? 5) >= 7 ? "说话冲、直来直去" : (p.temper ?? 5) <= 4 ? "说话客气" : "",
    ...(p.quirks || []).slice(0, 2).map((q) => `偶尔用口头禅「${q}」`)].filter(Boolean).join("，"),
  interests: (p.likes || []).join("、"),
  boundaries: (p.noTopics || []).length ? `不聊${p.noTopics.join("、")}` : "",
  never: p.noPeople || [],
  max_chars: REPLY_CHARS[Math.ceil(Math.max(1, Math.min(10, p.talk ?? 5)) / 2) - 1],
});
export const sendReplyProfile = () => {
  const p = Growth.load();
  if (!p) return;
  const body = JSON.stringify(replyProfile(p));
  try { if (localStorage.getItem("cw.replyProfile") === body) return; } catch { /* 存不了就每次送 */ }
  fetch("/api/review/persona", { method: "PUT", headers: { "Content-Type": "application/json" }, body })
    .then((r) => { if (r.ok) try { localStorage.setItem("cw.replyProfile", body); } catch { /* 下次再送 */ } })
    .catch(() => {});
};
// 口头禅不是句句都说：每 5 次回答里随机 3 次才告诉模型有口头禅，另外 2 次它不知道，就说不出来。
// 剩下几次存在本机，刷新后接着数；存不了就每次按 3/5 的机会抽
const QUIRK_IN = 3, QUIRK_OF = 5, QUIRK_KEY = "cw.quirk.turns";
// 追问也一样按 5 次一轮抽：主动五档各几次（高冷 / 被动 / 正常不追问）
const FOLLOW_IN = [0, 0, 0, 2, 3], FOLLOW_KEY = "cw.follow.turns";
const SWEAR_IN = 3, SWEAR_REBEL = 1, SWEAR_KEY = "cw.swear.turns";
// 每 QUIRK_OF 次里随机 n 次为真；一轮按档位分开存，换了档位就重新排
const drawTurn = (key, n) => {
  if (!n) return false;
  let d = null;
  try { d = JSON.parse(localStorage.getItem(key)); } catch (e) { /* 读不到就重新排 */ }
  let turns = d?.n === n ? d.turns : null;
  if (!Array.isArray(turns) || !turns.length) {
    turns = Array.from({ length: QUIRK_OF }, (_, i) => i < n);
    for (let i = turns.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [turns[i], turns[j]] = [turns[j], turns[i]]; }
  }
  const on = !!turns.pop();
  try { localStorage.setItem(key, JSON.stringify({ n, turns })); } catch (e) { /* 存不下不影响这一次 */ }
  return on;
};
const withQuirk = () => drawTurn(QUIRK_KEY, QUIRK_IN);
// 聊天里怎么称呼助手：人格选了男 / 女就是「他」「她」，没选或者还没有人格是「它」
export const ta = () => ({ 男: "他", 女: "她" })[Growth.load()?.gender] || "它";
export const pickOne = (list) => list[Math.floor(Math.random() * list.length)];
// 玩游戏时的字幕带个性（QUIPS.game）：拿到东西、输了这些场合，按最突出的那项个性加一句口气。
// 和口头禅一样不是句句都加（5 次里 3 次，drawTurn）；偶尔冒一句和场合无关的「抽风」话；最近用过的不再用。
// 同一句只挑一次（按任务、第几步、原话记住），界面重画时不会变来变去
const GAME_IN = 3, GAME_KEY = "cw.gamevoice.turns", gameSaid = new Map(), gameRecent = [];
export const fresh = (list) => {
  const left = list.filter((t) => !gameRecent.includes(t));
  const one = pickOne(left.length ? left : list);
  gameRecent.push(one);
  if (gameRecent.length > 12) gameRecent.shift();
  return one;
};
export function gameSay(run, i, st) {
  if (!st?.moment) return st?.think || "";
  const key = `${run.id}:${i}:${st.think}`;
  if (gameSaid.has(key)) return gameSaid.get(key);
  const G = QUIPS.game || {}, p = Growth.load(), mood = Growth.moodOf(p) || "plain";
  let text = st.think;
  const f = st.facts || {};
  const fill = (t) => {  // 句式里用到的事实缺一个就不用这一句
    let ok = true;
    const out = t.replace(/\{(\w+)\}/g, (_, k) => { if (f[k] === undefined || f[k] === "") ok = false; return f[k] ?? ""; });
    return ok ? out : null;
  };
  const ways = (G.facts?.[st.moment] || []).filter((t) => fill(t));  // 按句式避开最近用过的（填好的句子分数都不同，比了也白比）
  if (ways.length) text = fill(fresh(ways));
  if (G.short?.includes(mood)) text = st.short || st.think;
  else {
    const set = G[mood]?.[st.moment] || G.plain?.[st.moment];  // 这种个性没写这个场合：用平常那套
    const often = (G.often || ["got"]).includes(st.moment);       // 一局几十次的才按 5 次 3 次；破纪录这种难得的每次都说
    if (set && (!often || drawTurn(GAME_KEY, GAME_IN))) {
      const pre = set.pre?.length ? fresh(set.pre) : "", post = set.post?.length ? fresh(set.post) : "";
      const r = Math.random();
      if (pre && post) text = r < 0.6 ? text + post : r < 0.75 ? pre + text : pre + text + post;  // 多半加在后面（包袱在后面），有时两头，偶尔只在前面
      else text = pre + text + post;
    }
    if (G.wild?.length && (G.wildAt || []).includes(st.moment) && Math.random() < (G.wildOdds?.[mood] ?? 0)) text = `${text.replace(/[，。！]$/, "")}。${fresh(G.wild)}`;
  }
  if ((p?.emoji ?? 5) <= 4) text = text.replace(/\s*\p{Extended_Pictographic}\uFE0F?/gu, "");  // 不爱用表情的不带表情
  gameSaid.set(key, text);
  if (gameSaid.size > 300) gameSaid.delete(gameSaid.keys().next().value);
  return text;
}
window.addEventListener("cw:persona", () => { if (!SCENE && !PHONE) sendReplyProfile(); });  // 助手改了人格：说话方式跟着换  // 人格设定改过（人格页改完换页、刷新）就送一次，自动拟回复照新的来
