// 评论、发帖、朋友圈的样子：审核页和聊天卡片共用（设计图 https://claude.ai/artifact/UGKas6wSPAvYnHNsHRP15B：L1 + C1 + P1）。
// 评论：被评论的那条照朋友圈里的样子摆出来（C1）；朋友圈 / 帖子：照发出去的样子摆，字、标题、话题、图和视频都能直接改（P1）。
// 数据 p：{id, occasion, platform, text, title, tags, media: [{kind}], post: {who, text, time, pics: 张数}}
const OCC = { comment: ["评论", "c"], moments: ["朋友圈", "m"], post: ["发帖", "p"] };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ACCEPT = "image/*,video/*";

export const written = (occasion) => !!OCC[occasion];
export const occName = (occasion) => OCC[occasion]?.[0] || "";
export const chip = (occasion) => (OCC[occasion] ? `<span class="pv-occ ${OCC[occasion][1]}">${OCC[occasion][0]}</span>` : "");
export const fileUrl = (id, of, n) => `/api/review/${id}/file?of=${of}&n=${n}`;

// 评论的那条：头像、名字、字、配图、多久前
export function postHtml(id, post) {
  const pics = Array.from({ length: post.pics || 0 }, (_, i) => `<img src="${fileUrl(id, "post", i)}" alt="">`).join("");
  return `<div class="pv-post"><span class="pv-av">${esc((post.who || "对")[0])}</span><b class="pv-nm">${esc(post.who || "对方")}</b>
    ${post.text ? `<div class="pv-tx">${esc(post.text)}</div>` : ""}${pics ? `<div class="pv-thumbs">${pics}</div>` : ""}
    ${post.time ? `<div class="pv-tx pv-tm">${esc(post.time)}</div>` : ""}</div>`;
}

const tile = (id, m, n, locked, numbered) => {
  const pic = m.kind === "video"
    ? `<img src="${fileUrl(id, "cover", n)}" alt="" draggable="false" data-video="${fileUrl(id, "media", n)}"><span class="pv-play">${icon("play")}</span>`
    : `<img src="${fileUrl(id, "media", n)}" alt="" draggable="false">`;
  return `<div class="pv-ph${m.kind === "video" ? " vid" : ""}" data-ui="open" data-tip="${m.kind === "video" ? "点一下播放" : "点一下看大图"}">${pic}${numbered ? `<span class="pv-no">${n + 1}</span>` : ""}${locked ? ""
    : `<button type="button" class="pv-del" data-command="review.edit" data-args='{"id":${id},"drop":${n}}' data-tip="去掉">${icon("x")}</button>`}</div>`;
};

// 我要发的：照发出去的样子，一张卡片；locked = 已经处理过了，只看
export function mineHtml(p, { locked = false, me = "我" } = {}) {  // 评论也用它（只有字，没有图）
  const media = p.media || [];
  const one = media.length === 1 && media[0].kind === "video";  // 只有一段视频：像朋友圈那样放大一点
  const ro = locked ? "readonly" : "";
  return `<div class="pv-mine${locked ? " locked" : ""}" data-post="${p.id}"><span class="pv-av me">${esc(me[0])}</span><b class="pv-nm">${esc(me)}</b>
    ${p.occasion === "post" ? `<input class="pv-title" data-field="title" data-ui="input" value="${esc(p.title || "")}" placeholder="标题" ${ro}>` : ""}
    <textarea class="pv-text" data-field="text" data-ui="input" rows="${Math.min(8, Math.max(1, (p.text || "").split("\n").length))}" placeholder="${media.length ? "不配字" : "写点什么"}" ${ro}>${esc(p.text || "")}</textarea>
    ${p.occasion === "post" ? `<input class="pv-tags" data-field="tags" data-ui="input" value="${esc((p.tags || []).map((t) => `#${t}`).join(" "))}" placeholder="#话题" ${ro}>` : ""}
    ${media.length || (!locked && p.occasion !== "comment") ? `<div class="pv-grid${one ? " one" : ""}">${media.map((m, n) => tile(p.id, m, n, locked, media.length > 1)).join("")}${locked || media.length >= 9 ? ""
      : `<button type="button" class="pv-add" data-ui="open" data-add-media data-tip="加图片或视频">${icon("plus")}</button><input type="file" accept="${ACCEPT}" multiple hidden>`}</div>` : ""}
    ${p.platform ? `<div class="pv-foot">${icon("send")}发到 ${esc(p.platform)}${p.audience ? ` · ${esc(p.audience)}` : ""}${p.state ? ` · ${esc(p.state)}` : ""}</div>` : ""}</div>`;
}

// 视频的小图用它的封面；没有封面的（你自己加上来的）换成视频自己的画面；视频也读不到就写明，
// 不留空的播放器：安卓会给它画一个很大的播放图标
document.addEventListener("error", (e) => {
  const img = e.target;
  if (!img.dataset?.video) return;
  const v = Object.assign(document.createElement("video"), { src: `${img.dataset.video}#t=0.1`, muted: true, preload: "metadata" });
  v.addEventListener("error", () => {
    v.parentElement?.querySelector(".pv-play")?.remove();
    v.replaceWith(Object.assign(document.createElement("span"), { className: "pv-gone", textContent: "视频打不开" }));
  });
  img.replaceWith(v);
}, true);

