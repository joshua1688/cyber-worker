// 手机上看图：一张铺满屏宽，左右滑翻页，双指 / 双击放大，点一下收起按钮，往下拖或按返回键关掉；
// 右上角四个小方块看全部（三列），⋯ 在按钮下面弹出操作。电脑上的看图器是 ../viewer.js，从它那里转过来
import { imageUrl } from "../blocks.js";
import { el, esc, S } from "../core.js";
import { clockOf, shotSaid } from "../video-cards.js";
import { copyImage, copyWords, playAt } from "../viewer.js";
import { dim } from "./look.js";
import { saveButton, saveFile } from "./save.js";
import { pushLayer, shell } from "./shell.js";
import { GAP, gestures } from "./zoom-pan.js";

const GRID = `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="6.5" height="6.5" rx="1.5"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.5"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.5"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.5"/></svg>`;

// App 只存它认得的地址；没有 savesFrom 的旧版 App 认这几处
const OLD_APP_SAVES = ["/api/videos/file/", "/api/edits/file/", "/api/images/file/", "/api/videos/brief/"];
const appSaves = (url) => shell.savesFrom ? shell.savesFrom(url) : OLD_APP_SAVES.some((p) => url.startsWith(p));

/** 存成什么名字：同一张每次都一样，不同的图不撞名（手机里按名字认存没存过）。 */
function fileOf(c, r, i, shot) {
  if (r.saveAs) return { url: r.saveAs.url, name: `${c.title} ${r.saveAs.id}.${r.saveAs.ext}`, picture: true };
  const url = imageUrl(r), path = r.image || "", ext = /\.(\w{3,4})$/.exec(path)?.[1] || "jpg";
  const id = shot ? "" : ` ${(path.split("/").pop() || "").replace(/\.\w+$/, "").slice(0, 8)}`;
  return { url, name: `${c.title || "图片"} ${shot ? `分镜${r.n}` : i + 1}${id}.${ext}`, picture: true };
}

// 不打开看图页，直接把这几张存到手机
export const savePics = (c) => c.pics.forEach((r, i) => saveFile(fileOf(c, r, i, false)));

