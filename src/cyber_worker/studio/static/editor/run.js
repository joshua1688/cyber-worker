// 工作流编辑页：执行和空跑：变量、按钮区的等待倒计时、运行日志、急停
"use strict";

function renderStatus() {
  const el = $("#status");
  el.className = "status-pill" + (S.recording ? " rec" : S.running ? " busy" : "");
  const hk = prettyKey(S.recHotkey);
  el.textContent = S.stopping ? "正在保存录制…" : S.recording ? (hk ? `录制中 · 按 ${hk} 停止` : "录制中")
    : S.running === "waiting" ? "等待开始" : S.running ? "执行中" : "空闲";
  el.title = S.hotkey ? `急停：${prettyKey(S.hotkey)}` : "";
  const btn = $("#btn-record");
  btn.classList.toggle("recording", S.recording);
  btn.disabled = !!S.stopping;  // 状态栏写着在保存，几秒就好
  btn.innerHTML = `<span class="rec-dot"></span><span>${S.stopping ? "保存中…" : S.recording ? "停止" : "录制"}</span>`
    + (hk ? `<kbd class="kbd-in">${escapeHtml(hk)}</kbd>` : "");
  const dk = prettyKey(S.dryHotkey);
  $("#btn-dry").innerHTML = `${icon("flask")}<span>空跑</span>${dk ? `<kbd class="kbd-in">${escapeHtml(dk)}</kbd>` : ""}`;
  $("#btn-dry").title = `完整走一遍，但跳过「发送」${dk ? `（在任何窗口里按 ${dk} 也行）` : ""}`;
  $("#btn-run").title = "真的执行，会发送（Ctrl / ⌘ + Enter 按两次也行）";
  btn.title = S.recording
    ? `停止录制，保存录到的步骤（在任何窗口里按 ${hk} 也行）`
    : `录制你在目标窗口里的操作（在任何窗口里按 ${hk} 开始 / 停止）`;
}

// 执行期间，按钮区换成「在等什么 / 在干什么」+ 取消，不让用户对着灰按钮猜
function renderRunBusy() {
  const box = $("#run-busy");
  box.hidden = !S.running;
  box.classList.toggle("running", S.running === "running");
  $("#run-busy-bar").hidden = S.running !== "waiting";
  if (S.running === "waiting") {
    tickCountdown();
  } else if (S.running) {
    $("#run-busy-title").textContent = "正在执行…";
    $("#run-busy-sub").textContent = "动一下鼠标或键盘会立刻停下";
  }
}

// 倒计时：服务端推「还剩几秒」（你一动就回到满值），两次推送之间本地按时间往下走
const WAIT = { until: 0, total: 0, known: false, resetAt: 0, timer: null };
const RESET_HINT_MS = 1500; // 「重新计时」的提示至少留这么久，不然一闪就没了

function onRunWait(ev) {
  const now = performance.now();
  const shown = WAIT.known ? Math.max(0, (WAIT.until - now) / 1000) : null;
  // 比本地算出来的多了一截：说明你刚动过，重新计时
  if (shown !== null && ev.remaining > shown + 0.15) WAIT.resetAt = now;
  WAIT.until = now + ev.remaining * 1000;
  WAIT.total = ev.total || S.idleSec || ev.remaining;
  WAIT.known = true;
  startCountdown();
}

function startCountdown() {
  if (!WAIT.timer) WAIT.timer = setInterval(tickCountdown, 100);
  tickCountdown();
}

function stopCountdown() {
  clearInterval(WAIT.timer);
  Object.assign(WAIT, { timer: null, known: false, resetAt: 0 });
  $("#run-busy").classList.remove("reset");
}

function tickCountdown() {
  if (S.running !== "waiting") return stopCountdown();
  const fill = $("#run-busy-bar i");
  if (!WAIT.known) {
    // 还没收到第一次倒计时（或者根本不用等）
    $("#run-busy-title").textContent = "准备开始…";
    $("#run-busy-sub").textContent = `等你停手 ${S.idleSec} 秒再开始，免得跟你抢着操作`;
    fill.style.width = "0%";
    return;
  }
  const now = performance.now();
  const rem = Math.max(0, (WAIT.until - now) / 1000);
  const reset = WAIT.resetAt && now - WAIT.resetAt < RESET_HINT_MS;
  $("#run-busy-title").textContent = rem > 0 ? `别动鼠标或键盘，${rem.toFixed(1)} 秒后开始` : "马上开始…";
  $("#run-busy-sub").textContent = reset
    ? "检测到你在动，重新计时"
    : `等你停手 ${fmtSec(WAIT.total)} 秒再开始，免得跟你抢着操作`;
  $("#run-busy").classList.toggle("reset", !!reset);
  fill.style.width = `${WAIT.total ? Math.min(100, (1 - rem / WAIT.total) * 100) : 100}%`;
}

