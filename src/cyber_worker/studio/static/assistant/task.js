// 助手窗：发任务、思考链、回答、插话
import { late } from "./late.js";
import {
  LIVE_LINGER_MS,
  MIN_LIVE_W,
  ONLY,
  S,
  SCENE,
  active,
  body,
  doing,
  el,
  esc,
  fab,
  fsBar,
  gameSay,
  head,
  hunchOf,
  live,
  me,
  onOther,
  pickOne,
  placeLive,
  renderStrip,
  room,
  showSuggest,
  switchTo,
  ta,
  wkBusy,
  workerRun,
} from "./shell.js";
import {
  CAP_CPS,
  refreshHead,
  renderCap,
  setChat,
  sync,
} from "./window.js";
import {
  renderGoal,
} from "./goal.js";

// 前面的部分在调用时才用到的名字：一开始就挂到 late 上（函数声明会提升，和拆之前一样；读到的是活的值）
Object.defineProperties(late, {
  cardHtml: { get: () => cardHtml, enumerable: true },
  note: { get: () => note, enumerable: true },
  placeCursor: { get: () => placeCursor, enumerable: true },
  resetFx: { get: () => resetFx, enumerable: true },
  secOf: { get: () => secOf, enumerable: true },
  tell: { get: () => tell, enumerable: true },
  toYou: { get: () => toYou, enumerable: true },
  watchCover: { get: () => watchCover, enumerable: true },
});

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
const secOf = (run) => {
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
// 像真人连着发几条：回答里空一行就是下一条，一条一个气泡，上一条打完停一下再发下一条（split）。
// 最多 BUBBLES 条（后台按话量最多拆 6 条，再加一条改错字），多的并进最后一条；它问你的问题、出错和停下的说明不拆。
// 两条之间停多久看下一条多长：像在打下一条，一个字补发得快
const BUBBLES = 7;
const bubbleGap = (next) => {
  const n = [...next.replace(/\s/g, "")].length;
  return n <= 1 ? 150 + Math.random() * 100 : Math.min(900, 200 + n * 20) * (0.85 + Math.random() * 0.3);
};
// most：最多几条。干活的结果不限（要点多就一条一个，话量只管每条说得多简短）；闲聊最多 BUBBLES 条
const LIST_ITEM = /^\s*(?:\d+[.、．)）]|[-•·*]\s)/;  // 清单的一条：编号或项目符号开头
export const bubbles = (text, most = BUBBLES) => {
  // 连着的清单条目合成一个气泡（一眼看全，不刷屏）；开头、结尾的话各自一个
  const parts = text.split(/\n\s*\n/).map((x) => x.trim()).filter(Boolean)
    .reduce((out, x) => {
      if (LIST_ITEM.test(x) && out.length && LIST_ITEM.test(out[out.length - 1])) out[out.length - 1] += `\n${x}`;
      else out.push(x);
      return out;
    }, []);
  return parts.length > most ? [...parts.slice(0, most - 1), parts.slice(most - 1).join("\n")] : parts;
};
// 全屏窗口（另一个页面）盖在这一页上面、或者这一页看不见时：同一段回答那边在打，这边不再打一遍、不再响一遍；
// 回到这一页时，还没打完的直接整段出来（被盖住时计时器被放慢，回来会像又打了一遍）
const typers = new Set();
const quiet = () => document.hidden || !!S.covered;
// 全屏窗口没了（按 Esc、被关掉、工作室重启带走了）这一页不一定收到焦点：以为还被盖着就一直不出声。
// 盖着的期间隔 COVER_CHECK_MS 问一次后台它还在不在，不在了就当没盖着
const COVER_CHECK_MS = 2000;
async function checkCover() {
  if (!S.covered) return;
  try {
    const r = await fetch("/api/assistant/cover");
    if (r.ok && !(await r.json()).open) { S.covered = false; finishTyping(); }
  } catch { /* 问不到：下次再问 */ }
}
function watchCover() {
  clearInterval(S.coverTimer);
  S.coverTimer = setInterval(() => { if (S.covered) checkCover(); else clearInterval(S.coverTimer); }, COVER_CHECK_MS);
}
const finishTyping = () => [...typers].forEach((f) => f());
addEventListener("focus", () => { if (S.covered) { S.covered = false; finishTyping(); } });
document.addEventListener("visibilitychange", () => { if (!document.hidden) finishTyping(); });
// 一条开头几行「> 原话」：聊天里真有这句（你或它自己说过的）就是引用回复，照 QQ 画在气泡里上方，点了跳回原消息；
// 找不到出处就是普通引文（网页、文档里的原话），画成一段引用，不写是谁说的
const QUOTED = /^(?:>[^\n]*(?:\n|$))+/;
const flat = (t) => (t || "").replace(/\s+/g, "");
function quoteOf(part) {
  const m = part.match(QUOTED);
  if (!m) return [null, part];
  return [m[0].split("\n").map((l) => l.replace(/^>\s?/, "")).join("\n").trim(), part.slice(m[0].length).trim()];
}
// 被引用的那条：从最近往前找你说的、它说的气泡里含这句的
function quoted(q) {
  const want = flat(q);
  const all = [...body.querySelectorAll(".assist-you, .assist-result.bub")].reverse();
  return want ? all.find((n) => flat(n.querySelector(".tx")?.textContent ?? n.textContent).includes(want)) : null;
}
function quoteEl(q) {
  const src = quoted(q);
  if (!src) {
    const cite = el(`<blockquote class="assist-cite"></blockquote>`);
    cite.textContent = q;
    return cite;
  }
  const who = src.classList.contains("assist-you") ? "你" : me()?.name || "助手";
  const b = el(`<button type="button" class="assist-quote" data-ui="nav" title="跳到原消息"><b>${esc(who)}</b><span>${esc(q)}</span><i aria-hidden="true">⤒</i></button>`);
  b.addEventListener("click", (e) => {
    e.stopPropagation();
    if (!src.isConnected) return;
    src.scrollIntoView({ block: "center", behavior: late.calmMotion() ? "auto" : "smooth" });
    src.classList.remove("assist-flash");
    void src.offsetWidth;  // 再点一次也重新闪
    src.classList.add("assist-flash");
    src.addEventListener("animationend", () => src.classList.remove("assist-flash"), { once: true });
  });
  return b;
}
// stk：这句配的表情包。回答里单独一条 [表情包] 是放图的位置（模型看语境定：前、中、后），打字打到那里再放；
// 没写位置就放在最后（stickerAfter）
export function note(text, cls = "", run = null, split = false, stk = null) {
  body.querySelector(".assist-empty")?.remove();
  const parts = split && !cls ? bubbles(text, split === "all" ? Infinity : BUBBLES) : [text];
  const slotted = !!stk?.src && parts.includes(STICKER_MARK);
  const got = slotted && !S.restoring ? fetch(stk.src).then((r) => (r.ok ? r.blob() : null)).catch(() => null) : null;
  const asked = performance.now();
  const isSlot = (i) => slotted && parts[i] === STICKER_MARK;
  // 轮到放图：图好了马上放，没好最多等 STICKER_WAIT；等不到、你又说话了就把这个位置去掉
  const fill = (n) => {
    if (S.restoring) { n.replaceWith(stickerEl(stk.src, stk.alt, n.dataset.run)); return Promise.resolve(); }
    return Promise.race([got, new Promise((r) => setTimeout(() => r(null), STICKER_WAIT))]).then((blob) => {
      if (blob && (S.spokeAt || 0) <= asked) n.replaceWith(stickerEl(URL.createObjectURL(blob), stk.alt, n.dataset.run));
      else n.remove();
      body.scrollTop = body.scrollHeight;
    });
  };
  // 先把位置都占好（还没轮到的藏着）：中间你又发了话，也不会插到这几条当中
  const bodies = parts.map((p, i) => (cls || isSlot(i) ? (isSlot(i) ? "" : p) : quoteOf(p)[1]));
  const nodes = parts.map((p, i) => {
    if (isSlot(i)) { const n = el(`<div class="assist-stk-slot" hidden></div>`); place(n, run); return n; }
    const n = el(`<div class="assist-result ${cls || "bub"}"></div>`);
    n.hidden = i > 0;
    place(n, run);
    if (!cls) {
      const q = quoteOf(p)[0];
      if (q) n.append(quoteEl(q));
      n.append(el(`<span class="tx"></span>`));
    }
    return n;
  });
  const textOf = (n) => n.querySelector(".tx") || n;
  const all = () => nodes.forEach((n, i) => { if (isSlot(i)) { if (n.isConnected) fill(n); return; } n.hidden = false; textOf(n).textContent = bodies[i]; });
  const later = (over) => { if (stk && !slotted) stickerAfter(stk, run, over); return over; };  // 没写位置：放在最后
  if (cls || S.restoring || late.calmMotion() || quiet() || [...text].length < 2) { all(); body.scrollTop = body.scrollHeight; return later(Promise.resolve()); }
  let tick = 0, wait = 0, done = false, gap = false, keys = false, typed;
  const over = new Promise((r) => { typed = r; });  // 最后一条打完
  const gapOff = () => { if (gap) { gap = false; S.typeGap--; refreshHead(); } };
  const keysOn = (on) => { if (keys !== on) { keys = on; S.typeChars = (S.typeChars || 0) + (on ? 1 : -1); refreshHead(); } };  // 正在一个字一个字打
  const type = (i) => {
    gapOff();
    if (isSlot(i)) {  // 轮到放图的位置
      fill(nodes[i]).then(() => { if (done) return; if (i + 1 < nodes.length) type(i + 1); else { done = true; typers.delete(finish); typed(); } });
      return;
    }
    const n = nodes[i], chars = [...bodies[i]];
    let shown = 0;
    n.hidden = false;
    keysOn(true);
    tick = setInterval(() => {  // 25 毫秒一个字
      const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
      shown = Math.min(chars.length, shown + 1);
      textOf(n).textContent = chars.slice(0, shown).join("");
      if (keep) body.scrollTop = body.scrollHeight;
      if (shown < chars.length) return;
      clearInterval(tick);
      keysOn(false);
      if (i + 1 < nodes.length) {  // 下一条还在「输入」
        gap = true; S.typeGap = (S.typeGap || 0) + 1; refreshHead();
        wait = setTimeout(type, isSlot(i + 1) ? 300 : bubbleGap(bodies[i + 1]), i + 1);
      } else { done = true; typers.delete(finish); typed(); }
    }, 25);
  };
  const finish = () => {  // 一下子整段出来（切回这一页、点了气泡）：原来停在最新处就接着停在最新处，不被多出来的几行顶上去
    if (done) return;
    done = true; clearInterval(tick); clearTimeout(wait); gapOff(); keysOn(false);
    const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    all();
    if (keep) body.scrollTop = body.scrollHeight;
    typers.delete(finish);
    typed();
  };
  typers.add(finish);
  type(0);
  nodes.forEach((n) => n.addEventListener("click", finish, { once: true }));
  return later(over);
}
// 功能要用的小模型还没下（现在只有表情包）：在聊天里问一次。点了直接下或作罢，不经过模型；进度在 设置 › 功能组件
const MODEL_ASK = {
  stickers: { q: "这句挺适合配张表情包。发表情包要先下一个 24 MB 的小模型，下吗？",
    yes: ["下载，以后聊天配表情包", "24 MB，几秒钟"], no: ["先不用", "以后可以在 设置 › 功能组件 里下"],
    done: "好，在下了，下好就能发表情包", skip: "好，以后想要可以在 设置 › 功能组件 里下" },
};
function modelAsk(id) {
  const a = MODEL_ASK[id];
  const n = el(`<div class="assist-result ask-opts"></div>`);
  if (!a) return n;
  n.innerHTML = `<p>${esc(a.q)}</p><div class="ao-opts">${[a.yes, a.no].map(([t, d], i) => `
    <button type="button" class="ao-opt" data-ui="pick" data-pick="${i}"><b>${i + 1}</b><span>${esc(t)}${i === 0 ? `<i class="ao-rec">推荐</i>` : ""}<small>${esc(d)}</small></span>${icon("chevron")}</button>`).join("")}</div>`;
  n.addEventListener("click", (e) => {
    const b = e.target.closest("[data-pick]");
    if (!b || !n.isConnected || !n.classList.contains("ask-opts")) return;
    const yes = b.dataset.pick === "0";
    // 收成一问一答：它问的那句、你挑的那项（你的一句），再回一句
    const [q, you, reply] = [el(`<div class="assist-result bub"></div>`), el(`<div class="assist-you"></div>`), el(`<div class="assist-result bub"></div>`)];
    q.textContent = a.q;
    you.textContent = (yes ? a.yes : a.no)[0];
    reply.textContent = yes ? a.done : a.skip;
    n.replaceWith(q, you, reply);
    body.scrollTop = body.scrollHeight;
    if (yes) fetch(`/api/models/${id}`, { method: "POST" }).catch(() => {});
  });
  return n;
}
// 回答配的表情包：图在后台换字。字先发，打完最多再等 STICKER_WAIT；等不到、你又说话了，这次就不发也不补。
// 只发一张表情包（没有字）却没做出来：把图上那句当成字发
const STICKER_WAIT = 3000;
const STICKER_MARK = "[表情包]";  // 和 engine/humanize.STICKER_MARK 一样
export function stickerAfter(s, run, typed, alone = false) {
  if (s?.ask && !S.restoring) { Promise.resolve(typed).then(() => place(modelAsk(s.ask), run)); return; }
  if (!s?.src) return;
  if (S.restoring) { sticker(s.src, run, s.alt); return; }
  const asked = performance.now();
  const got = fetch(s.src).then((r) => (r.ok ? r.blob() : null)).catch(() => null);  // 字还在打时就开始取
  const late = new Promise((r) => setTimeout(() => r(null), STICKER_WAIT));
  // 先等字全部打完，再看图：好了马上发，没好最多再等 STICKER_WAIT（图先到也不插到字中间）
  Promise.resolve(typed).then(() => Promise.race([got, late])).then((blob) => {
    if ((S.spokeAt || 0) > asked) return;
    if (blob) sticker(URL.createObjectURL(blob), run, s.alt);
    else if (alone && s.alt) note(s.alt, "", run);
  });
}
// 表情包：单独一条，不套气泡；点开整页黑底看大图，Esc / ✕ 关
function stickerEl(src, alt = "", runId = "") {
  const n = el(`<button type="button" class="assist-sticker" data-ui="view" aria-label="表情包${alt ? `「${esc(alt)}」` : ""}，点开看大图"><img alt="" src="${esc(src)}"></button>`);
  if (runId) n.dataset.run = runId;
  n.querySelector("img").addEventListener("error", () => n.remove(), { once: true });  // 程序重启过，做好的图不在了
  n.querySelector("img").addEventListener("load", () => { if (body.scrollHeight - body.scrollTop - body.clientHeight < 200) body.scrollTop = body.scrollHeight; }, { once: true });
  n.addEventListener("click", () => viewSticker(src, n));
  return n;
}
export function sticker(src, run = null, alt = "") {
  body.querySelector(".assist-empty")?.remove();
  const n = stickerEl(src, alt);
  const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  place(n, run);
  const bottom = () => { if (keep) body.scrollTop = body.scrollHeight; };
  bottom();
  n.querySelector("img").addEventListener("load", bottom, { once: true });  // 图出来才知道多高
  return n;
}
function viewSticker(src, from) {
  const box = el(`<div class="stk-view" role="dialog" aria-modal="true" aria-label="表情包"><img alt="" src="${esc(src)}"><button type="button" class="icon-btn" data-ui="close" data-close aria-label="关闭">${icon("x")}</button></div>`);
  document.body.append(box);
  const img = box.querySelector("img");  // 小图最多放大到 2 倍，再大就糊了
  const fit = () => { img.style.width = `${img.naturalWidth * 2}px`; };
  if (img.complete) fit(); else img.addEventListener("load", fit, { once: true });
  const close = () => { removeEventListener("keydown", onKey, true); box.remove(); from?.focus(); };
  const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } };
  addEventListener("keydown", onKey, true);
  box.querySelector("[data-close]").addEventListener("click", close);
  box.querySelector("[data-close]").focus();
}
function sound(event) {
  if (SCENE || !S.liveOpen || quiet() || mediaPlaying()) return;  // 场景页不出声：声音由你看的那一页放，录像里的由后台按帮手合成  // 音效只在直播窗开着时响；全屏窗口开着时由它响，这一页不再响一遍
  fetch("/api/assistant/sound", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(event),
  }).catch(() => { /* 听不到声音不影响看 */ });
}
// 声音按每一个真实操作出（点一下、按一个键、打一个字、滚轮一下），不按步骤：后台每做一下记一条（d.ops，编号递增）
const opSound = (o) => (o.kind === "type" ? { kind: "type", text: o.text } : o.kind === "key" ? { kind: "key", label: o.label }
  : o.kind === "scroll" ? { kind: "scroll", dy: o.dy || (o.dx ? 0 : 3), dx: o.dx || 0 }
  : { kind: o.kind || "click", button: o.button || "left" });
