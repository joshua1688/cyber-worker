// 流程编辑页：步骤摘要和标签、运行状态、参数面板、流程选择器、菜单
"use strict";

// 一次运行结束时给人看的一句话：{ text, kind }。bad 是这次出问题的那一步（运行面板收到的审计记录）
function runOutcome(ev, bad) {
  if (ev.status === "cancelled") {
    return { text: /排队/.test(ev.reason || "") ? "已取消：还没开始做" : "急停", kind: "info" };
  }
  if (bad && userStop(bad)) return { text: "已停下：你动了鼠标或键盘", kind: "info" };
  if (ev.status === "ok") return { text: "成功", kind: "ok" };
  if (ev.status === "dry_run_stopped") return { text: "空跑完成：到「发送」前停下了，没有真的发出去", kind: "ok" };
  if (bad) {
    const where = stepNo(bad) ? `第 ${stepNo(bad)} 步` : "";
    return { text: `${STATUS_TEXT[ev.status] || "失败"}：${where}${human(bad.detail)}`, kind: "error" };
  }
  // 没走到任何一步就出错了（程序自己的错误）：原文照给，方便查
  return { text: `出了意外的错误：${human(ev.reason) || "没有说明"}（终端里有完整报错）`, kind: "error" };
}
const cleanDetail = (t) => (t || "").replace(/^[A-Za-z_][\w.]*(Error|Exception|Interrupted|Cancelled)?:\s*/, "");

// 步骤的标签（窗口、按图、发送、页面）放在摘要下面一行，不跟摘要抢宽度
function tags(s) {
  const t = [
    s.win ? `<span class="badge" title="在这个窗口里操作">${icon("window")}${escapeHtml(windowLabel(s.win))}</span>` : "",
    (s.action === "click" || s.action === "hover") && locateMode(s) === "image"
      ? `<span class="badge find" title="按图找：界面变了也能找到它再点">${icon("image")}按图</span>` : "",
    (s.action === "click" || s.action === "hover") && locateMode(s) === "text"
      ? `<span class="badge text" title="按文字找：${escapeHtml(s.text_target?.text || "")}">${icon("type")}按字</span>` : "",
    s.sends ? `<span class="badge send">${icon("send")}发送</span>` : "",
    s.expected_page ? `<span class="badge page" title="执行前核对页面">${icon("scan")}${escapeHtml(s.expected_page)}</span>` : "",
  ].join("");
  return t ? `<span class="tags">${t}</span>` : "";
}

