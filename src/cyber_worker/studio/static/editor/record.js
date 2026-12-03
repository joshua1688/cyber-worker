// 流程编辑页：新建流程、录制、执行、按键步骤、右键菜单、添加菜单
"use strict";

// 新建：点一下目标窗口（或从列表点一个）就直接创建，名字、标题、尺寸全部自动
const NF = { windows: [], picked: null };

async function openNewDialog() {
  NF.picked = null;
  ["#nf-name", "#nf-platform", "#nf-title", "#nf-width", "#nf-height"].forEach((s) => ($(s).value = ""));
  $("#nf-advanced").open = false;
  syncCreateButton();
  setPickCard(false);
  $("#new-dialog").showModal();
  await loadWindows();
}

async function loadWindows() {
  $("#win-list").innerHTML = `<div class="win-empty">正在读取窗口…</div>`;
  NF.windows = (await attempt(() => api("GET", "/api/windows"))) || [];
  renderWindows();
}

function renderWindows() {
  $("#win-list").innerHTML = NF.windows.length ? NF.windows.map((w, i) => `
    <button type="button" class="win-item ${NF.picked === i ? "on" : ""}" data-ui="pick" data-win="${i}" role="option" aria-selected="${NF.picked === i}">
      <span class="avatar">${escapeHtml((w.app[0] || "?").toUpperCase())}</span>
      <span><span class="t">${escapeHtml(w.title || w.app)}${w.minimized ? `<span class="tag">已最小化</span>` : ""}</span>
        <span class="s">${escapeHtml(w.app)} · ${w.width} × ${w.height}</span></span>
    </button>`).join("")
    : `<div class="win-empty">没有找到窗口。先把要操作的程序打开，再点「刷新」。</div>`;
}

// 自定义面板打开时，点列表只是选中（方便改名字再创建）；否则点了就建
function syncCreateButton() {
  const custom = $("#nf-advanced").open;
  $("#nf-create").hidden = !custom;
  $("#nf-create").disabled = NF.picked === null;
}

function fillAdvanced(w) {
  $("#nf-name").placeholder = w.suggested_name;
  $("#nf-platform").placeholder = w.platform;
  $("#nf-title").placeholder = w.match_title || "不需要";
  $("#nf-width").value = w.width;
  $("#nf-height").value = w.height;
}

async function createFromWindow(w, { record = false } = {}) {
  const custom = $("#new-dialog").open && $("#nf-advanced").open;
  const body = {
    name: (custom && $("#nf-name").value.trim()) || w.suggested_name,
    app: w.app,
    title: (custom && $("#nf-title").value.trim()) || w.match_title,
    width: (custom && +$("#nf-width").value) || w.width,
    height: (custom && +$("#nf-height").value) || w.height,
    platform: (custom && $("#nf-platform").value.trim()) || S.newApp || null,
  };
  const d = await attempt(() => api("POST", "/api/flows", body));
  if (!d) return false;
  if ($("#new-dialog").open) $("#new-dialog").close();
  await loadList(d.id);
  if (record) {
    await startRecording();
  } else {
    toast(`已新建「${body.name}」，点「录制」开始`);
  }
  return true;
}

// 等用户去点目标窗口。期间顶部一直有提示，点到 studio 自己不算
let picking = false;
async function pickByClick() {
  if (picking) return null;
  picking = true;
  const banner = document.createElement("div");
  banner.className = "pick-banner";
  banner.innerHTML = `${icon("pointer")}现在切到要操作的窗口，点一下它（20 秒内）`;
  document.body.append(banner);
  try {
    return await attempt(() => api("POST", "/api/windows/pick"));
  } finally {
    banner.remove();
    picking = false;
  }
}

function setPickCard(waiting) {
  $("#win-pick").classList.toggle("waiting", waiting);
  $("#win-pick-text").textContent = waiting ? "正在等你点击…" : "点一下目标窗口";
  $("#win-pick-sub").textContent = waiting
    ? "切到那个窗口（比如聊天窗口）点一下就行"
    : "点这里，然后切过去点一下那个窗口（比如聊天窗口）";
}

