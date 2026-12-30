// 工作流编辑页：步骤写成人话：摘要、标签、运行结果那一句
"use strict";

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
  if (!key) return S.workflow?.window.title || S.workflow?.window.app || "主窗口";
  const w = S.workflow?.windows?.[key];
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
