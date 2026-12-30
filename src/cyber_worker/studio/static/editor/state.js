// 工作流编辑页：页面状态 S、步骤类型表、变量写法
"use strict";

const S = {
  list: [],
  id: null,
  detail: null, // 服务端返回的完整信息（锚点、画面、问题）
  workflow: null, // 正在编辑的工作流（本地副本）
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
  dryHotkey: "", // 空跑当前工作流的全局快捷键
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
