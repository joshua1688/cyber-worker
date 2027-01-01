// 看图：分镜、截图的大图查看器（网格 / 单张、复制、看是在哪截的）
import { imageUrl, sourceTag } from "./blocks.js";
import { el, esc, S } from "./core.js";
import { body } from "./dom.js";
import { inline } from "./markdown.js";
import { panZoom } from "./pan-zoom.js";
import { briefUrl, clockOf, shotSaid } from "./video-cards.js";
// 图片查看器右上角 ⋯ 里的操作：跟着看的是什么变（单个分镜 / 网格图），图来自哪个视频文件夹（folder）才有播放、设封面。
// 叫法按两个平台通用的写：在文件夹中显示（访达 / 资源管理器）、用默认程序打开（预览 / 照片）
const COPY_KEY = IS_MAC ? "⌘C" : "Ctrl+C";
function viewerItems(c, mode, r) {
  const said = (c.shots || []).filter((x) => x.text);
  const items = mode === "one" ? [
    c.folder && ["play", "play", "从这里开始播放"], null,
    ["copy-img", "copy", "复制图片", COPY_KEY], r.text && ["copy-text", "page", "复制这段话"], null,
    c.folder && ["cover", "image", "设为视频封面", "", { file: r.frame || r.image }], ["save", "download", "存到下载文件夹"], null,
    ["open", "window", "用默认程序打开"], ["reveal", "folder", "在文件夹中显示"],
  ] : [
    said.length && ["copy-all", "page", "复制全部文字稿"], c.grids?.length && ["save-grids", "download", c.grids.length > 1 ? `存 ${c.grids.length} 张网格图到下载文件夹` : "存网格图到下载文件夹"], null,
    (c.grids?.length || c.folder) && ["reveal-grid", "folder", "在文件夹中显示"],
  ];
  // 去掉没有的项、开头结尾和连着的分隔线
  const out = items.filter((x) => x !== false && x !== undefined && x !== "" && x !== 0);
  return out.filter((x, k) => x || (k > 0 && k < out.length - 1 && out[k - 1]));
}
// 通用的图（show 积木卡片）：菜单按图从哪来——视频镜头能从这里播放、设封面；截图能看是在哪截的
function picItems(mode, r, where) {
  if (mode !== "one") return [];
  const video = r.store === "videos";
  const kept = !!r.image;  // 图片库、视频文件夹里的才能另存、打开；只给了网址的（审计截图、配图）只能复制
  const items = [
    video && ["play", "play", "从这里开始播放"], video && null,
    ["copy-img", "copy", "复制图片", COPY_KEY], video && r.text && ["copy-text", "page", "复制这段话"], null,
    video && ["cover", "image", "设为视频封面", "", { file: r.frame || r.image }], kept && ["save", "download", "存到下载文件夹"], null,
    kept && ["open", "window", "用默认程序打开"], kept && ["reveal", "folder", "在文件夹中显示"],
    r.from && null, r.from && ["where", "search", where ? "回到这张图" : "看是在哪截的"],
  ];
  const out = items.filter((x) => x !== false && x !== undefined && x !== "" && x !== 0);
  return out.filter((x, k) => x || (k > 0 && k < out.length - 1 && out[k - 1]));
}
const viewerMenu = (items) => `<div class="va-lb-menu" role="menu">${items.map((x) => x
  ? `<button type="button" role="menuitem" ${x[4] ? `data-command="video.${x[0]}" data-args="${esc(JSON.stringify(x[4]))}" data-toast` : `data-ui="view" data-act="${x[0]}"`}>${icon(x[1])}<span>${x[2]}</span>${x[3] ? `<kbd>${x[3]}</kbd>` : ""}</button>`
  : "<hr>").join("")}</div>`;
// 复制图片：剪贴板只认 PNG，JPEG 先画到画布上转一下；ClipboardItem 收 Promise，点击的那一下还算数（Safari 也行）
export function copyImage(url, refused = "这个浏览器不让复制图片：用「存到下载文件夹」吧") {
  const png = (async () => {
    const img = new Image();
    img.src = url;
    await img.decode();
    const cv = Object.assign(document.createElement("canvas"), { width: img.naturalWidth, height: img.naturalHeight });
    cv.getContext("2d").drawImage(img, 0, 0);
    return new Promise((ok) => cv.toBlob(ok, "image/png"));
  })();
  return navigator.clipboard.write([new ClipboardItem({ "image/png": png })])
    .then(() => toast("图片已复制"), () => toast(refused, true));
}
export const copyWords = (text, done) => navigator.clipboard.writeText(text)
  .then(() => toast(done, "info"), () => toast("复制没成功：浏览器不让写剪贴板", true));