const tagsOf = (s) => s.split(/[\s#＃,，]+/).map((t) => t.trim()).filter(Boolean);

// 卡片上改的字、标题、话题：离开输入框就存（点发的时候用它）；＋ 传图和视频；✕ 去掉以后 refresh 重画
export function bindMine(root, refresh) {
  root.addEventListener("change", async (e) => {
    const f = e.target.closest("[data-field]");
    const box = e.target.closest("[data-post]");
    if (f && box) {
      const field = f.dataset.field;
      const value = field === "tags" ? tagsOf(f.value) : f.value;
      try { await api("POST", `/api/review/${box.dataset.post}/edit`, { [field]: value }); } catch (err) { toast(err.message, true); }
      return;
    }
    if (e.target.matches(".pv-grid input[type=file]") && box) {
      let got = null;
      for (const file of e.target.files) {
        try {
          const res = await fetch(`/api/review/${box.dataset.post}/media`, { method: "POST", body: file,
            headers: { "Content-Type": "application/octet-stream", "X-Name": encodeURIComponent(file.name) } });
          const body = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(body.detail || "没传上去");
          got = body;
        } catch (err) { toast(err.message, true); }
      }
      refresh?.(got?.meta?.media);
    }
  });
  root.addEventListener("click", (e) => {
    const add = e.target.closest("[data-add-media]");
    if (add) add.parentElement.querySelector("input[type=file]")?.click();
  });
  root.addEventListener("cw:command", (e) => { if (e.detail.id === "review.edit") refresh?.(e.detail.data?.media); });
  root.addEventListener("pointerdown", (e) => dragTile(e, refresh));
}

const DRAG_FROM = 5;  // 按下后挪这么多像素才算开始拖（只是点一下不算）

// 播放器（和视频页同一个）：这一页还没有就现取
const loadPlayer = async () => {
  await loadScript("/static/video-controls.js");
  await loadScript("/static/watch-tracker.js");
  await loadScript("/static/video-player.js");
  return VideoPlayer;
};

// 点一张看：图片用图片查看器（这一条的图都能左右翻），视频用播放器，都在原地放，关掉还在这一条
async function showMedia(id, n, tiles) {
  const got = (await Commands.call("review.media_where", { id, n })).data || {};
  if (got.kind === "image") {
    const pics = [], at = { i: 0 };
    tiles.forEach((t, k) => {
      if (t.classList.contains("vid")) return;
      if (k === n) at.i = pics.length;
      pics.push({ url: fileUrl(id, "media", k) });
    });
    const { viewImages } = await import("/static/assistant/viewer.js");
    viewImages({ title: "配的图", pics }, "one", at.i);
    return;
  }
  const it = { id: got.id || `review/${id}/${n}`, title: got.title || "配的视频", plain: true, loose: !got.tab,
    dl: got.tab !== "rec", cut: got.tab === "cut", src: fileUrl(id, "media", n) };
  (await loadPlayer()).open(it);
}

// 按住一张拖到别处调顺序（设计图第 2 轮 B）：拿起的那张浮起来跟着手，原位置留虚线空位，放下的地方一道绿线，
// 序号跟着变；放下才存（review.edit move，和跟助手说「把第三张放第一」是同一条命令）
function dragTile(e, refresh) {
  const ph = e.target.closest(".pv-mine .pv-ph");
  if (!ph || e.button !== 0 || e.target.closest(".pv-del")) return;
  const grid = ph.parentElement, tiles = [...grid.querySelectorAll(".pv-ph")];
  e.preventDefault();
  const id = Number(ph.closest("[data-post]").dataset.post), locked = ph.closest(".pv-mine.locked");
  const from = tiles.indexOf(ph), x0 = e.clientX, y0 = e.clientY, r0 = ph.getBoundingClientRect();
  let lift = null, to = from;
  const number = () => {
    const order = tiles.map((_, i) => i);
    order.splice(to, 0, order.splice(from, 1)[0]);
    order.forEach((was, at) => { const no = tiles[was].querySelector(".pv-no"); if (no) no.textContent = at + 1; });
    const no = lift?.querySelector(".pv-no");
    if (no) no.textContent = to + 1;
  };
  const move = (ev) => {
    if (!lift) {
      if (locked || tiles.length < 2) return;
      if (Math.hypot(ev.clientX - x0, ev.clientY - y0) < DRAG_FROM) return;
      lift = ph.cloneNode(true);
      lift.querySelector(".pv-del")?.remove();
      lift.classList.add("pv-lift");
      Object.assign(lift.style, { width: `${r0.width}px`, height: `${r0.height}px` });
      document.body.append(lift);
      ph.classList.add("pv-slot");
    }
    lift.style.left = `${r0.left + ev.clientX - x0}px`;
    lift.style.top = `${r0.top + ev.clientY - y0}px`;
    let near = Infinity;
    tiles.forEach((t, i) => {
      const b = t.getBoundingClientRect(), d = Math.hypot(ev.clientX - b.left - b.width / 2, ev.clientY - b.top - b.height / 2);
      if (d < near) { near = d; to = i; }
    });
    grid.querySelector(".pv-bar")?.remove();
    if (to !== from) tiles[to].insertAdjacentHTML("beforeend", `<span class="pv-bar ${to > from ? "after" : "before"}"></span>`);
    number();
  };
  const up = async () => {
    removeEventListener("pointermove", move);
    removeEventListener("pointerup", up);
    removeEventListener("pointercancel", up);
    if (!lift) {  // 没拖：点了一下就看
      showMedia(id, from, tiles).catch((err) => toast(err.message, true));
      return;
    }
    lift.remove();
    ph.classList.remove("pv-slot");
    grid.querySelector(".pv-bar")?.remove();
    if (to === from) return;
    try {
      const got = await Commands.call("review.edit", { id, move: { from, to } });
      refresh?.(got?.data?.media);
    } catch (err) {
      to = from;
      number();
      toast(err.message, true);
    }
  };
  addEventListener("pointermove", move);
  addEventListener("pointerup", up);
  addEventListener("pointercancel", up);
}
