// 审计页：助手做的每件任务、工作流的每次运行各一行，没做成的排前面；同样的错合成一行（×N）。
// 两种都从 /api/tasks 来、长得一样；右边的详情在 audit/tasks.js。
"use strict";

const A = {
  rows: [],      // 列表上的行 {look, tasks}：同样的错合成一行（通常就一件）
  show: "all",   // all | bad | unmet | stopped
  find: "",      // 搜任务、工作流、应用的名字
  days: [],     // 有记录的日子 {day, runs, bad}，新的在前（今天总在）
  day: "",      // 正在看的那天 YYYY-MM-DD
  calMonth: "", // 月历正显示哪个月 YYYY-MM
};
// ---------------- 数据 ----------------

const dayStr = (d) => d.toLocaleDateString("sv-SE"); // YYYY-MM-DD
// 「今天」「昨天」，更早的「10月22日 周三」
function dayLabel(day) {
  const now = new Date();
  if (day === dayStr(now)) return "今天";
  if (day === dayStr(new Date(now.getTime() - 86400000))) return "昨天";
  const d = new Date(`${day}T00:00:00`);
  return `${d.getMonth() + 1}月${d.getDate()}日 周${"日一二三四五六"[d.getDay()]}`;
}

async function loadDays() {
  const days = await api("GET", "/api/tasks/days");
  const today = dayStr(new Date());
  if (!days.some((d) => d.day === today)) days.unshift({ day: today, runs: 0, bad: 0 });
  A.days = days;
  if (!days.some((d) => d.day === A.day)) A.day = today;
  renderDay();
}

const monthOf = (day) => day.slice(0, 7); // YYYY-MM
function shiftMonth(month, n) {
  const d = new Date(`${month}-01T00:00:00`);
  d.setMonth(d.getMonth() + n);
  return dayStr(d).slice(0, 7);
}

// 日期：筛选栏最左边「‹ 今天 ›」，‹ › 一天天翻（只翻有记录的日子）；点中间弹出月历
function renderDay() {
  const i = A.days.findIndex((d) => d.day === A.day);
  $("#day-label").textContent = dayLabel(A.day);
  $("#day-prev").disabled = i >= A.days.length - 1;
  $("#day-next").disabled = i <= 0;
  renderCalendar();
}

// 月历：一周从周一开始。全部成功的日子下面一个绿点，有失败的红点，没有记录的灰着点不了；今天、选中的那天加框
function renderCalendar() {
  A.calMonth ||= monthOf(A.day);
  const byDay = Object.fromEntries(A.days.map((x) => [x.day, x]));
  $("#day-menu").innerHTML = Calendar.html({
    month: A.calMonth, selected: A.day,
    min: monthOf(A.days[A.days.length - 1].day), max: monthOf(dayStr(new Date())),
    mark(day) {
      const rec = byDay[day];
      return { cls: [rec?.runs && "has", rec?.bad && "bad"].filter(Boolean).join(" "), off: !rec,
               tip: rec?.runs ? `${rec.runs} 次${rec.bad ? `，${rec.bad} 次失败` : ""}` : "没有记录" };
    },
    legend: `<div class="cal-legend"><span><i class="has"></i>成功</span><span><i class="bad"></i>失败</span></div>`,
  });
}

function setDay(day) {
  A.day = day;
  A.calMonth = monthOf(day);
  closeDropdowns();
  renderDay();
  return attempt(() => load());
}

// keep：刷新前正在看的那一件的编号，还在就接着看它
async function load(keep) {
  Tasks.items = (await api("GET", `/api/tasks?day=${A.day}`)).tasks;
  buildRows();
  await selectRow((keep && A.rows.find((r) => r.tasks.some((t) => t.id === keep))) || A.rows[0], keep);
}

const KEEP = { all: () => true, bad: (t) => t.status === "failed", unmet: (t) => t.status === "unmet", stopped: (t) => t.status === "stopped" };
function found() {
  const want = A.find.trim().toLowerCase();
  return Tasks.items.filter((t) => !want || `${t.title} ${t.text}`.toLowerCase().includes(want));
}

// 列表上的行：新的在前；同样的错合成一行，放在最近那次的位置
function buildRows() {
  const same = new Map();
  A.rows = [];
  for (const t of found().filter(KEEP[A.show]).sort((x, y) => y.at.localeCompare(x.at))) {
    const had = t.cause && same.get(t.cause);
    if (had) { had.tasks.push(t); continue; }
    const row = { tasks: [t] };
    if (t.cause) same.set(t.cause, row);
    A.rows.push(row);
  }
}
const currentRow = () => A.rows.find((r) => r.tasks.some((t) => t.id === Tasks.current));