// 从某个时间开始放这个视频：在视频页就直接打开播放器，别的页面跳到视频页再打开
export function playAt(folder, at) {
  if (S.playHere) return S.playHere({ folder, at });  // 手机：就在手机上放
  if (location.pathname === "/videos") dispatchEvent(new CustomEvent("cw:play", { detail: { folder, at } }));
  else location.href = `/videos?play=${encodeURIComponent(folder)}&t=${Math.floor(at)}`;
}
// 图片查看器：铺满整个页面、盖在助手窗上。单个分镜 = 大图 + 说的话 + 底下一排小图；网格图 = 所有分镜排成网格，点一格看它。
// 右上角 ⋯ 是更多操作（viewerItems）
export function viewImages(c, mode, at) {
  if (S.viewHere) return S.viewHere(c, mode, at);  // 手机：自己的看图页（phone/viewer.js）
  // 只放不重复的分镜（和生成的网格图一样）：画面又回到之前某个镜头的那几段不再摆一格，序号 1、2、3……一直数下去
  // pics：show 积木卡片里的图（视频镜头、截图、本机图片混着），序号按卡片里的顺序 1、2、3……
  const generic = !!c.pics;
  const shots = generic ? c.pics : (c.shots || []).filter((r) => r.image && !r.repeat);
  if (!shots.length) return;
  const urlOf = (r) => generic ? imageUrl(r) : briefUrl(r.image);
  const noOf = (r, k) => generic ? k + 1 : r.n;
  const tagOf = (r) => generic ? sourceTag(r) : clockOf(r.start || 0);
  const box = el(`<div class="va-lb" role="dialog" aria-modal="true" aria-label="${generic ? "看图" : "视频分析"}：${esc(c.title)}"></div>`);
  document.body.append(box);
  const stacked = !generic && shots.some((r) => r.quotes?.length);  // 口播的分镜：图上叠着台词，网格里按图自己的比例放
  if (stacked) box.addEventListener("load", (e) => {  // 各格一样高，量到一张就够
    const { naturalWidth: w, naturalHeight: h } = e.target;
    if (w && h && !box.style.getPropertyValue("--ar")) box.style.setProperty("--ar", `${w} / ${h}`);
  }, true);
  let i = Math.max(0, Math.min(at, shots.length - 1));
  // 回到网格图：停在离开时滚到的地方，标出刚才看的那一格（翻到看不见的地方就滚到它在中间）；只在这次打开期间记着
  let gridTop = null, viewed = mode === "one";
  let fromGrid = false;  // 从网格图点进的单个分镜：✕ / Esc 先回网格图，在网格图上再关
  let menuOpen = false;
  let where = false;  // 截图：换成截的时候的整张画面，框出截的那块（「看是在哪截的」）
  let zoom = null;  // 单张的大图：缩放、拖动（pan-zoom.js）
  const thumb = (r, k, cls) => `<button type="button" class="va-pic ${cls} ${k === i && (mode === "one" || viewed) ? "on" : ""}" data-ui="view" data-go="${k}">
    <img src="${urlOf(r)}" alt="" loading="lazy"><span class="va-no">${esc(noOf(r, k))}</span>${tagOf(r) ? `<span class="va-tm">${esc(tagOf(r))}</span>` : ""}</button>`;
  // 截图的出处 / 视频镜头说的话：放在大图下面
  const about = (r) => !generic || r.store === "videos" ? shotSaid(r)
    : `${r.caption ? `<p><b>${esc(r.caption)}</b></p>` : ""}${r.about ? `<p>${esc(r.about)}</p>` : ""}`;
  const fromUrl = (r) => imageUrl({ store: "captures", image: r.from });
  const boxAt = (b) => b ? `<i class="va-where" style="left:${b[0] * 100}%;top:${b[1] * 100}%;width:${b[2] * 100}%;height:${b[3] * 100}%"></i>` : "";
  const draw = () => {
    const r = shots[i];
    if (box.querySelector(".va-lb-grid")) gridTop = box.querySelector(".va-lb-main").scrollTop;
    const seg = `<span class="va-lb-seg">${(generic ? [["grid", "网格"], ["one", "单张"]] : [["grid", "网格图"], ["one", "单个分镜"]]).map(([m, t]) =>
      `<button type="button" class="${m === mode ? "on" : ""}" data-ui="view" data-mode="${m}">${t}</button>`).join("")}</span>`;
    // 网格图：所有分镜排成一格一格（角标和网格图文件里的一样），点一格看那个分镜
    const main = mode === "grid"
      ? `<div class="va-lb-grid ${stacked ? "whole" : ""}" style="--cols:${Math.min(6, Math.ceil(Math.sqrt(shots.length)))}">${shots.map((x, k) => thumb(x, k, "")).join("")}</div>`
      : `<button type="button" class="va-lb-arrow l" data-ui="view" data-step="-1" ${i ? "" : "disabled"} aria-label="上一个">${icon("chevron")}</button>
         <div class="va-lb-shot">${where && r.from
           ? `<span class="va-pic big"><span class="va-zin"><img src="${fromUrl(r)}" alt="" draggable="false">${boxAt(r.box)}</span></span><div class="va-lb-say"><p>在这截的：绿框就是这张图。</p></div>`
           : `<span class="va-pic big"><span class="va-zin"><img src="${urlOf(r)}" alt="" draggable="false"></span><span class="va-no">${esc(noOf(r, i))}</span>${tagOf(r) ? `<span class="va-tm">${esc(tagOf(r))}</span>` : ""}</span>
           <div class="va-lb-say">${about(r)}</div>`}</div>
         <button type="button" class="va-lb-arrow r" data-ui="view" data-step="1" ${i < shots.length - 1 ? "" : "disabled"} aria-label="下一个">${icon("chevron")}</button>`;
    const items = generic ? picItems(mode, r, where) : viewerItems(c, mode, r);
    const more = items.length ? `<span class="va-lb-more-wrap"><button type="button" class="va-lb-more ${menuOpen ? "on" : ""}" data-ui="toggle" data-more aria-label="更多" aria-haspopup="menu" aria-expanded="${menuOpen}">${icon("more")}</button>
        ${menuOpen ? viewerMenu(items) : ""}</span>` : "";
    box.innerHTML = `<div class="va-lb-top"><b>${esc(c.title)}</b><small>${generic ? `${shots.length} 张图` : `${shots.length} 个分镜 · ${clockOf(c.seconds || 0)}`}</small>${seg}
        ${more}<button type="button" class="va-lb-x" data-ui="close" data-close aria-label="关闭">${icon("x")}</button></div>
      <div class="va-lb-main">${main}</div>
      ${mode === "one" ? `<div class="va-lb-strip">${shots.map((x, k) => thumb(x, k, "")).join("")}</div>` : ""}`;
    zoom?.destroy();
    zoom = mode === "one" ? panZoom(box.querySelector(".va-pic.big")) : null;
    box.querySelector(".va-lb-strip .on")?.scrollIntoView({ block: "nearest", inline: "center" });
    if (mode === "grid") {
      const main = box.querySelector(".va-lb-main"), on = box.querySelector(".va-lb-grid .on");
      main.scrollTop = gridTop ?? 0;
      if (on) {
        const a = on.getBoundingClientRect(), m = main.getBoundingClientRect();
        if (a.top < m.top || a.bottom > m.bottom) on.scrollIntoView({ block: "center" });
      }
    }
    const say = box.querySelector(".va-lb-say");  // 字超过三行：底部淡出，滚到底就不淡
    if (say) {
      const fade = () => say.classList.toggle("more", say.scrollTop + say.clientHeight < say.scrollHeight - 2);
      fade();
      say.addEventListener("scroll", throttle(fade), { passive: true });
    }
  };
  const close = () => { zoom?.destroy(); removeEventListener("keydown", onKey, true); box.remove(); };
  const setMenu = (on) => {
    if (menuOpen === on) return;
    menuOpen = on;
    const main = box.querySelector(".va-lb-main"), top = main.scrollTop;  // 开关菜单不让网格图跳回顶上
    draw();
    box.querySelector(".va-lb-main").scrollTop = top;
  };
  const post = (path, body, done) => singleFlight(`${path} ${JSON.stringify(body)}`, () => api("POST", path, body)).then((x) => { if (done) toast(done); return x; }, (e) => toast(e.message, true));
  const run = (act) => {
    const r = shots[i];
    const name = generic ? `${c.title || "图"} ${i + 1}` : `${c.title} 分镜${r.n}`;
    const base = generic && r.store === "captures" ? "/api/images" : "/api/videos";
    if (act === "where") { where = !where; return draw(); }
    if (act === "play") { close(); return playAt(r.folder || c.folder, r.start || 0); }
    if (act === "copy-img") return copyImage(urlOf(r));
    if (act === "copy-text") return copyWords(r.text, "这段话已复制");
    if (act === "copy-all") {
      return copyWords((c.shots || []).filter((x) => x.text).map((x) => `${clockOf(x.start || 0)} ${x.text}`).join("\n"), "文字稿已复制");
    }
    if (act === "save") {
      return post(`${base}/save-copy`, { items: [{ file: r.image, name }] }).then((x) => x && toast(`已存到下载文件夹：${x.saved[0]}`));
    }
    if (act === "save-grids") {
      const many = c.grids.length > 1;
      return post("/api/videos/save-copy", { items: c.grids.map((g, k) => ({ file: g, name: `${c.title} 网格图${many ? k + 1 : ""}` })) })
        .then((x) => x && toast(many ? `${x.saved.length} 张网格图已存到下载文件夹` : `已存到下载文件夹：${x.saved[0]}`));
    }
    if (act === "open") return post(`${base}/open-file`, { file: r.image });
    if (act === "reveal") return post(`${base}/reveal`, { file: r.image });
    if (act === "reveal-grid") return post("/api/videos/reveal", c.grids?.length ? { file: c.grids[0] } : { folder: c.folder });
  };
  const back = () => {
    if (mode === "one" && fromGrid) { mode = "grid"; fromGrid = false; draw(); } else close();
  };
  const go = (k) => {
    if (mode === "grid") fromGrid = true;
    i = Math.max(0, Math.min(shots.length - 1, k)); mode = "one"; viewed = true; menuOpen = false; where = false; draw();
  };
  const onKey = (e) => {
    if (e.key === "Escape" && menuOpen) { e.preventDefault(); e.stopPropagation(); setMenu(false); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); back(); }
    else if (e.key.toLowerCase() === "c" && (IS_MAC ? e.metaKey : e.ctrlKey) && mode === "one" && !String(getSelection())) {
      e.preventDefault(); run("copy-img");
    }
    else if (mode === "one" && !menuOpen && zoom?.key(e)) e.preventDefault();
    else if (e.key === "ArrowLeft" && mode === "one") { e.preventDefault(); go(i - 1); }
    else if (e.key === "ArrowRight" && mode === "one") { e.preventDefault(); go(i + 1); }
  };
  addEventListener("keydown", onKey, true);
  box.addEventListener("click", (e) => {
    if (e.target.closest(".va-lb-menu [data-command]")) return setMenu(false);  // 设为封面：命令自己做，这里只收起菜单
    const a = e.target.closest("[data-more], .va-lb-menu [data-act]");
    if (a?.dataset.more !== undefined) return setMenu(!menuOpen);
    if (a) { setMenu(false); return run(a.dataset.act); }
    if (menuOpen && clickedOutside(e, ".va-lb-menu")) return setMenu(false);  // 点菜单外面先只收起菜单
    const t = e.target.closest("[data-close], [data-mode], [data-go], [data-step]");
    if (t?.dataset.close !== undefined) return back();
    if (t?.dataset.mode) {
      if (t.dataset.mode === "one" && mode === "grid") fromGrid = true;  // 用顶上的切换进单个分镜：也算从网格图来的
      if (t.dataset.mode === "grid") fromGrid = false;
      mode = t.dataset.mode;
      return draw();
    }
    if (t?.dataset.go) return go(Number(t.dataset.go));
    if (t?.dataset.step) return go(i + Number(t.dataset.step));
    // 点空白处什么都不做：只有右上角的 ✕ 和 Esc 能关（网格图、单个分镜都一样）
  });
  draw();
}
// 视频页 ⋯「看分镜和文字稿」：分析过的视频直接打开网格图（卡片数据由 /api/videos/card 给）
window.ShotViewer = { open: (c) => viewImages(c, "grid", 0) };
