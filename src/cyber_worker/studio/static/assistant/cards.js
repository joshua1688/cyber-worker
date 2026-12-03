// 助手窗：选择题、记忆更新、视频分析卡片、自动剪辑核对
import { late } from "./late.js";
import {
  S,
  active,
  body,
  clearSuggest,
  el,
  esc,
  fsInput,
  input,
} from "./shell.js";
import {
  takeOver,
  toYou,
} from "./task.js";

// 前面的部分在调用时才用到的名字：一开始就挂到 late 上（函数声明会提升，和拆之前一样；读到的是活的值）
Object.defineProperties(late, {
  choiceBlock: { get: () => choiceBlock, enumerable: true },
  editCard: { get: () => editCard, enumerable: true },
  memoCard: { get: () => memoCard, enumerable: true },
  questionsBlock: { get: () => questionsBlock, enumerable: true },
  settingsCard: { get: () => settingsCard, enumerable: true },
  settleChoice: { get: () => settleChoice, enumerable: true },
  videoCard: { get: () => videoCard, enumerable: true },
  videoSummary: { get: () => videoSummary, enumerable: true },
});

// ---------------- 让你挑一个（选择题） ----------------
// 问题 + 一项一块按钮（圆圈序号、做法、一句说明），最可能的在最上面。点一下 = 回答；回序号、回名字也行（后台认）。
// 答过以后按钮不能再点，选中的那项标出来
// 「设置改了」：哪一项 旧 → 新，右上角「撤销」（点了改回去，卡片划掉、写「已撤销」）
function settingsCard(c) {
  const n = el(`<div class="assist-set"></div>`);
  const draw = () => {
    const tail = c.undone ? `<span class="u">已撤销</span>` : c.undo ? `<button type="button" data-command="action.undo" data-args="${esc(JSON.stringify({ id: c.id }))}">${icon("undo")}撤销</button>` : "";
    n.classList.toggle("undone", !!c.undone);
    n.innerHTML = `<h5>${icon(c.icon || "gear")}${esc(c.title || "设置改了")}${tail}</h5>${(c.rows || []).map((r) => `<div class="r"><b>${esc(r.label)}</b><span>${
      r.after ? `${r.before ? `<s>${esc(r.before)}</s><i>→</i>` : ""}<em>${esc(r.after)}</em>` : `<s>${esc(r.before)}</s>`}</span></div>`).join("")}`;
  };
  draw();
  n.addEventListener("cw:command", (e) => {  // 「撤销」做完（命令 action.undo）：卡片标成已撤销
    if (e.detail.id !== "action.undo") return;
    c.undone = true;
    draw();
  });
  return n;
}
// 删东西前的确认：红色「删除」和「算了」，点了就当你说了那一句
function deleteBlock(question, options) {
  const n = el(`<div class="assist-del"></div>`);
  n.dataset.q = question;
  const [yes, no] = options;
  n.innerHTML = `<b>${esc(question)}</b>${yes.detail ? `<p>${esc(yes.detail)}</p>` : ""}
    <div class="acts"><button type="button" class="btn" data-ui="pick" data-pick="1">${esc(no?.title || "算了")}</button><button type="button" class="btn danger-fill" data-ui="pick" data-pick="0">${esc(yes.title)}</button></div>`;
  n.addEventListener("click", (e) => {
    const b = e.target.closest("[data-pick]");
    if (!b || n.dataset.q == null) return;
    settleChoice(n);
    late.start(options[Number(b.dataset.pick)].title);
  });
  return n;
}
// 选项上的排法示意图（拿不准怎么排时让你挑）：一行一个 / 一行两个大图 / 表格，灰色块画个大概
function layoutSketch(kind) {
  const line = (w) => `<i style="width:${w}%"></i>`;
  const body = kind === "cards" ? [0, 1, 2, 3].map(() => `<span><b></b>${line(80)}</span>`).join("")
    : kind === "table" ? [0, 1, 2, 3].map(() => `<span>${line(100)}${line(100)}${line(100)}</span>`).join("")
      : [0, 1, 2].map(() => `<span><b></b><em>${line(70)}${line(45)}</em></span>`).join("");
  return `<span class="ao-sk ${esc(kind)}" aria-hidden="true">${body}</span>`;
}
export function choiceBlock(question, options) {
  if (options[0]?.danger) return deleteBlock(question, options);
  const n = el(`<div class="assist-result ask-opts"></div>`);
  n.dataset.q = question;
  n.innerHTML = `<p>${esc(question)}</p><div class="ao-opts">${options.map((o, i) => `
    <button type="button" class="ao-opt" data-ui="pick" data-pick="${i}"><b>${i + 1}</b><span>${esc(o.title)}${o.recommend ? `<i class="ao-rec">推荐</i>` : ""}${o.detail ? `<small>${esc(o.detail)}</small>` : ""}${o.changes?.length ? `<span class="ao-chips">${o.changes.map((x) => `<em>${esc(x)}</em>`).join("")}</span>` : ""}${
      o.preview ? layoutSketch(o.preview) : ""}</span>${icon("chevron")}</button>`).join("")}
    <button type="button" class="ao-opt ao-other" data-ui="input" data-other><b>${icon("edit")}</b><span>其他<small>不是上面这些：直接打字说你想怎么做</small></span></button></div>`;
  n.addEventListener("click", (e) => {
    if (e.target.closest("[data-other]") && n.dataset.q != null) return sayOther();  // 其他：自己说，说的话就是回答
    const b = e.target.closest("[data-pick]");
    if (!b || n.dataset.q == null) return;
    const o = options[Number(b.dataset.pick)];
    if (o.secrets?.length) return secretForm(n, b, o.secrets);  // 「告诉你账号、密码」：在这里填，不当回答发出去
    settleChoice(n);
    if (o.takeover) return takeOver();  // 「我来操作」：窗口挪到你的屏幕上，交还时助手收到「我操作完了」
    late.start(o.title);
  });
  return n;
}
// 一次问几道题（多问题表单）：顶上一排小标签，一次看一题，选了自动到下一题；
// 带 show_if 的题，前面那题选的不是那项就划掉跳过；最后一页列出选了什么，点「提交」才交出去（「下载视频 · 只下载」）
function questionsBlock(question, qs) {
  const n = el(`<div class="assist-result ask-opts mq"></div>`);
  n.dataset.q = question;
  const picks = qs.map(() => null);
  let at = 0;  // 第几题；qs.length = 提交页
  const shown = () => {
    const on = [];
    qs.forEach((q, i) => {
      const c = q.show_if;
      on.push(!c || (on[c.question] && picks[c.question] != null && qs[c.question].options[picks[c.question]].title === c.answer));
    });
    return on;
  };
  const next = (from) => { const on = shown(); for (let i = from; i < qs.length; i++) if (on[i] && picks[i] == null) return i; return qs.length; };
  const draw = () => {
    const on = shown();
    // 划掉 = 前面那题答了、选的不是它要的那项（用不着）；前面还没答 = 还没轮到，普通灰色、点不了
    const skip = [];
    qs.forEach((q, i) => {
      const c = q.show_if;
      skip.push(!on[i] && !!c && (picks[c.question] != null || skip[c.question]));
    });
    const tabs = qs.map((q, i) => `<button type="button" data-ui="nav" data-tab="${i}" class="${i === at ? "on" : skip[i] ? "skip" : picks[i] != null ? "done" : ""}"${
      on[i] ? "" : " disabled"}>${on[i] && picks[i] != null && i !== at ? icon("check") : ""}${esc(q.header)}</button>`);
    const ready = qs.every((q, i) => !on[i] || picks[i] != null);
    tabs.push(`<button type="button" data-ui="nav" data-tab="${qs.length}" class="${at === qs.length ? "on" : ""}"${ready ? "" : " disabled"}>提交</button>`);
    let html = `<div class="mq-tabs">${tabs.join(`<em>›</em>`)}</div>`;
    if (at < qs.length) {
      const q = qs[at];
      const prev = qs.slice(0, at).map((_, i) => i).filter((i) => on[i]).pop();
      html += `<p>${esc(q.question)}</p><div class="ao-opts">${q.options.map((o, k) => `
        <button type="button" class="ao-opt${picks[at] === k ? " on" : ""}" data-ui="pick" data-pick="${k}"><b>${k + 1}</b><span>${esc(o.title)}${
          o.recommend ? `<i class="ao-rec">推荐</i>` : ""}${o.detail ? `<small>${esc(o.detail)}</small>` : ""}</span>${icon("chevron")}</button>`).join("")}
        <button type="button" class="ao-opt ao-other" data-ui="input" data-other><b>${icon("edit")}</b><span>其他<small>不是上面这些：直接打字说你想怎么做</small></span></button></div>${
        prev != null ? `<div class="mq-foot"><button type="button" class="mq-back" data-ui="nav" data-tab="${prev}">← 上一题</button></div>` : ""}`;
    } else {
      const skipped = qs.filter((q, i) => skip[i]).map((q) => `「${esc(q.header)}」`);
      html += `<p>就这么做？</p><div class="mq-sum">${qs.map((q, i) => on[i] ? `<button type="button" data-ui="nav" data-tab="${i}"><b>${esc(q.header)}</b><span>${
        esc(q.options[picks[i]].title)}</span></button>` : "").join("")}</div><div class="mq-foot"><span>${
        skipped.length ? `${skipped.join("")}不用答` : "点上面一项可以改"}</span><button type="button" class="btn primary" data-ui="pick" data-submit>提交</button></div>`;
    }
    n.innerHTML = html;
  };
  n.addEventListener("click", (e) => {
    if (n.dataset.q == null) return;
    if (e.target.closest("[data-other]")) return sayOther();
    const tab = e.target.closest("[data-tab]");
    if (tab && !tab.disabled) { at = Number(tab.dataset.tab); return draw(); }
    const b = e.target.closest("[data-pick]");
    if (b) {
      picks[at] = Number(b.dataset.pick);
      shown().forEach((on, i) => { if (!on) picks[i] = null; });  // 前面改了：用不着的题清掉
      at = next(at + 1) === qs.length ? next(0) : next(at + 1);
      return draw();
    }
    if (e.target.closest("[data-submit]")) {
      const on = shown();
      settleChoice(n);
      late.start(qs.flatMap((q, i) => on[i] ? [q.options[picks[i]].title] : []).join(" · "));
    }
  });
  draw();
  return n;
}
// 账号 / 密码 / 验证码：填的时候明文（看得清打对没有），填完不走对话，只交给这件事；
// 你那条画成小条（账号、验证码照写，密码是圆点），助手只拿到代号
function secretForm(n, b, kinds) {
  if (n.querySelector(".sec-form")) return n.querySelector(".sec-form input")?.focus();
  const f = el(`<form class="sec-form">${kinds.map((k) => `<label><span>${esc(k)}</span>
    <input name="${esc(k)}" autocomplete="off" spellcheck="false" autocapitalize="off"></label>`).join("")}
    <button type="submit" class="btn primary" data-ui="pick">填进去</button><small>只用在这个网站上，做完就忘</small></form>`);
  b.after(f);
  f.querySelector("input").focus();
  f.addEventListener("click", (e) => e.stopPropagation());
  f.addEventListener("submit", async (e) => {
    e.preventDefault();
    const values = Object.fromEntries(kinds.map((k) => [k, f.elements[k].value.trim()]).filter(([, v]) => v));
    const empty = kinds.find((k) => !f.elements[k].value.trim());
    if (empty) return f.elements[empty].focus();
    f.querySelector("button").disabled = true;
    try {
      await api("POST", "/api/assistant/secrets", { worker: S.run?.data?.worker || "", values });
      settleChoice(n);  // 你那条（小条）跟着状态画出来
    } catch (err) {
      f.querySelector("button").disabled = false;
      toast(err.message, true);
    }
  });
}
// 你给的保密内容：一样一个气泡（账号、验证码照写，密码只画圆点，不露长度）
const SECRET_ICON = { 账号: "user", 密码: "lock", 验证码: "shield" };
export function youLines(t) {
  const one = (html, text) => {
    const you = el(`<div class="assist-you"></div>`);
    if (html) { you.classList.add("sec"); you.innerHTML = html; } else you.textContent = text;
    return you;
  };
  if (!t?.secrets?.length) return [one("", t?.shown || t?.you || "")];
  return t.secrets.map((c) => one(`${icon(SECRET_ICON[c.kind] || "lock")}${esc(c.kind)}<b>${c.text ? esc(c.text) : "••••••"}</b>`));
}
// 选择题的「其他」：光标放进输入框、提示自己说；说完照常是回答（选择题跟着收成一问一答）
function sayOther() {
  const box = S.full && fsInput.offsetParent ? fsInput : input;
  clearSuggest();
  box.dataset.otherPh ??= box.placeholder;
  box.placeholder = "说说你想怎么做…";
  box.addEventListener("blur", () => {
    if (box.dataset.otherPh != null && !box.value) box.placeholder = box.dataset.otherPh;
    delete box.dataset.otherPh;
  }, { once: true });
  box.focus();
}
// 答过了（点的、打字回的都算）：选项收起来，只留问题那一句；你的回答照常作为你的一句话出现在下面
// 删除确认也一样：收成和它平时说话一样的灰色气泡
export function settleChoice(n) {
  const q = n.dataset.q;
  if (q == null) return;  // 已经收起过了（点了一下收一次，状态变了又来一次）
  delete n.dataset.q;
  n.className = "assist-result bub";
  n.textContent = q;
}

