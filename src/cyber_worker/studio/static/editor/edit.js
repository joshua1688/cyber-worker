// 工作流编辑页：改步骤：加、换、删、挪、复制、选中，撤销重做
"use strict";

// ---------------- 编辑 ----------------

function mutate(fn) {
  if (!S.workflow) return;
  S.undo.push(JSON.stringify(S.workflow));
  if (S.undo.length > 200) S.undo.shift();
  S.redo = [];
  fn(S.workflow);
  S.dirty = true;
  render();
  scheduleSave();
}

function undo() {
  if (!S.undo.length) return;
  S.redo.push(JSON.stringify(S.workflow));
  S.workflow = JSON.parse(S.undo.pop());
  afterHistory();
}

// 改完的提示，旁边带「撤销」。后来又改过别的就不从这里撤：撤的会是最新那一下，不是提示里说的
function undoableToast(msg) {
  const mark = S.undo.at(-1);
  toast(msg, false, { label: "撤销", run: () => (S.undo.at(-1) === mark ? undo() : toast("后来又改过别的了：点步骤上面的 ↶ 一步步往回撤", "info")) });
}

function redo() {
  if (!S.redo.length) return;
  S.undo.push(JSON.stringify(S.workflow));
  S.workflow = JSON.parse(S.redo.pop());
  afterHistory();
}

function afterHistory() {
  S.dirty = true;
  S.checked.clear();
  if (S.selected >= S.workflow.steps.length) S.selected = S.workflow.steps.length - 1;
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
function addStep(kind, at = S.workflow?.steps.length ?? 0, place = {}) {
  if (!S.workflow) return toast("先新建或选择一个工作流", true);
  const shot = S.frame === "reference" && stepShot() ? S.workflow.steps[S.selected].shot : undefined;
  const base = stepBase(kind, at, S.win || null);
  const ctrl = kind in CTRL;
  if (shot && kind !== "wait" && kind !== "wait_page" && !ctrl) base.shot = shot;
  // 新步骤前后各看一眼：挨着的不是延迟就垫 1 秒（在前面添加时，后面紧挨着的就是原来那一步）。控制步骤不用垫
  const steps = S.workflow.steps;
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
  const s = S.workflow.steps[i];
  if (isBox(s) && s.open !== false) return addStep(kind, i + 1, { inside: s.id });
  addStep(kind, blockEnd(S.workflow.steps, i) + 1, s.inside ? { inside: s.inside, ...(s.other ? { other: true } : {}) } : {});
}
function addBefore(kind, i) {
  const s = S.workflow.steps[i];
  addStep(kind, i, s.inside ? { inside: s.inside, ...(s.other ? { other: true } : {}) } : {});
}

// 某种步骤的默认值：位置在窗口 win 的中心；「等待页面」的窗口取它要等的页面所在的窗口，延迟不带窗口
function stepBase(kind, at, win) {
  if (kind in CTRL) return JSON.parse(JSON.stringify(CTRL_BASE[kind]));
  const { width, height } = (win && S.workflow.windows?.[win]) || S.workflow.window;
  const base = {
    wait: { action: "wait", seconds: 1 },
    key: { action: "key", combo: "enter" },
    click: { action: "click", x: Math.round(width / 2), y: Math.round(height / 2) },
    scroll: { action: "scroll", dy: 3, x: Math.round(width / 2), y: Math.round(height / 2) },
    hover: { action: "hover", x: Math.round(width / 2), y: Math.round(height / 2), seconds: 1, delay_after: 0 },
    drag: { action: "drag", x: Math.round(width / 2 - 80), y: Math.round(height / 2),
      x2: Math.round(width / 2 + 80), y2: Math.round(height / 2), duration: 0.5 },
    type: { action: "type", text: "", expected_page: lastPage(S.workflow.steps, at - 1) },
    wait_page: { action: "wait_page", page: lastPage(S.workflow.steps, at - 1) || Object.keys(S.detail?.pages || {})[0] || "",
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
  const old = S.workflow.steps[i];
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
  undoableToast(`${actionNo(S.workflow.steps, i) ? `第 ${actionNo(S.workflow.steps, i)} 步` : "这一行"}换成了「${TYPE[kind].name}」`);
}

function deleteSteps() {
  const idx = S.checked.size ? [...S.checked] : S.selected >= 0 ? [S.selected] : [];
  if (!idx.length) return;
  const drop = new Set(idx);
  for (const i of idx) for (let k = i; k <= blockEnd(S.workflow.steps, i); k++) drop.add(k);  // 判断、重复连同里面的步骤
  // 延迟不算步（和「4 步 · 6.3 秒」一样）：勾上的延迟跟着删，提示里只数步骤；只删了延迟才说延迟
  const steps = [...drop].filter((i) => S.workflow.steps[i].action !== "wait").length;
  mutate((sc) => (sc.steps = sc.steps.filter((_, i) => !drop.has(i))));
  S.checked.clear();
  S.selected = -1;
  render();
  undoableToast(steps ? `删除了 ${steps} 步` : `删除了 ${idx.length} 个延迟`);
}

function moveStep(from, to) {
  const all = S.workflow.steps;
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
  const step = S.workflow?.steps[i];
  if (step) for (const p of parentsOf(S.workflow.steps, step)) p.open = true;  // 收起的重复里的步骤：选中时展开给人看
  // 画面跟着切到这一步所在的窗口；等待页面切到那个页面锚点所在的窗口；延迟不操作窗口，不切
  if (step?.action === "wait_page") setWin(pageWindow(step.page, step.win), false);
  else if (step && step.action !== "wait" && !isCtrl(step)) setWin(step.win, false);
  // 画面类型（录制画面 / 当前画面）保持用户选的：在「当前画面」上逐步对照现在的窗口时不会被切走
  if (S.frame !== "shot") showFrame();
  render();
  $(`#step-list li[data-i="${i}"]`)?.scrollIntoView({ block: "nearest" });
}
Commands.on("editor.undo", () => { undo(); return ""; });
Commands.on("editor.redo", () => { redo(); return ""; });
function duplicateStep(i) {
  const end = blockEnd(S.workflow.steps, i);
  const copies = JSON.parse(JSON.stringify(S.workflow.steps.slice(i, end + 1)));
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
