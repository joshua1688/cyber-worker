// 核对剪了哪里：剪后 / 原片对照着看，列出每一处剪掉的、快进的
import { el, esc } from "./core.js";
import { jump } from "./scroll.js";
import { held } from "./takeover.js";
import { clockOf, EDIT_KINDS, editKind } from "./video-cards.js";
import { switchTo } from "./workers.js";

// 核对视图（设计图 V2）：一个大画面，「剪后 / 原片」切换（切到原片接着同一处放，听剪之前什么样）；
// 画面下的时间条上每一道是剪过的地方；右边全部剪辑点，按类别筛，点一条跳到那一处前 2 秒播放；← → 上一处 / 下一处。
// 盖满整页，和分镜查看器同一个底；只有 Esc / ✕ 关
const EditReview = (() => {
  const BEFORE = 2;  // 点一条：从那一处前几秒开始放
  let box = null, P = null, mode = "cut", only = "", cur = -1, held = null;  // held：点的那一条，放到它之前一直亮它
  const segs = () => [...P.spans.map(([a, b]) => [a, b, P.tempo || 1]), ...(P.ff || [])].sort((x, y) => x[0] - y[0]);
  const outOf = (t) => { let done = 0; for (const [a, b, k] of segs()) { if (t < a) return done; if (t < b) return done + (t - a) / k; done += (b - a) / k; } return done; };
  const srcOf = (o) => { let done = 0; for (const [a, b, k] of segs()) { const len = (b - a) / k; if (o < done + len) return a + (o - done) * k; done += len; } return P.duration; };
  const video = () => box?.querySelector("video");
  const nowOut = () => { const v = video(); return !v ? 0 : mode === "cut" ? v.currentTime : outOf(v.currentTime); };
  const rows = () => (P.removed || []).filter((r) => !only || r.kind === only);
  function mark(text) { return esc(text || "").replace(/【(.+?)】/g, "<s>$1</s>"); }
  function draw() {
    const kinds = Object.keys(EDIT_KINDS).filter((k) => (P.removed || []).some((r) => r.kind === k));
    const count = (k) => (P.removed || []).filter((r) => r.kind === k).length;
    box.innerHTML = `<div class="va-lb-top"><b>核对剪辑</b><small>${esc(P.title)} · ${clockOf(Math.round(P.duration))} → ${clockOf(Math.round(P.kept))} · ${(P.removed || []).length} 处</small>
        <button type="button" class="va-lb-x" data-ui="close" data-er="close" title="关闭 (Esc)" aria-label="关闭">${icon("x")}</button></div>
      <div class="er-main"><div class="er-stage">
        <span class="va-lb-seg er-seg">${[["cut", "剪后"], ["src", "原片"]].map(([m, t]) => `<button type="button" data-ui="view" data-er-mode="${m}" class="${mode === m ? "on" : ""}"
          ${m === "src" && !P.source_ok ? `disabled title="原片不在了，可能已经删掉"` : ""}>${t}</button>`).join("")}</span>
        <video playsinline controls src="${mode === "cut" ? `/api/edits/file/${encodeURIComponent(P.id)}` : `/api/edits/source/${encodeURIComponent(P.id)}`}"></video>
        <div class="er-tl" data-er="track"><i class="er-done"></i>${(P.removed || []).map((r) => `<span style="left:${Math.min(100, (r.out / (P.kept || 1)) * 100).toFixed(2)}%;background:${editKind(r.kind)[1]}"></span>`).join("")}<i class="er-ph"></i></div>
        <div class="er-tlx"><span>0:00</span><span>每一道是剪过的地方，颜色是类别</span><span>${clockOf(Math.round(P.kept))}</span></div>
        <p class="er-hint">切到「原片」接着同一处放，听剪之前是什么样 · ← → 上一处 / 下一处</p>
      </div><div class="er-side">
        <div class="er-filters"><button type="button" class="${only ? "" : "on"}" data-ui="view" data-er-only="">全部 <b>${(P.removed || []).length}</b></button>${kinds.map((k) => `<button type="button" class="${only === k ? "on" : ""}" data-ui="view" data-er-only="${k}"><i style="background:${editKind(k)[1]}"></i>${editKind(k)[0]} <b>${count(k)}</b></button>`).join("")}</div>
        <div class="er-rows">${rows().map((r, i) => `<button type="button" class="er-row" data-ui="view" data-er-row="${i}"><span class="t">${clockOf(r.out)}</span>
          <span class="w"><em style="background:${editKind(r.kind)[1]}">${editKind(r.kind)[0]}</em><span class="l">${r.kind === "fast_forward" || r.kind === "burst" ? `快进 ${r.to - r.from < 60 ? `${(r.to - r.from).toFixed(1)} 秒` : spanText(r.to - r.from)}` : `−${(r.to - r.from).toFixed(2)} 秒`}</span></span>
          ${r.text ? `<span class="x">${mark(r.text)}</span>` : ""}</button>`).join("")}</div>
      </div></div>`;
    hydrateIcons(box);
    const v = video();
    v.addEventListener("timeupdate", tick);
  }
  function tick() {
    if (!box) return;
    const o = nowOut(), pct = `${Math.min(100, (o / (P.kept || 1)) * 100).toFixed(2)}%`;
    box.querySelector(".er-ph").style.left = pct;
    box.querySelector(".er-done").style.width = pct;
    const list = rows();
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
    draw();
    seekOut(o, was);  // 接着同一处放
  }
  function onClick(e) {
    const t = e.target;
    if (t.closest("[data-er=close]")) return close();
    const m = t.closest("[data-er-mode]");
    if (m) return switchTo(m.dataset.erMode);
    const f = t.closest("[data-er-only]");
    if (f) { only = f.dataset.erOnly; cur = -1; held = null; const o = nowOut(), was = !video().paused; draw(); seekOut(o, was); return; }
    const r = t.closest("[data-er-row]");
    if (r) return jump(Number(r.dataset.erRow));
    const tr = t.closest("[data-er=track]");
    if (tr) { const b = tr.getBoundingClientRect(); seekOut(Math.min(1, Math.max(0, (e.clientX - b.left) / b.width)) * (P.kept || 0), !video().paused); }
  }
  function onKey(e) {
    if (!box) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); return close(); }
    if (e.target.closest?.("input, textarea")) return;
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault(); e.stopImmediatePropagation();
      jump(e.key === "ArrowRight" ? cur + 1 : (cur > 0 ? cur - 1 : 0));
    }
    if (e.key === " " && e.target === document.body) { e.preventDefault(); const v = video(); if (v.paused) v.play().catch(() => {}); else v.pause(); }
  }
  function close() {
    video()?.pause();
    box?.remove();
    box = null;
    removeEventListener("keydown", onKey, true);
  }
  async function open(id) {
    let plan;
    try { plan = await (await fetch(`/api/edits/plan/${encodeURIComponent(id)}`)).json(); } catch { plan = null; }
    if (!plan?.spans) { toast("这个剪好的视频不在了，可能已经删掉", true); return; }
    close();
    P = plan; mode = "cut"; only = ""; cur = -1; held = null;
    box = el(`<div class="va-lb er-lb" role="dialog" aria-modal="true" aria-label="核对剪辑：${esc(P.title)}"></div>`);
    document.body.append(box);
    box.addEventListener("click", onClick);
    addEventListener("keydown", onKey, true);
    draw();
  }
  return { open };
})();
window.EditReview = EditReview;
Commands.on("edit.review", ({ id }) => { EditReview.open(id); return ""; });
