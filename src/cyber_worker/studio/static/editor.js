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
  seg.innerHTML = keys.map((k) => `<button type="button" data-win="${k ?? ""}" class="${(k || null) === S.win ? "on" : ""}"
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
      ${rec ? `<span style="width:15px"></span>` : `<input type="checkbox" class="check" data-check="${i}" ${S.checked.has(i) ? "checked" : ""} aria-label="${n ? `勾选第 ${n} 步` : "勾选这个延迟"}">`}
      <span class="num">${n ?? ""}</span>
      <span class="type-ico sm ${s.action}" title="${t.name}">${icon(t.icon)}</span>
      <span class="body">
        <span class="summary">${escapeHtml(summary(s))}</span>
        ${s.note ? `<span class="sub">${escapeHtml(s.note)}</span>` : s.action === "repeat" && s.open === false ? `<span class="sub">里面 ${inner} 步</span>` : ""}
        ${tags(s)}
      </span>
      ${s.action === "repeat" ? `<button type="button" class="step-fold ${s.open === false ? "closed" : ""}" data-fold="${i}" title="${s.open === false ? "展开" : "收起"}" aria-label="${s.open === false ? "展开" : "收起"}里面的步骤">${icon("chevron")}</button>` : ""}
      ${probs.length ? `<span class="badge warn" title="${escapeHtml(probs.map((p) => p.text).join("\n") + "\n点开这一步看怎么修")}">${icon("alert")}${probs.length}</span>` : ""}
      ${mark ? `<span class="run-mark ${mark[1]}" title="${S.runMarks[s.id] === "stop" ? "已停下" : STATUS_TEXT[S.runMarks[s.id]]}">${icon(mark[0])}</span>` : ""}
      ${rec ? "" : `<button type="button" class="step-more" data-more="${i}" title="添加、换成、复制、删除（也可以右键这一行）" aria-label="${n ? `第 ${n} 步的更多操作` : "这个延迟的更多操作"}">${icon("more")}</button>`}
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
        <button class="btn primary" data-empty="record"><span class="rec-dot" style="background:currentColor"></span>开始录制</button>
        <button class="btn" data-empty="add">${icon("plus")}手动添加一步</button>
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
        <button class="btn primary" data-empty="quick">${icon("pointer")}点一下目标窗口，开始录制</button>
        <button class="btn" data-empty="tour">${icon("help")}看看新手引导</button>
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
  return `<select class="input" data-f="button">${[["left", "左键"], ["right", "右键"], ["middle", "中键"]]
    .map(([v, t]) => `<option value="${v}" ${button === v ? "selected" : ""}>${t}</option>`).join("")}</select>`;
}

function modChips(mods = []) {
  return `<div class="seg" data-seg="mods">${["ctrl", "shift", "alt", "cmd"].map((m) =>
    `<button type="button" data-v="${m}" class="${mods.includes(m) ? "on" : ""}">${MOD_TEXT[m]}</button>`).join("")}</div>`;
}

function num(name, value, step = 1) {
  return `<input type="number" class="input" data-f="${name}" data-t="num" step="${step}" value="${value ?? ""}">`;
}

function toggle(name, checked, text) {
  return `<label class="toggle-row"><input type="checkbox" data-f="${name}" data-t="bool" ${checked ? "checked" : ""}> ${text}</label>`;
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
          <button type="button" data-v="1" class="${mode === "1" ? "on" : ""}">单击</button>
          <button type="button" data-v="2" class="${mode === "2" ? "on" : ""}">双击</button>
          <button type="button" data-v="hold" class="${mode === "hold" ? "on" : ""}">长按</button></div>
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
        `<button type="button" data-insert-var="${escapeHtml(v)}" title="插入变量：每次执行时再填内容">+ {${escapeHtml(v)}}</button>`).join("")}</div>`
      + `<span class="help">花括号里的是变量，执行时在「运行」里填，比如每次不同的评论</span>`
      + field("先清空", toggle("clear_first", s.clear_first !== false, "输入前先清空输入框"), "防止空跑或中断后留下的文字跟着一起发出去");
  } else if (s.action === "key") {
    body += field("按键", S.keyManual
      ? `<input type="text" class="input" data-f="combo" value="${escapeHtml(s.combo)}" placeholder="如 enter、ctrl+v、f5">
         <button type="button" class="link" data-keymanual>改回按键录入</button>`
      : `<button type="button" class="input key-cap" data-keycap>${escapeHtml(keyLabel(s.combo) || "点一下，再按键")}</button>
         <button type="button" class="link" data-keymanual>手动输入</button>`,
      "点一下框，再按键盘上的键或组合键（比如 Enter、Ctrl+V）。Ctrl+W、Ctrl+T、Win 这类会被浏览器或系统先抢走，录不到时点下面的常用键或「手动输入」")
      + `<div class="key-chips">${KEY_CHIPS.map((c) =>
        `<button type="button" data-keychip="${c}" class="${c === s.combo ? "on" : ""}">${escapeHtml(keyLabel(c))}</button>`).join("")}</div>`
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
    body += field("页面", `<select class="input" data-f="page">${names.length ? names.map((n) =>
        `<option ${n === s.page ? "selected" : ""}>${escapeHtml(n)}</option>`).join("") : `<option value="">还没有页面</option>`}</select>`,
        names.length ? "等到这个页面的锚点对上了才往下走" : "先在画面上「框选锚点」建一个页面")
      + field("最多等", `${num("timeout", s.timeout, 1)}<span class="muted">秒，超时就中止</span>`,
        "比固定延迟靠谱：电脑卡的时候多等一会儿，页面出来了马上继续");
  }
  const wins = Object.keys(S.flow.windows || {});
  if (wins.length && s.action !== "wait") {  // 延迟不操作窗口
    body += field("窗口", `<select class="input" data-f="win">${[null, ...wins].map((k) =>
      `<option value="${k || ""}" ${(s.win || null) === k ? "selected" : ""}>${escapeHtml(windowLabel(k))}</option>`).join("")}</select>`,
      "执行时会先切到这个窗口；上一步才打开的窗口会等它出现");
  }
  if (s.action !== "wait" && s.action !== "wait_page") {
    const page = [`<select class="input" data-f="expected_page">${pageOptions(s.expected_page)}</select>`,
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
      `<button type="button" class="btn sm ${j ? "" : "primary"}" data-fix="${escapeHtml(act)}">${escapeHtml(label)}</button>`).join("")}</div>` : ""}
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
        <button class="icon-btn" data-del-anchor="${escapeHtml(page)}" data-index="${i}" title="删除锚点">${icon("trash")}</button></div>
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
      <button type="button" class="btn danger-ghost sm" id="btn-delete-flow">${icon("trash")}删除</button>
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
      : `<button type="button" class="btn sm mp-export" data-export="${escapeHtml(xs[0].platform)}" title="把这个应用的所有流程导出成一个 .cwpack 文件，别人导入后就能直接使用">${icon("download")}导出</button>`}</span></div>
    ${xs.map((x) => {
      const idx = i++;
      return `<button type="button" class="mp-item ${idx === MP.active ? "active" : ""}" data-mp="${idx}"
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
  const ex = e.target.closest("[data-export]");
  if (ex) return attempt(() => exportPack(ex.dataset.export));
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
  const b = e.target.closest("[data-add]");
  if (!b) return;
  setAddMenu(false);
  addStep(b.dataset.add);
});
$("#btn-add").addEventListener("click", (e) => {
  e.stopPropagation();
  if ($("#add-menu").hidden) renderAddMenu();
  setAddMenu($("#add-menu").hidden);
});
document.addEventListener("click", (e) => {
  if (!e.target.closest("#add-group")) setAddMenu(false);
});
$("#btn-undo").addEventListener("click", undo);
$("#btn-redo").addEventListener("click", redo);
$("#btn-delete").addEventListener("click", deleteSteps);
$$(".tabs button").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));

$("#select-all").addEventListener("change", (e) => {
  S.checked = e.target.checked ? new Set(S.flow.steps.map((_, i) => i)) : new Set();
  render();
});

$("#steps-empty").addEventListener("click", (e) => {
  const act = e.target.closest("[data-empty]")?.dataset.empty;
  if (act === "record") $("#btn-record").click();
  else if (act === "add") openEndMenu(e.target.closest("[data-empty]"));
  else if (act === "quick") quickStart();
  else if (act === "tour") startTour();
});