// ---------------- 记忆更新 ----------------
// 记忆里记下、改了、忘了什么：聊天里一张小卡片，每条一行（改了的把旧内容划掉），右上角去人格页管理
const MEMO_OP = { add: "记住", update: "改了", forget: "忘了" };
export function memoCard(changes) {
  const n = el(`<div class="assist-memo"></div>`);
  n.innerHTML = `<h5>${icon("brain")}记忆更新<a href="/persona?memory=about">管理记忆</a></h5>${changes.map((c) => `
    <div><b class="${esc(c.op)}">${MEMO_OP[c.op] || "记住"}</b><span>${c.op === "forget" ? `<s>${esc(toYou(c.content))}</s>`
      : esc(toYou(c.content))}${c.op === "update" && c.before ? ` <s>${esc(toYou(c.before))}</s>` : ""}</span></div>`).join("")}`;
  return n;
}
export function showMemo(changes) {
  if (!changes?.length) return;
  // 有事还在做（回答还没出来）：先留着，这件事的回答出来以后跟在回答下面
  const busy = Object.values(S.runs || {}).find((r) => active(r.data));
  if (busy) { (busy.memos ||= []).push(changes); return; }
  body.querySelector(".assist-empty")?.remove();
  const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  body.append(memoCard(changes));
  if (keep) body.scrollTop = body.scrollHeight;
}