async function selectRow(row, keep) {
  const id = row ? (row.tasks.find((t) => t.id === keep) || row.tasks[0]).id : "";
  if (!id || Tasks.detail?.id !== id) Tasks.detail = null;  // 刷新时还是这一件：先别闪成「正在打开」
  Tasks.current = id;
  render();
  if (id) await openTask(id);
}

// ---------------- 渲染 ----------------

function render() {
  renderStats();
  renderTabs();
  renderList();
  renderTask();
}

// 最上面四张卡片：看的那一天的统计，不跟着搜索和标签变。成功率只算有结果的，按停的不算
function renderStats() {
  const n = (status) => Tasks.items.filter((t) => t.status === status).length;
  const done = n("done"), failed = n("failed"), unmet = n("unmet"), ended = done + failed + unmet;
  const rate = !ended ? "—" : `${Math.floor(done / ended * 100)}%`;  // 往下取：有一件没成就不写 100%
  const tile = (value, label, tone = "") => `<div class="stat ${tone}"><div class="v">${value}</div><div class="k">${label}</div></div>`;
  $("#day-stats").innerHTML = tile(Tasks.items.length, "全部任务") + tile(rate, "成功率", ended ? "ok" : "")
    + tile(failed, "失败", failed ? "bad" : "") + tile(unmet, "没办成", unmet ? "warn" : "");
}

function counts() {
  const all = found();
  return Object.fromEntries(Object.entries(KEEP).map(([k, keep]) => [k, all.filter(keep).length]));
}

function setShow(v) {
  A.show = v;
  $$("#f-show button").forEach((x) => x.classList.toggle("on", x.dataset.v === v));
  refilter();
}
function refilter() {
  buildRows();
  const row = currentRow();
  if (row) return render();
  return attempt(() => selectRow(A.rows[0]));
}

// 标签后面直接带数量；一件都没有的不占地方
function renderTabs() {
  const n = counts();
  $$("#f-show [data-n]").forEach((el) => {
    el.textContent = n[el.dataset.n];
    el.classList.toggle("zero", !n[el.dataset.n]);
    if (el.dataset.n !== "all") el.parentElement.hidden = !n[el.dataset.n] && A.show !== el.dataset.n;
  });
}

function closeDropdowns() {
  $$(".dd-pop").forEach((m) => (m.hidden = true));
  $$("[aria-haspopup]").forEach((b) => b.setAttribute("aria-expanded", "false"));
}
function toggleDropdown(btn, menu) {
  const open = menu.hidden;
  closeDropdowns();
  menu.hidden = !open;
  btn.setAttribute("aria-expanded", String(open));
  if (open) menu.querySelector(".on")?.scrollIntoView({ block: "nearest" });
}

function renderList() {
  const cur = currentRow();
  $("#list").innerHTML = A.rows.map((r, i) => taskRow(r, i, r === cur)).join("");
  $("#list-empty").hidden = A.rows.length > 0;
  $("#list-empty h3").textContent = !Tasks.items.length ? "这一天还没有记录"
    : A.find.trim() ? "没搜到" : { bad: "没有失败的", unmet: "没有没办成的", stopped: "没有停止的" }[A.show] || "没有记录";
}

// ↑ ↓：上一件 / 下一件
async function moveRow(delta) {
  const i = Math.max(0, A.rows.indexOf(currentRow())) + delta;
  await selectRow(A.rows[Math.max(0, Math.min(A.rows.length - 1, i))]);
  $("#list .run-row.on")?.scrollIntoView({ block: "nearest" });
}

