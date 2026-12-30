// 选择题：选项、一次问几道、删除确认、「其他」自己说，答过就收起
import { secretForm } from "./cards.js";
import { diffHtml } from "./diff-view.js";
import { clearSuggest, start } from "./composer.js";
import { el, esc, S } from "./core.js";
import { body, fsInput, input } from "./dom.js";
import { publishCard, settle as settlePublish } from "./publish-card.js";
import { takeOver } from "./takeover.js";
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
    start(options[Number(b.dataset.pick)].title);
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
// 扫码登录：登录页上的二维码放在问题下面；扫好了盖一层「在手机上点确认」，换了新码图跟着换
const QR_STATE = { scanned: `<span class="aq-over"><i>✓</i>扫好了<br>在手机上点确认</span>` };
function qrHtml(q) {
  return `<div class="ask-qr" data-n="${q.n}"><span class="aq-pic"><img src="${esc(q.pic)}" alt="登录二维码">${QR_STATE[q.state] || ""}</span>
    <span class="aq-say"><span>用手机上这个网站的 App 扫一扫</span><small>扫完在手机上点「确认登录」</small>
    <span class="aq-tm">${q.state === "scanned" ? "等你在手机上确认" : "过期了我会自动换一张"}</span></span></div>`;
}
export function syncQr(n, q) {
  const old = n?.querySelector(".ask-qr");
  if (!old || !q) return;
  if (old.dataset.n === String(q.n) && !!old.querySelector(".aq-over") === (q.state === "scanned")) return;
  old.replaceWith(el(qrHtml(q)));
}
// 动手改文件前问你：把要改的几行放在问题下面，看清楚再点
const askDiff = (files) => files.map((f) => `<div class="ask-diff">${files.length > 1 ? `<b>${esc(f.path.split(/[\\/]/).pop())}</b>` : ""}${diffHtml(f.path, f.lines)}${
  f.cut > 0 ? `<p class="ag-cut">还有 ${f.cut} 行没列</p>` : ""}</div>`).join("");
export function choiceBlock(question, options, qr = null) {
  if (options[0]?.danger) return deleteBlock(question, options);
  if (options[0]?.publish) { const c = publishCard(options[0].publish, { asking: true }); c.dataset.q = question; return c; }
  const n = el(`<div class="assist-result ask-opts"></div>`);
  n.dataset.q = question;
  n.innerHTML = `<p>${esc(question)}</p>${qr ? qrHtml(qr) : ""}${askDiff(options[0]?.diff || [])}<div class="ao-opts">${options.map((o, i) => `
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
    start(o.title);
  });
  return n;
}
// 一次问几道题（多问题表单）：顶上一排小标签，一次看一题，选了自动到下一题；
// 带 show_if 的题，前面那题选的不是那项就划掉跳过；最后一页列出选了什么，点「提交」才交出去（「下载视频 · 只下载」）
export function questionsBlock(question, qs) {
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
      start(qs.flatMap((q, i) => on[i] ? [q.options[picks[i]].title] : []).join(" · "));
    }
  });
  draw();
  return n;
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
  if (n.classList.contains("assist-publish")) return settlePublish(n);  // 发布的那张：内容留着，只收按钮
  delete n.dataset.q;
  n.className = "assist-result bub";
  n.textContent = q;
}
