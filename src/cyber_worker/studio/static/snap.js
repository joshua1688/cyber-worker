// 推送机器人的卡片截图：拿卡片 → 用助手窗口同一个 showCard 画 → 图都加载完 → 报位置（后台网页外壳截这一块）
import { postCard, settingsCard } from "./assistant/cards.js";
import { momentsCard, showCard } from "./assistant/show.js";

// 挑视频：和聊天里的挑选卡片一样，只是不带勾选框和底下的按钮（聊天软件里回序号挑）
function pickSnap(c) {
  const n = document.createElement("div");
  n.className = "assist-result pk-card";
  n.innerHTML = PickList.html(c, new Set(), true);
  n.querySelectorAll(".pk-box").forEach((b) => b.remove());
  return n;
}

// 卡片种类 → 助手窗口里画它的那个函数（和聊天里一模一样）
const DRAW = { show: showCard, settings: settingsCard, post: postCard, moments: momentsCard, pick: pickSnap };

const box = document.querySelector(".snap-body");
const report = (row) => window.webkit?.messageHandlers?.cw?.postMessage(row);
const loaded = (img) => img.complete ? Promise.resolve() : new Promise((r) => { img.onload = img.onerror = r; });

async function draw() {
  const id = location.hash.slice(1);
  const card = await fetch(`/api/snap/${encodeURIComponent(id)}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (!card) return report({ error: "no card" });
  if (card.kind === "post") card.locked = true;  // 帖子按发出去的样子画：不带加图、删图
  const n = (DRAW[card.kind] || showCard)(card);
  box.append(n);
  n.querySelectorAll("img").forEach((i) => { i.loading = "eager"; });
  await Promise.all([...n.querySelectorAll("img")].map(loaded));
  await document.fonts.ready;
  await new Promise((r) => setTimeout(r, 120));  // 排版落定（后台网页的窗口看不见，requestAnimationFrame 不走）
  const r = box.getBoundingClientRect();
  document.body.dataset.ready = "1";
  report({ snap: { x: r.left, y: r.top, w: r.width, h: Math.ceil(r.height) } });
}
draw();