// 列表：选中 / 勾选 / 拖拽排序
const list = $("#step-list");
list.addEventListener("click", (e) => {
  const more = e.target.closest("[data-more]");
  if (more) {
    const i = +more.dataset.more;
    if (i !== S.selected) select(i);
    const r = $(`#step-list [data-more="${i}"]`).getBoundingClientRect();
    openStepMenu(i, r.right - 4, r.bottom + 4);
    return;
  }
  const cb = e.target.closest("[data-check]");
  if (cb) {
    const i = +cb.dataset.check;
    cb.checked ? S.checked.add(i) : S.checked.delete(i);
    render();
    return;
  }
  const li = e.target.closest("li");
  if (li && !li.classList.contains("recording")) select(+li.dataset.i === S.selected ? -1 : +li.dataset.i);
});
let dragFrom = null;
list.addEventListener("dragstart", (e) => {
  dragFrom = +e.target.closest("li").dataset.i;
  e.dataTransfer.effectAllowed = "move";
});
list.addEventListener("dragover", (e) => {
  const li = e.target.closest("li");
  if (dragFrom === null || !li) return;
  e.preventDefault();
  $$("#step-list li.drag-over").forEach((x) => x.classList.remove("drag-over"));
  li.classList.add("drag-over");
});
list.addEventListener("drop", (e) => {
  const li = e.target.closest("li");
  if (dragFrom === null || !li) return;
  e.preventDefault();
  moveStep(dragFrom, +li.dataset.i);
  dragFrom = null;
});
list.addEventListener("dragend", () => {
  dragFrom = null;
  $$("#step-list li.drag-over").forEach((x) => x.classList.remove("drag-over"));
});

// 步骤参数：change 时提交一次（进历史）
$("#pane-step").addEventListener("change", (e) => {
  const el = e.target;
  if (!el.dataset.f) return;
  const name = el.dataset.f;
  let v = el.type === "checkbox" ? el.checked : el.value;
  if (el.dataset.t === "num") v = el.value === "" ? null : Number(el.value);
  if ((name === "expected_page" || name === "win") && v === "") v = null;
  if (name === "text_target.text") S.editText = null;  // 改完了：变回紫框
  if (name === "text_target.text" && !String(v).trim()) {
    toast("要找的字不能空：写上要点的那段字，或者点「换一段字」在画面上点一段", true);
    return renderStepPane();
  }
  mutate((sc) => {
    const step = sc.steps[S.selected];
    if (v === null && (name === "x" || name === "y") && step.action === "scroll") {
      step.x = step.y = null;
    } else if (name.startsWith("target.")) {
      if (step.target) step.target[name.slice(7)] = v;
    } else if (name.startsWith("text_target.")) {
      const key = name.slice(12);
      if (key === "match") v = v ? "contains" : "exact";
      if (key === "text") for (const x of varsIn(v)) if (!sc.variables.includes(x)) sc.variables.push(x);
      if (step.text_target) step.text_target[key] = v;
    } else {
      step[name] = v;
    }
    // 等待页面换了页面：窗口跟着换成新页面锚点所在的窗口
    if (name === "page" && step.action === "wait_page") step.win = pageWindow(v, step.win);
    // 文本里用到的变量自动声明，不用再去「流程设置」里填
    if (name === "text") {
      step.typed_with_ime = false; // 用户亲手改过了，不再是输入法的按键
      for (const x of varsIn(v)) if (!sc.variables.includes(x)) sc.variables.push(x);
    }
  });
});
$("#pane-step").addEventListener("toggle", (e) => {
  if (e.target.matches("details.more")) S.moreOpen = e.target.open;
}, true);
// 就地改字：改完（回车、点别处）或者没改就离开，都变回紫框
$("#pane-step").addEventListener("focusout", (e) => {
  if (!e.target.matches(".text-chip.editing")) return;
  setTimeout(() => {
    if (S.editText == null) return;
    S.editText = null;
    renderStepPane();
  });
});
// 点别处 = 保存（全站规矩：回车、点外面都算数，Esc 才是不改）：Esc 已经把字放回去了，change 照常提交；空着就不改
$("#pane-step").addEventListener("change", (e) => {
  if (!e.target.matches(".text-chip.editing") || e.target.value.trim()) return;
  e.target.value = e.target.defaultValue;
  e.stopImmediatePropagation();
}, true);
$("#pane-step").addEventListener("keydown", (e) => {
  if (e.target.matches(".text-chip.editing") && (e.key === "Enter" || e.key === "Escape")) {
    if (e.key === "Escape") e.target.value = e.target.defaultValue;
    else e.target.dataset.ok = "1";
    e.stopPropagation();
    e.target.blur();
  }
});
// 点按钮时输入框会先失焦，所以失焦前记下光标位置
$("#pane-step").addEventListener("focusout", (e) => {
  if (e.target.dataset.f !== "text") return;
  e.target.dataset.cursor = e.target.selectionStart;
  e.target.dataset.cursorEnd = e.target.selectionEnd;
});
$("#pane-step").addEventListener("click", (e) => {
  const fix = e.target.closest("[data-fix]");
  if (fix) {
    fixProblem(fix.dataset.fix, fix);
    return;
  }
  const mode = e.target.closest('[data-seg="mode"] button');
  if (mode) {
    mutate((sc) => {
      const st = sc.steps[S.selected];
      if (mode.dataset.v === "hold") Object.assign(st, { count: 1, hold: st.hold > 0 ? st.hold : 1 });
      else Object.assign(st, { count: +mode.dataset.v, hold: 0 });
    });
    return;
  }
  const loc = e.target.closest('[data-seg="locate"] button');
  if (loc && !loc.disabled) {
    const v = loc.dataset.v;
    if (v === "text" && locateMode(S.flow.steps[S.selected]) === "text") return;
    if (v === "text") useText();
    else if (v === "image" && !S.flow.steps[S.selected].target) setAnchorMode(true, "target");
    else mutate((sc) => {
      const st = sc.steps[S.selected];
      delete st.locate;  // 按图 / 固定坐标照旧看 use_target；要找的字留着，切回来不用重新选
      st.use_target = v === "image";
      if (v === "image") followTarget(st, st.target);
    });
    return;
  }
  if (e.target.closest("[data-edit-text]")) {
    S.editText = S.selected;
    renderStepPane();
    const input = $("#pane-step .text-chip.editing");
    input?.focus();
    input?.select();
    return;
  }
  if (e.target.closest("[data-pick-text]")) {
    S.pickText = S.selected;
    render();
    toast("在左边画面上点一段字", "info");
    return;
  }
  if (e.target.closest("[data-read-region]")) {
    setAnchorMode(true, "readRegion");
    return;
  }
  if (e.target.closest("[data-read-try]")) {
    ensureSaved().then((ok) => ok && tryRead());  // 试读用存好的流程（画面按步骤取）
    return;
  }
  if (e.target.closest("[data-text-region]")) {
    setAnchorMode(true, "textRegion");
    return;
  }
  if (e.target.closest("[data-clear-region]")) {
    mutate((sc) => delete sc.steps[S.selected].text_target.region);
    return;
  }
  if (e.target.closest("[data-reframe]")) {
    setAnchorMode(true, "target");
    return;
  }
  const mod = e.target.closest('[data-seg="mods"] button');
  if (mod) {
    mutate((sc) => {
      const st = sc.steps[S.selected];
      const set = new Set(st.modifiers || []);
      set.has(mod.dataset.v) ? set.delete(mod.dataset.v) : set.add(mod.dataset.v);
      st.modifiers = ["ctrl", "shift", "alt", "cmd"].filter((m) => set.has(m));
    });
    return;
  }
  if (e.target.closest("[data-keycap]")) {
    startKeyCapture(e.target.closest("[data-keycap]"));
    return;
  }
  const keyChip = e.target.closest("[data-keychip]");
  if (keyChip) {
    mutate((sc) => (sc.steps[S.selected].combo = keyChip.dataset.keychip));
    return;
  }
  if (e.target.closest("[data-keymanual]")) {
    S.keyManual = !S.keyManual;
    renderStepPane();
    if (S.keyManual) $("#pane-step [data-f=combo]")?.focus();
    return;
  }
  const chip = e.target.closest("[data-insert-var]");
  if (!chip) return;
  const ta = $("#pane-step [data-f=text]");
  const token = `{${chip.dataset.insertVar}}`;
  // 没点进输入框就追加到末尾；点进去了就插在光标处
  const focused = document.activeElement === ta || ta.dataset.cursor != null;
  const at = focused ? +(ta.dataset.cursor ?? ta.selectionStart) : ta.value.length;
  const end = focused ? +(ta.dataset.cursorEnd ?? ta.selectionEnd) : at;
  ta.value = ta.value.slice(0, at) + token + ta.value.slice(end);
  ta.dispatchEvent(new Event("change", { bubbles: true }));
});

