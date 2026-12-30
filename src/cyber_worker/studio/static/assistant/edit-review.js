// 核对剪了哪里：剪后 / 原片对照着看，列出每一处剪掉的、快进的
import { el, esc } from "./core.js";
import { jump } from "./scroll.js";
import { held } from "./takeover.js";
import { clockOf, EDIT_KINDS, editKind } from "./video-cards.js";
import { switchTo } from "./workers.js";

// 核对视图（设计图 V2）：一个大画面，「剪后 / 原片」切换（切到原片接着同一处放，听剪之前什么样）；
// 画面和控制条就是播放器那一套（video-controls.js），进度条上每一道是剪过的地方；右边全部剪辑点，按类别筛，点一条跳到那一处前 2 秒播放；[ ] 上一处 / 下一处。
// 盖满整页，和分镜查看器同一个底；只有 Esc / ✕ 关。用模态窗口开：播放器也是模态的（在顶层），不这样会被它压在下面
const EditReview = (() => {
  const BEFORE = 2;  // 点一条：从那一处前几秒开始放
  let box = null, P = null, ctl = null, mode = "cut", only = "", cur = -1, held = null;  // held：点的那一条，放到它之前一直亮它
  const segs = () => [...P.spans.map(([a, b]) => [a, b, P.tempo || 1]), ...(P.ff || [])].sort((x, y) => x[0] - y[0]);
  const outOf = (t) => { let done = 0; for (const [a, b, k] of segs()) { if (t < a) return done; if (t < b) return done + (t - a) / k; done += (b - a) / k; } return done; };
  const srcOf = (o) => { let done = 0; for (const [a, b, k] of segs()) { const len = (b - a) / k; if (o < done + len) return a + (o - done) * k; done += len; } return P.duration; };
  const video = () => box?.querySelector("video");
  const nowOut = () => { const v = video(); return !v ? 0 : mode === "cut" ? v.currentTime : outOf(v.currentTime); };
  const rows = () => (P.removed || []).filter((r) => !only || r.kind === only);
  function mark(text) { return esc(text || "").replace(/【(.+?)】/g, "<s>$1</s>"); }
  const urlOf = (m) => `/api/edits/${m === "cut" ? "file" : "source"}/${encodeURIComponent(P.id)}`;
  // 进度条上的标记：成片里剪掉的那段已经没了，只是接口上的一道；原片里还在，从哪到哪画成一段
  const WIDE = 0.8;  // 占进度条百分之几以上才画成段，再短就是一道
  function marksHtml() {
    const cut = mode === "cut", total = (cut ? P.kept : P.duration) || 1, pct = (t) => Math.min(100, t / total * 100);
    const segs = [], ticks = [];  // 段跟着进度条的圆头裁；一道的比进度条高，不能裁
    [...(P.removed || [])].sort((x, y) => (y.to - y.from) - (x.to - x.from)).forEach((r) => {  // 长的先画，短的盖在上面看得见
      const at = pct(cut ? r.out : r.from), wide = cut ? 0 : pct(r.to) - at;
      (wide > WIDE ? segs : ticks).push(`<i class="er-mark ${wide > WIDE ? "wide" : ""}" style="left:${at.toFixed(2)}%;${wide > WIDE ? `width:${wide.toFixed(2)}%;` : ""}background:${editKind(r.kind)[1]}"></i>`);
    });
    return `<span class="er-segs">${segs.join("")}</span>${ticks.join("")}`;
  }
  function draw() {
    box.innerHTML = `<div class="va-lb-top"><b>核对剪辑</b><small>${esc(P.title)} · ${clockOf(Math.round(P.duration))} → ${clockOf(Math.round(P.kept))} · ${(P.removed || []).length} 处</small>
        <button type="button" class="va-lb-x" data-ui="close" data-er="close" title="关闭 (Esc)" aria-label="关闭">${icon("x")}</button></div>
      <div class="er-main"><div class="er-stage">
        <span class="va-lb-seg er-seg">${[["cut", "剪后"], ["src", "原片"]].map(([m, name]) => `<button type="button" data-ui="view" data-er-mode="${m}"
          ${m === "src" && !P.source_ok ? `disabled title="原片不在了，可能已经删掉"` : ""}>${name}</button>`).join("")}</span>
        <div class="vid-body"><div class="vid-stage"><video playsinline></video><span class="vid-flash" hidden></span></div>
          ${VideoControls.html({ seconds: P.kept, marks: `<span class="er-marks"></span><span class="er-marks past"></span><b class="er-head"></b>` })}</div>
        <p class="er-hint">进度条上有颜色的是剪过的地方，颜色是类别 · 切到「原片」接着同一处放，看剪掉了哪几段 · [ ] 上一处 / 下一处</p>
      </div><div class="er-side"><div class="er-filters"></div><div class="er-rows"></div></div></div>`;
    hydrateIcons(box);
    ctl = VideoControls.bind(box.querySelector(".vid-body"), { seconds: () => (mode === "cut" ? P.kept : P.duration) });
    video().addEventListener("timeupdate", tick);
    drawMode();
    drawSide();
  }
  function drawMode() {
    box.querySelectorAll("[data-er-mode]").forEach((b) => b.classList.toggle("on", b.dataset.erMode === mode));
    box.querySelectorAll(".er-marks").forEach((m) => { m.innerHTML = marksHtml(); });
    video().src = urlOf(mode);
  }
  function drawSide() {
    const all = P.removed || [], count = (k) => all.filter((r) => r.kind === k).length;
    box.querySelector(".er-filters").innerHTML = `<button type="button" class="${only ? "" : "on"}" data-ui="view" data-er-only="">全部 <b>${all.length}</b></button>${Object.keys(EDIT_KINDS).filter(count).map((k) => `<button type="button" class="${only === k ? "on" : ""}" data-ui="view" data-er-only="${k}"><i style="background:${editKind(k)[1]}"></i>${editKind(k)[0]} <b>${count(k)}</b></button>`).join("")}`;
    const list = box.querySelector(".er-rows");
    list.innerHTML = rows().map((r, i) => `<button type="button" class="er-row" data-ui="view" data-er-row="${i}"><span class="t">${clockOf(r.out)}</span>
          <span class="w"><em style="background:${editKind(r.kind)[1]}">${editKind(r.kind)[0]}</em><span class="l">${r.kind === "fast_forward" || r.kind === "burst" ? `快进 ${r.to - r.from < 60 ? `${(r.to - r.from).toFixed(1)} 秒` : spanText(r.to - r.from)}` : `−${(r.to - r.from).toFixed(2)} 秒`}</span></span>
          ${r.text ? `<span class="x">${mark(r.text)}</span>` : ""}</button>`).join("");
    list.scrollTop = 0;
    cur = -1;
    tick();
  }
  function tick() {
    if (!box) return;
    const o = nowOut(), list = rows();
    let i = -1;
    for (let k = 0; k < list.length && list[k].out <= o + 0.05; k++) i = k;
    if (held != null) { if (o < list[held]?.out + 0.05 && o >= list[held]?.out - BEFORE - 0.5) i = held; else held = null; }
    if (i !== cur) {
      cur = i;
      box.querySelectorAll(".er-row.on").forEach((x) => x.classList.remove("on"));
      const row = box.querySelector(`[data-er-row="${i}"]`);
      if (row) { row.classList.add("on"); row.scrollIntoView({ block: "nearest" }); }
    }
  }
  function seekOut(o, play = true) {
    const v = video();
    const go = () => { v.currentTime = Math.max(0, mode === "cut" ? o : srcOf(o)); if (play) v.play().catch(() => {}); };
    if (v.readyState >= 1) go(); else v.addEventListener("loadedmetadata", go, { once: true });
  }
  function jump(i) {
    const list = rows();
    if (!list.length) return;
    i = Math.max(0, Math.min(list.length - 1, i));
    const r = list[i];
    held = i;
    if (mode === "cut") seekOut(Math.max(0, r.out - BEFORE));
    else { const v = video(); v.currentTime = Math.max(0, r.from - BEFORE); v.play().catch(() => {}); }
  }
  function switchTo(m) {
    if (m === mode || (m === "src" && !P.source_ok)) return;
    const o = nowOut(), was = !video()?.paused;
    mode = m;
    drawMode();
    seekOut(o, was);  // 接着同一处放
  }
  function onClick(e) {
    const t = e.target;
    if (t.closest("[data-er=close]")) return close();
    const m = t.closest("[data-er-mode]");
    if (m) return switchTo(m.dataset.erMode);
    const f = t.closest("[data-er-only]");
    if (f) { only = f.dataset.erOnly; held = null; return drawSide(); }
    const r = t.closest("[data-er-row]");
    if (r) return jump(Number(r.dataset.erRow));
  }
  function onKey(e) {
    if (!box) return;
    e.stopImmediatePropagation();  // 下面的播放器也在页面上听按键：不传给它，免得它跟着放、跟着跳
    if (e.type === "keyup") { if (e.key === " ") e.preventDefault(); return; }  // 点过的按钮不被空格再按一次
    if (e.key === "Escape") { if (document.fullscreenElement) return; e.preventDefault(); return close(); }  // 全屏时先退全屏
    if (e.target.closest?.("input, textarea")) return;
    if ((e.code === "BracketLeft" || e.code === "BracketRight") && !e.metaKey && !e.ctrlKey && !e.altKey) {  // 按键位认：中文输入法下是【】
      e.preventDefault();
      return jump(e.code === "BracketRight" ? cur + 1 : (cur > 0 ? cur - 1 : 0));
    }
    ctl.key(e);  // 别的键和视频页的播放器一样
  }
  function close() {
    video()?.pause();
    ctl?.close();
    ctl = null;
    const was = box;
    box = null;
    was?.close();
    was?.remove();
    removeEventListener("keydown", onKey, true);
    removeEventListener("keyup", onKey, true);
  }
  async function open(id) {
    let plan;
    try { plan = await (await fetch(`/api/edits/plan/${encodeURIComponent(id)}`)).json(); } catch { plan = null; }
    if (!plan?.spans) { toast("这个剪好的视频不在了，可能已经删掉", true); return; }
    try { await loadScript("/static/video-controls.js"); } catch (e) { toast(e.message, true); return; }
    close();
    P = plan; mode = "cut"; only = ""; cur = -1; held = null;
    document.querySelectorAll("dialog[open] video").forEach((v) => v.pause());  // 从播放器里打开的：它先停，关掉核对还在原处
    box = el(`<dialog class="va-lb er-lb" aria-label="核对剪辑：${esc(P.title)}"></dialog>`);
    document.body.append(box);
    box.addEventListener("click", onClick);
    box.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
    addEventListener("keydown", onKey, true);
    addEventListener("keyup", onKey, true);
    draw();
    box.showModal();
    box.focus({ preventScroll: true });
  }
  return { open };
})();
window.EditReview = EditReview;
Commands.on("edit.review", ({ id }) => { EditReview.open(id); return ""; });
