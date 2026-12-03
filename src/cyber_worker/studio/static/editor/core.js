// 流程设计页：左「添加步骤」、中步骤列表（勾选 / 拖拽排序 / 撤销重做）、右画布 + 标签页（参数 / 流程设置 / 运行）。
"use strict";

const S = {
  list: [],
  id: null,
  detail: null, // 服务端返回的完整信息（锚点、画面、问题）
  flow: null, // 正在编辑的流程（本地副本）
  selected: -1, // 选中的步骤下标
  checked: new Set(),
  undo: [],
  redo: [],
  dirty: false,
  anchorMode: false,
  regionFor: "anchor", // 框选的用途：anchor = 页面锚点；target = 当前点击步骤的目标图
  frame: "reference", // reference | latest | shot
  win: null, // 画面上显示的是哪个窗口（null = 主窗口）：每个窗口各有参考图和最新截图
  shot: null, // 运行截图 {url}
  tab: "step",
  recording: false,
  recSteps: [],
  running: false, // false | "waiting"（等用户松开鼠标和键盘）| "running"
  recHotkey: "", // 开始 / 停止录制的全局快捷键
  dryHotkey: "", // 空跑当前流程的全局快捷键
  seenRecIds: new Set(), // 处理过的录制结果：按钮的响应和推送事件可能各来一次
  runMarks: {}, // step_id → 最近一次运行的状态
  hotkey: "",
  reportedDirty: false, // 上次告诉服务端的「有没保存的修改」
};
// 这个标签页的编号：空跑快捷键遇到没保存的修改时，交给报告它的那个页面去跑
const PAGE_ID = crypto.randomUUID?.() ?? String(Math.random()).slice(2);

const NEEDS_PAGE = (s) => s.action === "type" || !!s.sends;
const VAR_RE = /\{([\p{L}\p{N}_]+)\}/gu;
const varsIn = (text) => [...(text || "").matchAll(VAR_RE)].map((m) => m[1]);
const TYPE = {
  click: { icon: "pointer", name: "点击" },
  type: { icon: "type", name: "输入文本" },
  key: { icon: "keyboard", name: "按键" },
  scroll: { icon: "scroll", name: "滚动" },
  wait: { icon: "clock", name: "延迟" },
  drag: { icon: "move", name: "拖动" },
  hover: { icon: "mouse", name: "悬停" },
  wait_page: { icon: "page", name: "等待页面" },
  read: { icon: "eye", name: "监控" },
  ...CTRL,
};

const stage = new Stage($("#canvas"), {
  onMove: (i, x, y, which) =>
    mutate((sc) => Object.assign(sc.steps[i], which === "end" ? { x2: x, y2: y } : { x, y })),
  onSelect: (i) => select(i),
  onRegion: (r) => {
    if (S.regionFor === "target") return saveTarget(r);
    if (S.regionFor === "textRegion") return setTextRegion(r);
    if (S.regionFor === "readRegion") return setReadRegion(r);
    if (S.regionFor === "signal") return setSignal(r);
    if (S.regionFor === "condRegion") return setCondRegion(r);
    $("#anchor-form").hidden = false;
    $("#anchor-hint").textContent = `已框选 ${r.w}×${r.h} 的区域，回车保存（名字可以不改）：`;
    const input = $("#anchor-page");
    if (!input.value) input.value = nextPageName();
    input.focus();
    input.select();
  },
  onHover: (pt) => ($("#coord").textContent = pt ? `x ${pt.x.toFixed(1)}  y ${pt.y.toFixed(1)}` : ""),
  onPickText: (box) => pickText(box),
});
document.addEventListener("themechange", () => stage.draw());

// ---------------- 加载 ----------------

async function loadList(selectId) {
  S.list = await api("GET", "/api/flows");
  // 记住的流程可能已经被删了：按顺序找第一个还存在的
  const exists = (x) => x && S.list.some((s) => s.id === x);
  const id = [selectId, S.id, remembered(), S.list[0]?.id].find(exists);
  if (id) {
    await open(id);
  } else {
    S.id = null;
    S.flow = null;
    S.detail = null;
    reportCurrent();
    render();
    await showFrame();
  }
}

async function open(id) {
  let d = await api("GET", `/api/flows/${id}/detail`);
  if (d.draft) {
    // 不再有「未保存」的草稿：新建的流程一打开就存进流程库，之后的修改自动保存
    d = await api("POST", `/api/flows/${id}/commit`);
    id = d.id;
    S.list = await api("GET", "/api/flows");
  }
  S.id = id;
  S.undo = [];
  S.redo = [];
  S.runMarks = {};
  S.selected = -1;
  S.shot = null;
  S.checked.clear();
  $("#run-log").innerHTML = "";
  try { localStorage.setItem("cw.flow", id); } catch {}
  history.replaceState(null, "", `/?flow=${encodeURIComponent(id)}`);
  reportCurrent();
  applyDetail(d);
  S.win = null;
  S.frame = d.frames.reference.main ? "reference" : "latest";
  S.auto = null;
  S.autoShow = null;
  loadAuto();
  await showFrame();
}