// 问题上的修复按钮
async function fixProblem(act, btn) {
  const i = S.selected;
  const s = S.flow?.steps[i];
  if (!s) return;
  if (act === "auto-page") {
    if (!(await ensureSaved())) return;
    btn.disabled = true;
    btn.textContent = "正在选…";
    const d = await attempt(() => api("POST", `/api/flows/${S.id}/auto-page`, { step_id: s.id }));
    if (!d) return render();
    S.undo.push(JSON.stringify(S.flow));
    S.redo = [];
    applyDetail(d);
    S.selected = i;
    S.frame = "reference";  // 看录制画面：新框的锚点就在上面
    await showFrame();
    render();
    const nos = d.auto_page.steps.map((id) => actionNo(S.flow.steps, S.flow.steps.findIndex((x) => x.id === id)));
    toast(`${d.auto_page.reused ? "沿用" : "自动选好了"}页面「${d.auto_page.page}」，第 ${nos.join("、")} 步执行前会先核对它（画面上的框就是锚点）`);
  } else if (act === "frame-anchor") {
    setWin(s.win, false);
    await showFrame();
    S.anchorFor = s.id;
    setAnchorMode(true);
    $("#anchor-page").value = nextPageName();
    toast("在画面上拖一个框，框住一块不会变的地方（比如窗口顶部的名字、标题），再点确定", "info");
  } else if (act === "pick-page") {
    $("#pane-step [data-f=page]")?.focus();
  } else if (act === "edit-text") {
    $("#pane-step [data-f=text]")?.select();
  } else if (act === "text-ok") {
    mutate((sc) => { sc.steps[i].typed_with_ime = false; });
  } else if (act === "snap-target") {
    mutate((sc) => {
      const st = sc.steps[i], t = st.target;
      Object.assign(st, { x: Math.round(t.x + t.w / 2), y: Math.round(t.y + t.h / 2) });
    });
  } else if (act.startsWith("declare-var:")) {
    const v = act.slice("declare-var:".length);
    mutate((sc) => { if (!sc.variables.includes(v)) sc.variables.push(v); });
    toast(`「${v}」设为变量了，执行前会让你填`);
  }
}

// 流程设置
$("#pane-flow").addEventListener("change", (e) => {
  const el = e.target;
  const name = el.dataset.s;
  if (!name) return;
  mutate((sc) => {
    if (name === "name") sc.name = el.value.trim();
    if (name === "description") sc.description = el.value.trim();
    if (name === "app") sc.window.app = el.value.trim();
    if (name === "title") sc.window.title = el.value.trim() || null;
    if (name === "variables") {
      sc.variables = el.value.split(/[,，\s]+/).map((x) => x.trim()).filter(Boolean);
      // 删掉的变量，说明也一起删
      sc.variable_notes = Object.fromEntries(Object.entries(sc.variable_notes || {}).filter(([k]) => sc.variables.includes(k)));
    }
    if (name.startsWith("note:")) {
      const notes = { ...(sc.variable_notes || {}) }, key = name.slice(5), text = el.value.trim();
      if (text) notes[key] = text;
      else delete notes[key];
      sc.variable_notes = notes;
    }
  });
});
$("#pane-flow").addEventListener("click", async (e) => {
  const del = e.target.closest("[data-del-anchor]");
  if (del) {
    if (!(await ensureSaved())) return;
    const d = await attempt(() => api("DELETE", `/api/flows/${S.id}/anchors/${del.dataset.delAnchor}/${del.dataset.index}`));
    if (d) applyDetail(d);
  }
});

// 删除流程（在「流程设置」最下面）：点两次确认
$("#pane-flow").addEventListener("click", (e) => {
  const btn = e.target.closest("#btn-delete-flow");
  if (!btn) return;
  confirmClick(btn, "再点一次，确认删除", async () => {
    await attempt(async () => {
      clearTimeout(saveTimer);
      await api("DELETE", `/api/flows/${S.id}/detail`);
      S.id = null;
      S.dirty = false;
      try { localStorage.removeItem("cw.flow"); } catch {}
      await loadList();
      toast("已删除");
    });
  });
});

$("#run-vars").addEventListener("change", (e) => {
  const v = savedVars();
  v[e.target.dataset.var] = e.target.value;
  try { localStorage.setItem(`cw.vars.${S.id}`, JSON.stringify(v)); } catch {}
  reportCurrent();
});

// 画面
$("#frame-seg").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-frame]");
  if (!b || b.disabled) return;
  S.frame = b.dataset.frame;
  showFrame();
});
$("#win-seg").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-win]");
  if (b) setWin(b.dataset.win);
});
$("#btn-capture").addEventListener("click", () => capture(false));
// 截图旁的 ▾：截一张 / 替换录制画面（录错了时用，只在「录制画面」上能点）
$("#btn-capture-menu").addEventListener("click", (e) => {
  e.stopPropagation();
  const menu = $("#capture-menu");
  menu.hidden = !menu.hidden;
  if (menu.hidden) return;
  const can = S.frame === "reference" && !!frameOf("reference");
  $("#cap-replace").disabled = !can;
  $("#cap-replace-title").textContent = can && stepShot()
    ? `替换第 ${actionNo(S.flow.steps, S.selected)} 步的录制画面` : "替换录制画面";
  $("#cap-replace-hint").textContent = can ? "录错时用，可撤销" : "先切到录制画面";
});
$("#cap-now").addEventListener("click", () => {
  $("#capture-menu").hidden = true;
  capture(false);
});
$("#cap-replace").addEventListener("click", () => {
  $("#capture-menu").hidden = true;
  capture(true);
});
document.addEventListener("click", (e) => {
  if (!e.target.closest("#capture-group")) $("#capture-menu").hidden = true;
});