function renderSteps() {
  const list = $("#step-list");
  const empty = $("#steps-empty");
  const steps = S.flow?.steps || [];
  const problems = localProblems();
  const marks = { ok: ["check", "ok"], skipped: ["skip", "skip"], aborted: ["x", "bad"], failed: ["x", "bad"],
                  cancelled: ["stop", "stop"], stop: ["stop", "stop"] };
  const all = [...steps, ...S.recSteps];
  const row = (s, i, rec) => {
    const parents = rec ? [] : parentsOf(steps, s);
    if (parents.some((p) => p.open === false)) return "";  // 收起的重复里面的步骤
    const d = parents.length;
    const inner = isBox(s) ? blockEnd(steps, i) - i : 0;
    const first = s.other && !steps[i - 1]?.other || (s.other && steps[i - 1]?.inside !== s.inside);
    const elseRow = first ? `<li class="step-else in d${Math.min(d, 2)}" data-i="${i}" draggable="false" style="--d:${d}">否则</li>` : "";
    const probs = problems[s.id] || [];
    const mark = marks[S.runMarks[s.id]];
    const t = TYPE[s.action] || { icon: "info", name: s.action };
    const n = actionNo(all, i);  // 延迟不编号
    return `${elseRow}<li class="step ${i === S.selected ? "selected" : ""} ${rec ? "recording" : ""} ${n ? "" : "idle"} ${d ? `in d${Math.min(d, 2)}` : ""} ${isCtrl(s) ? "ctl" : ""}" ${d ? `style="--d:${d}"` : ""} data-i="${i}" draggable="${!rec}">
      ${rec ? `<span style="width:15px"></span>` : `<input type="checkbox" class="check" data-ui="pick" data-check="${i}" ${S.checked.has(i) ? "checked" : ""} aria-label="${n ? `勾选第 ${n} 步` : "勾选这个延迟"}">`}
      <span class="num">${n ?? ""}</span>
      <span class="type-ico sm ${s.action}" title="${t.name}">${icon(t.icon)}</span>
      <span class="body">
        <span class="summary">${escapeHtml(summary(s))}</span>
        ${s.note ? `<span class="sub">${escapeHtml(s.note)}</span>` : s.action === "repeat" && s.open === false ? `<span class="sub">里面 ${inner} 步</span>` : ""}
        ${tags(s)}
      </span>
      ${s.action === "repeat" ? `<button type="button" class="step-fold ${s.open === false ? "closed" : ""}" data-ui="toggle" data-fold="${i}" title="${s.open === false ? "展开" : "收起"}" aria-label="${s.open === false ? "展开" : "收起"}里面的步骤">${icon("chevron")}</button>` : ""}
      ${probs.length ? `<span class="badge warn" title="${escapeHtml(probs.map((p) => p.text).join("\n") + "\n点开这一步看怎么修")}">${icon("alert")}${probs.length}</span>` : ""}
      ${mark ? `<span class="run-mark ${mark[1]}" title="${S.runMarks[s.id] === "stop" ? "已停下" : STATUS_TEXT[S.runMarks[s.id]]}">${icon(mark[0])}</span>` : ""}
      ${rec ? "" : `<button type="button" class="step-more" data-ui="toggle" data-more="${i}" title="添加、换成、复制、删除（也可以右键这一行）" aria-label="${n ? `第 ${n} 步的更多操作` : "这个延迟的更多操作"}">${icon("more")}</button>`}
      ${rec ? "" : `<span class="grip" title="拖动排序">${icon("grip")}</span>`}
    </li>`;
  };
  list.innerHTML = steps.map((s, i) => row(s, i, false)).join("")
    + S.recSteps.map((s, j) => row(s, steps.length + j, true)).join("");

  const isEmpty = steps.length + S.recSteps.length === 0;
  empty.hidden = !isEmpty;
  list.hidden = isEmpty;
  if (isEmpty) {
    empty.innerHTML = S.flow ? `
      <div class="empty-ico">${icon("flow", "lg")}</div>
      <h3>还没有步骤</h3>
      <p>录一遍你在目标窗口里的操作就行，其余的会自动处理。</p>
      <div class="actions">
        <button class="btn primary" data-command="editor.record" data-empty="record"><span class="rec-dot" style="background:currentColor"></span>开始录制</button>
        <button class="btn" data-ui="toggle" data-empty="add">${icon("plus")}手动添加一步</button>
      </div>
      <ol class="steps-guide">
        <li><b>1</b><span>点「开始录制」或按 ${recKbd()}，到目标窗口里像平时一样操作一遍</span></li>
        <li><b>2</b><span>再按一下 ${recKbd()} 停止：「发送」那一步和页面校验会自动设好</span></li>
        <li><b>3</b><span>点上面的「空跑」，看每一步截图对不对</span></li>
        <li><b>4</b><span>没问题再执行</span></li>
      </ol>` : `
      <div class="empty-ico">${icon("layers", "lg")}</div>
      <h3>欢迎使用赛博打工人</h3>
      <p>点下面的按钮，再去点一下你要自动化的窗口（比如某个聊天窗口），然后像平时一样操作一遍，就录好了。</p>
      <div class="actions">
        <button class="btn primary" data-command="editor.record" data-empty="quick">${icon("pointer")}点一下目标窗口，开始录制</button>
        <button class="btn" data-command="page.tour" data-empty="tour">${icon("help")}看看新手引导</button>
      </div>`;
  }
  $("#select-all").checked = steps.length > 0 && S.checked.size === steps.length;
  $("#select-all").disabled = !steps.length;
}

function renderTotal() {
  const steps = S.flow?.steps || [];
  const t = steps.reduce((sum, s) => sum + (s.action === "wait" ? s.seconds : s.delay_after ?? 0.5), 0);
  const n = steps.filter((s) => s.action !== "wait").length;  // 延迟不算步，时长照算
  // 有判断、重复：要多久事先不知道，不写时长
  $("#total").textContent = steps.some(isCtrl) ? `${n} 步` : `${n} 步 · ${t.toFixed(1)} 秒`;
  $("#total").title = `${n} 个动作（延迟不算步），预计用时 ${t.toFixed(1)} 秒（含延迟和每步操作后的等待）`;
}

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