export function phoneViewer(c, mode, start) {
  const shot = !c.pics;  // 视频的分镜；不然是卡片里、你发来的图
  const pics = shot ? (c.shots || []).filter((r) => r.image && !r.repeat).map((r) => ({ ...r, store: "videos" })) : c.pics;
  if (!pics.length) return;
  let i = Math.max(0, Math.min(start || 0, pics.length - 1));
  let fromGrid = false, dropMenu = null;
  const page = el(`<div class="pv" role="dialog" aria-modal="true" aria-label="看图：${esc(c.title || "")}">
    <div class="pv-stage"><div class="pv-track"></div></div>
    <div class="pv-all" hidden></div>
    <header><button type="button" data-ui="close" data-x aria-label="关闭">${icon("x")}</button><b aria-live="polite"></b>
      <span><button type="button" data-ui="view" data-all aria-label="全部">${GRID}</button><button type="button" data-ui="toggle" data-more aria-label="更多">${icon("more")}</button></span></header>
    <footer></footer></div>`);
  const $ = (s) => page.querySelector(s);
  const stage = $(".pv-stage"), track = $(".pv-track"), grid = $(".pv-all"), foot = $("footer");
  const stacked = shot && pics.some((r) => r.quotes?.length);  // 口播的分镜：图上叠着台词，按图自己的比例放，不裁掉字
  grid.classList.toggle("whole", stacked);
  if (stacked) grid.addEventListener("load", (e) => {
    const { naturalWidth: w, naturalHeight: h } = e.target;
    if (w && h && !grid.style.getPropertyValue("--ar")) grid.style.setProperty("--ar", `${w} / ${h}`);
  }, true);
  const slides = new Map();  // 序号 → {node, img, nw, nh}，只留前后各一张
  const slideAt = (k) => {
    if (k < 0 || k >= pics.length) return null;
    if (slides.has(k)) return slides.get(k);
    const r = pics[k], node = el(`<div class="pv-slide"><img src="${esc(imageUrl(r))}" alt="${esc(r.caption || "")}" draggable="false"></div>`);
    const one = { node, img: node.firstChild, nw: 0, nh: 0 };
    const ready = () => {
      one.nw = one.img.naturalWidth; one.nh = one.img.naturalHeight;
      if (one.nw && r.outline) framed(one, r.outline);
      if (slides.get(k) === one && Math.abs(k - i) <= 1) touch.reset();
    };
    slides.set(k, one);
    one.img.addEventListener("load", ready, { once: true });
    one.img.addEventListener("error", () => node.classList.add("bad"), { once: true });
    return one;
  };
  // 看是在哪截的（outline）：整张画面上框出那一块，框跟着图一起放大。卡片里的图自己也带 box，那是它在原图里的位置，不画
  const framed = (one, b) => {
    const n = el(`<span class="pv-framed"><i style="left:${b[0] * 100}%;top:${b[1] * 100}%;width:${b[2] * 100}%;height:${b[3] * 100}%"></i></span>`);
    one.img.replaceWith(n);  // 先占住原来的位置再把图放进去
    n.prepend(one.img);
    one.img = n;
  };
  const words = (r) => {
    const title = c.title ? `<small>${esc(c.title)}${r.store === "videos" && r.start != null ? ` · ${clockOf(r.start || 0)}` : ""}</small>` : "";
    const said = r.store === "videos" ? (r.text || r.turns?.length ? shotSaid(r) : "")
      : `${r.caption ? `<p>${esc(r.caption)}</p>` : ""}${r.about ? `<p>${esc(r.about)}</p>` : ""}`;
    return said + title;
  };
  const draw = () => {
    for (const [k, one] of slides) if (Math.abs(k - i) > 1) { one.node.remove(); slides.delete(k); }
    for (const d of [-1, 0, 1]) {
      const one = slideAt(i + d);
      if (!one) continue;
      one.node.style.left = `calc(${d * 100}% + ${d * GAP}px)`;
      if (!one.node.isConnected) track.append(one.node);
    }
    moveTrack(0, 0);
    touch.reset();
    const all = mode === "grid";
    page.classList.toggle("all", all);
    grid.hidden = !all;
    $("header b").textContent = all ? `${pics.length} 张图` : pics.length > 1 ? `${i + 1} / ${pics.length}` : "";
    $("[data-all]").hidden = all || pics.length < 2;
    $("[data-more]").hidden = all;
    foot.innerHTML = all ? "" : words(pics[i]);
    foot.hidden = !foot.innerHTML;
  };
  const moveTrack = (x, ms) => {
    track.style.transition = ms ? `transform ${ms}ms cubic-bezier(.2, .8, .2, 1)` : "none";
    track.style.transform = x ? `translateX(${x}px)` : "none";
  };
  const touch = gestures(stage, {
    slide: (d) => { const k = i + d; return k >= 0 && k < pics.length ? slideAt(k) : null; },
    track: moveTrack,
    turn: (d) => { i += d; draw(); },
    drop: (dy, done) => {
      page.classList.toggle("dropping", dy > 0 && !done);
      page.style.setProperty("--veil", Math.max(.2, 1 - dy / 420).toFixed(3));
      track.style.transition = dy && !done ? "none" : "transform .22s";
      track.style.transform = done ? `translateY(${innerHeight}px)` : dy ? `translateY(${dy}px) scale(${Math.max(.7, 1 - dy / 1200)})` : "none";
      if (done) { page.style.setProperty("--veil", "0"); page.classList.add("dropping"); setTimeout(leave, 200); }
    },
    tap: () => page.classList.toggle("bare"),
    zoomed: (on) => page.classList.toggle("zoomed", on),
  });
  const showGrid = () => {
    if (!grid.children.length) {
      grid.innerHTML = pics.map((r, k) => `<button type="button" data-ui="view" data-go="${k}" aria-label="第 ${k + 1} 张"><img src="${esc(imageUrl(r))}" alt="" loading="lazy">${
        r.store === "videos" && r.start != null ? `<i>${clockOf(r.start || 0)}</i>` : ""}</button>`).join("");
    }
    mode = "grid";
    page.classList.remove("bare", "zoomed");
    draw();
    grid.children[i].scrollIntoView({ block: "nearest" });
  };

  // ---------- ⋯：按钮下面弹出的操作，和播放页的 ⋯ 一个样子（App 的网页内核不让往剪贴板放图，App 里不列复制图片） ----------
  const openMenu = () => {
    const r = pics[i], folder = r.folder || (shot ? c.folder : "");
    const row = (act, pic, text) => `<button type="button" data-ui="view" data-act="${act}">${icon(pic)}${text}</button>`;
    const veil = el(`<div class="pv-veil"><div class="menu ph-acts" role="menu"><button type="button" data-ui="view" data-save></button>${
      shell ? "" : row("copy", "copy", "复制图片")}${r.store === "videos" && r.text ? row("words", "page", "复制这段话") : ""}${
      folder ? row("play", "play", "从这里开始播放") : ""}${r.from ? row("where", "search", "看是在哪截的") : ""}</div></div>`);
    const file = fileOf(c, r, i, shot);
    page.append(veil);
    const shut = () => { veil.remove(); dropMenu = null; };
    const drop = pushLayer(shut);
    dropMenu = () => { drop(); shut(); };
    const save = veil.querySelector("[data-save]");
    if (shell?.save && (!shell.savesPictures || !appSaves(file.url))) {
      save.innerHTML = `${icon("download")}存到手机`;
      save.addEventListener("click", () => toast(shell.savesFrom ? "这张图还存不到手机，在电脑上存吧" : "这一版 App 还存不了这张图，更新 App 后再试", true));
    } else saveButton(save, () => file, () => dropMenu?.());
    veil.addEventListener("click", (e) => {
      if (e.target === veil) return dropMenu();
      const act = e.target.closest("[data-act]")?.dataset.act;
      if (!act) return;
      dropMenu();
      if (act === "copy") copyImage(imageUrl(r), "这个浏览器不让复制图片，用「存到手机」吧");
      if (act === "words") copyWords(r.text, "这段话已复制");
      if (act === "play") { close(); playAt(folder, r.start || 0); }
      if (act === "where") phoneViewer({ title: "", pics: [{ store: "captures", image: r.from, outline: r.box, caption: "框出来的就是这张图" }] }, "one", 0);
    });
  };

  // ---------- 关 ----------
  const before = document.querySelector(".pv");  // 从另一张图里点开的（看是在哪截的）：关了回到那张
  let gone = false;
  const leave = () => {
    if (gone) return;
    gone = true;
    dropLayer();
    touch.stop();
    page.remove();
    S.viewing = !!before;
    dim(S.full || S.viewing);
  };
  const close = () => { page.classList.add("out"); setTimeout(leave, 160); };
  const back = () => {  // ✕、返回键：从全部点进来的先回全部
    if (mode === "one" && fromGrid) { fromGrid = false; showGrid(); return true; }
    close();
    return false;
  };
  let dropLayer = () => {};
  const listen = () => { dropLayer = pushLayer(() => { if (back()) listen(); }); };
  listen();
  page.addEventListener("click", (e) => {
    if (e.target.closest("[data-x]")) return back();
    if (e.target.closest("[data-all]")) { fromGrid = false; return showGrid(); }
    if (e.target.closest("[data-more]")) return openMenu();
    const go = e.target.closest("[data-go]");
    if (go) { i = Number(go.dataset.go); mode = "one"; fromGrid = true; draw(); }
  });
  S.viewing = true;  // 看图时整屏黑底（同步状态时不改回去）
  dim(true);
  document.body.append(page);
  if (mode === "grid") showGrid(); else draw();
}