// 告诉服务端界面上开着哪个流程、填了哪些变量、有没有没保存的修改：按录制 / 空跑快捷键时用的就是它们
function currentBody(dirty = S.dirty) {
  return { flow_id: S.id, variables: S.id ? savedVars() : {}, dirty: !!S.id && dirty, page: PAGE_ID };
}
function reportCurrent() {
  S.reportedDirty = S.dirty;
  api("POST", "/api/current", currentBody()).catch(() => {});
}

// 「宏」改叫「流程」以前的链接、本地记录：?macro=、cw.macro，流程 id 里是 templates/（现在是 flows/）
const fromLegacy = (id) => id && id.replace("/templates/", "/flows/");

function remembered() {
  try { return fromLegacy(localStorage.getItem("cw.flow") || localStorage.getItem("cw.macro")); } catch { return null; }
}

function applyDetail(d) {
  S.detail = d;
  S.flow = structuredClone(d.flow);
  S.dirty = false;
  if (S.selected >= S.flow.steps.length) S.selected = -1;
  render();
}

// 选中的步骤录制时的画面（这一步在画面上显示的窗口里才算）
function stepShot() {
  const s = S.flow?.steps[S.selected];
  return s && (s.win || null) === S.win ? S.detail?.shots?.[s.id] : undefined;
}

// 当前窗口的参考图 / 最新截图（没有就是 undefined）。选中的步骤有录制时的画面，「参考图」就显示它
function frameOf(kind) {
  if (kind === "reference" && stepShot()) return stepShot();
  return S.detail?.frames[kind]?.[S.win || "main"];
}

// 框锚点 / 目标图时告诉服务端画面上是哪一张
function frameParams() {
  if (S.frame === "reference" && stepShot()) return { frame: "step", step_id: S.flow.steps[S.selected].id };
  return { frame: S.frame === "reference" ? "reference" : "latest", win: S.win };
}

// 切换画面上显示的窗口。选中步骤时自动切到它所在的窗口；这个窗口没有当前这种画面就换另一种
function setWin(win, redraw = true) {
  win = win || null;
  if (win === S.win) return;
  S.win = win;
  if (S.frame === "shot" && (S.shot?.win || null) !== win) S.frame = "reference";
  if (redraw) showFrame();
}

// 只列步骤用到的窗口（以前录过、现在没有步骤在用的不列），再加上画面上正显示的那个；不到两个就不显示
function renderWinSeg() {
  const used = new Set([...(S.flow?.steps || []).map((s) => s.win || null), S.win]);
  const keys = [null, ...Object.keys(S.flow?.windows || {})].filter((k) => used.has(k));
  const seg = $("#win-seg");
  seg.hidden = keys.length < 2;
  if (seg.hidden) return;
  seg.innerHTML = keys.map((k) => `<button type="button" data-ui="view" data-win="${k ?? ""}" class="${(k || null) === S.win ? "on" : ""}"
      title="${escapeHtml(windowLabel(k))}">${escapeHtml(windowLabel(k))}</button>`).join("");
}

async function showFrame() {
  // 这个窗口没有当前这种画面（比如聊天窗口只截过「最新截图」）：换另一种
  const other = S.frame === "reference" ? "latest" : "reference";
  if (S.frame !== "shot" && !frameOf(S.frame) && frameOf(other)) S.frame = other;
  // 选中的是延迟：不操作任何窗口，不显示画面（显示了反而像在哪里做了什么）
  const sel = S.flow?.steps[S.selected];
  const idle = sel?.action === "wait" && S.frame !== "shot";
  const f = idle ? undefined : S.frame === "shot" ? S.shot : frameOf(S.frame);
  const scale = S.frame === "shot" ? (S.flow?.windows?.[S.shot?.win]?.scale ?? S.flow?.window.scale) : f?.scale;
  $$("#frame-seg button").forEach((b) => {
    b.classList.toggle("on", b.dataset.frame === S.frame);
    if (b.dataset.frame === "shot") b.hidden = !S.shot;
    if (b.dataset.frame === "latest") b.disabled = !frameOf("latest");
    if (b.dataset.frame === "reference") b.disabled = !frameOf("reference");
  });
  renderWinSeg();
  $("#canvas-empty").innerHTML = idle ? `延迟：等 ${escapeHtml(String(sel.seconds))} 秒，不操作窗口，没有画面`
    : `「${escapeHtml(windowLabel(S.win))}」还没有画面<br>打开这个窗口，再点右上角的「截图」`;
  const shot = S.frame === "reference" && f && f === stepShot();
  $("#frame-note").textContent = shot ? `第 ${actionNo(S.flow.steps, S.selected)} 步录制时的画面`
    : sel?.action === "wait_page" && f ? `等待页面「${sel.page}」：高亮的是它的锚点`
    : S.frame === "reference" && f ? `「${windowLabel(S.win)}」录制时的画面` : "";
  $("#canvas-empty").hidden = !!f;
  $("#canvas").hidden = !f;
  if (f?.url !== S.shownUrl) {  // 同一张图不重新加载（连着几步共用一张画面时）
    S.shownUrl = f?.url;
    await stage.setFrame(f?.url, scale).catch(() => toast("画面加载失败：图片可能被删了，点「截图」重新截一张", true));
  }
  syncStage();
}