// ---------------- 视频分析的结果卡片 ----------------
// 网格图 + 每个分镜的开始时间和说的话（原样）；总结是卡片后面单独的气泡；点网格图看大图（单个分镜 + 底下一排小图，顶上切「整体」）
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
function videoSummary(c) {
  if (!c.summary) return null;
  return el(`<div class="assist-result va-sum"><h4>总结</h4><p>${esc(c.summary.overall)}</p>
    ${c.summary.parts.map((x) => `<div class="va-seg"><b>${segLabel(x)}</b><span>${esc(x.text)}</span></div>`).join("")}</div>`);
}
// ---------------- 自动剪辑 ----------------
// 剪掉的每一类：叫法和颜色（时间条、各类几处、核对视图的列表都用这一份；后台的叫法在 live.EDIT_KINDS）
const EDIT_KINDS = {
  pause: ["停顿", "var(--teal)"], head: ["片头空白", "var(--teal)"], tail: ["片尾空白", "var(--teal)"],
  filler: ["语气词", "var(--orange)"], stutter: ["结巴", "var(--violet)"],
  filler_only: ["口头禅", "var(--info)"], hesitation: ["卡壳", "var(--warn)"], retake: ["说错重来", "var(--danger)"],
  fast_forward: ["快进", "var(--accent)"], idle: ["空闲", "var(--text-3)"], manual: ["你说剪掉的", "var(--danger)"], condense: ["不太重要的", "var(--violet)"],
  wait: ["等模型", "var(--text-3)"], retry: ["没成重来", "var(--danger)"], burst: ["连着操作加速", "var(--accent)"], loop: ["打转", "var(--warn)"],
};
const editKind = (k) => EDIT_KINDS[k] || [k, "var(--text-3)"];
const editSaved = (c) => Math.max(0, Math.round(c.duration || 0) - Math.round(c.kept || 0));  // 和卡片上两个时长相减对得上
// 结果卡片（设计图 A）：剪前 → 剪后、省多少；时间条上每一道是剪过的地方（颜色是类别）；各类几处；看剪后的 / 核对剪了哪里
function editCard(c) {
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
    if (location.pathname === "/videos") dispatchEvent(new CustomEvent("cw:play-edit", { detail: { id: c.id } }));
    else location.href = `/videos?edit=${encodeURIComponent(c.id)}`;
  });
  return n;
}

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

