// 流程编辑页：右边「步骤」标签页：这一步的参数怎么画、改了怎么提交
"use strict";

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

// 输入、按键打进哪里（画布上也标在那里）
function focusNote(s, i) {
  if (s.action !== "type" && s.action !== "key") return "";
  const k = focusClick(S.flow.steps, i);
  const what = s.action === "type" ? "打进" : "发到";
  return `<p class="focus-note">${icon("pointer")}${k >= 0
    ? `${what}第 ${actionNo(S.flow.steps, k)} 步点中的地方（画面上圈出来了）`
    : `${what}当前有焦点的地方：前面没有点击`}</p>`;
}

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
