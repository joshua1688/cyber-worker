// 审计页：工作流跑一次和助手做一件事显示成一个样，这里只放工作流多出来的几句话：
// 没做成的原因说人话、怎么修（能修的直达「去修改」）、程序拿不准的那一步为什么要看一眼。
"use strict";

const WorkflowRun = (() => {
  const entry = (t) => ({ step_id: t.workflow.step, status: "failed", detail: t.workflow.detail });

  function why(t) {
    if (!t.workflow.detail) return "";
    const e = entry(t);
    return `${stepNo(e) ? `第 ${stepNo(e)} 步：` : ""}${human(t.reason) || "没说原因"}`;
  }

  // 怎么修：{ text, edit }；edit 是「去修改」的地址，不用改工作流、工作流已经删了的没有
  function fix(t) {
    const got = advise(entry(t));
    const edit = got?.edit === false || !t.workflow.id ? "" : editUrl(t, t.workflow.step);
    if (!t.workflow.id) return { text: "这个工作流已经删了，或者还没保存，没法从这里去改。", edit };
    return { text: got?.text || "点「去修改」看看这一步；还是不行，点「让助手看看原因」。", edit };
  }
  const editUrl = (t, step) => `/?workflow=${encodeURIComponent(t.workflow.id)}${/^s\d+$/.test(step) ? `&step=${encodeURIComponent(step)}` : ""}`;

  // 做成了、但程序拿不准的那一步（规则同 automation/audit/reviewer.py）
  function doubt(s) {
    let m;
    if ((m = /按文字找到「(.*)」，.*（置信度 ([\d.]+)(?:，窗口里有 (\d+) 处)?/.exec(s.detail))) {
      if (+m[3] > 1) return `窗口里有 ${m[3]} 处「${m[1]}」，点的是离录制时最近的那处。看一眼有没有点对；`
        + "经常有同名的，就在「更多」里用「在哪找」框出只有它的那一块。";
      return `认出了「${m[1]}」，但字不太清楚。看一眼有没有点对；经常认错的话，改成按图找。`;
    }
    if (/页面锚点挪了位置/.test(s.detail)) return "窗口里的界面挪了位置，程序找到以后照常做了。看一眼有没有做对地方。";
    if (/按图找到目标/.test(s.detail)) return "找到了，但和录制时的样子差得有点多，下次可能就找不到了。重新框选一下更稳。";
    return "当时的画面和录制时不太像，看一眼有没有做对地方。";
  }

  return { why, fix, editUrl, doubt };
})();
