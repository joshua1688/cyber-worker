// 定时页：大字是最近要跑的任务，有待审核的才出现提醒条，下面是其他任务。
// 新建、改规则都找助手说一句（「每天 9 点看一下评论」「改成两小时一次」）；这里只管看、暂停。
// 数据来自 /api/schedule，任务有变化（新建、跑完）时服务端推 schedule 事件，页面重新拉一次。
"use strict";

const S = { jobs: [], pending: 0, loaded: false, error: "" };
const TONES = ["t3", "t2", "t1", "t4"];
const WEEK = "日一二三四五六";

function escapeText(s) {
  const d = document.createElement("div");
  d.textContent = s ?? "";
  return d.innerHTML;
}

const pad = (n) => String(n).padStart(2, "0");
const hm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
const daysBetween = (a, b) => Math.round((dayStart(b) - dayStart(a)) / 86400000);

// 下次什么时候：今天写几点；明天、后天写出来；一周内写周几；再远写日期
function whenOf(iso, now = new Date()) {
  const d = new Date(iso);
  const days = daysBetween(now, d);
  if (days <= 0) return hm(d);
  if (days === 1) return `明天 ${hm(d)}`;
  if (days === 2) return `后天 ${hm(d)}`;
  if (days < 7) return `周${WEEK[d.getDay()]} ${hm(d)}`;
  return `${d.getMonth() + 1} 月 ${d.getDate()} 日 ${hm(d)}`;
}

// 时间下面的小字：一小时内倒数分钟，今天以内说还有几小时，再远不写（时间里已经写了哪天）
function hintOf(iso, now = new Date()) {
  const min = Math.round((new Date(iso) - now) / 60000);
  if (min <= 0) return "马上";
  if (min < 60) return `还有 ${min} 分钟`;
  if (daysBetween(now, new Date(iso)) === 0) return `还有 ${Math.round(min / 60)} 小时`;
  return "";
}

// 上次跑得怎么样：一句话 + 颜色（没跑成红、没跑橙）
function lastOf(j) {
  const when = j.last_at ? `${relDay(j.last_at)} ` : "";
  const note = (j.last_note || "").split("\n")[0].trim();
  if (j.last_status === "running") return { text: "正在做…", level: "" };
  if (j.last_status === "ok") return { text: note && note.length <= 24 ? `${when}${note}` : `${when}正常`, level: "" };
  if (j.last_status === "failed") return { text: `${when}没跑成：${note || "没做完"}`, level: "bad" };
  if (j.last_status === "skipped") return { text: `${when}没跑：${note || "助手在忙"}`, level: "warn" };
  return { text: "还没跑过", level: "" };
}

function relDay(iso) {
  const days = daysBetween(new Date(iso), new Date());
  return days === 0 ? "今天" : days === 1 ? "昨天" : `${days} 天前`;
}

// 开关：开着的点了暂停（schedule.pause），关着的点了恢复（schedule.resume），和跟助手说的走同一条命令
const sw = (j) => `<button class="sched-sw ${j.on ? "on" : ""}" type="button" role="switch" aria-checked="${j.on}" aria-label="${j.on ? "暂停" : "开启"}「${escapeText(j.name)}」" data-command="schedule.${j.on ? "pause" : "resume"}" data-args='{"id":${j.id}}'></button>`;
const mark = (j) => `<span class="sched-mark ${j.on ? TONES[j.id % TONES.length] : "t5"}">${escapeText([...j.name][0] || "定")}</span>`;

function row(j) {
  const last = lastOf(j);
  const sub = `${escapeText(j.rule)}${j.on ? ` · ${escapeText(last.text)}` : ""}`;
  return `<div class="sched-row ${j.on ? "" : "off"}">
    ${mark(j)}
    <div class="sched-what"><b title="${escapeText(j.say)}">${escapeText(j.name)}</b><small class="sched-sub ${j.on ? last.level : ""}">${sub}</small></div>
    <div class="sched-when"><b>${j.on && j.next_at ? escapeText(whenOf(j.next_at)) : j.once && j.last_status ? "跑完了" : "已暂停"}</b><small>${j.on && j.next_at ? escapeText(hintOf(j.next_at)) : ""}</small></div>
    ${sw(j)}</div>`;
}