function renderTabs() {
  $$(".tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === S.tab));
  ["step", "flow", "run"].forEach((t) => ($(`#pane-${t}`).hidden = S.tab !== t));
  $("#tab-run").innerHTML = `${icon("play")}运行${S.running ? `<span class="dot-live"></span>` : ""}`;
}

function pageOptions(current) {
  const names = Object.keys(S.detail?.pages || {});
  if (current && !names.includes(current)) names.push(current);
  return `<option value="">不校验</option>` + names.map((n) =>
    `<option ${n === current ? "selected" : ""}>${escapeHtml(n)}</option>`).join("");
}

// 说明收进 ⓘ（鼠标停上去看），不占地方
function field(label, html, help) {
  const hint = help ? ` <span class="hint" title="${escapeHtml(help)}" aria-label="${escapeHtml(help)}" role="img">${icon("info")}</span>` : "";
  return `<label>${label}${hint}</label><div class="row">${html}</div>`;
}

function buttonSelect(button) {
  return `<select class="input" data-ui="input" data-f="button">${[["left", "左键"], ["right", "右键"], ["middle", "中键"]]
    .map(([v, t]) => `<option value="${v}" ${button === v ? "selected" : ""}>${t}</option>`).join("")}</select>`;
}

function modChips(mods = []) {
  return `<div class="seg" data-seg="mods">${["ctrl", "shift", "alt", "cmd"].map((m) =>
    `<button type="button" data-ui="input" data-v="${m}" class="${mods.includes(m) ? "on" : ""}">${MOD_TEXT[m]}</button>`).join("")}</div>`;
}

function num(name, value, step = 1) {
  return `<input type="number" class="input" data-ui="input" data-f="${name}" data-t="num" step="${step}" value="${value ?? ""}">`;
}

function toggle(name, checked, text) {
  return `<label class="toggle-row"><input type="checkbox" data-ui="input" data-f="${name}" data-t="bool" ${checked ? "checked" : ""}> ${text}</label>`;
}

let monitorTourChecked = false;
function maybeMonitorTour() {
  if (monitorTourChecked || S.flow?.steps[S.selected]?.action !== "read") return;
  monitorTourChecked = true;
  if (!Tour.seen("cw.tour.monitor")) requestAnimationFrame(startMonitorTour);
}

function renderStepPane() {
  const pane = $("#pane-step");
  const s = S.flow?.steps[S.selected];
  if (!s) {
    pane.innerHTML = `<div class="empty" style="padding:16px">
      <div class="empty-ico">${icon("sliders", "lg")}</div>
      <h3>选中一个步骤来编辑</h3>
      <p>在中间列表里点一下；点击和滚动步骤也可以直接在画面上拖动编号标记。</p></div>`;
    return;
  }
  const t = TYPE[s.action];
  const probs = localProblems()[s.id] || [];
  if (isCtrl(s)) {
    syncCond(s);
    const c = ctrlFields(s);
    pane.innerHTML = `<div class="section-title"><span class="type-ico sm ${s.action}">${icon(t.icon)}</span>第 ${actionNo(S.flow.steps, S.selected)} 步 · ${t.name}</div>
      ${probs.map(problemHtml).join("")}${c.html}
      ${c.more.length ? `<details class="more" ${S.moreOpen ? "open" : ""}><summary>${icon("chevron")}更多：${c.more.map((m) => m[0]).join("、")}</summary>
        <div class="fields">${c.more.map((m) => field(...m)).join("")}</div></details>` : ""}`;
    return;
  }
  let body = "";
  const more = []; // 不常用的：收进「更多」

  if (s.action === "click") {
    const mode = s.hold > 0 ? "hold" : s.count === 2 ? "2" : "1";
    body += field("位置", `x ${num("x", s.x, 0.1)} y ${num("y", s.y, 0.1)}`, "窗口内坐标（点）；也可以在画面上按住编号标记拖动")
      + field("方式", `<div class="seg" data-seg="mode">
          <button type="button" data-ui="input" data-v="1" class="${mode === "1" ? "on" : ""}">单击</button>
          <button type="button" data-ui="input" data-v="2" class="${mode === "2" ? "on" : ""}">双击</button>
          <button type="button" data-ui="input" data-v="hold" class="${mode === "hold" ? "on" : ""}">长按</button></div>
        ${mode === "hold" ? `<span class="num-inline">${num("hold", s.hold, 0.1)}<span class="muted">秒</span></span>` : ""}`,
        mode === "hold" ? "按住不放的时长，比如按住说话" : "打开聊天、打开文件这类操作通常要双击")
      + locateField(s, more)
      + field("发送", toggle("sends", s.sends, "这一下就是「发送」"), "空跑时会跳过这一步；必须指定所在页面");
    more.push(["按键", buttonSelect(s.button)], ["同时按住", modChips(s.modifiers), "比如按住 Ctrl 多选"]);
  } else if (s.action === "hover") {
    body += field("位置", `x ${num("x", s.x, 0.1)} y ${num("y", s.y, 0.1)}`, "鼠标停在哪里；也可以在画面上拖动标记")
      + field("停多久", `${num("seconds", s.seconds, 0.1)}<span class="muted">秒</span>`,
        "停在这里等资料卡、菜单这类悬停才出现的东西弹出来")
      + locateField(s, more);
  } else if (s.action === "drag") {
    body += field("起点", `x ${num("x", s.x, 0.1)} y ${num("y", s.y, 0.1)}`, "画面上圆点是起点、方块是终点，都可以直接拖")
      + field("终点", `x ${num("x2", s.x2, 0.1)} y ${num("y2", s.y2, 0.1)}`)
      + field("用时", `${num("duration", s.duration, 0.1)}<span class="muted">秒</span>`);
    more.push(["按键", buttonSelect(s.button)], ["同时按住", modChips(s.modifiers)]);
  } else if (s.action === "type") {
    const vars = S.flow.variables.length ? S.flow.variables : ["评论内容"];
    body += field("内容", `<textarea class="input" data-f="text" rows="3" placeholder="直接写要输入的文字，或点下面插入变量">${escapeHtml(s.text)}</textarea>`)
      + `<div class="var-chips">${vars.map((v) =>
        `<button type="button" data-ui="input" data-insert-var="${escapeHtml(v)}" title="插入变量：每次执行时再填内容">+ {${escapeHtml(v)}}</button>`).join("")}</div>`
      + `<span class="help">花括号里的是变量，执行时在「运行」里填，比如每次不同的评论</span>`
      + field("先清空", toggle("clear_first", s.clear_first !== false, "输入前先清空输入框"), "防止空跑或中断后留下的文字跟着一起发出去");
  } else if (s.action === "key") {
    body += field("按键", S.keyManual
      ? `<input type="text" class="input" data-f="combo" value="${escapeHtml(s.combo)}" placeholder="如 enter、ctrl+v、f5">
         <button type="button" class="link" data-ui="input" data-keymanual>改回按键录入</button>`
      : `<button type="button" class="input key-cap" data-ui="input" data-keycap>${escapeHtml(keyLabel(s.combo) || "点一下，再按键")}</button>
         <button type="button" class="link" data-ui="input" data-keymanual>手动输入</button>`,
      "点一下框，再按键盘上的键或组合键（比如 Enter、Ctrl+V）。Ctrl+W、Ctrl+T、Win 这类会被浏览器或系统先抢走，录不到时点下面的常用键或「手动输入」")
      + `<div class="key-chips">${KEY_CHIPS.map((c) =>
        `<button type="button" data-ui="input" data-keychip="${c}" class="${c === s.combo ? "on" : ""}">${escapeHtml(keyLabel(c))}</button>`).join("")}</div>`
      + field("次数", num("times", s.times ?? 1), "按住不放会自动重复，录下来就是这里的次数")
      + field("发送", toggle("sends", s.sends, "这一下就是「发送」"));
  } else if (s.action === "scroll") {
    body += field("纵向", `${num("dy", s.dy)}<span class="muted">格，正数向下</span>`)
      + field("横向", `${num("dx", s.dx ?? 0)}<span class="muted">格，正数向右</span>`)
      + field("位置", `x ${num("x", s.x, 0.1)} y ${num("y", s.y, 0.1)}`, "在哪里滚动；留空则在当前位置");
  } else if (s.action === "wait") {
    body += field("秒数", num("seconds", s.seconds, 0.1));
  } else if (s.action === "read") {
    body += readFields(s);
    more.push(...readMore());
  } else if (s.action === "wait_page") {
    const names = Object.keys(S.detail?.pages || {});
    if (s.page && !names.includes(s.page)) names.push(s.page);
    body += field("页面", `<select class="input" data-ui="input" data-f="page">${names.length ? names.map((n) =>
        `<option ${n === s.page ? "selected" : ""}>${escapeHtml(n)}</option>`).join("") : `<option value="">还没有页面</option>`}</select>`,
        names.length ? "等到这个页面的锚点对上了才往下走" : "先在画面上「框选锚点」建一个页面")
      + field("最多等", `${num("timeout", s.timeout, 1)}<span class="muted">秒，超时就中止</span>`,
        "比固定延迟靠谱：电脑卡的时候多等一会儿，页面出来了马上继续");
  }
  const wins = Object.keys(S.flow.windows || {});
  if (wins.length && s.action !== "wait") {  // 延迟不操作窗口
    body += field("窗口", `<select class="input" data-ui="input" data-f="win">${[null, ...wins].map((k) =>
      `<option value="${k || ""}" ${(s.win || null) === k ? "selected" : ""}>${escapeHtml(windowLabel(k))}</option>`).join("")}</select>`,
      "执行时会先切到这个窗口；上一步才打开的窗口会等它出现");
  }
  if (s.action !== "wait" && s.action !== "wait_page") {
    const page = [`<select class="input" data-ui="input" data-f="expected_page">${pageOptions(s.expected_page)}</select>`,
      NEEDS_PAGE(s) ? "输入和发送必须指定：执行前核对锚点，对不上就中止" : "可选：指定后执行前会核对"];
    // 输入、发送必须核对页面，放在外面；其他步骤可选，收进「更多」
    if (NEEDS_PAGE(s) || s.expected_page) body += field("所在页面", ...page);
    else more.push(["所在页面", ...page]);
    more.push(["截图前等待", `${num("delay_after", s.delay_after ?? 0.5, 0.1)}<span class="muted">秒后截图</span>`,
      "动作做完等多久再截图留证"],
      ["备注", `<input type="text" class="input" data-f="note" value="${escapeHtml(s.note || "")}" placeholder="可选" style="flex:1">`]);
  }
  pane.innerHTML = `
    <div class="section-title"><span class="type-ico sm ${s.action}">${icon(t.icon)}</span>${
      actionNo(S.flow.steps, S.selected) ? `第 ${actionNo(S.flow.steps, S.selected)} 步 · ` : ""}${t.name}</div>
    ${probs.map(problemHtml).join("")}
    ${focusNote(s, S.selected)}
    <div class="fields">${body}</div>
    ${s.action === "read" ? autoSection() : ""}
    ${more.length ? `<details class="more" ${S.moreOpen ? "open" : ""}>
      <summary>${icon("chevron")}更多：${more.map((m) => m[0]).join("、")}</summary>
      <div class="fields">${more.map((m) => field(...m)).join("")}</div>
    </details>` : ""}`;
  if (s.action === "read" && S.tab === "step") maybeMonitorTour();
}

function problemHtml(p) {
  return `<div class="problem">${icon("alert")}<div>
    <b>${escapeHtml(p.text)}</b>
    ${p.hint ? `<p>${escapeHtml(p.hint)}</p>` : ""}
    ${p.fixes.length ? `<div class="fixes">${p.fixes.map(([label, act], j) =>
      `<button type="button" class="btn sm ${j ? "" : "primary"}" data-ui="input" data-fix="${escapeHtml(act)}">${escapeHtml(label)}</button>`).join("")}</div>` : ""}
  </div></div>`;
}

// 输入、按键打进哪里（画布上也标在那里）
function focusNote(s, i) {
  if (s.action !== "type" && s.action !== "key") return "";
  const k = focusClick(S.flow.steps, i);
  const what = s.action === "type" ? "打进" : "发到";
  return `<p class="focus-note">${icon("pointer")}${k >= 0
    ? `${what}第 ${actionNo(S.flow.steps, k)} 步点中的地方（画面上圈出来了）`
    : `${what}当前有焦点的地方：前面没有点击`}</p>`;
}

function renderFlowPane() {
  const pane = $("#pane-flow");
  const sc = S.flow;
  if (!sc) {
    pane.innerHTML = `<p class="muted">还没有流程。</p>`;
    return;
  }
  const pages = S.detail?.pages || {};
  const anchors = Object.entries(pages).flatMap(([page, list]) => list.map((a, i) => `
    <div class="anchor-card">
      <div class="thumb"><img src="${a.url}" alt="${escapeHtml(page)}"></div>
      <div class="row"><b>${escapeHtml(page)}</b><span class="muted">#${i + 1}</span></div>
      <div class="row"><span class="muted">${a.w}×${a.h} @ (${a.x}, ${a.y})</span>
        <button class="icon-btn" data-ui="input" data-del-anchor="${escapeHtml(page)}" data-index="${i}" title="删除锚点">${icon("trash")}</button></div>
    </div>`)).join("");
  pane.innerHTML = `
    <div class="section-title">${icon("page")}基本信息</div>
    <div class="fields">
      ${field("流程名", `<input type="text" class="input" data-s="name" value="${escapeHtml(sc.name)}">`)}
      ${field("说明", `<input type="text" class="input" data-s="description" value="${escapeHtml(sc.description || "")}" placeholder="一句话说它是做什么的，比如：在群里发一条消息">`, "显示在应用首页的卡片上")}
      ${field("程序", `<input type="text" class="input" data-s="app" value="${escapeHtml(sc.window.app)}">`)}
      ${field("窗口标题", `<input type="text" class="input" data-s="title" value="${escapeHtml(sc.window.title || "")}" placeholder="可选">`, "同一程序有多个窗口时用")}
      ${field("窗口尺寸", `${sc.window.width} × ${sc.window.height}<span class="muted">（缩放 ${sc.window.scale}）</span>`, "坐标都相对这个尺寸；要换尺寸请新建流程")}
      ${field("变量", `<input type="text" class="input" data-s="variables" value="${escapeHtml(sc.variables.join(", "))}" placeholder="comment_draft" style="flex:1">`, "逗号分隔；在文本里写 {变量名} 使用")}
      ${sc.variables.map((v) => field(`<span class="var-name">{${escapeHtml(v)}}</span>`,
        `<input type="text" class="input" data-s="note:${escapeHtml(v)}" value="${escapeHtml(sc.variable_notes?.[v] || "")}" placeholder="该填什么，比如：群的名字，和 QQ 里显示的一样" style="flex:1">`,
        "以后模型用这个流程时，照这句话来填这个变量")).join("")}
    </div>
    <div class="section-title" style="margin-top:22px">${icon("scan")}页面锚点</div>
    ${anchors ? `<div class="anchors">${anchors}</div>`
      : `<div class="callout">${icon("info")}<span>还没有锚点。让目标窗口停在要校验的页面，点画面右上角的「截图」，再点旁边的「框锚点」。</span></div>`}
    <div class="danger-zone">
      <span><b>删除这个流程</b><small>连同它的锚点、目标图和截图一起删除，不能恢复</small></span>
      <button type="button" class="btn danger-ghost sm" id="btn-delete-flow" data-command="flow.delete" data-confirm="再点一次，确认删除">${icon("trash")}删除</button>
    </div>`;
}

function renderVars() {
  const box = $("#run-vars");
  const vars = S.flow?.variables || [];
  const saved = savedVars();
  box.innerHTML = vars.map((v) => field(`{${escapeHtml(v)}}`,
    `<input type="text" class="input" data-var="${escapeHtml(v)}" value="${escapeHtml(saved[v] || "")}" style="flex:1">`)).join("");
  box.hidden = !vars.length;
}

function savedVars() {
  try {
    return JSON.parse(localStorage.getItem(`cw.vars.${S.id}`)
      || localStorage.getItem(`cw.vars.${S.id.replace("/flows/", "/templates/")}`) || "{}");
  } catch { return {}; }
}

// ---------------- 事件 ----------------

// ---------------- 流程选择器：可搜索、按平台分组、草稿置顶、键盘可用 ----------------

const MP = { open: false, q: "", active: 0, items: [] };

function highlight(text, q) {
  const safe = escapeHtml(text);
  if (!q) return safe;
  const i = text.toLowerCase().indexOf(q.toLowerCase());
  if (i < 0) return safe;
  return escapeHtml(text.slice(0, i)) + `<mark>${escapeHtml(text.slice(i, i + q.length))}</mark>` +
    escapeHtml(text.slice(i + q.length));
}

function renderPickerTrigger() {
  const cur = S.list.find((x) => x.id === S.id);
  const av = $("#mp-avatar");
  if (!cur) {
    av.className = "mp-avatar none";
    av.textContent = "+";
    av.style.removeProperty("--h");
    $("#mp-name").textContent = S.list.length ? "选择一个流程" : "还没有流程";
    $("#mp-sub").textContent = S.list.length ? "" : "点这里新建";
    $("#mp-badge").innerHTML = "";
    return;
  }
  av.className = "mp-avatar";
  av.style.setProperty("--h", hueOf(cur.platform));
  const appName = S.flow?.window.title || S.flow?.window.app || cur.platform;  // 和应用页一样：窗口标题
  // 和应用页、审计页一样：有图标就盖在字母上面，没有（404）就露出字母
  av.innerHTML = `${escapeHtml(([...appName][0] || "?").toUpperCase())}<img class="app-icon" src="/api/app-icon/${encodeURIComponent(cur.platform)}" alt="" draggable="false">`;
  $("#mp-name").innerHTML = `<span class="mp-app">${escapeHtml(appName)}</span><span class="mp-sep">›</span>${escapeHtml(S.flow?.name || cur.name)}`;
  $("#mp-back").href = `/apps?app=${encodeURIComponent(cur.platform)}`;
  $("#mp-back").title = `回到 ${appName} 的首页`;
  const w = S.flow?.window;
  $("#mp-sub").textContent = S.dirty ? "正在保存…" : "已自动保存";
  $("#mp-sub").title = w ? `${w.app}${w.title ? " · " + w.title : ""} · ${w.width} × ${w.height}` : "";
  $("#mp-badge").innerHTML = "";
}

function renderPickerList() {
  const q = MP.q.trim().toLowerCase();
  const hits = S.list.filter((x) => !q || [x.name, x.platform, x.platform_title || ""].some((t) => t.toLowerCase().includes(q)));
  const groups = [];
  const drafts = hits.filter((x) => x.draft);
  if (drafts.length) groups.push(["未保存", drafts]);
  const byPlatform = {};
  hits.filter((x) => !x.draft).forEach((x) => (byPlatform[x.platform] ||= []).push(x));
  // 分组标题用应用的显示名（QQ），不是目录名（qq）；导出还是按目录名
  Object.keys(byPlatform).sort().forEach((p) => groups.push([byPlatform[p][0].platform_title || p, byPlatform[p]]));

  MP.items = groups.flatMap(([, xs]) => xs);
  MP.active = Math.min(MP.active, Math.max(0, MP.items.length - 1));
  let i = 0;
  $("#mp-list").innerHTML = MP.items.length ? groups.map(([title, xs]) => `
    <div class="mp-group"><span>${escapeHtml(title)}</span><span class="mp-group-r">${xs.length}${xs[0].draft ? ""
      : `<button type="button" class="btn sm mp-export" data-command="app.export" data-args="${escapeHtml(JSON.stringify({ app: xs[0].platform }))}" title="把这个应用的所有流程导出成一个 .cwpack 文件，别人导入后就能直接使用">${icon("download")}导出</button>`}</span></div>
    ${xs.map((x) => {
      const idx = i++;
      return `<button type="button" class="mp-item ${idx === MP.active ? "active" : ""}" data-ui="nav" data-mp="${idx}"
          role="option" aria-selected="${x.id === S.id}">
        ${avatar(x.platform, "sm", x.platform_title || x.platform)}
        <span class="t">${highlight(x.name, MP.q.trim())}</span>
        ${x.id === S.id ? `<span class="ok">${icon("check")}</span>` : ""}
      </button>`;
    }).join("")}`).join("")
    : `<div class="mp-empty">${q ? `没有找到「${escapeHtml(MP.q.trim())}」` : "还没有流程"}</div>`;
  $(`#mp-list [data-mp="${MP.active}"]`)?.scrollIntoView({ block: "nearest" });
}

function openPicker() {
  if (MP.open) return;
  MP.open = true;
  MP.q = "";
  MP.active = 0;
  $("#mp-q").value = "";
  $("#mp-pop").hidden = false;
  $("#mp-trigger").setAttribute("aria-expanded", "true");
  renderPickerList();
  MP.active = Math.max(0, MP.items.findIndex((x) => x.id === S.id));
  renderPickerList();
  $("#mp-q").focus();
}

function closePicker() {
  if (!MP.open) return;
  MP.open = false;
  $("#mp-pop").hidden = true;
  $("#mp-trigger").setAttribute("aria-expanded", "false");
}

async function choose(id) {
  closePicker();
  if (!id || id === S.id) return;
  if (S.dirty && !(await ensureSaved())) return;
  await attempt(() => open(id));
}

$("#mp-trigger").addEventListener("click", () => (MP.open ? closePicker() : openPicker()));
$("#mp-trigger").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    openPicker();
  }
});
$("#mp-q").addEventListener("input", (e) => {
  MP.q = e.target.value;
  MP.active = 0;
  renderPickerList();
});
$("#mp-q").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const n = MP.items.length;
    if (n) MP.active = (MP.active + (e.key === "ArrowDown" ? 1 : -1) + n) % n;
    renderPickerList();
  } else if (e.key === "Enter") {
    e.preventDefault();
    choose(MP.items[MP.active]?.id);
  } else if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    closePicker();
    $("#mp-trigger").focus();
  }
});
$("#mp-list").addEventListener("mousemove", (e) => {
  const b = e.target.closest("[data-mp]");
  if (b && +b.dataset.mp !== MP.active) {
    MP.active = +b.dataset.mp;
    $$("#mp-list .mp-item").forEach((x) => x.classList.toggle("active", +x.dataset.mp === MP.active));
  }
});
$("#mp-list").addEventListener("click", (e) => {
  if (e.target.closest("[data-command]")) return;  // 导出走命令 app.export
  const b = e.target.closest("[data-mp]");
  if (b) choose(MP.items[+b.dataset.mp]?.id);
});
$("#mp-new").addEventListener("click", () => {
  closePicker();
  openNewDialog();
});