$("#win-refresh").addEventListener("click", loadWindows);
$("#nf-advanced").addEventListener("toggle", syncCreateButton);
$("#win-pick").addEventListener("click", async () => {
  setPickCard(true);
  const w = await pickByClick();
  setPickCard(false);
  if (!w) return;
  if ($("#nf-advanced").open) {
    // 自定义模式：把点到的窗口放进列表并选中，让用户改完再创建
    NF.windows = [w, ...NF.windows.filter((x) => !(x.app === w.app && x.title === w.title))];
    NF.picked = 0;
    fillAdvanced(w);
    renderWindows();
    syncCreateButton();
  } else {
    await createFromWindow(w);
  }
});
$("#win-list").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-win]");
  if (!b) return;
  const w = NF.windows[+b.dataset.win];
  if ($("#nf-advanced").open) {
    NF.picked = +b.dataset.win;
    fillAdvanced(w);
    renderWindows();
    syncCreateButton();
  } else {
    await createFromWindow(w);
  }
});
$("#new-form").addEventListener("submit", async (e) => {
  if (e.submitter?.value !== "ok") return;
  e.preventDefault();
  const w = NF.windows[NF.picked];
  if (w) await createFromWindow(w);
});

// 还没有流程时的一键流程：点窗口 → 建流程 → 开始录制
async function quickStart() {
  const w = await pickByClick();
  if (w) await createFromWindow(w, { record: true });
}

// 录制
$("#btn-record-menu").addEventListener("click", (e) => {
  e.stopPropagation();
  const menu = $("#record-menu");
  menu.hidden = !menu.hidden;
  if (!menu.hidden) {
    const hk = prettyKey(S.recHotkey);
    $("#rec-menu-hotkey").innerHTML = hk ? `<kbd>${escapeHtml(hk)}</kbd> 在任何窗口开始 / 停止` : "";
  }
});
$("#rec-menu-more").addEventListener("click", () => {
  $("#record-menu").hidden = true;
  Settings.open("run");
});

// 「重新录制时」二选一：替换旧步骤 / 接在后面
let recordAppend = false;
function setAppendMode(append) {
  recordAppend = !!append;
  $$("#opt-mode button").forEach((b) => {
    const on = (b.dataset.v === "append") === recordAppend;
    b.classList.toggle("on", on);
    b.setAttribute("aria-checked", on);
  });
  $("#opt-mode-hint").textContent = recordAppend ? "新步骤接在最后一步后面" : "旧步骤按 Ctrl+Z 能找回";
}
document.addEventListener("click", (e) => {
  if (clickedOutside(e, "#record-group")) $("#record-menu").hidden = true;
});

async function startRecording() {
  if (!(await ensureSaved())) return;
  // 先清空再发请求：录制线程推送的步骤可能比这个请求的响应先到
  S.recSteps = [];
  const ok = await attempt(() => api("POST", "/api/record/start",
    { flow_id: S.id, record_delays: $("#opt-delays").checked, record_append: recordAppend }));
  // 推送的「开始录制」事件可能比响应先到，那边已经提示过了就不再重复
  if (ok && !S.recording) {
    S.recording = true;
    render();
    toast(recStartHint(), "info");
  }
}

function recStartHint() {
  const hk = prettyKey(S.recHotkey);
  return hk ? `开始录制：到目标窗口里像平时一样操作，做完按 ${hk} 停止，不用切回来`
    : "开始录制：到目标窗口里像平时一样操作，做完回来点「停止」";
}

async function stopRecording() {
  S.stopping = true;  // 停止要等好几秒：先让人看到已经在停了
  renderStatus();
  const d = await attempt(() => api("POST", "/api/record/stop"));
  S.stopping = false;
  if (d) await handleRecordDone(d);
  else {
    S.recording = false;
    S.recSteps = [];
    render();
  }
}

