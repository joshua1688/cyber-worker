// 工作流编辑页：问题检查（和服务端规则一致）和问题上的一键修
"use strict";

// ---------------- 问题检查（与服务端 problems() 规则一致） ----------------

// 每条问题：text 是什么问题，hint 为什么、怎么办（大白话），fixes 是一点就修的按钮 [文字, 动作]
const PAGE_WHY = "打字、发送之前，程序要先在窗口里认出一块不会变的区域（叫「锚点」，比如聊天窗口顶部的名字），"
  + "确认窗口里是对的画面，免得把字打到别的聊天里。";
const PAGE_FIXES = [["自动选一个", "auto-page"], ["我自己框", "frame-anchor"]];

function localProblems() {
  const out = {};
  if (!S.workflow) return out;
  const pages = new Set(Object.keys(S.detail?.pages || {}));
  const seen = new Set();
  for (const s of S.workflow.steps) {
    const add = (text, hint = "", fixes = []) => (out[s.id] ||= []).push({ text, hint, fixes });
    if (isCtrl(s)) ctrlProblems(s, S.workflow.steps, S.workflow.steps.indexOf(s)).forEach((p) => add(...p));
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
        if (!S.workflow.variables.includes(v)) {
          add(`{${v}} 还不是变量`, `现在会原样打出「{${v}}」这几个字。设为变量后，每次执行前填上这次要打的内容。`,
            [["设为变量", `declare-var:${v}`]]);
        }
      }
    }
  }
  return out;
}

function problemHtml(p) {
  return `<div class="problem">${icon("alert")}<div>
    <b>${escapeHtml(p.text)}</b>
    ${p.hint ? `<p>${escapeHtml(p.hint)}</p>` : ""}
    ${p.fixes.length ? `<div class="fixes">${p.fixes.map(([label, act], j) =>
      `<button type="button" class="btn sm ${j ? "" : "primary"}" data-ui="input" data-fix="${escapeHtml(act)}">${escapeHtml(label)}</button>`).join("")}</div>` : ""}
  </div></div>`;
}

// 问题上的修复按钮
async function fixProblem(act, btn) {
  const i = S.selected;
  const s = S.workflow?.steps[i];
  if (!s) return;
  if (act === "auto-page") {
    if (!(await ensureSaved())) return;
    btn.disabled = true;
    btn.textContent = "正在选…";
    const d = await attempt(() => api("POST", `/api/workflows/${S.id}/auto-page`, { step_id: s.id }));
    if (!d) return render();
    S.undo.push(JSON.stringify(S.workflow));
    S.redo = [];
    applyDetail(d);
    S.selected = i;
    S.frame = "reference";  // 看录制画面：新框的锚点就在上面
    await showFrame();
    render();
    const nos = d.auto_page.steps.map((id) => actionNo(S.workflow.steps, S.workflow.steps.findIndex((x) => x.id === id)));
    toast(`${d.auto_page.reused ? "沿用" : "自动选好了"}页面「${d.auto_page.page}」，第 ${nos.join("、")} 步执行前会先核对它（画面上的框就是锚点）`);
  } else if (act === "frame-anchor") {
    setWin(s.win, false);
    await showFrame();
    S.anchorFor = s.id;
    setAnchorMode(true);
    $("#anchor-page").value = nextPageName();
    toast("在画面上拖一个框，框住一块不会变的地方（比如窗口顶部的名字、标题），再点确定", "info");
  } else if (act === "pick-page") {
    focusPickBox("page");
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