// ---------------- 编辑 ----------------

function mutate(fn) {
  if (!S.flow) return;
  S.undo.push(JSON.stringify(S.flow));
  if (S.undo.length > 200) S.undo.shift();
  S.redo = [];
  fn(S.flow);
  S.dirty = true;
  render();
  scheduleSave();
}

function undo() {
  if (!S.undo.length) return;
  S.redo.push(JSON.stringify(S.flow));
  S.flow = JSON.parse(S.undo.pop());
  afterHistory();
}

function redo() {
  if (!S.redo.length) return;
  S.undo.push(JSON.stringify(S.flow));
  S.flow = JSON.parse(S.redo.pop());
  afterHistory();
}

function afterHistory() {
  S.dirty = true;
  S.checked.clear();
  if (S.selected >= S.flow.steps.length) S.selected = S.flow.steps.length - 1;
  render();
  scheduleSave();
}

function nextId(steps) {
  const nums = steps.map((s) => /^s(\d+)$/.exec(s.id)).filter(Boolean).map((m) => +m[1]);
  return "s" + String(Math.max(0, ...nums) + 1).padStart(2, "0");
}

function lastPage(steps, before) {
  for (let i = before; i >= 0; i--) if (steps[i]?.expected_page) return steps[i].expected_page;
  return null;
}

// 新步骤放在画布上正显示的那个窗口、那张画面上（在哪张图上点的「添加」，就加在哪张图上），
// 默认位置是这个窗口的中心；前后挨着的不是延迟就各垫一个 1 秒延迟（加的本身就是延迟时不垫）
function addStep(kind, at = S.flow?.steps.length ?? 0, place = {}) {
  if (!S.flow) return toast("先新建或选择一个流程", true);
  const shot = S.frame === "reference" && stepShot() ? S.flow.steps[S.selected].shot : undefined;
  const base = stepBase(kind, at, S.win || null);
  const ctrl = kind in CTRL;
  if (shot && kind !== "wait" && kind !== "wait_page" && !ctrl) base.shot = shot;
  // 新步骤前后各看一眼：挨着的不是延迟就垫 1 秒（在前面添加时，后面紧挨着的就是原来那一步）。控制步骤不用垫
  const steps = S.flow.steps;
  const padBefore = !ctrl && kind !== "wait" && at > 0 && steps[at - 1]?.action !== "wait" && !isCtrl(steps[at - 1])
    && !!steps[at - 1].other === !!place.other;
  const padAfter = !ctrl && kind !== "wait" && at < steps.length && steps[at]?.action !== "wait" && !isCtrl(steps[at])
    && (steps[at].inside || null) === (place.inside || null);
  mutate((sc) => {
    if (padBefore) sc.steps.splice(at++, 0, { id: nextId(sc.steps), action: "wait", seconds: 1, ...place });
    sc.steps.splice(at, 0, { id: nextId(sc.steps), ...base, ...place });
    if (padAfter) sc.steps.splice(at + 1, 0, { id: nextId(sc.steps), action: "wait", seconds: 1, ...place });
  });
  select(at);
}

// 「在后面添加」：判断、展开的重复后面是放进里面；其他的和这一步同级，放在它整块后面
function addAfter(kind, i) {
  const s = S.flow.steps[i];
  if (isBox(s) && s.open !== false) return addStep(kind, i + 1, { inside: s.id });
  addStep(kind, blockEnd(S.flow.steps, i) + 1, s.inside ? { inside: s.inside, ...(s.other ? { other: true } : {}) } : {});
}
function addBefore(kind, i) {
  const s = S.flow.steps[i];
  addStep(kind, i, s.inside ? { inside: s.inside, ...(s.other ? { other: true } : {}) } : {});
}