// 截一张窗口现在的样子。replace：用它换掉画布上那张录制画面（录错了的时候），否则只更新「当前画面」并切过去
async function capture(replace) {
  if (!(await ensureSaved())) return;
  const params = new URLSearchParams();
  if (S.win) params.set("win", S.win);
  if (replace) {
    params.set("replace", "true");
    if (stepShot()) params.set("step_id", S.flow.steps[S.selected].id);
  }
  const before = JSON.stringify(S.flow);
  const d = await attempt(() => api("POST", `/api/flows/${S.id}/capture?${params}`));
  if (!d) return;
  if (replace) {  // 换的只是图片路径，撤销就换回原来那张
    S.undo.push(before);
    S.redo = [];
  }
  const keep = S.selected;
  applyDetail(d);
  S.selected = keep < S.flow.steps.length ? keep : -1;
  if (!replace) S.frame = "latest";
  await showFrame();
  render();
  const ids = d.replaced_steps || [];
  toast(!replace ? "已截图，画面切到「当前画面」"
    : ids.length ? `已更新第 ${numRanges(ids.map((id) => actionNo(S.flow.steps, S.flow.steps.findIndex((s) => s.id === id))))} 步的录制画面（Ctrl+Z 换回原来的）`
    : `已更新「${windowLabel(S.win)}」的录制画面（Ctrl+Z 换回原来的）`);
}
$("#btn-anchor-mode").addEventListener("click", () => setAnchorMode(!S.anchorMode || S.regionFor !== "anchor"));
function setAnchorMode(on, purpose = "anchor") {
  S.anchorMode = on;
  S.regionFor = on ? purpose : "anchor";
  stage.setAnchorMode(on);
  stage.tapOk = on && purpose === "signal";  // 点红点：点一下就行，不用拖
  $("#anchor-reset").hidden = !(on && purpose === "signal" && S.flow?.auto?.signal);  // 已经点过：可以重置成不用
  $("#btn-anchor-mode").classList.toggle("on", on && purpose === "anchor");
  $("#anchor-bar").hidden = !on;
  $("#anchor-form").hidden = true;
  $("#anchor-hint").textContent = purpose === "target"
    ? "在画面上框出这一步要点的东西（头像、按钮、文字），执行时会在窗口里找到它再点"
    : purpose === "textRegion" ? "框出要在哪一块里找这段字（比如整个会话列表）：只认这一块，快，也不会被别处同样的字带偏"
    : purpose === "readRegion" ? "框出要盯的那块（比如整个聊天记录区）：执行到这一步就把里面的字读出来，图片记成「[图片]」"
    : purpose === "condRegion" ? "框出要看的那一块：只在这里面找这段字"
    : purpose === "signal" ? "在画面上点一下红点（有新消息时出现的小数字），或者拖出一小块：这块变了才去读。画面上没有红点的话，先点右上角「截图」"
    : "在画面上拖出一块这个页面独有、不会变化的区域（按钮、标题），别选头像和正文";
  $("#page-names").innerHTML = Object.keys(S.detail?.pages || {}).map((n) => `<option value="${escapeHtml(n)}">`).join("");
  if (on && S.frame === "shot") {
    S.frame = frameOf("latest") ? "latest" : "reference";
    showFrame();
  }
}
$("#anchor-reset").addEventListener("click", () => {
  setAnchorMode(false);
  setAuto((a) => Object.assign(a, { signal: null, signal_win: null }));
  toast("触发区域去掉了：跟着名字找那一行", "info");
});
$("#anchor-cancel").addEventListener("click", () => {
  S.anchorFor = null;
  setAnchorMode(false);
});
$("#anchor-page").addEventListener("keydown", (e) => {
  if (e.key === "Enter") $("#anchor-ok").click();
});
$("#anchor-ok").addEventListener("click", async () => {
  const page = $("#anchor-page").value.trim();
  if (!page) return toast("给页面起个名字", true);
  if (!(await ensureSaved())) return;
  const d = await attempt(() => api("POST", `/api/flows/${S.id}/anchors`, { page, ...stage.region, ...frameParams() }));
  if (d) {
    applyDetail(d);
    setAnchorMode(false);
    $("#anchor-page").value = "";
    toast(`已添加锚点：${page}`);
    // 从某一步的「我自己框」来的：这个页面直接给那一步
    const asked = S.flow.steps.findIndex((x) => x.id === S.anchorFor);
    S.anchorFor = null;
    if (asked >= 0 && pageWins(page).has(S.flow.steps[asked].win || null)) {
      const key = S.flow.steps[asked].action === "wait_page" ? "page" : "expected_page";
      if (S.flow.steps[asked][key] !== page) mutate((sc) => (sc.steps[asked][key] = page));
    }
    await autoAssignPage(page);
  }
});

// 「重新框选目标」框好了：直接存成这一步的目标图
async function saveTarget(r) {
  const step = S.flow.steps[S.selected];
  if (!step || (step.action !== "click" && step.action !== "hover")) return setAnchorMode(false);
  if (!(await ensureSaved())) return;
  const d = await attempt(() => api("POST", `/api/flows/${S.id}/targets`,
    { ...frameParams(), step_id: step.id, shot_of: frameParams().step_id, ...r }));
  setAnchorMode(false);
  if (d) {
    const keep = S.selected;
    applyDetail(d);
    S.selected = keep;
    render();
    toast(`第 ${actionNo(S.flow.steps, keep)} 步改成按这块图找`);
  }
}

// 点击 / 悬停的「定位」：按图找 / 按文字找 / 固定坐标，三种都是「目标 + 最多等」这一套：
// 按图找的目标是一块图（重新框选），按文字找的目标是一段字（点它改字、换一段字）。不常用的放进这一步的「更多」
function locateField(s, more) {
  const mode = locateMode(s);
  const has = !!s.target;
  const url = S.detail?.targets?.[s.id];
  const seg = `<div class="seg" data-seg="locate">
      <button type="button" data-v="image" class="${mode === "image" ? "on" : ""}">按图找</button>
      <button type="button" data-v="text" class="${mode === "text" ? "on" : ""}">按文字找</button>
      <button type="button" data-v="fixed" class="${mode === "coord" ? "on" : ""}">固定坐标</button></div>`;
  const help = mode === "image" ? "执行时先在窗口里找这块图，找到了点在它上面；界面变了（列表多了一条）也能点中，找不到就等，超时中止"
    : mode === "text" ? "执行时先认出窗口里的字，找到这段字才点；样子一样、只有字不同（会话列表里的名字、菜单项）也能点对，列表换了顺序也不怕"
    : has ? "按录制时的坐标点，界面一变就可能点错"
    : "录制时这里认不出来（空白、纯色），所以按坐标点；可以改成按文字找，或者自己框一块目标图";
  let html = field("定位", seg, help);
  if (S.pickText === S.selected) {
    html += field("", `<span class="loc-status info">在左边画面上点一段字</span>`);
  } else if (mode === "text") {
    html += textTarget(s, more);
  } else if (mode === "image") {
    html += field("目标", `<span class="target-thumb">${url ? `<img src="${url}" alt="目标图">` : ""}</span>
        <button type="button" class="btn sm" data-reframe>${icon("scan")}重新框选</button>`,
        "按钮样子变了一点时，执行中会自动记住它的新样子；真的找不到了才需要「重新框选」")
      + field("最多等", `${num("target.timeout", s.target.timeout ?? 5, 1)}<span class="muted">秒，找不到就中止</span>`);
  } else if (!has) {
    html += field("", `<button type="button" class="btn sm" data-reframe>${icon("scan")}在画面上框一块目标</button>`);
  }
  return html;
}

// 按文字找的「目标」：紫框里是要找的字（点一下就地改）、换一段字；下面一行说当前画面里找不找得到
function textTarget(s, more) {
  const t = s.text_target;
  const chip = S.editText === S.selected
    ? `<input type="text" class="input text-chip editing" data-f="text_target.text" value="${escapeHtml(t.text)}" aria-label="要找的字">`
    : `<button type="button" class="text-chip" data-edit-text title="点一下改字">${escapeHtml(t.text)}</button>`;
  let status;
  if (S.frame === "shot") status = ["muted", "切到「录制画面」或「当前画面」，看看找不找得到"];
  else if (HAS_VAR.test(t.text)) status = ["muted", "带变量：执行时才知道找哪段字"];
  else if (S.texts?.error) status = ["warn", S.texts.error];
  else if (!S.texts?.data) status = ["muted", "正在认画面上的字…"];
  else {
    const n = S.texts.data.hits.length;
    status = n === 0 ? ["warn", "当前画面里没找到：画面不是这一步的样子，或者字和画面上的不一样"]
      : n === 1 ? ["ok", "当前画面里找得到，只有 1 处"]
      : ["info", `当前画面里有 ${n} 处，执行时点离录制位置最近的那处`];
  }
  more.unshift(
    ["包含就算", toggle("text_target.match", t.match === "contains", "这一行里包含这段字就算对上"),
      "名字太长显示不全（「张三丰的小…」）时勾上；不勾就要整段字一样（不管空格、全角半角、大小写）"],
    ["在哪找", t.region
      ? `<span class="muted">只在框出的那块里找</span><button type="button" class="link" data-clear-region>改成整个窗口</button>`
      : `<button type="button" class="btn sm" data-text-region>${icon("scan")}框一块区域</button>`,
      "只认这一块：更快，也不会被窗口里别处同样的字带偏"]);
  return field("目标", `${chip}<button type="button" class="btn sm" data-pick-text>${icon("pointer")}换一段字</button>`,
      "要找的字可以写 {好友} 这样的变量，每次执行找不同的人；「换一段字」是在左边画面上点一段")
    + field("", `<span class="loc-status ${status[0]}">${escapeHtml(status[1])}</span>`)
    + field("最多等", `${num("text_target.timeout", t.timeout ?? 5, 1)}<span class="muted">秒，找不到就中止</span>`);
}

// 「监控」步骤只有 3 行：盯谁、监控区域、触发方式（新内容在哪不用选：没见过的就是新的）；不常用的（检查间隔、触发区域）收进「更多」，
// 说明放 ⓘ 和新手引导里
// 读到的一条：谁说了什么（名字在上、内容在下）；没有头像的地方（群公告）只有字
function readItem(b) {
  if (!b.who) return `<li class="${b.kind}">${escapeHtml(b.text)}</li>`;
  return `<li class="said"><b class="who">${escapeHtml(b.who)}</b><span class="${b.kind}">${escapeHtml(b.text)}</span></li>`;
}

