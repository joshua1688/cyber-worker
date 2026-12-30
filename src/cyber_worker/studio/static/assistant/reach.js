// 它主动找你说话、顺口问一句、进应用页打个招呼
import { bubbles, note } from "./bubbles.js";
import { actionRow } from "./cards.js";
import { choiceBlock } from "./choices.js";
import { active, face, me, PHONE, S, SCENE } from "./core.js";
import { body, fab, input } from "./dom.js";
import { saw } from "./older.js";
import { personaLine } from "./voice.js";
import { enterChat } from "./window.js";
// ---------- 主动找你说话：个性里「主动」那一格定多勤（高冷 / 被动 / 正常 / 主动 / 黏人）。
// 只在作息的在线时间、手上没活、你有一阵没说话时；它说了你没回（哪里回都算，服务端记着），就不再说。
// 页面没在看（你不在电脑前）也问一声：服务端只在你最近是在聊天软件里说话时才说，说的发到那里 ----------
const REACH_DAY = [0, 1, 1, 2, 4];          // 每天最多几次
const REACH_GAP_H = [0, 24, 6, 3, 1.5];     // 两次至少隔几小时
const REACH_QUIET_MS = 20 * 60 * 1000;      // 你这么久没跟它说话才开口
const REACH_TICK = 60 * 1000, REACH_CHANCE = 1 / 15;  // 每分钟看一次，合适时也按机会开口，不卡整点
const REACH_KEY = "cw.reach";               // {day, n, at, morning, night}，存不了就只在这一页里算
let saidAt = Date.now(), reachMem = {}, reaching = false;
const reachLog = () => { try { return JSON.parse(localStorage.getItem(REACH_KEY)) || {}; } catch { return reachMem; } };
const reachSave = (r) => { reachMem = r; try { localStorage.setItem(REACH_KEY, JSON.stringify(r)); } catch { /* 隐私模式 */ } };
export function heardYou() {
  saidAt = Date.now();
}
// 这时候该不该开口、为什么开口（morning 早上问候 / night 深夜关心 / care 随口关心）；不该就是 null
function reachWhy(p, now) {
  const weekend = now.getDay() === 0 || now.getDay() === 6;
  const hours = (weekend ? p.rest : p.work) || [], h = now.getHours();
  if (!hours.includes(h)) return null;
  const tier = Math.ceil(Math.max(1, Math.min(10, p.reach ?? 5)) / 2) - 1;
  const r = reachLog(), today = now.toDateString();
  const n = r.day === today ? r.n || 0 : 0;
  if (!REACH_DAY[tier] || n >= REACH_DAY[tier]) return null;
  if (r.at && now - r.at < REACH_GAP_H[tier] * 3600e3) return null;
  const first = Math.min(...hours);
  if (h < 11 && h <= first + 1 && r.morning !== today) return "morning";
  if ((h >= 23 || h < 4) && tier >= 2 && r.night !== today) return "night";
  return tier >= 3 ? "care" : null;  // 被动只问早，正常问早和晚，主动、黏人随时关心
}
async function reachOut() {
  if (SCENE || PHONE) return;
  const p = Growth.load();
  if (!p || reaching || S.queue.length || input.value.trim()) return;
  if ((S.run && active(S.run.data)) || Date.now() - saidAt < REACH_QUIET_MS) return;
  const now = new Date(), why = reachWhy(p, now);
  if (!why || Math.random() > REACH_CHANCE) return;
  reaching = true;
  let text = null, entry = "";
  S.posting = (S.posting || 0) + 1;
  try {
    const r = await fetch("/api/assistant/reach", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ why, persona: personaLine(), away: document.hidden }) });
    ({ text, entry } = r.ok ? await r.json() : { text: null });
  } catch { /* 连不上就不说 */ } finally { S.posting--; }
  reaching = false;
  if (!text || (S.run && active(S.run.data)) || Date.now() - saidAt < REACH_QUIET_MS) return;  // 问模型的时候你开口了：不插嘴
  const r = reachLog(), today = now.toDateString();
  reachSave({ ...r, day: today, n: (r.day === today ? r.n || 0 : 0) + 1, at: +now, [why === "care" ? "care" : why]: today });
  saw(entry);
  note(text, "", null, true);
  if (!S.open) {  // 窗口收着：头像点个头冒个气泡，点气泡打开聊天
    const face = fab.querySelector(".assist-face");
    if (face) Greet.ack(face, face, (spot) => enterChat(spot), bubbles(text)[0]);
  }
}
setInterval(reachOut, REACH_TICK);

// 后台的事告诉你一声（代聊的小结、要你拿主意的）：聊天里一段话，窗口收着就头像冒个气泡
export function showMention(text, action) {
  if (SCENE || !text) return;
  body.querySelector(".assist-empty")?.remove();
  const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  const said = note(text, "", null, true);
  if (action) said.then(() => { body.append(...actionRow(action)); if (keep) body.scrollTop = body.scrollHeight; });  // 说完再出按钮
  if (keep) body.scrollTop = body.scrollHeight;
  if (!S.open) {
    const face = fab.querySelector(".assist-face");
    if (face) Greet.ack(face, face, (spot) => enterChat(spot), text.split("\n")[0]);
  }
}

// 它顺口问一句（后台拿不准的事）：聊天里带选项；窗口收着就头像冒个气泡，点了打开聊天
export function showAside(ev) {
  if (SCENE || !ev.options?.length) return;
  body.querySelector(".assist-empty")?.remove();
  const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  body.append(choiceBlock(ev.text, ev.options));
  if (keep) body.scrollTop = body.scrollHeight;
  if (!S.open) {
    const face = fab.querySelector(".assist-face");
    if (face) Greet.ack(face, face, (spot) => enterChat(spot), ev.text);
  }
}

// 进页面打个招呼。等第一次状态同步：正在干活就不打扰。第一次来有新手引导，等它结束
const greet = () => {
  const m = me();
  if (!S.open && !(S.run && active(S.run.data))) Greet.play(fab, m ? m.move : 0, enterChat);
};
// 进门打招呼：顶上六个标签页都会；多久打一次由 Greet 按时间管（各页共用一个计时，来回切不会烦）。
// 工作流编辑器、初次设置不打。新手引导在放就等它放完
const GREET_PAGES = ["/persona", "/apps", "/review", "/schedule", "/videos", "/audit"];
export function greetOnApps() {
  if (!GREET_PAGES.some((p) => location.pathname.startsWith(p))) return;
  const touring = () => document.querySelector(".tour-block, .tour-pop, .page-tip, body.teaching");
  const wait = () => (touring() ? setTimeout(wait, 500) : setTimeout(() => {
    if (touring()) wait();  // 这一会儿里说明刚冒出来：等它收了再打，不能就此不打了
    else if (!document.querySelector("dialog[open], .pn-up")) greet();
  }, 300));
  setTimeout(wait, 700);
}