// ---------------- 平台包：一键导出 / 选文件或拖进页面导入，不弹确认 ----------------

async function importPack(file) {
  closePicker();
  if (S.dirty && !(await ensureSaved())) return;
  const r = await attempt(() => api("POST", "/api/packs", file));
  if (!r) return;
  toast(`已导入「${r.title || r.platform}」：${r.ids.length} 个流程`);
  await attempt(() => loadList(r.ids[0]));
}

$("#mp-import").addEventListener("click", () => $("#pack-file").click());
$("#pack-file").addEventListener("change", (e) => {
  const file = e.target.files[0];
  e.target.value = "";  // 同一个文件可以再导一次
  if (file) importPack(file);
});

// 拖文件进页面（步骤列表里拖动排序不是文件，不受影响）
let dragDepth = 0;
const isFileDrag = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
document.addEventListener("dragenter", (e) => {
  if (!isFileDrag(e)) return;
  dragDepth++;
  $("#drop-overlay").hidden = false;
});
document.addEventListener("dragleave", (e) => {
  if (isFileDrag(e) && --dragDepth <= 0) {
    dragDepth = 0;
    $("#drop-overlay").hidden = true;
  }
});
document.addEventListener("dragover", (e) => {
  if (isFileDrag(e)) e.preventDefault();
});
document.addEventListener("drop", (e) => {
  if (!isFileDrag(e)) return;
  e.preventDefault();
  dragDepth = 0;
  $("#drop-overlay").hidden = true;
  const file = e.dataTransfer.files[0];
  if (file) importPack(file);
});
document.addEventListener("mousedown", (e) => {
  if (MP.open && !e.target.closest("#mp")) closePicker();
});
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && !Tour.els) {
    e.preventDefault();
    MP.open ? closePicker() : openPicker();
  }
});