function opsEffect(run, d) {
  const ops = d.ops || [], last = ops.length ? ops[ops.length - 1].n : 0;
  if (run.opsSeen == null) { run.opsSeen = last; return; }
  const fresh = ops.filter((o) => o.n > run.opsSeen);
  run.opsSeen = Math.max(run.opsSeen, last);
  // 一下一声、一下一个特效，隔开一点；按着挪的位置（move）不出声、不占间隔，排在它前面那下之后
  let k = 0;
  for (const o of fresh) {
    if (o.you) continue;  // 你自己在输入框里打的字：只进录像和直播的声音，这一页不响、不画
    // 带上哪件事的第几下：几个页面（全屏窗口和原页面）同时在看，后台同一下只放一次
    const at = k * 45, go = () => { if (o.kind !== "move") sound({ ...opSound(o), run: d.id || run.id || "", n: o.n }); opFx(o); late.wake(); };
    if (o.kind !== "move") k++;
    if (at) setTimeout(go, at); else go();
  }
}
// 操作特效，和「执行」时真实屏幕上的一样（flow/io/effects.py 的 EffectBoard）：画在光标那里，一个真实操作一个。
// 颜色：左键绿、右键橙、中键蓝；标签在光标右下方，第一行是鼠标的（双击、右键、长按、拖动、滚动、悬停），第二行是键盘的
const BUTTON_COLOR = { left: "rgb(33,196,94)", right: "rgb(245,158,10)", middle: "rgb(56,189,247)" };
const BUTTON_TEXT = { right: "右键", middle: "中键" };
const HOVER_COLOR = BUTTON_COLOR.middle;
export const DRAG_SLOP = 8, PRESS_FADE_MS = 600, HOVER_MS = 1000, KBD_MS = 1200, WHEEL_MS = 800;
export function resetFx() {
  S.ripples = []; S.press = null; S.presses = []; S.tags = []; S.wheel = null; S.kbd = null; S.hovers = [];
}
resetFx();
function tag(text, x, y, ms, accent, row = 0) {  // 鼠标旁的小标签：ms 之后 0.3 秒淡出
  const t = performance.now();
  S.tags = S.tags.filter((g) => g.row !== row);  // 同一行只留最新的一个，不叠在一起
  const g = { text, x, y, t, until: t + ms, accent, row };
  S.tags.push(g);
  return g;
}
const HAND_MS = 60;  // 按着挪时光标从上一个位置走到新位置用多久
export const TURN_MIN = 5;  // 光标挪了这么多（点，按画布缩放）才转朝向
function opFx(o) {
  if (o.kind === "move") {  // 按着挪：光标照真实位置走；这一步的光标不再照步骤的位置摆（S.hand）。按着的路线在 drawLive 里跟着光标记
    const c = S.cursor, from = c ? cursorNow(performance.now()) : { x: o.x, y: o.y };
    const now = performance.now(), born = c ? c.born : now;
    S.cursor = !S.glides ? { x: o.x, y: o.y, fromX: from.x, fromY: from.y, t: now, born }  // 「显示操作效果」关着：系统箭头
      : { keys: [[from.x, from.y, 0], [o.x, o.y, HAND_MS / 1000]], key: `hand|${o.n}`, t: now, born, dir: c?.dir ?? null,
        last: c?.last ?? null, turnFrom: c?.turnFrom ?? null };
    S.hand = S.stepKey;
    return;
  }
  if (!S.cursor || o.kind === "type") return;  // 打字的标签跟着步骤里打出来的字走（typedEffect）
  const now = performance.now(), { x, y } = cursorNow(now), button = o.button || "left", color = BUTTON_COLOR[button] || CLICK_COLOR;
  if (o.kind === "click" || o.kind === "double") {
    S.ripples.push({ x, y, t: now, color, double: o.kind === "double" });
    const text = o.kind === "double" ? `${BUTTON_TEXT[button] || ""}双击` : BUTTON_TEXT[button];
    if (text) tag(text, x, y, 600, color);
  } else if (o.kind === "press") {
    S.press = { x, y, t: now, color, path: [[x, y]], released: null };
  } else if (o.kind === "release") {
    const p = S.press;
    if (!p) return;
    p.path.push([x, y]);
    p.released = now;
    S.presses.push(p);
    S.press = null;
    tag(p.dragged ? "拖动" : `长按 ${((now - p.t) / 1000).toFixed(1)} 秒`, x, y, 700, color);
  } else if (o.kind === "scroll") {
    const w = S.wheel, dy = o.dy || 0, dx = o.dx || 0;
    const same = w && now < w.tag.until + 600 && w.dy * dy >= 0 && w.dx * dx >= 0;
    S.wheel = same ? w : { dy: 0, dx: 0, tag: tag("", x, y, WHEEL_MS, HOVER_COLOR) };
    S.wheel.dy += dy; S.wheel.dx += dx;
    const parts = [S.wheel.dy && `${S.wheel.dy > 0 ? "↓" : "↑"} ${Math.abs(S.wheel.dy)}`, S.wheel.dx && `${S.wheel.dx > 0 ? "→" : "←"} ${Math.abs(S.wheel.dx)}`].filter(Boolean);
    Object.assign(S.wheel.tag, { text: `滚动  ${parts.join("  ") || "0"}`, x, y, until: now + WHEEL_MS });
    if (!S.tags.includes(S.wheel.tag)) S.tags.push(S.wheel.tag);
  } else if (o.kind === "key") {
    const k = S.kbd && now < S.kbd.tag.until + 1000 ? S.kbd : { items: [], tag: tag("", x, y, KBD_MS, "rgb(230,230,230)", 1) };
    k.items = [...k.items, keyName(o.label || "")].slice(-3);
    Object.assign(k.tag, { text: `按键  ${k.items.join(" → ")}`, x, y, until: now + KBD_MS });
    if (!S.tags.includes(k.tag)) S.tags.push(k.tag);
    S.kbd = k;
    S.typed = null;  // 键盘那一行换成按键
  } else if (o.kind === "hover") {
    S.hovers.push({ x, y, t: now, ms: HOVER_MS });
    tag("悬停", x, y, HOVER_MS, HOVER_COLOR);
  }
}
// 按键的名字照执行时的写法：ctrl+v → Ctrl + V
const keyName = (k) => String(k).split("+").map((p) => (p.length === 1 ? p.toUpperCase()
  : { cmd: "⌘", command: "⌘", ctrl: "Ctrl", control: "Ctrl", alt: "Alt", option: "⌥", shift: "Shift", enter: "Enter", return: "Enter",
    esc: "Esc", escape: "Esc", space: "空格", tab: "Tab", backspace: "Backspace", delete: "Delete" }[p.toLowerCase()] || p)).join(" + ");