$("#list").addEventListener("click", (e) => {
  const b = e.target.closest("[data-row]");
  if (b) attempt(() => selectRow(A.rows[+b.dataset.row]));
});
$("#viewer").addEventListener("click", (e) => {
  const fb = e.target.closest("[data-feedback]"), d = Tasks.detail;  // 任务详情里别的点击在 audit/tasks.js
  if (fb) Feedback.open(d.id, "", d.steps[Tasks.step]?.pic ? `${shotUrl(d.steps[Tasks.step])}&masked=true` : null);
});
$("#f-show").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-v]");
  if (b) setShow(b.dataset.v);
});
$("#day-btn").addEventListener("click", (e) => {
  if ($("#day-menu").hidden) {
    A.calMonth = monthOf(A.day); // 每次打开都从正在看的那个月开始
    renderCalendar();
  }
  toggleDropdown(e.currentTarget, $("#day-menu"));
});
$("#day-prev").addEventListener("click", () => setDay(A.days[A.days.findIndex((d) => d.day === A.day) + 1].day));
$("#day-next").addEventListener("click", () => setDay(A.days[A.days.findIndex((d) => d.day === A.day) - 1].day));
$("#day-menu").addEventListener("click", (e) => {
  const nav = e.target.closest("[data-cal]");
  if (nav) {
    A.calMonth = shiftMonth(A.calMonth, +nav.dataset.cal);
    return renderCalendar();
  }
  const b = e.target.closest("[data-day]");
  if (b) setDay(b.dataset.day);
});
// 点下拉外面、按 Esc 收起
document.addEventListener("click", (e) => {
  if (clickedOutside(e, ".dd")) closeDropdowns();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $$(".dd-pop").some((m) => !m.hidden)) {
    closeDropdowns();
    e.stopPropagation();
  }
}, true);
$("#task-search").addEventListener("input", (e) => { A.find = e.target.value; refilter(); });
// 清空这一天：按钮（点两次）和助手说的走同一条命令 audit.clear；按钮上没写哪天就是正在看的这天
Commands.on("audit.clear", async (args) => {
  const say = await Commands.server("audit.clear", { day: args.day || A.day });
  toast(say);
  await attempt(async () => { await loadDays(); await load(); });
  return "";
});
// 助手说「看看昨天的运行记录」「只看失败的」：换日期、换标签
Commands.on("audit.view", async ({ day, show, find }) => {
  if (find !== undefined && find !== null) $("#task-search").value = A.find = find.trim();
  if (day && day !== A.day) await setDay(day); else refilter();
  if (show) setShow(show);
  return "";
});
// 助手说「反馈一下刚才的问题」：选中那一件，打开预览
Commands.on("task.report_open", async ({ id, note }) => {
  if (id.slice(0, 10) !== A.day) await setDay(id.slice(0, 10));
  await openTask(id);
  renderList();
  const s = Tasks.detail.steps[Tasks.step];
  Feedback.open(id, note || "", s?.pic ? `${shotUrl(s)}&masked=true` : null);
  return "";
});
$("#btn-refresh").addEventListener("click", () => attempt(() => load(Tasks.current)));

document.addEventListener("keydown", (e) => {
  if (Tour.els || $(".va-lb") || $("dialog[open]") || e.target.matches("input, select, textarea") || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "ArrowDown") { e.preventDefault(); moveRow(1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); moveRow(-1); }
  else if (e.key === "ArrowRight") { e.preventDefault(); pickStep(Tasks.step + 1); }
  else if (e.key === "ArrowLeft") { e.preventDefault(); pickStep(Tasks.step - 1); }
});

// 有新的执行结果时自动刷新（停留在今天时）
connectEvents((ev) => {
  if (ev.type === "settings") Settings.applyRemote(ev);
  if (ev.type === "tasks" && A.day === dayStr(new Date())) attempt(async () => { await loadDays(); await load(Tasks.current); });
  if (ev.type === "run_state" && ev.state === "done" && A.day === dayStr(new Date())) {
    attempt(async () => { await loadDays(); await load(Tasks.current); });
  }
  if (ev.type === "apps") attempt(async () => { await loadDays(); await load(Tasks.current); });  // 助手清了记录、改了工作流名
});

function startTour() {
  Tour.start([
    { el: "#day-stats", title: "这一天做得怎么样", body: "一共做了几件、成功率多少、几件没做成。你自己按停的不算进成功率。" },
    { el: "#filters", title: "筛选", body: "按日期翻，按名字搜，或者只看失败的、没办成的。标签上的数字是这一天有几件。" },
    { el: "#list-scroll", title: "一件任务一行", body: "没做成的排最前，同样的错合成一行，标着 ×N。↑ ↓ 切换。" },
    { el: "#viewer", title: "看停在哪一步", body: "点一步看当时的画面。没做成的可以再试一次、让助手看看原因，或者反馈给开发者，隐私信息会自动抹掉。" },
  ], "cw.tour.audit2");
}
Commands.on("page.tour", () => { startTour(); return ""; });

// 编辑器运行面板的「看详情」：/audit?day=…&run=… 直接打开那次运行
const linked = new URLSearchParams(location.search);
Commands.ready = attempt(async () => {
  if (linked.get("day")) A.day = linked.get("day");
  await loadDays();
  await load(linked.get("run") ? `${A.day}-f${linked.get("run")}` : undefined);
});
