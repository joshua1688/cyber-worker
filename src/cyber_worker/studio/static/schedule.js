// 定时页：大字是最近要跑的任务，有事才出现提醒条，下面是其他任务。
// 新建都去应用页找助手说一句；这里只管看、暂停。现在还是示例数据，页面上写明了。
const TASKS = [
  { id: "fam", mark: "家", tone: "t3", name: "看家庭群新消息", rule: "每 30 分钟", last: "上次没有新消息", time: "09:30", hint: "还有 12 分钟", at: 1, on: true },
  { id: "buy", mark: "京", tone: "t2", name: "查机械键盘价格", rule: "每天中午 12 点", last: "昨天正常", time: "12:00", hint: "今天", at: 2, on: true },
  { id: "hike", mark: "徒", tone: "t1", name: "看周末徒步群评论", rule: "每天早上 9 点", last: "今天 8 条等你审核 ›", time: "明天 09:00", hint: "每天", at: 3, on: true, level: "warn", href: "/review" },
  { id: "week", mark: "表", tone: "t4", name: "导出周报", rule: "每周一下午 6 点", last: "上次没跑成：窗口没打开", time: "周一 18:00", hint: "还有 6 天", at: 4, on: true, level: "bad" },
  { id: "exp", mark: "淘", tone: "t5", name: "查快递", rule: "每天晚上 8 点", last: "昨天正常", time: "20:00", hint: "", at: 5, on: false },
];

const sw = (t) => `<button class="sched-sw ${t.on ? "on" : ""}" type="button" role="switch" aria-checked="${t.on}" aria-label="${t.on ? "暂停" : "开启"}「${escapeText(t.name)}」" data-toggle="${t.id}"></button>`;

function escapeText(s) {
  const d = document.createElement("div");
  d.textContent = s;
  return d.innerHTML;
}

function row(t) {
  const sub = `${escapeText(t.rule)}${t.on ? ` · ${escapeText(t.last)}` : ""}`;
  const small = t.on && t.href ? `<a class="sched-sub ${t.level || ""}" href="${t.href}">${sub}</a>` : `<small class="sched-sub ${t.on ? t.level || "" : ""}">${sub}</small>`;
  return `<div class="sched-row ${t.on ? "" : "off"}">
    <span class="sched-mark ${t.on ? t.tone : "t5"}">${escapeText(t.mark)}</span>
    <div class="sched-what"><b>${escapeText(t.name)}</b>${small}</div>
    <div class="sched-when"><b>${t.on ? escapeText(t.time) : "已暂停"}</b><small>${t.on ? escapeText(t.hint) : ""}</small></div>
    ${sw(t)}</div>`;
}

function render() {
  const on = TASKS.filter((t) => t.on).sort((a, b) => a.at - b.at);
  const off = TASKS.filter((t) => !t.on);
  const [next, ...rest] = on;  // 没有带时间的任务时不显示大字
  const pending = Number(sessionStorage.getItem("cw.sample.review") ?? 8);
  $("#sched-main").innerHTML = `
    <div class="sched-head"><h1>定时</h1><button class="btn" type="button" id="sched-new">${icon("spark")}让助手新建</button></div>
    ${next ? `<section class="sched-hero"><div class="sched-clock">${escapeText(next.time)}</div>
      <div class="sched-what"><span class="sched-soon">${escapeText(next.hint)}</span><b>${escapeText(next.name)}</b><small class="sched-sub">${escapeText(next.rule)} · ${escapeText(next.last)}</small></div>${sw(next)}</section>` : ""}
    ${pending > 0 ? `<a class="sched-notice" href="/review"><i></i>今天 09:00 看评论，有 ${pending} 条等你审核<span>去审核 ›</span></a>` : ""}
    <div class="sched-list">${rest.map(row).join("")}${off.map(row).join("")}</div>`;
  $("#sched-new").addEventListener("click", () => {
    location.href = `/apps?assistant=${encodeURIComponent("比如：每天 9 点看一下评论")}`;
  });
}

$("#sched-main").addEventListener("click", (e) => {
  const b = e.target.closest("[data-toggle]");
  if (!b) return;
  const t = TASKS.find((x) => x.id === b.dataset.toggle);
  t.on = !t.on;
  render();
});

connectEvents((ev) => { if (ev.type === "settings") Settings.applyRemote(ev); });
hydrateIcons();
render();

function startTour() {
  Tour.start([
    { el: "#sched-new", title: "新建定时任务", body: "点这里找助手，说一句话就行，比如：每天 9 点看一下评论。" },
    { el: ".sched-hero", when: () => !!$(".sched-hero"), title: "下一个任务", body: "最大的这块是接下来最先要做的事。右边的开关可以暂停它。" },
    { el: ".sched-list", title: "其他任务", body: "别的定时任务都在这里，看什么时候跑、上次跑得怎么样。不想跑了就关掉开关。" },
  ], "cw.tour.schedule");
}
$("#btn-tour").addEventListener("click", startTour);
if (!Tour.seen("cw.tour.schedule")) startTour();