// 某种步骤的默认值：位置在窗口 win 的中心；「等待页面」的窗口取它要等的页面所在的窗口，延迟不带窗口
function stepBase(kind, at, win) {
  if (kind in CTRL) return JSON.parse(JSON.stringify(CTRL_BASE[kind]));
  const { width, height } = (win && S.flow.windows?.[win]) || S.flow.window;
  const base = {
    wait: { action: "wait", seconds: 1 },
    key: { action: "key", combo: "enter" },
    click: { action: "click", x: Math.round(width / 2), y: Math.round(height / 2) },
    scroll: { action: "scroll", dy: 3, x: Math.round(width / 2), y: Math.round(height / 2) },
    hover: { action: "hover", x: Math.round(width / 2), y: Math.round(height / 2), seconds: 1, delay_after: 0 },
    drag: { action: "drag", x: Math.round(width / 2 - 80), y: Math.round(height / 2),
      x2: Math.round(width / 2 + 80), y2: Math.round(height / 2), duration: 0.5 },
    type: { action: "type", text: "", expected_page: lastPage(S.flow.steps, at - 1) },
    wait_page: { action: "wait_page", page: lastPage(S.flow.steps, at - 1) || Object.keys(S.detail?.pages || {})[0] || "",
      timeout: 10 },
    // 读取：默认框住窗口中间一大块，加好后提示在画面上重新框
    read: { action: "read", x: Math.round(width * 0.1), y: Math.round(height * 0.1),
      w: Math.round(width * 0.8), h: Math.round(height * 0.8) },
  }[kind];
  if (kind === "wait_page") base.win = pageWindow(base.page);
  else if (kind !== "wait" && win) base.win = win;
  return base;
}

// 「换成 ▾」：把选中的这一步就地换成另一种步骤。编号、窗口、那张画面、备注照旧；
// 位置、所在页面、「发送」标记新类型用得上就沿用（点击换成按键，「发送」还在；换成延迟就都不要了）
const POSITIONED = new Set(["click", "scroll", "hover", "drag"]);
function changeStep(i, kind) {
  const old = S.flow.steps[i];
  const base = stepBase(kind, i, old.win || null);
  if (kind !== "wait" && kind !== "wait_page") {
    if (old.shot) base.shot = old.shot;
    if (old.expected_page) base.expected_page = old.expected_page;
  }
  if (POSITIONED.has(kind) && POSITIONED.has(old.action)) {
    Object.assign(base, { x: old.x, y: old.y });
    if (kind === "drag") Object.assign(base, old.action === "drag" ? { x2: old.x2, y2: old.y2 } : { x2: old.x + 160, y2: old.y });
  }
  if (old.sends && (kind === "click" || kind === "key")) base.sends = true;
  if (old.note) base.note = old.note;
  mutate((sc) => (sc.steps[i] = { id: old.id, ...base }));
  select(i);
  toast(`${actionNo(S.flow.steps, i) ? `第 ${actionNo(S.flow.steps, i)} 步` : "这一行"}换成了「${TYPE[kind].name}」，可以撤销`);
}

function deleteSteps() {
  const idx = S.checked.size ? [...S.checked] : S.selected >= 0 ? [S.selected] : [];
  if (!idx.length) return;
  const drop = new Set(idx);
  for (const i of idx) for (let k = i; k <= blockEnd(S.flow.steps, i); k++) drop.add(k);  // 判断、重复连同里面的步骤
  // 延迟不算步（和「4 步 · 6.3 秒」一样）：勾上的延迟跟着删，提示里只数步骤；只删了延迟才说延迟
  const steps = [...drop].filter((i) => S.flow.steps[i].action !== "wait").length;
  mutate((sc) => (sc.steps = sc.steps.filter((_, i) => !drop.has(i))));
  S.checked.clear();
  S.selected = -1;
  render();
  toast(steps ? `删除了 ${steps} 步，可以撤销` : `删除了 ${idx.length} 个延迟，可以撤销`);
}

function moveStep(from, to) {
  const all = S.flow.steps;
  const end = blockEnd(all, from);
  if (to >= from && to <= end) return;  // 不能拖进自己里面
  const down = to > end;
  const target = all[to];
  // 往上拖：放在目标前面，和它同级。往下拖：放在目标后面，展开的判断、重复就放进里面
  const inTarget = down && isBox(target) && target.open !== false;
  const stop = down && !inTarget ? blockEnd(all, to) : to;
  const size = end - from + 1;
  const at = down ? stop + 1 - size : to;
  const place = inTarget ? { inside: target.id, other: false } : { inside: target.inside || null, other: !!target.other };
  mutate((sc) => {
    const block = sc.steps.splice(from, size);
    block[0].inside = place.inside;
    block[0].other = place.other;
    sc.steps.splice(at, 0, ...block);
  });
  S.checked.clear();
  select(at);
}

function select(i) {
  if (i !== S.selected) ctlClose();
  S.selected = i;
  if (i >= 0) S.tab = "step";
  const step = S.flow?.steps[i];
  if (step) for (const p of parentsOf(S.flow.steps, step)) p.open = true;  // 收起的重复里的步骤：选中时展开给人看
  // 画面跟着切到这一步所在的窗口；等待页面切到那个页面锚点所在的窗口；延迟不操作窗口，不切
  if (step?.action === "wait_page") setWin(pageWindow(step.page, step.win), false);
  else if (step && step.action !== "wait" && !isCtrl(step)) setWin(step.win, false);
  // 画面类型（录制画面 / 当前画面）保持用户选的：在「当前画面」上逐步对照现在的窗口时不会被切走
  if (S.frame !== "shot") showFrame();
  render();
  $(`#step-list li[data-i="${i}"]`)?.scrollIntoView({ block: "nearest" });
}