async function handleRecordDone(d) {
  if (d.rec_id && S.seenRecIds.has(d.rec_id)) return; // 同一次录制的结果已经处理过
  if (d.rec_id) S.seenRecIds.add(d.rec_id);
  S.recording = false;
  S.stopping = false;
  S.recSteps = [];
  if (d.id !== S.id) return render(); // 录的是别的流程（比如切走了）：不覆盖当前画面
  // 替换掉了旧步骤：旧的放进撤销历史，Ctrl+Z 就回来
  if (d.replaced && S.flow) {
    S.undo.push(JSON.stringify(S.flow));
    S.redo = [];
  }
  applyDetail(d);
  // 告诉用户替他自动做了什么
  const done = [`录入 ${d.added} 步`];
  if (d.replaced) done.push(`替换了原来的 ${d.replaced} 步（Ctrl+Z 恢复）`);
  if (d.auto_targets) done.push(`${d.auto_targets} 次点击会按图找`);
  if (d.auto_texts) done.push(`${d.auto_texts} 次会按文字找`);
  if (d.auto_send) {
    const i = S.flow.steps.findIndex((s) => s.id === d.auto_send);
    done.push(`第 ${actionNo(S.flow.steps, i)} 步标为「发送」`);
  }
  if (d.auto_anchor) {
    const fresh = d.auto_anchor.pages.filter((p) => !(d.auto_anchor.reused || []).includes(p));
    if (d.auto_anchor.reused?.length) done.push(`沿用页面「${d.auto_anchor.reused.join("、")}」`);
    if (fresh.length) done.push(`自动生成页面「${fresh.join("、")}」`);
    if (d.auto_anchor.steps.length) done.push(`${d.auto_anchor.steps.length} 步会先核对页面`);
    S.win = d.last_win || null; // 录制结束时所在的窗口，自动选的锚点多半就在这里
    S.frame = "reference"; // 录完看录制画面：点哪一步就显示那一步录制时的样子（没有就退回当前画面）
    await showFrame();
  } else {
    const pages = Object.keys(S.detail.pages || {});
    if (pages.length === 1) await autoAssignPage(pages[0]);
    await showFrame(); // 参考图可能换成了这一遍录的
  }
  if (d.dropped_pages?.length) done.push(`收起了没有步骤再用的页面「${d.dropped_pages.join("、")}」`);
  toast(done.join(" · "));
  const imeAt = S.flow.steps.findIndex((s) => s.typed_with_ime);
  if (imeAt >= 0) {
    select(imeAt);
    toast(`第 ${actionNo(S.flow.steps, imeAt)} 步是用中文输入法打的，只录到了按键，请在右边填上实际要输入的文字`, true);
    setTimeout(() => $("#pane-step [data-f=text]")?.select(), 50);
  }
  // 没能自动选出锚点的输入 / 发送步骤：选中第一步，右边就是修复按钮
  const missAt = S.flow.steps.findIndex((s) => d.auto_anchor?.missing?.includes(s.id) && !s.expected_page);
  if (imeAt < 0 && missAt >= 0) {
    select(missAt);
    toast(`第 ${actionNo(S.flow.steps, missAt)} 步没能自动设好「在哪个画面执行」：在右边点「自动选一个」，或「我自己框」`, true);
  }
  if (!Object.keys(localProblems()).length) toast("录好了，已自动保存。点上面的「空跑」先跑一遍看看");
}

// 录制、空跑、执行：按钮、快捷键、助手说的都走命令（docs/commands.md）
const needFlow = () => { if (!S.flow) throw new Error("编辑器里还没打开流程"); };
Commands.on("editor.record", () => {
  S.recording ? stopRecording() : S.flow ? startRecording() : quickStart();  // 新建要等你点窗口：不等它
  return "";
});
Commands.on("editor.dry_run", async () => { needFlow(); await run(true); return ""; });
Commands.on("editor.run", async () => { needFlow(); await run(false); return ""; });

let runStarting = false; // 写回、排队这一小段时间里再按一次（快捷键连按两下）不重复跑
async function run(dryRun) {
  if (runStarting || S.running) return;
  runStarting = true;
  try {
    if (!(await ensureSaved())) return;
    const variables = {};
    $$("[data-var]").forEach((el) => (variables[el.dataset.var] = el.value));
    const missing = S.flow.variables.filter((v) => !variables[v]);
    if (missing.length) {
      setTab("run");
      return toast(`先在右边「运行」里填变量：${missing.join("、")}`, true);
    }
    await attempt(() => api("POST", `/api/flows/${S.id}/run`, { dry_run: dryRun, variables }));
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
  S.shot = { url: li.dataset.url, win: S.flow.steps.find((s) => s.id === li.dataset.step)?.win || null };
  S.win = S.shot.win;
  S.frame = "shot";
  showFrame();
  const i = S.flow.steps.findIndex((s) => s.id === li.dataset.step);
  if (i >= 0) {
    S.selected = i;
    renderSteps();
    syncStage();
  }
});