const fmtSec = (s) => (Number.isInteger(s) ? String(s) : s.toFixed(1));

function renderVars() {
  const box = $("#run-vars");
  const vars = S.workflow?.variables || [];
  const saved = savedVars();
  box.innerHTML = vars.map((v) => field(`{${escapeHtml(v)}}`,
    `<input type="text" class="input" data-var="${escapeHtml(v)}" value="${escapeHtml(saved[v] || "")}" style="flex:1">`)).join("");
  box.hidden = !vars.length;
}

function savedVars() {
  try {
    return JSON.parse(localStorage.getItem(`cw.vars.${S.id}`)
      || ["flows", "templates"].map((d) => localStorage.getItem(`cw.vars.${S.id.replace("/workflows/", `/${d}/`)}`)).find(Boolean) || "{}");
  } catch { return {}; }
}

$("#run-vars").addEventListener("change", (e) => {
  const v = savedVars();
  v[e.target.dataset.var] = e.target.value;
  try { localStorage.setItem(`cw.vars.${S.id}`, JSON.stringify(v)); } catch {}
  reportCurrent();
});

// 录制、空跑、执行：按钮、快捷键、助手说的都走命令（docs/commands.md）
const needWorkflow = () => { if (!S.workflow) throw new Error("编辑器里还没打开工作流"); };
Commands.on("editor.dry_run", async () => { needWorkflow(); await run(true); return ""; });
Commands.on("editor.run", async () => { needWorkflow(); await run(false); return ""; });

let runStarting = false; // 写回、排队这一小段时间里再按一次（快捷键连按两下）不重复跑
async function run(dryRun) {
  if (runStarting || S.running) return;
  runStarting = true;
  try {
    if (!(await ensureSaved())) return;
    const variables = {};
    $$("[data-var]").forEach((el) => (variables[el.dataset.var] = el.value));
    const missing = S.workflow.variables.filter((v) => !variables[v]);
    if (missing.length) {
      setTab("run");
      return toast(`先在右边「运行」里填变量：${missing.join("、")}`, true);
    }
    await attempt(async () => {
      const got = await api("POST", `/api/workflows/${S.id}/run`, { dry_run: dryRun, variables });
      if (got.assistant) await Commands.run("assistant.open");  // 从网址开始的：助手在它自己的浏览器里做，进度看助手窗口
    });
  } finally {
    runStarting = false;
  }
}

// 急停 / 运行面板的「取消」：同一条命令，后台做；这里只换说法、取消后马上对一下状态
Commands.on("run.panic", async ({ cancel } = {}) => {
  const say = await Commands.server("run.panic");
  toast(cancel ? "已取消" : say, "info");
  if (cancel) syncStatus();
  return "";
});

$("#run-log").addEventListener("click", (e) => {
  const li = e.target.closest("li[data-url]");
  if (!li) return;
  S.shot = { url: li.dataset.url, win: S.workflow.steps.find((s) => s.id === li.dataset.step)?.win || null };
  S.win = S.shot.win;
  S.frame = "shot";
  showFrame();
  const i = S.workflow.steps.findIndex((s) => s.id === li.dataset.step);
  if (i >= 0) {
    S.selected = i;
    renderSteps();
    syncStage();
  }
});

// 执行中定期跟服务端对一次状态：万一「完成」事件在断线时丢了，按钮也不会一直灰着
let runWatch = null;
function watchRun() {
  clearInterval(runWatch);
  runWatch = setInterval(syncStatus, 3000);
}
async function syncStatus() {
  const st = await api("GET", "/api/status").catch(() => null);
  if (!st) return;
  S.hotkey = st.panic_hotkey;
  S.recHotkey = st.record_hotkey;
  S.dryHotkey = st.dry_run_hotkey;
  const wasRecording = S.recording;
  S.recording = !!st.recording;
  S.stopping = !!st.stopping;
  if (S.running && !st.busy) S.running = false;
  if (!S.running) clearInterval(runWatch);
  if (wasRecording !== S.recording || !S.running) render();
}