export const fxAlive = (now) => S.ripples.length || S.press || S.presses.length || S.hovers.length
  || S.tags.some((g) => now < g.until + 300);
// 打字效果，和真实执行时屏幕上的一样（flow/io/effects.py）：每个字一声青轴，鼠标右下方的标签逐字变长
export const TYPED_MS = 1200, TYPED_FADE = 300, TYPED_MAX = 16;
// 底部的步骤名：出现后停 2 秒再淡出，和系统「短提示」（Android Toast.LENGTH_SHORT）一样长，淡出 200ms
export const LABEL_MS = 2000, LABEL_FADE = 200;
export const labelAlive = (now) => S.label && now - S.label.t < LABEL_MS + LABEL_FADE;
function typedEffect(steps, before) {
  steps.forEach((step, i) => {
    const had = before?.steps[i]?.typed || "", now = step.typed || "";
    if (now.length <= had.length) return;
    S.typed = { text: now, t: S.typed?.step === i ? S.typed.t : performance.now(), last: performance.now(), step: i };
    S.tags = S.tags.filter((g) => g.row !== 1); S.kbd = null;  // 键盘那一行换成打的字
  });
}
export const typedText = (t) => `输入  ${t.length <= TYPED_MAX ? t : `…${t.slice(1 - TYPED_MAX)}`}`.replaceAll("\n", "⏎");
export const typedAlive = (now) => S.typed && now - S.typed.last < TYPED_MS + TYPED_FADE;
function closeStream() {
  if (S.ws) { S.ws.onclose = null; S.ws.close(); S.ws = null; }
}
// 系统的箭头光标（28×40 点，点击点在图片里的比例）
export const CURSOR = { img: null, w: 28, h: 40, hx: 5 / 28, hy: 5 / 40 };
fetch("/api/assistant/cursor").then(async (r) => {
  if (!r.ok) return;
  const [hx, hy] = (r.headers.get("X-Hotspot") || "").split(",").map(Number);
  if (hx >= 0 && hy >= 0) { CURSOR.hx = hx; CURSOR.hy = hy; }
  CURSOR.img = await createImageBitmap(await r.blob());
}).catch(() => { /* 取不到就画一个 */ });
// 点击效果，和真实执行时屏幕上的一样（flow/io/effects.py 的 _Click、_ring、_dot）：白描边的绿圈向外扩 + 中心一个点
export const CLICK_MS = 500;
const CLICK_COLOR = "rgb(33,196,94)";
export function drawClick(ctx, x, y, t, s, color = CLICK_COLOR, double = false) {
  const e = 1 - (1 - t) ** 3;
  const ring = (c, width, alpha, r = (8 + 24 * e) * s) => {
    ctx.globalAlpha = alpha; ctx.strokeStyle = c; ctx.lineWidth = width;
    ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.stroke();
  };
  const dot = (color, r, alpha) => {
    ctx.globalAlpha = alpha; ctx.fillStyle = color;
    ctx.beginPath(); ctx.arc(x, y, r * s, 0, 7); ctx.fill();
  };
  ctx.save();
  ring("#fff", 5 * s, (1 - t) * 0.85);
  ring(color, 3 * s, 1 - t);
  if (double) {  // 第二圈稍晚一点、小一点：两下点击
    const t2 = Math.max(0, t - 0.25) / 0.75, r2 = (6 + 16 * (1 - (1 - t2) ** 3)) * s;
    if (t2 > 0) { ring("#fff", 4.5 * s, (1 - t2) * 0.85, r2); ring(color, 2.5 * s, 1 - t2, r2); }
  }
  const d = Math.max(0, 1 - 2 * t);
  dot("#fff", 6, d * 0.85);
  dot(color, 4.5, d);
  ctx.restore();
}
// 长按：淡淡一圈 + 每秒转一圈的进度弧 + 中心一个点
export function drawHold(ctx, x, y, held, a, s, color) {
  ctx.save();
  ctx.lineCap = "round";
  ctx.globalAlpha = 0.35 * a; ctx.strokeStyle = color; ctx.lineWidth = 2 * s;
  ctx.beginPath(); ctx.arc(x, y, 16 * s, 0, 7); ctx.stroke();
  const turn = held < 30 ? (held % 1) * Math.PI * 2 : Math.PI * 2;
  ctx.globalAlpha = a; ctx.lineWidth = 4 * s;
  ctx.beginPath(); ctx.arc(x, y, 16 * s, -Math.PI / 2, -Math.PI / 2 + Math.max(0.02, turn)); ctx.stroke();
  ctx.fillStyle = color;
  ctx.beginPath(); ctx.arc(x, y, 5 * s, 0, 7); ctx.fill();
  ctx.restore();
}
// 悬停：呼吸的一圈 + 中心一个点
export function drawHover(ctx, x, y, age, a, s) {
  ctx.save();
  ctx.globalAlpha = 0.8 * a; ctx.strokeStyle = HOVER_COLOR; ctx.fillStyle = HOVER_COLOR; ctx.lineWidth = 2.5 * s;
  ctx.beginPath(); ctx.arc(x, y, (13 + 4 * Math.sin(age / 1200 * Math.PI * 2)) * s, 0, 7); ctx.stroke();
  ctx.beginPath(); ctx.arc(x, y, 3.5 * s, 0, 7); ctx.fill();
  ctx.restore();
}
// 拖动：起点一个点、沿路的线（白边、按键颜色的芯）、末端一个圈；a = 不透明度（松手后淡出）
export function drawDrag(ctx, pts, a, s, color = CLICK_COLOR) {
  if (pts.length < 2) return;
  const [x0, y0] = pts[0], [x1, y1] = pts[pts.length - 1];
  ctx.save();
  ctx.lineCap = "round"; ctx.lineJoin = "round";
  for (const [ink, width, alpha] of [["#fff", 7 * s, 0.7], [color, 4 * s, 0.9]]) {
    ctx.globalAlpha = alpha * a; ctx.strokeStyle = ink; ctx.lineWidth = width;
    ctx.beginPath(); ctx.moveTo(x0, y0);
    for (const [x, y] of pts.slice(1)) ctx.lineTo(x, y);
    ctx.stroke();
  }
  ctx.globalAlpha = a; ctx.fillStyle = color;
  ctx.beginPath(); ctx.arc(x0, y0, 5 * s, 0, 7); ctx.fill();
  for (const [ink, width, alpha] of [["#fff", 5 * s, 0.85], [color, 3 * s, 1]]) {
    ctx.globalAlpha = alpha * a; ctx.strokeStyle = ink; ctx.lineWidth = width;
    ctx.beginPath(); ctx.arc(x1, y1, 12 * s, 0, 7); ctx.stroke();
  }
  ctx.restore();
}
// 「显示操作效果」关着：系统箭头直接滑过去（先慢后快再慢，带一点弧度）
export const CURSOR_MS = 220;
const ease = (p) => (p < 0.5 ? 4 * p * p * p : 1 - (-2 * p + 2) ** 3 / 2);
function moveCursor(x, y) {
  const c = S.cursor;
  if (c && !c.keys && c.x === x && c.y === y) return;
  const from = c ? cursorNow(performance.now()) : { x: x - 0.04, y: y + 0.05 };
  S.cursor = { x, y, fromX: from.x, fromY: from.y, t: performance.now(), born: c ? c.born : performance.now() };
}
// 开着：绿色光标照着后台算好的路线游（step.glide：x、y 是 0–1，t 是秒；路线和快慢在 flow/glide.py）。
// 游的时候尖朝前、轻轻摆尾（不拖尾迹，用户的决定）；到了往前冲过一点再弹回停稳；停着时轻轻浮
function glideTo(keys, key) {
  const c = S.cursor;
  S.glides = true;  // 后台给了路线 = 开着「显示操作效果」：按着挪时也画绿色光标
  if (c?.key === key) return;
  S.cursor = { keys, key, t: performance.now(), born: c ? c.born : performance.now(), dir: c?.dir ?? null, last: null };
}
// 中途接上一件正在做的事（全屏窗口是另开的一页、刷新、切帮手）：光标直接停在最后一个有位置的步骤上。
// 只看最后一步的话，最后一步是「放大看」「等一下」这类没有位置的，光标就不见了
function placeCursor(d) {
  const i = (d.steps || []).findLastIndex((s) => s.at);
  if (i < 0) return;
  const st = d.steps[i], now = performance.now();
  if (st.glide?.length) {
    glideTo(st.glide, `${i + 1}|${st.glide[0]}|${st.glide[st.glide.length - 1]}`);
    S.cursor.t = now - (st.glide[st.glide.length - 1][2] + 1) * 1000;  // 已经游完、冲过头那一下也弹完了
  } else {
    moveCursor(st.at[0], st.at[1]);
    S.cursor.t = now - CURSOR_MS;
  }
  S.cursor.born = now - 1000;
}
export function cursorNow(now) {
  const c = S.cursor;
  if (c.keys) {
    const ks = c.keys, el = (now - c.t) / 1000, end = ks[ks.length - 1][2];
    if (el >= end) return { x: ks[ks.length - 1][0], y: ks[ks.length - 1][1], p: 1, still: el - end };
    let k = 1;
    while (k < ks.length - 1 && ks[k][2] < el) k++;
    const [x0, y0, t0] = ks[k - 1], [x1, y1, t1] = ks[k], r = (el - t0) / ((t1 - t0) || 1);
    return { x: x0 + (x1 - x0) * r, y: y0 + (y1 - y0) * r, p: el / end, still: -1 };
  }
  const p = Math.min(1, (now - c.t) / CURSOR_MS), e = ease(p);
  const bend = Math.sin(Math.PI * e) * 0.12;
  const dx = c.x - c.fromX, dy = c.y - c.fromY;
  return { x: c.fromX + dx * e - dy * bend, y: c.fromY + dy * e + dx * bend, p };
}
const DART_COLOR = "rgb(47,201,142)";
export const TIP_REST = -Math.PI / 2 - 0.36;  // 形状里箭头尖朝的方向（左上偏上）：停着、刚出现时就这样
const DART = (() => {  // 三角「飞镖」的轮廓（贝塞尔：点、进来的手柄、出去的手柄），绕点击点转 20° 让左边竖直
  const raw = [[[55, 30], [0, 0], [-7, -2]], [[43, 41], [-1, -8], [0, 0]], [[64, 98], [0, 0], [3, 8]], [[77, 99], [-4, 7], [0, 0]],
    [[86, 79], [0, 0], [2, -4]], [[95, 70], [-4, 2], [0, 0]], [[108, 63], [0, 0], [7, -4]], [[107, 50], [7, 3], [0, 0]]];
  const a = 20 * Math.PI / 180, c = Math.cos(a), s = Math.sin(a), turn = ([x, y]) => [x * c - y * s, x * s + y * c];
  return raw.map(([v, ti, to]) => [turn([v[0] - 55, v[1] - 30]), turn(ti), turn(to)]);
})();
export function drawDart(ctx, x, y, rot, s) {
  const k = 0.27 * s;
  ctx.save(); ctx.translate(x, y); ctx.rotate(rot); ctx.scale(k, k);
  ctx.beginPath(); ctx.moveTo(...DART[0][0]);
  DART.forEach((a, i) => { const b = DART[(i + 1) % DART.length]; ctx.bezierCurveTo(a[0][0] + a[2][0], a[0][1] + a[2][1], b[0][0] + b[1][0], b[0][1] + b[1][1], b[0][0], b[0][1]); });
  ctx.closePath(); ctx.shadowColor = DART_COLOR; ctx.shadowBlur = 26 * k; ctx.fillStyle = DART_COLOR; ctx.fill();
  ctx.shadowBlur = 0; ctx.lineWidth = 5; ctx.strokeStyle = "#fff"; ctx.lineJoin = "round"; ctx.stroke(); ctx.fill();
  ctx.restore();
}
// 全屏时有帮手问你问题：底栏右边的聊天按钮上冒一个气泡提醒，点它推出聊天面板回答
function askedYou(workers) {
  S.wkAsked ||= {};
  for (const w of workers) {
    const was = S.wkAsked[w.id];
    S.wkAsked[w.id] = w.status;
    if (w.status !== "waiting" || was === "waiting" || !S.full || S.chat || !me()) continue;
    const btn = fsBar.querySelector(".fs-chat");
    late.speaking.then(() => Greet.ack(btn, btn, () => setChat(true), `${w.icon || "✦"} ${w.short || w.title}在等你回答`));
  }
}
// 接管（take over）：直播窗标题栏「✋ 我来操作」；接管着的时候它变成橙色「你在操作」，画面上盖一层「窗口在你的屏幕上」
const takeBtn = live.querySelector("[data-take]"), held = live.querySelector(".live-held");
function syncTake(d) {
  const on = !!d?.taken, can = !!d && active(d) && !!d.live;
  takeBtn.hidden = !(can || on);
  takeBtn.classList.toggle("taken", on);
  takeCmd(on);
  takeBtn.querySelector("span").textContent = on ? "你在操作" : "我来操作";
  takeBtn.title = on ? "点一下交还给助手" : "助手停下来，它正在用的窗口挪到你的屏幕上，你自己操作";
  held.hidden = !on;
  if (on) held.style.top = `${live.querySelector(".live-screen").offsetTop}px`;
}
// 按钮上的命令（data-command）跟着状态换：我来操作 = live.take，你在操作 = live.give_back；带上正看着的帮手
const takeCmd = (on) => {
  takeBtn.dataset.command = on ? "live.give_back" : "live.take";
  takeBtn.dataset.args = JSON.stringify({ worker: S.run?.data?.worker || "" });
};
export const takeOver = () => Commands.run("live.take", { worker: S.run?.data?.worker || "" }).catch((e) => toast(e.message, true));


