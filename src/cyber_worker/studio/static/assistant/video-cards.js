// 视频卡片：分镜和文字稿、分段总结、剪好的视频
import { el, esc, S } from "./core.js";
import { head } from "./dom.js";
import { viewImages } from "./viewer.js";

// ---------------- 视频分析的结果卡片 ----------------
// 网格图 + 每个分镜的开始时间和说的话（原样）；总结是卡片后面单独的气泡；点网格图看大图（单个分镜 + 底下一排小图，顶上切「整体」）
// 图片还没到时占位的地方轻轻闪（load），到了、坏了就停
export const LOADED = `onload="this.parentNode.classList.remove('load')" onerror="this.parentNode.classList.remove('load')"`;
export const briefUrl = (rel) => `/api/videos/brief/${rel.split("/").map(encodeURIComponent).join("/")}`;
export const clockOf = clockText;
// 几个人说的：换人就另起一行，前面标「声音N」，情绪、语种跟在后面；没人说话的标出听到的声音（背景音乐、笑声……）
const turnHtml = (t) => {
  const tags = t.lang || "";
  return `<span class="va-turn">${t.who ? `<b class="va-who">${esc(t.name || `说话人${t.who}`)}</b>` : ""}${tags ? `<i class="va-mood">${esc(tags)}</i>` : ""}${esc(t.text)}</span>`;
};
export const shotSaid = (r) => r.turns?.length ? r.turns.map(turnHtml).join("")
  : r.text ? esc(r.text)
    : `<span class="va-none">${r.repeat ? `（画面又回到镜头 ${r.n}）` : r.continued ? "（接上一段）" : "（这一段没有说话）"}</span>`;
// 每段标时间段（像视频章节）；以前存下的总结没有时间，照旧显示镜头号
const segLabel = (x) => x.start != null ? `${clockOf(x.start)}–${clockOf(x.end ?? x.start)}`
  : x.from === x.to ? x.from : `${x.from}–${x.to}`;
// 总结单独一个气泡，放在卡片后面：聊天滚到底就是它，不用翻过长长的分镜列表
export function videoSummary(c) {
  if (!c.summary) return null;
  return el(`<div class="assist-result va-sum"><h4>总结</h4><p>${esc(c.summary.overall)}</p>
    ${c.summary.parts.map((x) => `<div class="va-seg"><b>${segLabel(x)}</b><span>${esc(x.text)}</span></div>`).join("")}</div>`);
}
// ---------------- 自动剪辑 ----------------
// 剪掉的每一类：叫法和颜色（时间条、各类几处、核对视图的列表都用这一份；后台的叫法在 live.EDIT_KINDS）
export const EDIT_KINDS = {
  pause: ["停顿", "var(--teal)"], head: ["片头空白", "var(--teal)"], tail: ["片尾空白", "var(--teal)"],
  filler: ["语气词", "var(--orange)"], stutter: ["结巴", "var(--violet)"],
  filler_only: ["口头禅", "var(--info)"], hesitation: ["卡壳", "var(--warn)"], retake: ["说错重来", "var(--danger)"],
  fast_forward: ["快进", "var(--accent)"], idle: ["空闲", "var(--text-3)"], manual: ["你说剪掉的", "var(--danger)"], condense: ["不太重要的", "var(--violet)"],
  wait: ["等模型", "var(--text-3)"], retry: ["没成重来", "var(--danger)"], burst: ["连着操作加速", "var(--accent)"], loop: ["打转", "var(--warn)"],
};
export const editKind = (k) => EDIT_KINDS[k] || [k, "var(--text-3)"];
const editSaved = (c) => Math.max(0, Math.round(c.duration || 0) - Math.round(c.kept || 0));  // 和卡片上两个时长相减对得上
// 结果卡片（设计图 A）：剪前 → 剪后、省多少；时间条上每一道是剪过的地方（颜色是类别）；各类几处；看剪后的 / 核对剪了哪里
export function editCard(c) {
  const n = el(`<div class="assist-result ae"></div>`);
  const kept = c.kept || 1;
  const kinds = Object.keys(EDIT_KINDS).filter((k) => c.counts?.[k]);
  n.innerHTML = `<div class="ae-h">自动剪辑<small title="${esc(c.title)}">${esc(c.title)}</small></div>
    <div class="ae-big"><b>${clockOf(Math.round(c.duration || 0))}</b><i>→</i><b>${clockOf(Math.round(c.kept || 0))}</b><em>省 ${spanText(editSaved(c))}</em></div>
    <div class="ae-bar">${(c.marks || []).map(([t, k]) => `<span style="left:${Math.min(100, (t / kept) * 100).toFixed(2)}%;background:${editKind(k)[1]}"></span>`).join("")}</div>
    ${kinds.length ? `<div class="ae-chips">${kinds.map((k) => `<span><i style="background:${editKind(k)[1]}"></i>${editKind(k)[0]}<b>${c.counts[k]}</b></span>`).join("")}</div>`
      : `<p class="ae-none">没有找到要剪的地方，视频原样留着</p>`}
    <div class="ae-btns"><button type="button" class="pri" data-ui="view" data-ae="play">${icon("play")}看剪后的</button>
      <button type="button" data-command="edit.review" data-args="${esc(JSON.stringify({ id: c.id }))}">${icon("layers")}核对剪了哪里</button></div>`;
  n.addEventListener("click", (e) => {
    const b = e.target.closest("[data-ae]");
    if (!b) return;
    if (S.playHere) return S.playHere({ edit: c.id, title: c.title });
    if (location.pathname === "/videos") dispatchEvent(new CustomEvent("cw:play-edit", { detail: { id: c.id } }));
    else location.href = `/videos?edit=${encodeURIComponent(c.id)}`;
  });
  return n;
}

export function videoCard(c) {
  const n = el(`<div class="assist-result va"></div>`);
  const shots = c.shots || [];
  const count = shots.filter((r) => !r.repeat).length;
  const pic = c.grids?.length ? `<button type="button" class="va-grid load" data-ui="view" data-va="grid" title="看网格图"><img ${LOADED} src="${briefUrl(c.grids[0])}" alt="网格图"></button>` : "";
  n.innerHTML = `<div class="va-h">分镜和文字稿<small><span class="va-name" title="${esc(c.title)}">${esc(c.title)}</span><span class="va-num">· ${count} 个分镜 · ${clockOf(c.seconds || 0)}</span></small></div>
    ${pic}${c.speech_ok === false ? `<p class="va-note">语音识别用不了，只有分镜画面</p>` : ""}
    <ol class="va-list" style="--nd:${String(Math.max(1, ...shots.map((r) => r.n || 0))).length}">${shots.map((r) => r.repeat  // 画面切回之前的镜头：不占序号，写明回到第几个，再接这段说的话
      ? `<li class="re"><b title="画面回到镜头 ${esc(r.n)}">↺</b><span><small>${clockOf(r.start || 0)}</small><em>回到镜头 ${esc(r.n)}</em>${r.text ? `：${esc(r.text)}` : ""}</span></li>`
      : `<li><b>${esc(r.n)}</b><span><small>${clockOf(r.start || 0)}</small>${shotSaid(r)}</span></li>`).join("")}</ol>`;
  n.addEventListener("click", (e) => {  // 点网格图打开查看器（在文件夹中显示在视频页的播放窗口里）
    const b = e.target.closest("[data-va]");
    if (b) viewImages(c, b.dataset.va, 0);
  });
  return n;
}