function readFields(s) {
  const tried = S.readPreview?.id === s.id ? S.readPreview : null;
  const list = tried?.error ? `<span class="loc-status warn">${escapeHtml(tried.error)}</span>`
    : tried?.blocks ? (tried.blocks.length
      ? `<ol class="read-blocks">${tried.blocks.map(readItem).join("")}</ol>`
      : `<span class="loc-status warn">这一块里没认出东西：换一张画面，或者重新框</span>`)
    : tried ? `<span class="loc-status muted">正在读…</span>` : "";
  const a = autoOf(S.flow.auto) || AUTO_DEFAULT;
  const seg = (key, items) => `<div class="seg">${items.map(([v, t, off]) => `<button type="button" data-auto-when="${v}"
      class="${a.when === v ? "on" : ""}" ${off ? `disabled title="${off}"` : ""}>${t}</button>`).join("")}</div>`;
  return field("监控区域", `<span class="state-chip area" title="画面上青色虚线框">${icon("scan")}已设置</span>
        <button type="button" class="btn sm" data-read-region>${icon("scan")}重新框选</button>`,
      "框住会出新内容的地方，比如聊天区、动态列表、评论区")
    + field("触发方式", seg("when", [["signal", "画面变化"], ["every", "定时"],
        ["live", "实时", readOnlyFlow() ? "" : "需要先点开的流程会动鼠标，不能实时"]]),
      "画面变化：监控区域有变化时识别；定时：按间隔识别；实时：每隔几秒识别一次")
    + field("", `<button type="button" class="btn sm" data-read-try>${icon("eye")}测试识别</button>
        ${tried?.blocks ? `<span class="muted">读到 ${tried.blocks.length} ${tried.blocks.some((b) => b.who) ? "条消息" : "段"}</span>` : ""}`)
    + (list ? `<div class="read-preview">${list}</div>` : "");
}

// 「更多」里的：检查间隔（定时 / 实时）或保底检查（画面变化）、触发区域
function readMore() {
  const a = autoOf(S.flow.auto) || AUTO_DEFAULT;
  const minutes = `<input type="number" class="input num" data-auto="every_minutes" min="5" max="1440" value="${a.every_minutes}">`;
  return [
    a.when === "live" ? ["检查间隔", `每 <input type="number" class="input num" data-auto="every_seconds" min="10" max="600" value="${a.every_seconds}"> 秒`]
      : a.when === "every" ? ["检查间隔", `每 ${minutes} 分钟`]
      : ["保底检查", `每 ${minutes} 分钟`, "画面一直没有变化时，也按这个间隔识别一次"],
    ...(a.when === "signal" ? [["触发区域", a.signal
      ? `<span class="state-chip sig" title="画面上橙色虚线框">${icon("pointer")}已设置<button type="button" class="chip-x" data-auto-signal-clear aria-label="不用触发区域了">${icon("x")}</button></span>
         <button type="button" class="btn sm" data-auto-signal>${icon("pointer")}重新选择</button>`
      : `<button type="button" class="btn sm" data-auto-signal>${icon("pointer")}在画面上选择</button>`,
      "可选：新消息提示在固定位置（比如图标上的红点）时设置；不设置就看监控区域"]] : []),
  ];
}

// 试读：用画布上正显示的画面读一遍框出的那块
async function tryRead() {
  const s = S.flow.steps[S.selected];
  S.readPreview = { id: s.id };
  render();
  try {
    const d = await api("POST", `/api/flows/${S.id}/read-preview`, { ...frameParams(), x: s.x, y: s.y, w: s.w, h: s.h });
    if (S.readPreview?.id === s.id) S.readPreview = { id: s.id, blocks: d.blocks };
  } catch (e) {
    if (S.readPreview?.id === s.id) S.readPreview = { id: s.id, error: e.message };
  }
  render();
}

function setReadRegion(r) {
  setAnchorMode(false);
  const i = S.selected;
  if (S.flow?.steps[i]?.action !== "read") return;
  S.readPreview = null;
  mutate((sc) => Object.assign(sc.steps[i], { x: r.x, y: r.y, w: r.w, h: r.h }));
}

// ---------------- 自动运行（「监控」这一步下面的卡片；「运行」里看每次读到了什么） ----------------
// 带「监控」步骤、不会发送的流程可以自己隔一阵去看一次：读到的和上次比，多出来的就是新的。
// 盯几个群：把「点开它」那一步按的字换成变量，每个群各跑各的、各记各读到哪

const TAP_W = 44, TAP_H = 32;  // 在画面上点一下红点：以点的地方为中心框这么大一块
const AUTO_DEFAULT = { on: true, when: "signal", every_minutes: 30, every_seconds: 30, signal: null, signal_win: null, var: null, targets: [] };
const autoOf = (a) => (a ? { ...AUTO_DEFAULT, ...a } : null);
const hasRead = () => !!S.flow?.steps.some((s) => s.action === "read");
const readOnlyFlow = () => !!S.flow?.steps.length && S.flow.steps.every((s) => s.action === "read" || s.action === "wait");
// 后台用的编号前缀：「应用/流程文件名」（监控事件的 key 是它，盯几个群的后面再接「#群名」）
const autoKey = () => {
  const [platform, , ...rest] = (S.id || "").split("/");
  return `${platform}/${rest.join("/").replace(/\.yaml$/, "")}`;
};
const ofThisFlow = (key) => !!S.id && (key === autoKey() || key.startsWith(`${autoKey()}#`));

// 「点开它」那一步：「监控」前面最后一个按文字找的点击 / 悬停（点开哪个群）
function openStep() {
  const r = S.flow.steps.findIndex((s) => s.action === "read");
  for (let i = r - 1; i >= 0; i--) {
    const s = S.flow.steps[i];
    if ((s.action === "click" || s.action === "hover") && locateMode(s) === "text" && s.text_target?.text) return i;
  }
  return -1;
}

// 盯的是谁（只用来给「监控」这一步起名字）：老流程里盯几个的是自动运行里的名字；只盯一个的，是「监控」这一步
// 按名字点开的那个（老流程），或者前面那一步点开的。界面上已经不填「盯谁」了：一个群开一个窗口，框住聊天区就行
function whoList() {
  const a = autoOf(S.flow?.auto);
  if (a?.var) return a.targets;
  const read = S.flow?.steps.find((s) => s.action === "read");
  if (read?.find && !HAS_VAR.test(read.find)) return [read.find];
  const i = S.flow ? openStep() : -1;
  return i >= 0 && !HAS_VAR.test(S.flow.steps[i].text_target.text) ? [S.flow.steps[i].text_target.text] : [];
}

// 「监控」步骤叫什么：盯的那个（几个的写「等 N 个」），没有就写窗口名
function readSummary(s) {
  const names = whoList();
  return names.length ? `监控「${names[0]}」${names.length > 1 ? `等 ${names.length} 个` : ""}` : `监控「${windowLabel(s.win || null)}」这块`;
}

// 「监控」步骤下面的自动运行开关：一行，图标、名字、现在的情况、开关
function autoSection() {
  if (!hasRead()) return "";
  const a = autoOf(S.flow.auto);
  const sends = S.flow.steps.some((s) => s.sends);
  const last = S.auto?.summary?.last;
  const status = sends ? "会发送东西的流程不能自动运行"
    : a?.on ? `开着${last ? ` · ${atText(last.at)} 看过` : " · 还没看过"}` : a ? "暂停中" : "关着：只在你点「执行」时跑";
  return `<div class="auto-bar ${a?.on ? "on" : ""}">
      <span class="auto-ico">${icon("auto")}</span>
      <span class="auto-title"><b>自动运行</b><small>${status}</small></span>
      <label class="switch" title="${a?.on ? "关掉 = 暂停" : "打开：自己隔一阵去看一次"}"><input type="checkbox" data-auto="on" ${a?.on ? "checked" : ""} ${sends ? "disabled" : ""} aria-label="自动运行"><span></span></label>
    </div>`;
}

function setAuto(fn) {
  mutate((sc) => {
    const a = autoOf(sc.auto) || { ...AUTO_DEFAULT };
    fn(a);
    sc.auto = a;
  });
}

function setSignal(r) {
  setAnchorMode(false);
  const box = r.tap ? { x: Math.max(0, round1(r.x - TAP_W / 2)), y: Math.max(0, round1(r.y - TAP_H / 2)), w: TAP_W, h: TAP_H }
    : { x: r.x, y: r.y, w: r.w, h: r.h };
  const win = frameWin();
  setAuto((a) => Object.assign(a, { signal: box, signal_win: win && win !== "main" ? win : null }));
  toast("好了：这一块变了才去读", "info");
}