function videoCard(c) {
  const n = el(`<div class="assist-result va"></div>`);
  const shots = c.shots || [];
  const count = shots.filter((r) => !r.repeat).length;
  const pic = c.grids?.length ? `<button type="button" class="va-grid" data-ui="view" data-va="grid" title="看网格图"><img src="${briefUrl(c.grids[0])}" alt="网格图"></button>` : "";
  n.innerHTML = `<div class="va-h">分镜和文字稿<small><span class="va-name" title="${esc(c.title)}">${esc(c.title)}</span><span class="va-num">· ${count} 个分镜 · ${clockOf(c.seconds || 0)}</span></small></div>
    ${pic}${c.speech_ok === false ? `<p class="va-note">语音识别用不了，只有分镜画面</p>` : ""}
    <ol class="va-list" style="--nd:${String(Math.max(1, ...shots.map((r) => r.n || 0))).length}">${shots.map((r) => r.repeat  // 画面切回之前的镜头：不占序号，写明回到第几个，再接这段说的话
      ? `<li class="re"><b title="画面回到镜头 ${esc(r.n)}">↺</b><span><small>${clockOf(r.start || 0)}</small><em>回到镜头 ${esc(r.n)}</em>${r.text ? `：${esc(r.text)}` : ""}</span></li>`
      : `<li><b>${esc(r.n)}</b><span><small>${clockOf(r.start || 0)}</small>${shotSaid(r)}</span></li>`).join("")}</ol>`;
  n.addEventListener("click", (e) => {  // 点网格图打开查看器（在文件夹中显示在视频页的播放窗口里）
    const b = e.target.closest("[data-va]");
    if (b) late.viewImages(c, b.dataset.va, 0);
  });
  return n;
}