// 「＋ 添加」下拉：选一种就插在选中的步骤后面
function setAddMenu(open) {
  $("#add-menu").hidden = !open;
  $("#btn-add").setAttribute("aria-expanded", open);
}
$("#add-menu").addEventListener("click", (e) => {
  if (toggleGroup(e)) return renderAddMenu();
});
Commands.on("editor.add_step", ({ kind }) => {
  if (!S.flow) throw new Error("编辑器里还没打开流程");
  setAddMenu(false);
  addStep(kind);
  return "";
});
$("#btn-add").addEventListener("click", (e) => {
  e.stopPropagation();
  if ($("#add-menu").hidden) renderAddMenu();
  setAddMenu($("#add-menu").hidden);
});
document.addEventListener("click", (e) => {
  if (clickedOutside(e, "#add-group")) setAddMenu(false);
});
Commands.on("editor.undo", () => { undo(); return ""; });
Commands.on("editor.redo", () => { redo(); return ""; });
Commands.on("editor.delete_steps", () => { deleteSteps(); return ""; });
$$(".tabs button").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));

$("#select-all").addEventListener("change", (e) => {
  S.checked = e.target.checked ? new Set(S.flow.steps.map((_, i) => i)) : new Set();
  render();
});

$("#steps-empty").addEventListener("click", (e) => {
  if (e.target.closest("[data-command]")) return;  // 录制 / 新建 / 引导走命令
  const act = e.target.closest("[data-empty]")?.dataset.empty;
  if (act === "add") openEndMenu(e.target.closest("[data-empty]"));
});

