// 思考链和任务卡片：一步步做了什么、正在做哪一步、用了多久
import { active, doing, esc, me, S } from "./core.js";
import { body, fab } from "./dom.js";
import { gameSay, pickOne, ta } from "./voice.js";

// ---------- 任务 ----------
// 规划链：只列做过的和正在想的，步数事先不知道（网页会变）
// 动手时这一步自己转圈、右边写「操作中」，做完才打勾；等模型时最下面一行转圈写「思考中」。同一时刻只有一个圈在转
// 每来一次进度整张卡片都会重画：动画按同一个时钟接着走（负的 animation-delay），不然每做完一步就从头转、从头跳
// 等模型时「思考中」，动手时「操作中」（phase 由后台给）
// 确定要干活、还一步没做：模型在定整件事怎么做，叫「规划中」；之后每一步之间叫「思考中」
const thinking = (phase, first = false) => {
  const now = performance.now() / 1000, ago = (period) => `${-(now % period).toFixed(3)}s`;
  const label = phase === "act" ? "操作中" : first ? "规划中" : "思考中";
  return `<div class="assist-node now" role="status" aria-label="${label}" style="--spin-at:${ago(.8)};--hop-at:${ago(1.2)};--sweep-at:${ago(1.8)}"><div class="assist-step"><span class="mark"><span class="assist-spin sm"></span></span><span class="assist-wave" aria-hidden="true">${
    [...label].map((c, i) => `<i style="--i:${i}">${c}</i>`).join("")}<span class="assist-dots">${[3, 4, 5].map((i) => `<b style="--i:${i}"></b>`).join("")}</span></span></div></div>`;
};
// 照存好的流程做的那一步：「⟲ 计算器算术 · 3/3」画成回放图标 + 流程名和进度
// 想法是对着你说的：模型偶尔还是会写「用户」，显示时改成「你」（「用户名」是界面上的字，不动）
export const toYou = (t) => (t || "").replace(/用户(?!名)/g, "你");
const thinkHtml = (t) => (t?.startsWith("⟲ ") ? `${icon("replay", "think-ic")}${esc(t.slice(2))}` : esc(toYou(t)));
// 干活时插的话（读到了的）：一行灰字记在链里，气泡没了也查得到。回答它问的问题照常在聊天框里
const talkRow = (t) => `<div class="assist-node talk"><div class="assist-step"><span class="mark">${icon("chat")}</span>你：${esc(t.you)}</div>${
  t.reply ? `<div class="assist-think">${ta()}：${replyHtml(t.reply, t.sticker, "assist-talk-stk")}</div>` : ""}</div>`;