$("#pane-step").addEventListener("change", (e) => {
  const el = e.target.closest("[data-auto]");
  if (!el) return;
  const k = el.dataset.auto;
  if (k === "on") {
    if (!S.flow.auto) {
      mutate((sc) => { sc.auto = { ...AUTO_DEFAULT }; });
      toast("自动运行打开了：第一次只记下现在的内容，以后多出来的才算新的", "info");
    } else setAuto((a) => { a.on = el.checked; });
  } else {
    const [lo, hi] = k === "every_minutes" ? [5, 1440] : [10, 600];
    const v = Math.min(hi, Math.max(lo, Math.round(+el.value || lo)));
    setAuto((a) => { a[k] = v; });
  }
});
$("#pane-step").addEventListener("click", (e) => {
  const when = e.target.closest("[data-auto-when]");
  if (when && !when.disabled) return setAuto((a) => { a.when = when.dataset.autoWhen; });
  if (e.target.closest("[data-auto-signal]")) {
    setAnchorMode(true, "signal");
    syncStage();
    return;
  }
  if (e.target.closest("[data-auto-signal-clear]")) return setAuto((a) => Object.assign(a, { signal: null, signal_win: null }));
});

// ---- 「运行」里：每次读到了什么 ----

const atText = (at) => {
  const today = new Date().toLocaleDateString("sv-SE");
  return at.slice(0, 10) === today ? at.slice(11, 16) : `${at.slice(5, 10)} ${at.slice(11, 16)}`;
};

async function loadAuto() {
  if (!S.id || !S.flow?.auto || !hasRead() || S.id.startsWith("_draft/")) {
    S.auto = null;
    return renderAuto();
  }
  const id = S.id;
  const d = await api("GET", `/api/monitors/flow/${id}`).catch(() => null);
  if (S.id !== id) return;
  S.auto = d;
  renderAuto();
}

function renderAuto() {
  const box = $("#auto-box");
  const a = autoOf(S.flow?.auto), d = S.auto;
  box.hidden = !a || !d;
  $("#run-hint").hidden = !box.hidden;  // 「先空跑再执行」是给会发送的流程说的；自动运行的只读不发
  if (box.hidden) return;
  const st = Object.values(d.states || {})[0];
  const status = st?.wait ? `等你停手再读（还要 ${st.wait} 秒）` : st ? "正在读…"
    : !a.on ? "自动运行暂停中" : d.paused_all ? "自动运行已全部暂停（点顶部「在盯」继续）"
    : `自动运行中${d.summary?.last ? ` · ${atText(d.summary.last.at)} 读过` : ""}`;
  const many = a.var && a.targets.length > 1;
  const show = many && a.targets.includes(S.autoShow) ? S.autoShow : null;
  const counts = Object.fromEntries(a.targets.map((t) => [t, d.runs.filter((r) => r.target === t && r.ok).reduce((n, r) => n + r.new.length, 0)]));
  const runs = d.runs.filter((r) => !show || r.target === show).slice(0, 30);
  const row = (r) => {
    const right = !r.ok ? `<span class="bad-text">没读成：${escapeHtml(human(r.reason) || r.reason)}</span>`
      : r.first ? `<span class="muted">第一次：记下现在的</span>`
      : r.new.length ? `<span class="ok-text">新 ${r.new.length} 条</span>` : `<span class="muted">没有新的</span>`;
    const why = r.ok && r.new.length && !r.first ? (r.gap ? "和上次一条都对不上（可能一屏放不下了），这次看到的都算新的"
      : `这 ${r.new.length} 条上次没见过`) : "";
    return `<li class="auto-run ${r.new.length && r.ok && !r.first ? "fresh" : ""}" ${r.screenshot ? `data-shot="${escapeHtml(r.screenshot)}" title="点一下，中间画面换成这次的截图"` : ""}>
      <span class="auto-run-head"><b>${atText(r.at)}</b>${many && r.target ? `<span class="badge watch">${escapeHtml(r.target)}</span>` : ""}<span class="grow"></span>${right}</span>
      ${r.ok && !r.first && r.new.length ? `<span class="auto-new">${r.new.map((p) => `<span>${p.who ? `<b class="who">${escapeHtml(p.who)}</b>：` : ""}${escapeHtml(p.text)}</span>`).join("")}</span>` : ""}
      ${why ? `<small class="muted">${why}</small>` : ""}</li>`;
  };
  box.innerHTML = `
    <div class="auto-status"><span class="dot ${st ? "busy" : a.on && !d.paused_all ? "on" : ""}"></span><span class="grow">${status}</span>
      ${st ? `<button type="button" class="btn sm" data-auto-act="cancel">${icon("x")}取消这次</button>`
        : `<button type="button" class="btn sm" data-auto-act="read">${icon("eye")}现在读一次</button>`}</div>
    ${many ? `<div class="seg auto-filter">${[null, ...a.targets].map((t) => `<button type="button" data-auto-show="${escapeHtml(t ?? "")}" class="${show === t ? "on" : ""}">${
      t ? `${escapeHtml(t)}${counts[t] ? ` <span class="ok-text">${counts[t]}</span>` : ""}` : "全部"}</button>`).join("")}</div>` : ""}
    ${runs.length ? `<ol class="auto-runs">${runs.map(row).join("")}</ol>`
      : `<p class="muted small">还没读过。${a.on ? "到时间会自己去读，" : ""}也可以点「现在读一次」。</p>`}`;
  hydrateIcons(box);
}

$("#auto-box").addEventListener("click", async (e) => {
  const act = e.target.closest("[data-auto-act]")?.dataset.autoAct;
  if (act === "read") {
    if (!(await ensureSaved())) return;
    const r = await attempt(() => api("POST", `/api/monitors/flow/${S.id}/read`, {}));
    if (r) toast(r.queued > 1 ? `马上去读这 ${r.queued} 个，等你停手几秒就开始` : "马上去读，等你停手几秒就开始", "info");
    return;
  }
  if (act === "cancel") {
    await attempt(() => api("POST", `/api/monitors/flow/${S.id}/cancel`, {}));
    return loadAuto();
  }
  const f = e.target.closest("[data-auto-show]");
  if (f) {
    S.autoShow = f.dataset.autoShow || null;
    return renderAuto();
  }
  const li = e.target.closest("li[data-shot]");
  if (li) {
    S.shot = { url: li.dataset.shot, win: S.flow.steps.find((s) => s.action === "read")?.win || null };
    S.win = S.shot.win;
    S.frame = "shot";
    showFrame();
  }
});

function nextPageName() {
  const used = new Set(Object.keys(S.detail?.pages || {}));
  let n = 1;
  while (used.has(`页面${n}`)) n++;
  return `页面${n}`;
}

// 页面的锚点截自哪些窗口（null = 主窗口）：页面只能用在同一个窗口的步骤上
function pageWins(page) {
  return new Set((S.detail?.pages?.[page] || []).map((a) => a.win || null));
}

// 页面锚点所在的窗口；这个页面还没有锚点就用 fallback
function pageWindow(page, fallback = null) {
  const wins = [...pageWins(page)];
  return wins.length ? wins[0] : fallback;
}