function setTab(tab) {
  S.tab = tab;
  renderTabs();
  if (tab === "run") loadAuto();
}

// 自动保存：改完停一下就写回，没有「保存」按钮。撤销 / 重做照样在页面里
let saveTimer = null;
function scheduleSave() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => ensureSaved(), 600);
}

// 把页面上的修改写回。写的这段时间里又改了：页面上的留着，稍后再存一次
async function writeBack() {
  const sent = JSON.stringify(S.flow);
  const d = await attempt(() => api("PUT", `/api/flows/${S.id}/detail`, S.flow));
  if (!d) return d;
  if (JSON.stringify(S.flow) === sent) {
    const keep = S.selected;
    applyDetail(d);
    S.selected = keep < d.flow.steps.length ? keep : -1;
    showFrame(); // 撤销换回了原来的录制画面时，画布跟着换（同一张图不会重新加载）
  } else {
    S.detail = { ...d, flow: S.detail.flow };
    scheduleSave();
  }
  render();
  return d;
}

// 需要服务端读流程的操作（录制、截图、锚点、执行、切换流程）之前，先把还没写回的修改写回
async function ensureSaved() {
  clearTimeout(saveTimer);
  if (!S.dirty) return true;
  return !!(await writeBack());
}

// ---------------- 问题检查（与服务端 problems() 规则一致） ----------------

// 每条问题：text 是什么问题，hint 为什么、怎么办（大白话），fixes 是一点就修的按钮 [文字, 动作]
const PAGE_WHY = "打字、发送之前，程序要先在窗口里认出一块不会变的区域（叫「锚点」，比如聊天窗口顶部的名字），"
  + "确认窗口里是对的画面，免得把字打到别的聊天里。";
const PAGE_FIXES = [["自动选一个", "auto-page"], ["我自己框", "frame-anchor"]];

function localProblems() {
  const out = {};
  if (!S.flow) return out;
  const pages = new Set(Object.keys(S.detail?.pages || {}));
  const seen = new Set();
  for (const s of S.flow.steps) {
    const add = (text, hint = "", fixes = []) => (out[s.id] ||= []).push({ text, hint, fixes });
    if (isCtrl(s)) ctrlProblems(s, S.flow.steps, S.flow.steps.indexOf(s)).forEach((p) => add(...p));
    if (seen.has(s.id)) add("步骤编号重复", "保存一下就会重新编号");
    seen.add(s.id);
    const otherWin = (p) => add(`页面「${p}」是在别的窗口里框的`,
      `这一步在「${windowLabel(s.win)}」窗口里执行，拿别的窗口里框的锚点来核对，永远对不上。`
      + "点「自动选一个」在这个窗口里重新选，或者自己框一块。", PAGE_FIXES);
    const noAnchor = (p) => add(`页面「${p}」还没有锚点`,
      "没有锚点就没法确认窗口里是不是这个画面。点「自动选一个」，或者自己在画面上框一块。", PAGE_FIXES);
    if (NEEDS_PAGE(s) && !s.expected_page) {
      add("还没设「在哪个画面执行」", PAGE_WHY + "点「自动选一个」让程序自己挑，或者点「我自己框」在画面上拖一个框。", PAGE_FIXES);
    }
    if (s.typed_with_ime) {
      // Mac 上分不清输入法自己切的中 / 英文：打的本来就是英文时，点「文字没错」就行
      add(`录到的是输入法按键「${s.text}」`, "录制时开着中文输入法，只录到了按键，没录到打出来的字。请改成实际要输入的文字；"
        + "如果你打的本来就是这些字母（输入法切成了英文），点「文字没错」。",
        [["改文字", "edit-text"], ["文字没错", "text-ok"]]);
    }
    if (s.expected_page && !pages.has(s.expected_page)) noAnchor(s.expected_page);
    else if (s.expected_page && !pageWins(s.expected_page).has(s.win || null)) otherWin(s.expected_page);
    if (s.action === "wait_page" && !s.page) {
      add("还没选要等哪个页面", "这一步会一直等到窗口里出现某个画面再往下走。选一个页面，或者自己框一块新的。",
        [...(pages.size ? [["选页面", "pick-page"]] : []), ...PAGE_FIXES]);
    } else if (s.action === "wait_page" && !pages.has(s.page)) noAnchor(s.page);
    else if (s.action === "wait_page" && !pageWins(s.page).has(s.win || null)) otherWin(s.page);
    if (offTarget(s)) add(...OFF_TARGET);
    if (s.action === "type") {
      for (const v of varsIn(s.text)) {
        if (!S.flow.variables.includes(v)) {
          add(`{${v}} 还不是变量`, `现在会原样打出「{${v}}」这几个字。设为变量后，每次执行前填上这次要打的内容。`,
            [["设为变量", `declare-var:${v}`]]);
        }
      }
    }
  }
  return out;
}