// 按键步骤：点一下框，按什么就记什么（和设置里录快捷键一样）。存的还是 ctrl+v 这种写法，显示成 Ctrl + V
const KEY_CHIPS = ["enter", "esc", "tab", "backspace", "ctrl+v", "ctrl+a", "ctrl+c", "space"];
const KEY_CODES = {
  ...KEY_CODE_NAMES, NumpadEnter: "enter", Escape: "esc",
  BracketLeft: "[", BracketRight: "]", Backslash: "\\", Quote: "'",
};
const KEY_LABELS = {
  ctrl: "Ctrl", shift: "Shift", alt: "Alt", cmd: IS_MAC ? "⌘" : "Win", enter: "Enter", esc: "Esc", tab: "Tab",
  backspace: "Backspace", delete: "Delete", space: "Space", home: "Home", end: "End", page_up: "PageUp", page_down: "PageDown",
  up: "↑", down: "↓", left: "←", right: "→",
};
function keyLabel(combo) {
  return (combo || "").split("+").filter(Boolean)
    .map((k) => KEY_LABELS[k] || (/^f\d+$/.test(k) ? k.toUpperCase() : k.length === 1 ? k.toUpperCase() : k)).join(" + ");
}
function keyFromEvent(e) {
  const c = e.code || "";
  if (/^Key[A-Z]$/.test(c)) return c.slice(3).toLowerCase();
  if (/^(Digit|Numpad)\d$/.test(c)) return c.slice(-1);
  if (/^F([1-9]|1[0-2])$/.test(c)) return c.toLowerCase();
  return KEY_CODES[c] || null;
}
let keyCapture = null;  // 正在录按键的那个框
function startKeyCapture(el) {
  keyCapture = el;
  el.classList.add("capturing");
  el.textContent = "请按下按键…";
  el.title = "按下要录的键或组合键";
  el.focus();
}
function stopKeyCapture() {
  if (!keyCapture) return;
  keyCapture = null;
  renderStepPane();
}
// 录按键时，键盘事件全给它：Delete、Ctrl+Z 这些不能再去删步骤、撤销
window.addEventListener("keydown", (e) => {
  if (!keyCapture) return;
  e.preventDefault();
  e.stopPropagation();
  const mods = [e.ctrlKey && "ctrl", e.shiftKey && "shift", e.altKey && "alt", e.metaKey && "cmd"].filter(Boolean);
  if (["Control", "Shift", "Alt", "Meta", "AltGraph", "OS"].includes(e.key)) {
    keyCapture.textContent = `${keyLabel(mods.join("+"))} + …`;
    return;
  }
  const name = keyFromEvent(e);
  if (!name) {
    keyCapture.textContent = "这个键录不了，换一个";
    return;
  }
  const combo = [...mods, name].join("+");
  keyCapture = null;
  mutate((sc) => (sc.steps[S.selected].combo = combo));
}, true);
document.addEventListener("focusout", (e) => {
  if (keyCapture && e.target === keyCapture) stopKeyCapture();
});

