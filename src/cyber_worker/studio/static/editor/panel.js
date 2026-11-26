// 流程编辑页：列表和参数面板的操作、画面、截图、目标框选、定位方式
"use strict";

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
  if (clickedOutside(e, "#capture-group")) $("#capture-menu").hidden = true;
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