// 序号跟着定位走：换了要找的图 / 字（或者切到按图找 / 按文字找）时，点击位置不在它上面就移到它正中间；
// 本来就在上面的不动（录制时点在按钮偏左的地方，照旧点那里）。规则同服务端 routes/edit.follow_target
function followTarget(st, box) {
  if (!box || box.w == null) return;
  const inside = box.x <= st.x && st.x <= box.x + box.w && box.y <= st.y && st.y <= box.y + box.h;
  if (!inside) Object.assign(st, { x: Math.round((box.x + box.w / 2) * 10) / 10, y: Math.round((box.y + box.h / 2) * 10) / 10 });
}

// 按图找的点击 / 悬停：点击位置离目标框太远，执行时会点到目标外面（规则同服务端 state.off_target）
const OFF_TARGET = ["点击位置不在目标图上", "执行时会先找到目标图，再偏出去这么远点下去，会点到目标外面。"
  + "点「移回目标中心」，或者把画面上的编号标记拖回橙色框里。", [["移回目标中心", "snap-target"]]];
function offTarget(s) {
  const t = s.target;
  if (!t || locateMode(s) !== "image" || (s.action !== "click" && s.action !== "hover")) return false;
  const m = 24;  // 差不多半个按钮
  return s.x < t.x - m || s.x > t.x + t.w + m || s.y < t.y - m || s.y > t.y + t.h + m;
}

// ---------------- 渲染 ----------------

function render() {
  const has = !!S.flow;
  if (S.id && S.dirty !== S.reportedDirty) reportCurrent();
  renderWinSeg(); // 增删步骤后用到的窗口可能变了
  const busy = S.recording;
  $("#btn-add").disabled = !has || busy;
  $("#btn-record").disabled = picking;
  $("#btn-record-menu").disabled = !has || busy;
  $("#btn-capture").disabled = $("#btn-capture-menu").disabled = $("#btn-anchor-mode").disabled = !has || busy;
  $("#btn-undo").disabled = !S.undo.length || busy;
  $("#btn-redo").disabled = !S.redo.length || busy;
  $("#btn-delete").disabled = !has || (!S.checked.size && S.selected < 0) || busy;
  $("#btn-dry").disabled = $("#btn-run").disabled = !has || busy || !!S.running;
  renderRunBusy();
  $("#steps-card").classList.toggle("has-checked", S.checked.size > 0);
  renderPickerTrigger();
  renderSteps();
  renderTotal();
  renderTabs();
  renderStepPane();
  renderFlowPane();
  renderVars();
  renderStatus();
  syncStage();
}

// 画面上显示的是哪个窗口：参考图是主窗口；最新截图记着自己是哪个窗口；运行截图跟着对应步骤
function frameWin() {
  return S.frame === "shot" ? S.shot?.win || null : S.win;
}

function syncStage() {
  if (!S.flow) return stage.setData([], {}, -1);
  const sel = S.flow.steps[S.selected];
  stage.readBlocks = sel?.action === "read" && S.readPreview?.id === sel.id ? S.readPreview.blocks : null;
  const a = S.flow.auto;  // 自动运行的提示框（橙色）：选中「监控」步骤、或者正在点红点时画出来
  stage.signal = a?.when === "signal" && a.signal && (sel?.action === "read" || S.regionFor === "signal")
    ? { ...a.signal, win: a.signal_win || null } : null;
  stage.setData([...S.flow.steps, ...S.recSteps], S.detail?.pages, S.selected, frameWin());
  syncTexts();
}

// ---------------- 按文字找 ----------------

const ELLIPSIS = ["…", "...", "⋯"];  // 名字太长显示不全时末尾的省略号（同 locator/text.ELLIPSIS）
const ROW_REACH = 120;  // 点在同一行、离字这么近也算点的是这段字（同 locator/text.ROW_REACH）
const ICON_PREFIX = /^[A-Za-z]\s+(?=[^\x00-\x7f])/u;  // 开头单独一个字母再空格、后面是中文：多半是图标被认成了字母（同 locator/text.ICON_PREFIX）
const HAS_VAR = /\{[^{}]+\}/u;
// 每次都不一样的字（时间、日期、未读数）和太短的（头像常被认成「0」）不拿来找（同 locator/text.usable）
const DAY_WORDS = /昨天|今天|前天|刚刚|(星期|周)[一二三四五六日天]|上午|下午|中午|晚上|凌晨|早上|(秒|分钟|小时|天)前/gu;
const volatile = (t) => /^[\d\s:：/.\-+%·]*$/u.test(t.replace(DAY_WORDS, ""));
const usable = (text) => {
  const t = targetOf({ text, x: 0, y: 0, w: 0, h: 0 }).text;
  return t.normalize("NFKC").replace(/\s+/gu, "").length >= 2 && !volatile(t);
};

