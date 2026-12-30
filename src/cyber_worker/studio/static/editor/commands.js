// 工作流编辑页：助手用话改工作流的命令（按步骤编号或第几步找到那一步，做法和页面上点的是同一个函数）
"use strict";

function stepAt(step) {
  if (!S.workflow) throw new Error("编辑器里还没打开工作流");
  const key = String(step ?? "").trim(), steps = S.workflow.steps;
  const i = /^\d+$/.test(key) ? steps.findIndex((_, k) => actionNo(steps, k) === Number(key)) : steps.findIndex((s) => s.id === key);
  if (i < 0) throw new Error(`没有第 ${key} 步`);
  return i;
}
const editable = () => { if (S.recording) throw new Error("正在录制，先停止录制再改"); };
Commands.on("editor.add_step", ({ kind, after }) => {
  if (!S.workflow) throw new Error("编辑器里还没打开工作流");
  editable();
  setAddMenu(false);
  if (after) addAfter(kind, stepAt(after)); else addStep(kind);
  return "";
});
Commands.on("editor.delete_steps", ({ steps } = {}) => {
  editable();
  if (steps?.length) S.checked = new Set(steps.map(stepAt));
  deleteSteps();
  return "";
});
Commands.on("editor.select", ({ step }) => { select(stepAt(step)); return ""; });
Commands.on("editor.duplicate", ({ step }) => { editable(); duplicateStep(stepAt(step)); return ""; });
Commands.on("editor.move", ({ step, to }) => { editable(); moveStep(stepAt(step), stepAt(to)); return ""; });
Commands.on("editor.change", ({ step, kind }) => { editable(); changeStep(stepAt(step), kind); return ""; });
Commands.on("editor.tab", ({ tab }) => { if (tab === "step" && S.selected < 0 && S.workflow?.steps.length) select(0); setTab(tab); return ""; });
Commands.on("editor.frame", async ({ frame }) => {
  if (!S.workflow) throw new Error("编辑器里还没打开工作流");
  if (!frameOf(frame)) throw new Error(frame === "latest" ? "还没截过当前画面：先截一张" : "还没有录制画面");
  S.frame = frame;
  await showFrame();
  return "";
});
Commands.on("editor.auto_page", async ({ step }) => {
  editable();
  const i = stepAt(step), pageOf = () => S.workflow.steps[i]?.expected_page || S.workflow.steps[i]?.page;
  select(i);
  await fixProblem("auto-page", document.createElement("span"));
  if (!pageOf()) throw new Error("没自动选出来：在画面上框一块不会变的地方（editor.anchor）");
  return "";
});
// 后台已经按工作流格式核对过值；step 空 = 工作流设置
Commands.on("editor.set", async ({ step, fields }) => {
  editable();
  const i = step ? stepAt(step) : -1;
  mutate((sc) => {
    for (const [k, v] of Object.entries(fields)) {
      const box = step ? sc.steps[i] : k === "app" || k === "title" ? sc.window : sc;
      if (v === null && step) delete box[k]; else box[k] = v;
    }
    if (fields.text !== undefined && step) sc.steps[i].typed_with_ime = false;  // 字是你说的，不是按键认出来的
  });
  if (step) select(i);
  if (!(await ensureSaved())) throw new Error("没存上，这个值工作流里用不了");
  return "";
});
// 后台改了开着的这个工作流（监控的开关、间隔）：重新读，免得自动保存又写回旧的
connectEvents(async (ev) => {
  if (ev.type !== "workflow_changed" || ev.workflow_id !== S.id || S.dirty) return;
  const d = await api("GET", `/api/workflows/${S.id}/detail`).catch(() => null);
  if (d && S.id === ev.workflow_id && !S.dirty) { applyDetail(d); loadAuto(); }
});
