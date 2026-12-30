// 工作流编辑页：左边的步骤列表：画出来、选中 / 勾选、拖着排序
"use strict";

function renderSteps() {
  const list = $("#step-list");
  const empty = $("#steps-empty");
  const steps = S.workflow?.steps || [];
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
    // 「如果 / 重复」和里面的步骤合成一块底色；块的头一行和最后一行圆角
    const box = !rec && !d && inner > 0 && s.open !== false;
    const last = !rec && d && !(steps[i + 1] && parentsOf(steps, steps[i + 1]).length);
    // 结束：列表里只写「结束」+ 正常 / 出问题，原因点开看（在面板里）
    const end = s.action === "end";
    const text = end ? "结束" : summary(s);
    return `${elseRow}<li class="step ${i === S.selected ? "selected" : ""} ${rec ? "recording" : ""} ${n ? "" : "idle"} ${d ? `in d${Math.min(d, 2)}` : ""} ${isCtrl(s) ? "ctl" : ""} ${box ? "box" : ""} ${last ? "box-last" : ""}" ${d ? `style="--d:${d}"` : ""} data-i="${i}" draggable="${!rec}">
      ${rec ? `<span style="width:15px"></span>` : `<input type="checkbox" class="check" data-ui="pick" data-check="${i}" ${S.checked.has(i) ? "checked" : ""} aria-label="${n ? `勾选第 ${n} 步` : "勾选这个延迟"}">`}
      <span class="num">${n ?? ""}</span>
      <span class="type-ico sm ${s.action}" title="${t.name}">${icon(t.icon)}</span>
      <span class="body">
        <span class="summary" title="${escapeHtml(summary(s))}">${escapeHtml(text)}</span>
        ${s.note ? `<span class="sub">${escapeHtml(s.note)}</span>` : s.action === "repeat" && s.open === false ? `<span class="sub">里面 ${inner} 步</span>` : ""}
        ${tags(s)}
      </span>
      ${end ? `<span class="end-tag ${s.bad === false ? "ok" : "bad"}">${s.bad === false ? "正常" : "出问题"}</span>` : ""}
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
    empty.innerHTML = S.workflow ? `
      <div class="empty-ico">${icon("workflow", "lg")}</div>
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
  const steps = S.workflow?.steps || [];
  const t = steps.reduce((sum, s) => sum + (s.action === "wait" ? s.seconds : s.delay_after ?? 0.5), 0);
  const n = steps.filter((s) => s.action !== "wait").length;  // 延迟不算步，时长照算
  // 有判断、重复：要多久事先不知道，不写时长
  $("#total").textContent = steps.some(isCtrl) ? `${n} 步` : `${n} 步 · ${t.toFixed(1)} 秒`;
  $("#total").title = `${n} 个动作（延迟不算步），预计用时 ${t.toFixed(1)} 秒（含延迟和每步操作后的等待）`;
}

$("#select-all").addEventListener("change", (e) => {
  S.checked = e.target.checked ? new Set(S.workflow.steps.map((_, i) => i)) : new Set();
  render();
});

$("#steps-empty").addEventListener("click", (e) => {
  if (e.target.closest("[data-command]")) return;  // 录制 / 新建 / 引导走命令
  const act = e.target.closest("[data-empty]")?.dataset.empty;
  if (act === "add") openEndMenu(e.target.closest("[data-empty]"));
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