// 定位方式：按文字找 / 按图找 / 固定坐标（没写 locate 的旧步骤看 target / use_target）
function locateMode(s) {
  if (s.locate) return s.locate;
  return s.target && s.use_target !== false ? "image" : "coord";
}

// 按这一段字找：显示不全（末尾省略号）的去掉省略号、改成「包含」（同 locator/text.target_of）
function targetOf(box, old = {}) {
  // 去掉的部分（图标、省略号）连同它在框里占的宽度一起去掉（按字宽算，同 locator/text.target_of）：
  // 执行时「包含」点的是剩下这几个字的中间，两边得是同一个参照
  const width = (t) => [...t].reduce((n, c) => n + (/[\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe4f\uff00-\uff60\uffe0-\uffe6]/u.test(c) ? 2 : 1), 0);
  const line = box.text.trim(), unit = box.w / Math.max(width(line), 1);
  let text = line, match = "exact", x = box.x;
  const icon = ICON_PREFIX.exec(text);
  if (icon) {
    x = Math.round((box.x + width(icon[0]) * unit) * 10) / 10;
    [text, match] = [text.slice(icon[0].length), "contains"];
  }
  const e = ELLIPSIS.find((t) => text.endsWith(t));
  if (e) [text, match] = [text.slice(0, -e.length).trimEnd(), "contains"];
  const w = text === line ? box.w : Math.round(width(text) * unit * 10) / 10;
  const keep = { timeout: old.timeout, region: old.region };
  return { ...Object.fromEntries(Object.entries(keep).filter(([, v]) => v != null)), text, match,
    x, y: box.y, w, h: box.h };
}

// 点 (x, y) 点的是哪段字：点在字上，或同一行、离字不远；只看能拿来找的字（同 locator/text.text_at）
function textAt(boxes, x, y) {
  const gap = (b) => Math.max(b.x - x, 0, x - (b.x + b.w));
  const near = boxes.filter((b) => b.y - 4 <= y && y <= b.y + b.h + 4 && gap(b) <= ROW_REACH && usable(b.text));
  const box = near.sort((a, b) => gap(a) - gap(b) || Math.abs(a.y + a.h / 2 - y) - Math.abs(b.y + b.h / 2 - y))[0];
  return box ? titleOf(box, boxes) : null;
}

// 这一项的第一行：正上方紧挨着、左边对齐的那行字（会话名字在最后一条消息上面）（同 locator/text.title_of）
function titleOf(box, boxes) {
  for (;;) {
    const above = boxes.filter((b) => b !== box && usable(b.text) && Math.abs(b.x - box.x) <= 8
      && Math.abs(box.y - (b.y + b.h)) <= 6 && b.y < box.y);
    if (!above.length) return box;
    box = above.sort((a, b) => b.y - a.y)[0];
  }
}

function textParams(s) {
  const t = s.text_target?.text || "";
  const p = { ...frameParams(), text: HAS_VAR.test(t) ? "" : t, match: s.text_target?.match || "exact" };
  return new URLSearchParams(Object.entries(p).filter(([, v]) => v != null));
}

// 选中按文字找的步骤（或正在「换一段字」）：认出画面上的字，画布上框出来，面板里说当前画面找不找得到。
// 同一张画面、同一段字只认一次
function syncTexts() {
  const s = S.flow?.steps[S.selected];
  const want = s && S.frame !== "shot" && S.shownUrl
    && ((s.action === "click" || s.action === "hover") ? (locateMode(s) === "text" || S.pickText === S.selected)
      : isCtrl(s) && S.pickText === S.selected);
  if (!want) {
    if (S.pickText != null && S.pickText !== S.selected) S.pickText = null;
    if (S.texts) {
      S.texts = null;
      stage.setTexts(null);
    }
    return;
  }
  const params = textParams(s);
  const key = `${S.id}|${S.shownUrl}|${params}`;
  if (S.texts?.key === key) return stage.setTexts(S.texts.data || null, S.pickText === S.selected);
  S.texts = { key };
  stage.setTexts(null, S.pickText === S.selected);
  api("GET", `/api/flows/${S.id}/texts?${params}`).then((d) => {
    if (S.texts?.key !== key) return;
    S.texts.data = d;
    stage.setTexts(d, S.pickText === S.selected);
    renderStepPane();
  }).catch((e) => {
    if (S.texts?.key !== key) return;
    S.texts.error = e.message;
    renderStepPane();
  });
}

// 认出来的字（等它认完）：「按文字找」要在点击处找字时用
async function textsNow(s) {
  syncTexts();
  for (let i = 0; i < 100 && S.texts && !S.texts.data && !S.texts.error; i++) await new Promise((r) => setTimeout(r, 100));
  if (S.texts?.error) toast(S.texts.error, true);
  return S.texts?.data || null;
}