function onState(d) {
  // 服务器一件事都没有（工作室重启过）：页面上还在做的那件已经没了，收尾说一声，不然一直转圈
  if (!d && active(S.run?.data)) d = { ...S.run.data, status: "failed", error: "工作室重启了，这件事没做完", hint: "要的话再说一遍" };
  if (d?.workers) {
    askedYou(d.workers);
    S.workers = d.workers;
    for (const w of d.workers) if (w.run?.id) workerRun[w.id] = w.run.id;
    if (d.worker) workerRun[d.worker] = d.id;
    for (const w of d.workers) if (w.run && active(w.run) && !S.runs[w.run.id] && S.run) late.addRun(w.run.id, w.run.text, w.run, false);  // 刷新后没在看的帮手：卡片也接上
    for (const w of d.workers) if (w.run && S.runs[w.run.id]) S.runs[w.run.id].icon = w.icon;  // 做完收起时那一行用它的图标
    for (const w of d.workers) if (w.run) onOther(w.run);  // 没在看的帮手（也包括刚才还在看的那个）
  }
  if (d && S.run && S.run.id !== d.id) {
    if (S.runs[d.id]) switchTo(S.runs[d.id]);  // 正看着的帮手换了
    else if (active(d) && !d.prev && !S.sending) { late.addRun(d.id, d.text, d); return; }  // 别处派的、正看着的帮手：跟上
  }
  let run = S.run;
  if (d && run && run.id !== d.id && d.prev?.id === run.id) {  // 上一句做完、马上接着做排着队的下一句：先把上一句收尾，再跟上新的
    onState(d.prev);
    if (active(d)) late.addRun(d.id, d.text, d);
    return;
  }
  if (!d || !run || run.id !== d.id) return;
  const before = run.data;
  // 虚拟屏开了才出现。太窄放不下，就只留「直播」小按钮，不盖住助手窗
  // 不用人看着的事（下载这类）：不自动弹，想看点「直播」
  if (d.live && !d.quiet && !before?.live && !S.liveClosedByUser && room() >= MIN_LIVE_W) S.liveOpen = true;
  const last = d.steps[d.steps.length - 1];
  if (run.joined) {  // 中途接上的：停在最后一个有位置的步骤上，不从头游
    placeCursor(d);
    run.joined = false;
  }
  // 这一步有了位置：光标移过去；按钮类再放波纹和音效
  S.stepKey = `${d.steps.length}|${last?.at}`;
  // 按着挪的时候光标跟真实位置，不回到这一步的位置；拖动那一步只跟真实的手走（预定路线跑在手前面，会被往回拉）
  if (last?.at && S.hand !== S.stepKey && !last.drag) {
    if (last.glide?.length) glideTo(last.glide, `${d.steps.length}|${last.glide[0]}|${last.glide[last.glide.length - 1]}`);
    else moveCursor(last.at[0], last.at[1]);
  }
  // 波纹、长按、拖动这些特效按每一个真实操作画（opsEffect），不按步骤：连着点时两次更新之间按了好几下也一下不漏
  typedEffect(d.steps, before);
  opsEffect(run, d);
  if (last && last.name !== S.label?.text) S.label = { text: last.name, t: performance.now() };
  run.data = d;
  syncTake(d);
  run.secAt = performance.now();  // 后台只在有新进度时才报秒数：两次之间页面自己往上数
  late.heard(run, d);
  hunchOf(run, d);
  const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  run.card.innerHTML = cardHtml(run);
  if (keep) body.scrollTop = body.scrollHeight;
  if (d.status === "waiting" && run.asked !== d.note) {
    run.asked = d.note;
    const was = S.restoring;
    S.restoring ||= !!run.resumed;  // 换页回来：问过的那句早就打出来过了，直接摆上
    if (d.questions?.length) { run.askBlock = late.questionsBlock(d.note, d.questions); place(run.askBlock, run); body.scrollTop = body.scrollHeight; }
    else if (d.options?.length) { run.askBlock = late.choiceBlock(d.note, d.options); place(run.askBlock, run); body.scrollTop = body.scrollHeight; }
    else note(d.note, "", run);
    S.restoring = was;
  }
  run.resumed = false;
  if (run.askBlock && d.status !== "waiting") {  // 答过了（点的、打字回的都算）：按钮收起来，标出选的哪项
    late.settleChoice(run.askBlock);
    run.askBlock = null;
  }
  late.drawAnswers(run, d);
  if (d.status === "running") run.asked = null;
  for (const c of d.cards || []) {  // 网页里有好几个视频：挑选卡片（和视频页弹窗里的是同一项）
    if (c.kind !== "pick") continue;
    const open = (run.pickOpen ||= {})[c.id];
    if (c.picked && open?.isConnected) { open.replaceWith(late.pickCard(c, true)); delete run.pickOpen[c.id]; }  // 打字挑的：也收起来
    if ((run.pickShown ||= new Set()).has(c.id)) continue;
    run.pickShown.add(c.id);
    const card = late.pickCard(c, !!c.picked);
    if (!c.picked) run.pickOpen[c.id] = card;
    place(card, run);
    body.scrollTop = body.scrollHeight;
  }
  for (const c of d.cards || []) {  // 下载的文件：第一行出现就放进聊天，之后每次更新进度
    if (c.kind !== "files" || !late.fileRows(c).length) continue;
    if (run.filesCard) run.filesCard.update(c);
    else if (!run.told) { run.filesCard = late.filesCard(c); place(run.filesCard, run); body.scrollTop = body.scrollHeight; }  // 已经收尾的（刷新后只为接着放画面的那个）：聊天记录里画过了
  }
  if (!active(d) && before?.status !== d.status && !run.told) {
    tell(run, d);
    if (d.status === "stopped") {  // 你点了停下：排着队的那几句也不做了
      for (const q of S.queue.splice(0)) { q.tag.textContent = "已停下，没回"; }
    }
    // 虚拟显示器留着（设置里保留）：直播窗和画面都留着。不留：收完最后一帧再收起直播窗
    // 别的帮手还在干：通道留着（状态更新也走它，关了帮手栏、别的帮手的进展都不再动），只收起直播窗
    if (!d.kept) setTimeout(() => { if (S.run === run) { if (!wkBusy().length) closeStream(); hideLive(run); } }, LIVE_LINGER_MS);
  }
  sync();
  renderStrip();
  renderCap();
  renderGoal();
  renderRest();
  late.wake();
}
// 直播窗常驻：做完了、虚拟显示器留着，直播窗不收，等最后的字幕打完换成「空闲中」（画面调暗，写上一个目标）。
// 新的一件事开始就撤掉。场景页（录像、直播推流用的）不显示：录像结尾不录到变暗的画面
const REST_AFTER_MS = 2500, REST_MAX_MS = 20000;
const REST_WORD = { done: "已完成", failed: "没做成", stopped: "已停下" };
function renderRest() {
  const d = S.run?.data;
  const resting = !SCENE && !!d && !active(d) && !!d.kept;
  if (!resting) { clearTimeout(S.restTimer); S.restTimer = 0; S.restOf = null; setRest(null); return; }
  if (S.restOf === d.id) return;
  S.restOf = d.id;
  const typing = Math.min(REST_MAX_MS, [...(d.note || "")].length / CAP_CPS * 1000);
  clearTimeout(S.restTimer);
  S.restTimer = setTimeout(() => { if (S.run?.data?.id === d.id && !active(S.run.data)) setRest(S.run.data); }, typing + REST_AFTER_MS);
}
function setRest(d) {
  live.classList.toggle("rest", !!d);
  live.querySelector(".lv-rest").hidden = !d;
  live.querySelector(".live-state").textContent = d ? "· 空闲中" : "";
  if (!d) return;
  const goal = d.objective || "", word = REST_WORD[d.status] || "已完成";
  live.querySelector(".lr-s").innerHTML = goal ? `上一个：${esc(goal)} · <b class="${d.status === "done" ? "ok" : ""}">${word}</b>` : "";
}
// 回答的出处：平时只露一行「N 个来源」，点开是来源列表（每行前面是网站图标），点一条直接在新标签页打开那个网站。
// 图标直接从那个网站取（/favicon.ico，浏览器自己缓存），取不到换成按网站名配色的小圆点
const siteIcon = (c) => `<img class="ct-fav" alt="" src="${esc(`${new URL(c.url).origin}/favicon.ico`)}" data-h="${hueOf(c.site)}" referrerpolicy="no-referrer">`;
function citeFold(cites, run, last) {
  const box = el(`<div class="ct"><button type="button" data-ui="toggle" class="ct-fold">${cites.length} 个来源<span class="ct-arrow">›</span></button><div class="ct-list" hidden>${
    cites.map((c) => `<a class="ct-item" href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">${siteIcon(c)}<span>${esc(c.title || c.site)}</span><small>${esc(c.site)}</small></a>`).join("")}</div></div>`);
  box.querySelectorAll("img.ct-fav").forEach((img) => img.addEventListener("error", () => {
    img.replaceWith(Object.assign(document.createElement("i"), { className: "ct-fav ct-dot", style: `--h:${img.dataset.h}` }));
  }, { once: true }));
  if (last?.isConnected && last.classList.contains("bub")) last.append(box); else place(box, run);
  const list = box.querySelector(".ct-list");
  box.querySelector(".ct-fold").addEventListener("click", () => {
    list.hidden = !list.hidden;
    box.classList.toggle("open", !list.hidden);
  });
}
// 一件事做完了：把回答（或停下、出错的说明）写在它的卡片后面；做成了流程再给个链接
export function tell(run, d) {
  run.told = true;
  // 自动剪辑的结果卡片：放在回答前面（回答一两句说剪了什么，卡片是细节）
  (d.cards || []).forEach((c) => { if (c.kind === "edit" && !(run.editShown ||= new Set()).has(c.id)) { run.editShown.add(c.id); place(late.editCard(c), run); } });
  if (d.status === "done") {
    if (d.note || !d.sticker) {
      const typed = note(d.note || "做完了。", "", run, d.task ? "all" : true, d.sticker);
      const last = run.tail;  // 回答的最后一条气泡：「N 个来源」收在它里面
      if (d.cites?.length) Promise.resolve(typed).then(() => citeFold(d.cites, run, last));
    } else stickerAfter(d.sticker, run, null, true);
    if (d.suggest && !S.restoring && run === S.run) showSuggest(d.suggest);
    (d.cards || []).forEach((c) => {
      if (c.kind === "pick" && !(run.pickShown ||= new Set()).has(c.id)) place(late.pickCard(c, true), run);  // 回看旧任务：只看
      if (c.kind === "moments" && c.hits?.length) place(late.momentsCard(c), run);
      if (c.kind === "show") place(late.showCard(c), run);
      if (c.kind === "files" && !run.filesCard && late.fileRows(c).length) place(run.filesCard = late.filesCard(c), run);  // 回看旧任务
      if (c.kind !== "video") return;
      place(late.videoCard(c), run);
      const sum = late.videoSummary(c);
      if (sum) place(sum, run);
    });
    if (d.flow_id) {
      place(el(`<a class="assist-link" href="/?flow=${encodeURIComponent(d.flow_id)}">打开流程 ›</a>`), run);
      body.scrollTop = body.scrollHeight;
    }
  }
  else if (d.status === "stopped" && d.note) note(d.note, "stopped", run);
  else if (d.status === "failed") note(`${d.error}${d.hint ? `${/[。！？]$/.test(d.error) ? "" : "。"}${d.hint}` : ""}`, "stopped", run);
  // 回答放好了再接上（马上放：重画聊天记录时推迟放会跑到所有记录的最后面）：
  // 记忆更新；改了软件里的东西跟「设置改了」卡片（停下、出错了也照样列出已经改了的）
  (run.memos || []).splice(0).forEach((c) => place(late.memoCard(c), run));
  (d.cards || []).forEach((c) => { if (c.kind === "settings") place(late.settingsCard(c), run); });
}
// 任务结束：结果已经写在聊天窗里，直播窗看完最后一帧就自己收起。你正指着它、拖着它就等你松开
function hideLive(run) {
  if (S.run !== run || !S.liveOpen || active(run.data) || S.full) return;  // 全屏时留着，你自己退
  if (live.matches(":hover") || head.classList.contains("dragging")) { setTimeout(() => hideLive(run), 500); return; }
  const done = () => { if (S.run === run && !active(run.data)) { S.liveOpen = false; sync(); } };
  if (late.calmMotion()) { done(); return; }
  live.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateY(10px) scale(.94)" }],
    { duration: 240, easing: "ease-in" }).onfinish = done;
}
export function openStream() {
  closeStream();
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/assistant/live${ONLY}`);
  ws.binaryType = "blob";
  ws.onmessage = async (e) => {
    if (typeof e.data === "string") { onState(JSON.parse(e.data)); return; }
    const seq = S.frameSeq = (S.frameSeq || 0) + 1;
    const img = await createImageBitmap(e.data);
    if (seq < (S.shownSeq || 0)) { img.close?.(); return; }  // 解码有快有慢：晚到的旧帧不盖新帧
    S.shownSeq = seq;
    S.image?.close?.();
    S.image = img;
    const ratio = img.width / img.height;
    if (Math.abs(ratio - S.ratio) > 0.01) { S.ratio = ratio; if (S.liveOpen) placeLive(); }
    late.drawLive();
  };
  ws.onclose = () => { S.ws = null; if (active(S.run?.data) || wkBusy().length) setTimeout(openStream, 1000); };
  S.ws = ws;
}