function render() {
  const on = S.jobs.filter((j) => j.on && j.next_at).sort((a, b) => a.next_at.localeCompare(b.next_at));
  const off = S.jobs.filter((j) => !(j.on && j.next_at));
  const [next, ...rest] = on;
  const head = `<div class="sched-head"><h1>定时</h1><button class="btn" type="button" id="sched-new" data-command="assistant.open" data-args='{"hint":"比如：每天 9 点看一下评论"}'>${icon("spark")}让助手新建</button></div>`;
  const notice = S.pending > 0
    ? `<a class="sched-notice" href="/review"><i></i>有 ${S.pending} 条回复等你审核<span>去审核 ›</span></a>` : "";
  let body;
  if (!S.loaded) body = "";
  else if (S.error) body = `<div class="sched-empty"><b>读不到定时任务</b><small>${escapeText(S.error)}</small></div>`;
  else if (!S.jobs.length) {
    body = `<div class="sched-empty"><b>还没有定时任务</b><small>找助手说一句就行，比如「每天 9 点看一下评论」「每半小时看看家庭群有没有新消息」</small></div>`;
  } else {
    const last = next ? lastOf(next) : null;
    body = `${next ? `<section class="sched-hero"><div class="sched-clock">${escapeText(whenOf(next.next_at))}</div>
      <div class="sched-what"><span class="sched-soon">${escapeText(hintOf(next.next_at) || next.rule)}</span><b title="${escapeText(next.say)}">${escapeText(next.name)}</b><small class="sched-sub ${last.level}">${escapeText(next.rule)} · ${escapeText(last.text)}</small></div>${sw(next)}</section>` : ""}
      <div class="sched-list">${rest.map(row).join("")}${off.map(row).join("")}</div>`;
  }
  $("#sched-main").innerHTML = head + notice + body;
  hydrateIcons($("#sched-main"));
}

async function load() {
  try {
    const got = await api("GET", "/api/schedule");
    Object.assign(S, { jobs: got.jobs || [], pending: got.pending || 0, error: "" });
  } catch (e) {
    S.error = e.message || String(e);
  }
  S.loaded = true;
  render();
}

const flip = (on) => async (args) => {
  const j = S.jobs.find((x) => x.id === Number(args.id));
  if (j) { j.on = on; render(); }  // 先在页面上拨过去，服务端回来再校准（schedule 事件会重新拉）
  try { return await Commands.server(on ? "schedule.resume" : "schedule.pause", args); } catch (err) {
    if (j) { j.on = !on; render(); }
    throw err;
  }
};
Commands.on("schedule.pause", flip(false));
Commands.on("schedule.resume", flip(true));

connectEvents((ev) => {
  if (ev.type === "settings") Settings.applyRemote(ev);
  if (ev.type === "schedule" || ev.type === "review") load();
});
hydrateIcons();
render();
load();
setInterval(render, 30000);  // 倒数的分钟跟着走

function startTour() {
  Tour.start([
    { el: "#sched-new", title: "新建定时任务", body: "点这里找助手，说一句话就行，比如：每天 9 点看一下评论。改时间、删掉也是跟它说。" },
    { el: ".sched-hero", when: () => !!$(".sched-hero"), title: "下一个任务", body: "最大的这块是接下来最先要做的事。右边的开关可以暂停它。" },
    { el: ".sched-list", when: () => !!$(".sched-list"), title: "其他任务", body: "别的定时任务都在这里，看什么时候跑、上次跑得怎么样。不想跑了就关掉开关。" },
  ], "cw.tour.schedule");
}
Commands.on("page.tour", () => { startTour(); return ""; });
if (!Tour.seen("cw.tour.schedule")) startTour();