// 同一窗口里的输入 / 发送步骤还没指定页面的，自动填上 page 并保存。别的窗口的步骤不填：
// 主窗口的锚点拿去核对聊天窗口，永远对不上
async function autoAssignPage(page) {
  const wins = pageWins(page);
  const idx = S.flow.steps
    .map((s, i) => (NEEDS_PAGE(s) && !s.expected_page && wins.has(s.win || null) ? i : -1))
    .filter((i) => i >= 0);
  if (!idx.length) return;
  mutate((sc) => idx.forEach((i) => (sc.steps[i].expected_page = page)));
  if (await ensureSaved()) toast(`已把「${page}」设为第 ${idx.map((i) => actionNo(S.flow.steps, i)).join("、")} 步的所在页面`);
}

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
    <button type="button" class="win-item ${NF.picked === i ? "on" : ""}" data-win="${i}" role="option" aria-selected="${NF.picked === i}">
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
$("#opt-mode").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-v]");
  if (!b || (b.dataset.v === "append") === recordAppend) return;
  setAppendMode(b.dataset.v === "append");
  Settings.update({ record_append: recordAppend });
});
document.addEventListener("click", (e) => {
  if (!e.target.closest("#record-group")) $("#record-menu").hidden = true;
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

$("#btn-record").addEventListener("click", () =>
  S.recording ? stopRecording() : S.flow ? startRecording() : quickStart());

// 执行
$("#btn-dry").addEventListener("click", () => run(true));
$("#btn-run").addEventListener("click", (e) => confirmClick(e.currentTarget, "确认执行（会真的发送）", () => run(false)));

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

$("#btn-panic").addEventListener("click", async () => {
  const r = await attempt(() => api("POST", "/api/panic"));
  if (r) toast(r.cancelled_queued ? `已急停，另外取消了 ${r.cancelled_queued} 个排队中的任务` : "已急停", "info");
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
    const html = items.map((el) => el.outerHTML.replace("data-add=", `${attr}=`));
    if (!items.length) return "";  // 「换成」时这一组没有可选的
    const on = g.name === open;
    const color = GROUP_COLOR[g.name];
    const mini = on ? "" : `<span class="fold-mini" ${color ? `style="color:var(--${color})"` : ""}>${items.map((el) => el.querySelector("svg").outerHTML).join("")}</span>`;
    return `<button type="button" class="fold-head ${on ? "open" : ""}" data-group="${g.name}" aria-expanded="${on}"><b>${g.name}</b><span class="fold-tail">${mini}${icon("chevron")}</span></button>`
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
    `<button type="button" class="ctx-item ${cls}" role="menuitem" ${attr}>${icon(ico)}<span>${text}</span><i>${tail}</i></button>`;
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

// 快捷键
document.addEventListener("keydown", (e) => {
  if (Tour.els) return;
  if (e.key === "Escape" && !($("#step-menu").hidden && $("#step-submenu").hidden)) {
    closeStepMenus();
    return;
  }
  // 「＋」「录制 ▾」「截图 ▾」下拉开着：Esc 先关它（和右键菜单、流程选择器一样），不去动选中的步骤
  const drops = ["#add-menu", "#record-menu", "#capture-menu"].filter((m) => !$(m).hidden);
  if (e.key === "Escape" && drops.length) {
    drops.forEach((m) => { $(m).hidden = true; });
    $("#btn-add").setAttribute("aria-expanded", false);
    return;
  }
  const typing = e.target.matches("input, textarea, select");
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === "s") {
    e.preventDefault();
    if (S.flow) ensureSaved().then((ok) => ok && toast("已保存"));
    return;
  }
  if (mod && e.key === "Enter") {
    // 执行会真的发送：和点按钮一样，第一下只是准备（按钮变红写着「确认执行」），4 秒内再按一下才执行。没有全局快捷键
    e.preventDefault();
    const b = $("#btn-run");
    if (!b.disabled) b.click();
    return;
  }
  if (typing || $("#new-dialog").open) return;
  if (mod && e.key.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? redo() : undo(); }
  else if (mod && e.key.toLowerCase() === "y") { e.preventDefault(); redo(); }
  else if (mod && e.key.toLowerCase() === "d" && S.selected >= 0) { e.preventDefault(); duplicateStep(S.selected); }
  else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); deleteSteps(); }
  else if (e.key === "ArrowDown" && S.flow) { e.preventDefault(); select(Math.min(S.selected + 1, S.flow.steps.length - 1)); }
  else if (e.key === "ArrowUp" && S.flow) { e.preventDefault(); select(Math.max(S.selected - 1, 0)); }
  else if (e.key === "Escape") { if (S.anchorMode) setAnchorMode(false); else if (!cancelPickText()) select(-1); }
});

window.addEventListener("beforeunload", (e) => {
  if (S.dirty) e.preventDefault();
});
// 关掉页面时撤回「有没保存的修改」，不然空跑快捷键会一直交给这个已经不在的页面
window.addEventListener("pagehide", () => {
  if (!S.dirty) return;
  const body = new Blob([JSON.stringify(currentBody(false))], { type: "application/json" });
  navigator.sendBeacon("/api/current", body);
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

$("#btn-cancel-run").addEventListener("click", async () => {
  const r = await attempt(() => api("POST", "/api/panic"));
  if (r) toast("已取消", "info");
  syncStatus();
});

// 实时事件
connectEvents((ev) => {
  if (ev.type === "record") {
    S.recSteps = ev.steps;
    renderSteps();
    syncStage();
  } else if (ev.type === "record_state") {
    const started = ev.recording && !S.recording;
    S.recording = ev.recording;
    S.stopping = !!ev.stopping;  // 按了快捷键停止：在保存录到的步骤
    if (started) {
      S.recSteps = [];
      if (ev.flow_id === S.id) toast(recStartHint(), "info");
    }
    render();
  } else if (ev.type === "record_done") {
    handleRecordDone(ev);
  } else if (ev.type === "toast") {
    toast(ev.text, ev.kind || !!ev.error);
  } else if (ev.type === "hotkeys") {
    applyHotkeys(ev.items);
  } else if (ev.type === "settings") {
    Settings.applyRemote(ev);
  } else if (ev.type === "monitor_run" && ofThisFlow(ev.key)) {
    loadAuto();
  } else if (ev.type === "monitor_state" && ofThisFlow(ev.key) && S.auto) {
    const t = ev.key.split("#")[1] || "";
    if (ev.state) S.auto.states = { ...S.auto.states, [t]: ev.state };
    else delete S.auto.states?.[t];
    renderAuto();
  } else if (ev.type === "run_wait" && ev.flow_id === S.id) {
    if (S.running === "waiting") onRunWait(ev);
  } else if (ev.type === "dry_run_request" && ev.page === PAGE_ID && ev.flow_id === S.id) {
    run(true); // 按了空跑快捷键、这里有没保存的修改：和点「空跑」一样，先写回再跑
  } else if (ev.type === "run_state" && ev.flow_id === S.id) {
    if (ev.state === "queued") {
      S.running = "waiting";
      S.idleSec = ev.idle_sec ?? 2;
      stopCountdown();
      S.runMarks = {};
      S.runBad = null;
      S.tab = "run";
      $("#run-log").innerHTML = "";
      watchRun();
    } else if (ev.state === "running") {
      S.running = "running";
    } else {
      S.running = false;
      const { text, kind } = runOutcome(ev, S.runBad);
      // 提示只说一句发生了什么；怎么修、截图在审计页（「看详情」直接打开这次运行）。
      // 急停：按下急停时已经提示过「已急停」，这里不再弹一条
      if (ev.status !== "cancelled") toast(text, kind);
      const bad = S.runBad;
      const more = bad ? `<a class="link" href="/audit?day=${bad.at.slice(0, 10)}&run=${encodeURIComponent(bad.run_id)}">看详情 ›</a>` : "";
      $("#run-log").insertAdjacentHTML("beforeend",
        `<li class="summary-row"><span class="st ${{ error: "failed", info: "stop" }[kind] || "ok"}">${escapeHtml(text)}</span>${more}</li>`);
      pickUpLearnedLooks();
    }
    render();
  } else if (ev.type === "run_entry" && ev.flow_id === S.id) {
    const en = ev.entry;
    // 你动了鼠标或键盘被打断：记成「中止」，但流程没毛病，和急停一样显示成灰色的「已停下」
    const st = userStop(en) ? "stop" : en.status;
    S.runMarks[en.step_id] = st;
    if (en.status === "failed" || en.status === "aborted") S.runBad = en;
    $("#run-log .summary-row.muted")?.remove();
    const ico = { ok: "check", skipped: "skip", aborted: "x", failed: "x", cancelled: "stop", stop: "stop" }[st] || "info";
    $("#run-log").insertAdjacentHTML("beforeend",
      `<li ${en.screenshot_url ? `data-url="${en.screenshot_url}"` : ""} data-step="${escapeHtml(en.step_id)}" title="${en.screenshot_url ? "点击查看截图" : ""}">
        <span class="st ${st}">${icon(ico)}</span>
        <span class="st ${st}">${st === "stop" ? "已停下" : STATUS_TEXT[st] || st}</span>
        <span class="detail" title="${escapeHtml(cleanDetail(en.detail))}">${escapeHtml(stepLabel(en.step_id, en.action))}${en.detail && st !== "cancelled" ? " · " + escapeHtml(human(en.detail)) : ""}</span>
        <span class="muted">${en.page_score != null ? `页面 ${en.page_score.toFixed(2)}` : ""}</span>
      </li>`);
    renderSteps();
  }
}, onReconnect);

// 页面旧了也不自动刷新的时候：有没保存的修改、能撤销的历史，或正在录制 / 执行 / 框选
Build.canReload = () => !S.dirty && !S.undo.length && !S.redo.length && !S.recording && !S.running && !S.anchorMode;
Build.beforeReload = () => ensureSaved();

// 执行时可能自动记住了按钮的新样子（写进了流程文件的 target.alt）：页面上的流程跟着更新，
// 不然下次自动保存会用页面上的旧内容把它盖掉。有没保存的修改就只把 alt 合进来，修改照样留着
async function pickUpLearnedLooks() {
  const id = S.id;
  const d = await api("GET", `/api/flows/${id}/detail`).catch(() => null);
  if (!d || id !== S.id) return;
  const fresh = new Map(d.flow.steps.map((s) => [s.id, s.target]));
  const changed = S.flow.steps.filter((s) => {
    const t = fresh.get(s.id);
    return s.target && t && t.image === s.target.image && t.alt !== s.target.alt;
  });
  if (!changed.length) return;
  if (!S.dirty) {
    const keep = S.selected;
    applyDetail(d);
    S.selected = keep < S.flow.steps.length ? keep : -1;
    render();
  } else {
    changed.forEach((s) => (s.target.alt = fresh.get(s.id).alt));
    scheduleSave();
  }
}

// 连上（包括 studio 重启后自动重连）：断线期间的事件都丢了，跟服务端对一次，屏幕上的流程以文件为准
async function onReconnect() {
  await syncStatus();
  if (!S.id || S.dirty || S.recording) return;  // 有没保存的修改就不覆盖
  const d = await api("GET", `/api/flows/${S.id}/detail`).catch(() => null);
  if (d && !S.dirty) applyDetail(d);
}

// 快捷键在设置里改了（这个页面或别的页面）：按钮、状态栏、引导里的提示跟着换
function applyHotkeys(items) {
  const by = Object.fromEntries(items.map((it) => [it.name, it.combo]));
  S.recHotkey = by.record ?? S.recHotkey;
  S.dryHotkey = by.dry_run ?? S.dryHotkey;
  S.hotkey = by.panic ?? S.hotkey;
  render();
}
document.addEventListener("hotkeys", (e) => applyHotkeys(e.detail.items));

// 「录制延迟」「重新录制时」：▾ 菜单里和设置里是同一个设置，改了记进配置
document.addEventListener("settings", (e) => {
  $("#opt-delays").checked = e.detail.record_delays;
  setAppendMode(e.detail.record_append);
});
$("#opt-delays").addEventListener("change", (e) => Settings.update({ record_delays: e.target.checked }));

// ---------------- 新手引导 ----------------

function startTour() {
  const rec = recKbd();
  Tour.start([
    { el: "#flow-picker", title: "现在在哪个应用、哪个流程",
      body: "「QQ › 群聊天」：这是 QQ 应用里的「群聊天」这个流程。左边的「‹」回到 QQ 的首页，那里能看到它的所有流程；点这一栏可以直接切到别的流程、新建流程。改动会自动保存，不用点保存；Ctrl/⌘+Z 撤销。" },
    { el: "#run-bar", title: "录制 → 空跑 → 执行",
      body: `点「录制」或在任何窗口里按 ${rec}，到目标窗口里像平时一样操作，再按一下就停止。录完点「空跑」（或在任何窗口里按 <kbd>${escapeHtml(prettyKey(S.dryHotkey) || "Alt+T")}</kbd>）完整走一遍但不发送；确认没问题再点「执行」，要点两次确认。执行会真的发送，所以没有全局快捷键。` },
    { el: "#steps-card", title: "步骤列表",
      body: "点一行编辑，拖动排序，勾选后批量删除。右键一步（或点它右边的 ⋯）可以在前后添加一步、换成别的类型、复制、删除；顶部的「＋」加在最后。黄色 ⚠ 表示这一步还缺东西：点开这一步，右边会说明原因，大多一点按钮就能修好。" },
    { el: "#stage-card .card-head", title: "画面上方这一排",
      body: "「录制画面」是录制时的样子，「当前画面」是窗口现在的样子，执行后点运行记录还会多出「运行截图」。"
        + "流程用到好几个窗口时，旁边可以切换显示哪个窗口。右边「截图」截一张窗口现在的样子；「框锚点」在画面上拖一块不会变的区域，"
        + "程序靠它认出页面。录制画面截错了，点「截图」旁边的 ▾。" },
    { el: "#canvas-area", title: "画面：每一步录制时的样子",
      body: "选中哪一步，就显示那一步动作之前的画面，编号标记是点击位置，可以直接拖。蓝色虚线框是页面锚点，程序靠它认出「现在在哪个页面」；橙色框是按图找的目标图，紫色框是按文字找的字，界面变了也能找到它再点。",
      before: () => setTab("step") },
    { el: "#panel", title: "参数、流程设置、运行日志",
      body: "输入和发送步骤执行前会核对「所在页面」，对不上就停下，宁可不发也不发错。说明藏在 ⓘ 里，不常用的选项在「更多」里。空跑 / 执行的进度和每一步截图在「运行」里。",
      before: () => { if (S.flow?.steps.length && S.selected < 0) select(0); setTab("step"); } },
    { el: "#nav-audit", title: "事后回看",
      body: "每一步都留了截图和记录；审计页按每次运行分组，失败和可疑的排在前面，按 1 / 2 标记就行。" },
    { el: "#btn-settings", title: "设置都在齿轮里",
      body: `深色 / 浅色外观、快捷键、录制与执行的细节都在这里。录制开关现在是 ${rec}，想换就在「快捷键」里直接按下新的组合键；跟其他软件或系统冲突会当场提示。` },
    { el: "#btn-panic", title: "随时可以停",
      body: `点「急停」或在任何窗口里按 <kbd>${escapeHtml(prettyKey(S.hotkey) || "急停热键")}</kbd> 立刻中止。执行时你一动鼠标或键盘，它也会自己停下来。` },
  ], "cw.tour.editor", () => setTab(S.selected >= 0 ? "step" : S.tab));
}

// 引导、空状态里显示的录制快捷键
function recKbd() {
  return `<kbd>${escapeHtml(prettyKey(S.recHotkey) || "Alt+R")}</kbd>`;
}
$("#btn-tour").addEventListener("click", () => (S.flow?.steps[S.selected]?.action === "read" ? startMonitorTour() : startTour()));

// 「监控」这一步的新手引导：第一次选中它时自动开始。每张只有标题、一句话、一张小图
function startMonitorTour() {
  Tour.start([
    { el: "#pane-step [data-read-region]", title: "监控区域", body: "在画面上框住会出新内容的地方", pic: Pics.area() },
    { el: '#pane-step [data-auto-when="signal"]', title: "触发方式", body: "选「画面变化」就行", pic: Pics.when() },
  ], "cw.tour.monitor");
}

(async () => {
  const st = await attempt(() => api("GET", "/api/status"));
  if (st) {
    S.hotkey = st.panic_hotkey;
    S.recHotkey = st.record_hotkey;
    S.dryHotkey = st.dry_run_hotkey;
    S.recording = !!st.recording;
    S.stopping = !!st.stopping;
    // 配置的快捷键被别的软件占了、自动换成了备选：告诉用户
    (st.hotkey_notes || []).forEach((n) => toast(n, "info"));
  }
  // 审计页「去修改」带过来的：直接打开那个流程、选中出问题的那一步
  const q = new URLSearchParams(location.search);
  const linked = fromLegacy(q.get("flow") || q.get("macro"));
  if (!linked && !q.has("new")) return location.replace("/persona?home=1");
  await attempt(() => loadList(linked));
  if (q.get("step") && S.flow) {
    const i = S.flow.steps.findIndex((s) => s.id === q.get("step"));
    if (i >= 0) select(i);
  }
  if (q.has("new")) {
    S.newApp = q.get("app");  // 在某个应用里「录一个新流程」：建在这个应用下
    quickStart();
  } else if (q.get("dry") && S.flow) {
    run(true);  // 应用首页卡片上的「空跑」
  }
  if (!Tour.seen("cw.tour.editor")) startTour();
})();