// 切到「按文字找」：已经有要找的字就直接切；没有就用点击处的那段字；点击处没有字就让人在画面上点一段
async function useText() {
  const i = S.selected, s = S.flow.steps[i];
  if (s.text_target) return mutate((sc) => {
    sc.steps[i].locate = "text";
    followTarget(sc.steps[i], sc.steps[i].text_target);
  });
  S.pickText = i;
  render();
  const d = await textsNow(s);
  if (S.selected !== i || S.pickText !== i || !d) return;
  const box = textAt(d.boxes, s.x, s.y);
  if (box) return pickText(box);
  toast("点击处附近没认出字：在左边画面上点一段字", "info");
}

// 画面上点了一段字（「换一段字」时）：按它找
function pickText(box) {
  const i = S.pickText;
  if (i == null || !S.flow?.steps[i]) return;
  S.pickText = null;
  if (isCtrl(S.flow.steps[i])) {  // 判断、重复要找的字：数字会变，写成 N
    const path = CTL.pick;
    CTL.pick = null;
    return mutate((sc) => setPath(sc.steps[i], path, box.text.replace(/\d+/g, "N")));
  }
  mutate((sc) => {
    const st = sc.steps[i];
    st.text_target = targetOf(box, st.text_target || {});
    st.locate = "text";
    followTarget(st, st.text_target);
  });
}

function cancelPickText() {
  if (S.pickText == null) return false;
  S.pickText = null;
  CTL.pick = null;
  render();
  return true;
}

// 「只在一块区域里找」框好了
function setTextRegion(r) {
  setAnchorMode(false);
  const i = S.selected;
  if (!S.flow?.steps[i]?.text_target) return;
  mutate((sc) => (sc.steps[i].text_target.region = { x: r.x, y: r.y, w: r.w, h: r.h }));
}

// [1, 2, 3, 5] → "1–3、5"
function numRanges(nums) {
  const out = [];
  for (const n of nums) {
    const last = out[out.length - 1];
    if (last && n === last[1] + 1) last[1] = n;
    else out.push([n, n]);
  }
  return out.map(([a, b]) => (a === b ? `${a}` : b === a + 1 ? `${a}、${b}` : `${a}–${b}`)).join("、");
}

function windowLabel(key) {
  if (!key) return S.flow?.window.title || S.flow?.window.app || "主窗口";
  const w = S.flow?.windows?.[key];
  return w ? (w.title || w.app) : key;
}

const BUTTON_TEXT = { right: "右键", middle: "中键" };
const MOD_TEXT = { ctrl: "Ctrl", shift: "Shift", alt: "Alt", cmd: "⌘" };
const modsText = (s) => (s.modifiers || []).map((m) => MOD_TEXT[m] + "+").join("");

// 点在哪：按文字找的写那段字，其余写坐标
const where = (s) => (locateMode(s) === "text" ? `「${s.text_target.text}」` : `(${s.x}, ${s.y})`);

function summary(s) {
  if (isCtrl(s)) return ctrlSummary(s);
  switch (s.action) {
    case "click": {
      const how = s.hold > 0 ? `长按 ${s.hold} 秒` : s.count === 2 ? "双击" : "点击";
      return `${modsText(s)}${BUTTON_TEXT[s.button] || ""}${how} ${where(s)}`;
    }
    case "drag": return `${modsText(s)}${BUTTON_TEXT[s.button] || ""}拖动 (${s.x}, ${s.y}) → (${s.x2}, ${s.y2})`;
    case "hover": return `悬停 ${where(s)} ${s.seconds} 秒`;
    case "type": return s.text ? `输入「${s.text}」` : "输入（还没填内容）";
    case "key": return `按 ${keyLabel(s.combo)}${s.times > 1 ? ` × ${s.times}` : ""}`;
    case "scroll": {
      const parts = [];
      if (s.dy) parts.push(`向${s.dy > 0 ? "下" : "上"} ${Math.abs(s.dy)} 格`);
      if (s.dx) parts.push(`向${s.dx > 0 ? "右" : "左"} ${Math.abs(s.dx)} 格`);
      return `滚动 ${parts.join("、") || "0 格"}`;
    }
    case "wait": return `等待 ${s.seconds} 秒`;
    case "wait_page": return s.page ? `等待页面「${s.page}」出现（最多 ${s.timeout} 秒）` : "等待页面（还没选）";
    case "read": return readSummary(s);
  }
  return s.action;
}

// 运行日志里的步骤和原因写成人话：「第 2 步」，去掉「CalibrationError: 」这类程序异常名
// 「第 N 步 · 点击」；延迟（d01…）不算步，只写「延迟」
// 「开始」「找窗口」是运行开头的检查，不是步骤（和审计页一样的叫法）
const stepLabel = (id, action) => { const m = /^s(\d+)$/.exec(id); const name = TYPE[action]?.name || { start: "开始", calibrate: "找窗口" }[action] || action; return m ? `第 ${+m[1]} 步 · ${name}` : name; };