// 右键一步：在后面添加 / 在前面添加 / 换成 / 复制一份 / 删除；「添加」「换成」往右弹出 8 种步骤类型。
// 在列表空白处右键（或空流程里点「手动添加一步」）：直接是类型，加在最后
const MENU = { i: -1, sub: null };
const SUB_TITLE = { after: "在后面添加", before: "在前面添加", change: "换成", end: "添加到最后" };
// 子菜单（在后面添加 / 换成…）照搬添加菜单，连分组标题一起；换成时去掉现在这种，去掉后空了的分组不要标题
// 添加步骤的菜单都是折叠的（加号、在后面添加、在前面添加、换成）：一次开一组，记住上次开的。
// 只有一项的组也折叠，每行样子一致（用户的决定）。步骤种类写在 index.html 的 #add-menu 里，第一次用时读出来
const GROUP_COLOR = { 鼠标: "orange", 键盘: "info", 读取: "teal", 控制: "violet" };
let typeGroups = null;
function readTypeGroups() {
  if (typeGroups) return typeGroups;
  typeGroups = [];
  for (const el of $("#add-menu").children) {
    if (el.classList.contains("menu-group")) typeGroups.push({ name: el.textContent.trim(), items: [] });
    else if (el.classList.contains("add-item")) typeGroups.at(-1).items.push(el);
  }
  typeGroups.title = $("#add-menu .menu-title").outerHTML;
  return typeGroups;
}
const openGroup = () => localStorage.getItem("cw.addGroup") ?? "鼠标";
function typeItems(skip, plain = false, attr = "data-pick") {
  const open = openGroup();
  return readTypeGroups().map((g) => {
    const items = g.items.filter((el) => el.dataset.add !== skip && !(plain && el.dataset.add in CTRL));
    // 「＋」菜单里点了就加一步（命令 editor.add_step）；「在后面添加 / 换成」里只是选种类
    const html = items.map((el) => el.outerHTML.replace(/data-ui="pick" data-add="(\w+)"/, attr === "data-add"
      ? `data-command="editor.add_step" data-args='{"kind":"$1"}' data-add="$1"` : `data-ui="pick" ${attr}="$1"`));
    if (!items.length) return "";  // 「换成」时这一组没有可选的
    const on = g.name === open;
    const color = GROUP_COLOR[g.name];
    const mini = on ? "" : `<span class="fold-mini" ${color ? `style="color:var(--${color})"` : ""}>${items.map((el) => el.querySelector("svg").outerHTML).join("")}</span>`;
    return `<button type="button" class="fold-head ${on ? "open" : ""}" data-ui="toggle" data-group="${g.name}" aria-expanded="${on}"><b>${g.name}</b><span class="fold-tail">${mini}${icon("chevron")}</span></button>`
      + (on ? `<div class="fold-body">${html.join("")}</div>` : "");
  }).join("");
}
function renderAddMenu() {
  const groups = readTypeGroups();
  $("#add-menu").innerHTML = groups.title + typeItems(null, false, "data-add");
}
// 点组名：展开它（再点收起），只重画这个菜单。stopPropagation：重画后点的按钮没了，外面判断「点在菜单外」会误关
function toggleGroup(e) {
  const head = e.target.closest("[data-group]");
  if (!head) return false;
  e.stopPropagation();
  localStorage.setItem("cw.addGroup", openGroup() === head.dataset.group ? "" : head.dataset.group);
  return true;
}
function placeMenu(el, x, y) {
  el.hidden = false;
  const r = el.getBoundingClientRect();
  el.style.left = `${Math.max(8, Math.min(x, innerWidth - r.width - 8))}px`;
  el.style.top = `${Math.max(8, Math.min(y, innerHeight - r.height - 8))}px`;
}
function closeStepMenus() {
  $("#step-menu").hidden = $("#step-submenu").hidden = true;
  MENU.sub = null;
}
function openStepMenu(i, x, y) {
  MENU.i = i;
  const item = (attr, ico, text, tail = "›", cls = "") =>
    `<button type="button" class="ctx-item ${cls}" data-ui="pick" role="menuitem" ${attr}>${icon(ico)}<span>${text}</span><i>${tail}</i></button>`;
  $("#step-menu").innerHTML = item('data-sub="after"', "plus", "在后面添加")
    + item('data-sub="before"', "plus", "在前面添加")
    + (isCtrl(S.flow.steps[i]) ? "" : item('data-sub="change"', "loop", "换成"))
    + `<div class="menu-sep"></div>`
    + item('data-act="dup"', "copy", "复制一份", "<kbd>Ctrl+D</kbd>")
    + item('data-act="del"', "trash", "删除", "<kbd>Del</kbd>", "danger");
  $("#step-submenu").hidden = true;
  placeMenu($("#step-menu"), x, y);
}
function openSub(kind, anchor) {
  if (MENU.sub === kind && !$("#step-submenu").hidden) return;
  MENU.sub = kind;
  $$("#step-menu [data-sub]").forEach((b) => b.classList.toggle("on", b.dataset.sub === kind));
  const sub = $("#step-submenu");
  sub.innerHTML = `<div class="menu-title menu-head">${icon(kind === "change" ? "swap" : "plus")}${SUB_TITLE[kind]}</div>`
    + typeItems(kind === "change" ? S.flow.steps[MENU.i]?.action : null, kind === "change");
  sub.hidden = false;
  const r = anchor.getBoundingClientRect();
  const w = sub.getBoundingClientRect().width;
  placeMenu(sub, r.right + 4 + w > innerWidth ? r.left - w - 4 : r.right + 4, r.top - 6);
}
function openEndMenu(anchor, x, y) {
  if (!S.flow) return;
  MENU.i = -1;
  $("#step-menu").hidden = true;
  MENU.sub = "end";
  const sub = $("#step-submenu");
  sub.innerHTML = `<div class="menu-title menu-head">${icon("plus")}${SUB_TITLE.end}</div>${typeItems(null)}`;
  if (anchor) {
    const r = anchor.getBoundingClientRect();
    placeMenu(sub, r.left, r.bottom + 4);
  } else placeMenu(sub, x, y);
}
function duplicateStep(i) {
  const end = blockEnd(S.flow.steps, i);
  const copies = JSON.parse(JSON.stringify(S.flow.steps.slice(i, end + 1)));
  mutate((sc) => {
    const ids = {};
    const made = [];
    for (const c of copies) {
      if (c.sends) c.sends = false;  // 复制出来的不能也是「发送」，不然会发两遍
      const id = nextId([...sc.steps, ...made]);
      ids[c.id] = id;
      made.push({ ...c, id, inside: ids[c.inside] ?? c.inside });
    }
    sc.steps.splice(end + 1, 0, ...made);
  });
  select(end + 1);
  toast("复制了一份，接在后面");
}
$("#step-menu").addEventListener("mouseover", (e) => {
  const b = e.target.closest("[data-sub]");
  if (b) openSub(b.dataset.sub, b);
});
$("#step-menu").addEventListener("click", (e) => {
  const sub = e.target.closest("[data-sub]");
  if (sub) return openSub(sub.dataset.sub, sub);
  const act = e.target.closest("[data-act]")?.dataset.act;
  const i = MENU.i;
  closeStepMenus();
  if (act === "dup") duplicateStep(i);
  else if (act === "del") {
    S.checked.clear();
    S.selected = i;
    deleteSteps();
  }
});
$("#step-submenu").addEventListener("click", (e) => {
  if (toggleGroup(e)) {
    const sub = $("#step-submenu");
    const { left, top } = sub.getBoundingClientRect();
    const head = sub.querySelector(".menu-head").outerHTML;
    const change = MENU.sub === "change";
    sub.innerHTML = head + typeItems(change ? S.flow.steps[MENU.i]?.action : null, change);
    return placeMenu(sub, left, top);  // 变高了也不出屏幕
  }
  const kind = e.target.closest("[data-pick]")?.dataset.pick;
  if (!kind) return;
  const { i, sub } = MENU;
  closeStepMenus();
  if (sub === "after") addAfter(kind, i);
  else if (sub === "before") addBefore(kind, i);
  else if (sub === "change") changeStep(i, kind);
  else addStep(kind);
});
list.addEventListener("contextmenu", (e) => {
  const li = e.target.closest("li");
  if (!li || li.classList.contains("recording")) return;
  e.preventDefault();
  const i = +li.dataset.i;
  if (i !== S.selected) select(i);
  openStepMenu(i, e.clientX, e.clientY);
});
$("#steps-card").addEventListener("contextmenu", (e) => {
  if (e.defaultPrevented || e.target.closest("li, .card-head, input, textarea, button") || !S.flow || S.recording) return;
  e.preventDefault();
  openEndMenu(null, e.clientX, e.clientY);
});
document.addEventListener("mousedown", (e) => {
  if (!e.target.closest("#step-menu, #step-submenu, [data-more], [data-empty]")) closeStepMenus();
});
window.addEventListener("resize", closeStepMenus);
$("#step-list").addEventListener("scroll", closeStepMenus);

