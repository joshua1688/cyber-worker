// 发到平台的那条：助手填好了等你点「发布」，或者你直接让发、已经发出去的。右上角的状态跟着审核里那一条变。
import { start } from "./composer.js";
import { el, esc } from "./core.js";
import { viewImages } from "./viewer.js";

const LONG = 2.2;  // 高是宽的这么多倍以上：缩完看不清，只露开头一段，标「长图」

export const STATE = { waiting: ["等你点发布", "w"], pending: ["没发，在审核里", ""], approved: ["排着队", ""], sending: ["正在发…", ""],
  sent: ["✓ 已发布", "ok"], failed: ["没发成", "bad"], rejected: ["不发了", ""] };

function setState(n, state) {
  const [text, cls] = STATE[state] || ["", ""], tag = n.querySelector("h6 small");
  tag.textContent = text;
  tag.className = cls;
}

const wordsHtml = (c) => `${c.title ? `<strong>${esc(c.title)}</strong>` : ""}${c.text ? `<p>${esc(c.text)}</p>` : ""}
    ${c.tags?.length ? `<em>${esc(c.tags.map((t) => `#${t}`).join(" "))}</em>` : ""}
    ${c.audience && c.audience !== "公开" ? `<div class="who">${icon("eye")}${esc(c.audience)}</div>` : ""}`;

const picUrl = (id, n = 0) => `/api/share/card/${id}/pic?n=${n}`;

// 要发的图整张显示，点一下看大图（几张能左右翻）；视频是封面，不点
function picHtml(c) {
  if (!c.media?.length) return "";
  const img = `<img src="${picUrl(c.id)}" alt="">`;
  return c.media[0].kind === "image" ? `<button type="button" class="pic" data-ui="view" aria-label="看大图">${img}</button>` : `<span class="pic">${img}</span>`;
}

function bindPic(n, c) {
  const box = n.querySelector(".pic"), img = box?.firstChild;
  if (!box) return;
  img.addEventListener("load", () => box.classList.toggle("long", img.naturalHeight > img.naturalWidth * LONG));
  img.addEventListener("error", () => box.remove());
  if (box.tagName !== "BUTTON") return;
  const pics = c.media.flatMap((m, k) => m.kind === "image" ? [{ url: picUrl(c.id, k) }] : []);
  box.addEventListener("click", () => viewImages({ title: "配的图", pics }, "one", 0));
}

export function publishCard(c, { asking = false } = {}) {
  const n = el(`<div class="assist-publish" data-item="${c.id}"></div>`);
  n.innerHTML = `<h6><img src="/api/brand-icon/${encodeURIComponent(c.platform)}" alt=""><b>${esc(c.platform)}</b><small></small></h6>
    ${picHtml(c)}
    <div class="words">${wordsHtml(c)}</div>
    ${asking ? `<div class="acts"><button type="button" class="btn" data-ui="pick" data-say="先不发">先不发</button><button type="button" class="btn primary" data-ui="pick" data-say="发布">发布</button></div>` : ""}`;
  bindPic(n, c);
  n.addEventListener("click", (e) => {
    const b = e.target.closest("[data-say]");
    if (!b) return;
    settle(n);
    start(b.dataset.say);
  });
  setState(n, asking ? "waiting" : "sending");
  refresh(n, asking);
  return n;
}

// 图标、短名字、现在的状态
async function refresh(n, asking = !!n.querySelector(".acts")) {
  let got;
  try { got = await api("GET", `/api/share/card/${n.dataset.item}`); } catch { return; }
  n.querySelector("h6 img").src = `/api/brand-icon/${encodeURIComponent(got.icon)}`;
  n.querySelector("h6 b").textContent = got.short;
  n.querySelector(".words").innerHTML = wordsHtml(got);  // 改过的：两边一样
  if (!asking || got.status !== "sending") setState(n, got.status);
}

// 答过了：按钮收起来，内容留着看
export function settle(n) {
  n.querySelector(".acts")?.remove();
  delete n.dataset.q;
  setState(n, "sending");
  refresh(n, false);
}

export function publishChanged(id) {
  document.querySelectorAll(`.assist-publish[data-item="${Number(id)}"]`).forEach((n) => refresh(n));
}
