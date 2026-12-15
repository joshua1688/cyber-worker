// 定时页：大字是最近要跑的任务，有待审核的才出现提醒条，下面是其他任务。
// 右上角「＋ 新建」弹出表单；点列表里的任务弹同一个表单来修改、删除。助手也能新建、修改（同一组命令）。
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
  return `<div class="sched-row ${j.on ? "" : "off"}" role="button" tabindex="0" data-ui="open" data-job="${j.id}">
    ${mark(j)}
    <div class="sched-what"><b title="${escapeText(j.say)}">${escapeText(j.name)}</b><small class="sched-sub ${j.on ? last.level : ""}">${sub}</small></div>
    <div class="sched-when"><b>${j.on && j.next_at ? escapeText(whenOf(j.next_at)) : j.once && j.last_status ? "跑完了" : "已暂停"}</b><small>${j.on && j.next_at ? escapeText(hintOf(j.next_at)) : ""}</small></div>
    ${sw(j)}</div>`;
}

function render() {
  const on = S.jobs.filter((j) => j.on && j.next_at).sort((a, b) => a.next_at.localeCompare(b.next_at));
  const off = S.jobs.filter((j) => !(j.on && j.next_at));
  const [next, ...rest] = on;
  const head = `<div class="sched-head"><h1>定时</h1><button class="btn primary" type="button" id="sched-new" data-ui="open">${icon("plus")}新建</button></div>`;
  const notice = S.pending > 0
    ? `<a class="sched-notice" href="/review"><i></i>有 ${S.pending} 条回复等你审核<span>去审核 ›</span></a>` : "";
  let body;
  if (!S.loaded) body = "";
  else if (S.error) body = `<div class="sched-empty"><b>读不到定时任务</b><small>${escapeText(S.error)}</small></div>`;
  else if (!S.jobs.length) {
    body = `<div class="sched-empty"><b>还没有定时任务</b><small>点右上角「新建」，比如每天 9 点看一下评论</small></div>`;
  } else {
    const last = next ? lastOf(next) : null;
    body = `${next ? `<section class="sched-hero" role="button" tabindex="0" data-ui="open" data-job="${next.id}"><div class="sched-clock">${escapeText(whenOf(next.next_at))}</div>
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

// ---------------- 新建 / 修改的表单 ----------------
// F：表单里正在填的（还没保存）。kind = once / day / week / month / every
const KINDS = [["once", "只一次"], ["day", "每天"], ["week", "每周"], ["month", "每月"], ["every", "每隔几分钟"]];
let F = null;
let dlg = null;

function kindOf(j) {
  if (j.once) return "once";
  if (j.every) return "every";
  if (j.monthday) return "month";
  if (j.days || j.weekday) return "week";
  return "day";
}

function openForm(job) {
  const now = new Date(Date.now() + 3600000);
  const ymd = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  F = job
    ? { id: job.id, job, say: job.say, kind: kindOf(job), date: (job.once || "").slice(0, 10) || ymd,
        time: (job.once || "").slice(11, 16) || job.at || "09:00",
        days: (job.days || (job.weekday ? String(job.weekday) : "")).split(",").filter(Boolean).map(Number),
        monthday: job.monthday || 1, every: job.every || 30, between: job.between || "", next: null, error: "", open: "" }
    : { id: null, say: "", kind: "day", date: ymd, time: "09:00", days: [], monthday: 1, every: 30, between: "",
        next: null, error: "", open: "" };
  if (F.kind === "week" && !F.days.length) F.days = [1, 2, 3, 4, 5];
  if (!dlg) {
    dlg = document.createElement("dialog");
    dlg.className = "sched-form";
    document.body.append(dlg);
    dlg.addEventListener("click", (e) => { if (backdropClick(e, dlg)) dlg.close(); });
    dlg.addEventListener("input", onInput);
    dlg.addEventListener("change", onInput);
    dlg.addEventListener("click", onFormClick);
    dlg.addEventListener("cancel", (e) => {  // Esc：日期或时间的弹出层开着时只收起它
      if (!F.open) return;
      e.preventDefault();
      setOpen("");
    });
  }
  drawForm();
  dlg.showModal();
  if (!job) dlg.querySelector("textarea")?.focus();
  preview();
}

// 「只一次」的哪天：按钮 + 和审计页一样的月历（今天以前的不能选）
function dateLabel(day) {
  const d = new Date(`${day}T00:00:00`);
  const gap = daysBetween(new Date(), d);
  const tag = gap === 0 ? "今天" : gap === 1 ? "明天" : gap === 2 ? "后天" : `周${WEEK[d.getDay()]}`;
  return `${d.getMonth() + 1}月${d.getDate()}日 · ${tag}`;
}

function calHtml() {
  const today = Calendar.dayStr(new Date());
  return Calendar.html({ month: F.calMonth, selected: F.date, min: Calendar.monthOf(today),
                         mark: (day) => ({ off: day < today }) });
}

function datePick() {
  const open = F.open === "date";
  return `<div class="sched-pick" data-pick="date">
    <button type="button" class="input sched-date" data-ui="toggle" data-open="date" aria-haspopup="dialog" aria-expanded="${open}">${icon("calendar")}<span>${dateLabel(F.date)}</span></button>
    <div class="menu day-cal sched-cal" role="dialog" aria-label="选日期" ${open ? "" : "hidden"}>${open ? calHtml() : ""}</div></div>`;
}

// 时间：按钮 + 时、分两列滚动（time-picker.js）
function timePick() {
  const open = F.open === "time";
  return `<div class="sched-pick" data-pick="time">
    <button type="button" class="input sched-time" data-ui="toggle" data-open="time" aria-haspopup="dialog" aria-expanded="${open}">${icon("clock")}<span>${F.time}</span></button>
    <div class="menu tp-pop sched-tp" role="dialog" aria-label="选时间" ${open ? "" : "hidden"}>${open ? TimePicker.html(F.time) : ""}</div></div>`;
}

function pickTime(part, v) {
  const [h, m] = F.time.split(":");
  F.time = part === "h" ? `${v}:${m}` : `${h}:${v}`;
  dlg.querySelector(".sched-time span").textContent = F.time;
  preview();
}

// 打开 / 收起日期或时间的弹出层（which 为空 = 都收起）
function setOpen(which) {
  const was = F.open;
  F.open = which;
  F.calMonth = Calendar.monthOf(F.date);
  for (const kind of new Set([was, which])) {
    const pick = kind && dlg.querySelector(`.sched-pick[data-pick=${kind}]`);
    if (pick) pick.outerHTML = kind === "date" ? datePick() : timePick();
  }
  hydrateIcons(dlg);
  if (which === "time") TimePicker.bind(dlg.querySelector(".sched-tp"), pickTime);
}

function whenFields() {
  const time = timePick();
  if (F.kind === "once") return `${datePick()}${time}`;
  if (F.kind === "day") return time;
  if (F.kind === "week") {
    const days = [1, 2, 3, 4, 5, 6, 7].map((d) => `<button type="button" class="sched-day ${F.days.includes(d) ? "on" : ""}" data-ui="pick" data-day="${d}" aria-pressed="${F.days.includes(d)}">${WEEK[d % 7]}</button>`).join("");
    return `<div class="sched-days">${days}</div>${time}`;
  }
  if (F.kind === "month") return `<span class="sched-unit">每月</span><input class="input" type="number" min="1" max="31" data-f="monthday" value="${F.monthday}"><span class="sched-unit">号</span>${time}`;
  return `<span class="sched-unit">每隔</span><input class="input" type="number" min="5" max="10080" step="5" data-f="every" value="${F.every}"><span class="sched-unit">分钟</span>`;
}

function footNote() {
  if (F.error) return `<span class="sched-next bad">${escapeText(F.error)}</span>`;
  return F.next ? `<span class="sched-next">下次：<b>${escapeText(whenOf(F.next))}</b></span>` : `<span class="sched-next"></span>`;
}

function drawForm() {
  const edit = F.id != null;
  dlg.innerHTML = `
    <div class="sched-form-h"><b>${edit ? "修改定时任务" : "新建定时任务"}</b><button class="icon-btn" type="button" data-ui="close" aria-label="关掉">${icon("x")}</button></div>
    <div class="sched-form-b">
      <label class="sched-field"><span>让助手做什么</span><textarea class="input" data-f="say" placeholder="比如：看一下家庭群有没有新消息">${escapeText(F.say)}</textarea></label>
      <div class="sched-field"><span>什么时候</span>
        <div class="seg">${KINDS.map(([k, t]) => `<button type="button" class="${F.kind === k ? "on" : ""}" data-ui="pick" data-kind="${k}">${t}</button>`).join("")}</div>
        <div class="sched-when-row">${whenFields()}</div>
      </div>
    </div>
    <div class="sched-form-f">${edit ? `<button type="button" class="sched-del" data-command="schedule.delete" data-args='{"id":${F.id}}'>删除</button>` : footNote()}
      <button type="button" class="btn" data-ui="close">取消</button>
      <button type="button" class="btn primary" data-command="${edit ? "schedule.change" : "schedule.add"}" data-toast>${edit ? "保存" : "建好"}</button></div>`;
  hydrateIcons(dlg);
}

function onInput(e) {
  const k = e.target.dataset?.f;
  if (!k) return;
  F[k] = e.target.type === "number" ? Number(e.target.value) : e.target.value;
  if (k !== "say") preview();
}

function onFormClick(e) {
  if (e.target.closest("[data-ui=close]")) return dlg.close();
  const toggle = e.target.closest("[data-open]")?.dataset.open;
  if (toggle) return setOpen(F.open === toggle ? "" : toggle);
  const nav = e.target.closest(".sched-cal [data-cal]");
  if (nav) {
    F.calMonth = Calendar.shift(F.calMonth, +nav.dataset.cal);
    dlg.querySelector(".sched-cal").innerHTML = calHtml();
    return hydrateIcons(dlg);
  }
  const cal = e.target.closest(".sched-cal .cal-day");
  if (cal) {
    F.date = cal.dataset.day;
    setOpen("");
    return preview();
  }
  if (F.open && clickedOutside(e, ".sched-pick")) setOpen("");
  const kind = e.target.closest("[data-kind]")?.dataset.kind;
  if (kind && kind !== F.kind) {
    F.kind = kind;
    F.open = "";
    if (kind === "week" && !F.days.length) F.days = [1, 2, 3, 4, 5];
    drawForm();
    preview();
    return;
  }
  const day = e.target.closest("[data-day]");
  if (day) {
    const d = Number(day.dataset.day);
    F.days = F.days.includes(d) ? F.days.filter((x) => x !== d) : [...F.days, d].sort();
    day.classList.toggle("on");
    day.setAttribute("aria-pressed", String(F.days.includes(d)));
    preview();
  }
}

// 表单 → 命令的时间参数（schedule.add / change 的写法）
function ruleArgs() {
  if (F.kind === "once") return { once: `${F.date} ${F.time}` };
  if (F.kind === "day") return { at: F.time };
  if (F.kind === "week") return { at: F.time, days: F.days.length ? F.days : [] };
  if (F.kind === "month") return { at: F.time, monthday: F.monthday };
  return { every_minutes: F.every, ...(F.between ? { between: F.between } : {}) };
}

let previewAt = 0;
async function preview() {
  const mine = ++previewAt;
  if (F.kind === "week" && !F.days.length) {
    Object.assign(F, { next: null, error: "选一周里的哪几天" });
  } else {
    try {
      const got = await api("POST", "/api/schedule/preview", ruleArgs());
      if (mine !== previewAt) return;
      Object.assign(F, { next: got.next_at, error: "" });
    } catch (e) {
      if (mine !== previewAt) return;
      Object.assign(F, { next: null, error: e.message || String(e) });
    }
  }
  const foot = dlg?.querySelector(".sched-next");
  if (foot && F.id == null) foot.outerHTML = footNote();
}

async function save(id) {
  const say = (F.say || "").trim();
  if (!say) throw new Error("写一下到点让助手做什么");
  if (F.error) throw new Error(F.error);
  const args = { say, ...ruleArgs() };
  if (id === "schedule.change") {
    Object.assign(args, { id: F.id, whole: true });
    if (F.job.name === F.job.say.slice(0, 20)) args.name = say.slice(0, 20);  // 名字是照着内容起的：跟着改
  }
  await Commands.call(id, args);
  dlg.close();
  return id === "schedule.add" ? "建好了" : "改好了";
}
Commands.on("schedule.add", () => save("schedule.add"));
Commands.on("schedule.change", () => save("schedule.change"));

// 删除：点一下就删，提示里能撤销（不用两下确认）
Commands.on("schedule.delete", async (args) => {
  const got = await Commands.call("schedule.delete", args);
  dlg?.close();
  toast(got.say.replace(/删掉了定时任务\s*#\d+/, "删掉了"));
  const el = $(".toasts")?.lastElementChild;
  if (el && got.undo) {
    el.insertAdjacentHTML("beforeend", `<button type="button" class="toast-undo" data-command="action.undo" data-args='{"id":"${got.undo}"}' data-toast>撤销</button>`);
  }
  return "";
});

document.addEventListener("click", (e) => {
  if (e.target.closest("[data-command]")) return;
  if (e.target.closest("#sched-new")) return openForm(null);
  const row = e.target.closest("[data-job]");
  if (row) openForm(S.jobs.find((j) => j.id === Number(row.dataset.job)));
});
document.addEventListener("keydown", (e) => {
  const row = e.target.closest?.("[data-job]");
  if (row && (e.key === "Enter" || e.key === " ") && !e.target.closest("[data-command]")) { e.preventDefault(); row.click(); }
});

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
    { el: "#sched-new", title: "新建定时任务", body: "写让助手做什么、选什么时候就行，比如：每天 9 点看一下评论。点列表里的任务可以修改或删除。" },
    { el: ".sched-hero", when: () => !!$(".sched-hero"), title: "下一个任务", body: "最大的这块是接下来最先要做的事。右边的开关可以暂停它。" },
    { el: ".sched-list", when: () => !!$(".sched-list"), title: "其他任务", body: "别的定时任务都在这里，看什么时候跑、上次跑得怎么样。不想跑了就关掉开关。" },
  ], "cw.tour.schedule");
}
Commands.on("page.tour", () => { startTour(); return ""; });
if (!Tour.seen("cw.tour.schedule")) startTour();