// 后台任务的进度：灰底小圆，绿色扇形从 12 点钟方向顺时针填（半径 3.5、线宽 7 的一圈描边正好是一块扇形）
const pie = (pct) => `<svg class="assist-pie" viewBox="0 0 16 16" aria-hidden="true"><circle class="tr" cx="8" cy="8" r="7"/><circle class="ar" cx="8" cy="8" r="3.5" pathLength="100" stroke-dasharray="${Math.max(0, Math.min(100, pct))} 100"/></svg>`;
export function chainHtml(d, base = 0) {
  const running = d.status === "running";
  const lastStep = d.steps[d.steps.length - 1];
  // 正在动手、或者在等后台任务（下载、分析视频，带进度）：这一步自己转圈 / 画圆环，做完才打勾
  const acting = running && d.steps.length > 0 && (d.phase === "act" || !!lastStep.progress);
  const talks = (d.talk || []).filter((t) => t.heard && !t.answer && t.at >= base);
  const talkAt = (k) => talks.filter((t) => Math.min(t.at - base, d.steps.length) === k).map(talkRow).join("");
  const rows = talkAt(0) + d.steps.map((st, i) => {  // 第一步之前说的（还在规划时插的话）排最前面
    const last = i === d.steps.length - 1;
    const after = talkAt(i + 1);
    if (acting && last) {
      const ago = `${-((performance.now() / 1000) % .8).toFixed(3)}s`;  // 每次重画接着转，不从头来
      const doing = st.doing || "操作中";  // 游戏控制器在等模型：「思考中」；等后台任务：「等待中」
      const p = st.progress;  // 后台任务的进度：圆环填到几成，小字最左边是百分比
      const mark = p?.pct != null ? pie(p.pct) : `<span class="assist-spin sm"></span>`;
      const line = p ? `${p.pct != null ? `<b class="assist-pct">${p.pct}%</b>` : ""}${p.pct != null && p.text ? " · " : ""}${esc(p.text || "")}` : thinkHtml(gameSay(d, i, st));
      return `<div class="assist-node now" role="status" aria-label="${esc(doing)}" style="--spin-at:${ago}"><div class="assist-step"><span class="mark">${mark}</span>${esc(st.name)}<small>${esc(doing)}</small></div><div class="assist-think">${line}</div></div>${after}`;
    }
    const bad = st.failed || (d.status === "failed" && last);
    const stopped = d.status === "stopped" && last;
    const state = bad ? "bad" : stopped ? "stopped" : "done";
    // 一条细灰线串起状态图标。不编号：步数和顺序都是走出来的
    const mark = bad ? "✕" : stopped ? "■" : "✓";
    const t = st.sec != null ? `<small>${st.sec.toFixed(1)}s</small>` : "";  // 刚想好的这一步还没用时：下一步开始才算得出来
    const think = (running && last) || st.failed ? `<div class="assist-think">${thinkHtml(gameSay(d, i, st))}</div>` : "";
    return `<div class="assist-node ${state}"><div class="assist-step"><span class="mark">${mark}</span>${esc(st.name)}${t}</div>${think}</div>${after}`;
  }).join("") + (running && !acting ? thinking(d.phase, !d.steps.length && !base) : "");
  return rows ? `<div class="assist-steps">${rows}</div>` : "";
}
// 用了多少秒：后台最近报的秒数 + 之后过去的时间（一直在想、没有新进度时也照样走）
export const secOf = (run) => {
  const d = run?.data;
  if (!d) return 0;
  if (!active(d) || run.secAt == null) return d.sec;
  return Math.max(d.sec, Math.floor(d.sec + (performance.now() - run.secAt) / 1000));
};
setInterval(() => {  // 每秒刷一下秒数：只换字，不重画卡片（重画会打断转圈和小动作）
  if (!S.run || !active(S.run.data)) return;
  const t = S.run.card?.querySelector("[data-sec]");
  if (t) t.textContent = `${spanText(secOf(S.run))}`;
  const tick = fab.querySelector("[data-busy]");
  if (tick) tick.textContent = `正在规划 · ${spanText(secOf(S.run))}`;
}, 1000);
export function cardHtml(run) {
  let d = run.data;
  if (d.status === "waiting") return chainHtml({ ...d, status: "done", steps: d.steps.slice(run.base || 0) });
  if (d.status === "running") {
    const base = run.base || 0;
    // 还不知道是聊一句还是要干活：先只显示「思考中…」，真做了第一步才变成任务卡片（开场白、计时、思考链）
    if (!doing(d)) return `<div class="assist-steps">${thinking("think")}</div>`;
    d = { ...d, steps: d.steps.slice(base) };
    d.base = base;
    return `<div class="assist-title"><span>${me() ? esc(run.line || (run.line = pickOne(QUIPS.assistant.moods?.[Growth.moodOf(Growth.load())]?.working || QUIPS.assistant.voices[Growth.voiceOf(Growth.load())]?.working || QUIPS.assistant.working))) : "正在规划……"}</span><small data-sec>${spanText(secOf(run))}</small></div>
      ${chainHtml(d, d.base)}`;  // 停下在输入框右边的 ■
  }
  const n = d.steps.length;
  if (!n && d.status === "done") return "";  // 只是聊了一句，没做事：不要「做了 0 步」
  const line = { done: `做了 ${n} 步，用时 ${spanText(d.sec)}`, stopped: `已停下，用时 ${spanText(d.sec)}`, failed: `没做完，用时 ${spanText(d.sec)}` }[d.status];
  const mark = { done: `<span class="tick">✓</span>`, stopped: `<span class="stop">■</span>`, failed: `<span class="fail">✕</span>` }[d.status];
  return `<button class="assist-toggle" type="button" data-ui="toggle" data-toggle aria-expanded="${!!run.open}">${mark}${line}<small>${run.open ? "收起" : "展开"}${icon("chevron")}</small></button>
    ${run.open ? chainHtml(d) : ""}`;
}
// 它的回答：检查过才显示，再一个字一个字打出来（一直是约 40 字/秒，长短都一样，不突然变快；点一下就整段出来）。
// 出错、停下这类正经话（cls 有值）一次显示
// run：这句回答属于哪件事——接在那件事的卡片后面，你排着队的下一句还在它下面
export function place(n, run) {
  if (run?.id) n.dataset.run = run.id;  // 属于哪件事：几个帮手同时干时，没在看的那个的东西整组收起来
  if (run?.tail?.isConnected && !othersAfter(run)) { run.tail.after(n); run.tail = n; return; }
  // 它的卡片后面已经有别的帮手的事了（几件同时干、那件先做完）：按发生的先后接在最后，不插回前面
  body.append(n);
  if (run) run.tail = n;
}
// 这件事的卡片后面，有没有别的帮手的东西（你排队的话、它自己的回答不算）
function othersAfter(run) {
  for (let n = run.tail?.nextElementSibling; n; n = n.nextElementSibling) {
    if (n.dataset.run && n.dataset.run !== run.id) return true;
  }
  return false;
}
