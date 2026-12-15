// 助手窗共用的底子：页面开关（场景页、帮手录像、全屏窗口）、小工具、状态 S

// 直播场景（/scene）：专用虚拟屏上的只读页面，录像和推流抓它。永远是全屏直播的样子，跟着你页面上的聊天开合和输入框
export const SCENE = location.pathname === "/scene";
// 帮手自己的直播场景（/scene?worker=编号，录像用）：只跟这一个帮手，永远是全屏、聊天收着、输入栏空着
export const WORKER = SCENE ? new URLSearchParams(location.search).get("worker") || "" : "";
export const ONLY = WORKER ? `?worker=${encodeURIComponent(WORKER)}` : "";
export const HIT_ROWS = 3;  // 找到的片段超过这么多处：卡片里排成一格一格的拼图

export const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstChild; };
export const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// 助手就是用户的角色：名字、形象、境界都跟角色卡走；还没有角色时是普通的「助手」
export const me = () => {
  const p = Growth.load();
  // 跳过了新手测试：还是那个机器人，和测试页左边摆的一样
  if (!p) return { name: "助手", portrait: "🤖", realm: Growth.realm(0).label, level: 0, move: 0 };
  const r = Growth.realm(p.xp);
  return { name: p.name, portrait: p.portrait, realm: r.label, level: r.i, move: Growth.moveOf(p) };
};
export const face = (m) => (m.portrait?.startsWith("data:") ? `<img src="${esc(m.portrait)}" alt="">` : esc(m.portrait || "🤖"));
export const fabFace = (m) => `<span class="assist-me-sm"><span class="assist-face">${face(m)}</span></span>`;
export const active = (d) => d?.status === "running" || d?.status === "waiting";  // waiting：它问了问题，在等你回答
// 真在干活：已经做了一步、或者开了虚拟屏。只是在想怎么回你一句话时不算（不亮小点、不写「上班中」、不摆任务卡片）
export const doing = (d) => d?.status === "running" && (d.steps?.length > 0 || !!d.live || !!d.task);

export const S = { full: false, chat: false, ratio: 16 / 9, open: false, liveOpen: false, run: null, moved: null, ripples: [], image: null, cursor: null, label: null, queue: [], runs: {}, workers: [] };
export const afterSync = [];  // sync 之后还要做的（场景页：报告现在的样子）
// macOS 的全屏是一个盖满屏幕的窗口（?cover=1）：系统全屏是单独的桌面空间，那时后台开的程序读不到窗口
export const COVER = new URLSearchParams(location.search).has("cover");
