// 控制步骤：判断、重复、结束、AI 操作。步骤还是一条平铺的列表，里面的步骤用 inside 记外面那一步的编号，紧跟在它后面。
// 运行在 automation/runner.py 和 automation/control.py。
const CTRL = {
  if: { icon: "diamond", name: "判断" },
  repeat: { icon: "loop", name: "重复" },
  end: { icon: "stop", name: "结束" },
  ai: { icon: "star4", name: "AI 操作" },
};
const isCtrl = (s) => !!s && s.action in CTRL;
const isBox = (s) => !!s && (s.action === "if" || s.action === "repeat");
const CTRL_BASE = {
  if: { action: "if", delay_after: 0, cond: { has: true, text: "" } },
  repeat: { action: "repeat", delay_after: 0, until: "end", minutes: 15, times: 20, cond: { has: true, text: "" }, max_times: 200, open: true },
  end: { action: "end", delay_after: 0, reason: "", bad: true },
  ai: { action: "ai", delay_after: 0, goal: "", done_text: "", max_steps: 8 },
};

// 第 i 步连同它里面的所有步骤，最后一步的下标
function blockEnd(steps, i) {
  const ids = new Set([steps[i].id]);
  let end = i;
  for (let k = i + 1; k < steps.length && ids.has(steps[k].inside); k++) {
    ids.add(steps[k].id);
    end = k;
  }
  return end;
}
function parentsOf(steps, s) {
  const out = [];
  for (let id = s.inside; id;) {
    const p = steps.find((x) => x.id === id);
    if (!p || out.includes(p)) break;
    out.push(p);
    id = p.inside;
  }
  return out;
}
const untilText = (s) => ({
  end: "滚不动了",
  time: `满 ${s.minutes} 分钟`,
  count: `做够 ${s.times} 次`,
  see: `${s.cond?.has === false ? "没有" : "出现"}「${s.cond?.text || "…"}」`,
})[s.until] || "滚不动了";
function ctrlSummary(s) {
  if (s.action === "if") return `如果${s.cond?.has === false ? "没有" : "有"}「${s.cond?.text || "…"}」`;
  if (s.action === "repeat") return s.until === "count" ? `重复，${untilText(s)}` : `重复，直到${untilText(s)}`;
  if (s.action === "end") return s.reason ? `结束，因为${s.reason}` : "结束";
  return s.goal ? `AI 操作：${s.goal}` : "AI 操作（还没写要做什么）";
}
// 没填好的地方：说清要做什么，点一下直接去填
function ctrlProblems(s, steps, i) {
  const out = [];
  const fill = (path) => [["去填", `ctl-edit:${path}`]];
  if (s.action === "if" && !s.cond?.text) out.push(["还没写要找什么", "写上画面上要找的那段字，有它才做里面的步骤。", fill("cond.text")]);
  if (s.action === "repeat" && s.until === "see" && !s.cond?.text) out.push(["还没写看到什么就停", "写上画面上的那段字，看到它就不再重复。", fill("cond.text")]);
  if (s.action === "ai" && !s.goal) out.push(["还没写要 AI 做什么", "用一句话写清楚，比如：在结果里选中 {地点}。", fill("goal")]);
  if (s.action === "repeat" && steps.slice(i + 1, blockEnd(steps, i) + 1).some((x) => x.sends)) out.push(["「重复」里面有「发送」", "会把一样的话一遍遍发出去，这样不能运行。把发送的那几步挪到「重复」外面。", []]);
  if (isBox(s) && blockEnd(steps, i) === i) out.push(["里面还没有步骤", "右键这一行，选「在后面添加」，步骤就会放进里面。", []]);
  return out;
}

const CTL = { edit: null, pick: null, count: null };
const getPath = (o, path) => path.split(".").reduce((x, k) => x?.[k], o);
function setPath(o, path, v) {
  const keys = path.split(".");
  let x = o;
  for (const k of keys.slice(0, -1)) x = x[k] ||= {};
  x[keys[keys.length - 1]] = v;
}
const ctlClose = () => { CTL.edit = null; };

function ctlNow(s) {
  const c = s.cond;
  if (!c?.text || CTL.count == null) return "";
  const found = CTL.count > 0;
  const met = found === (c.has !== false);
  const then = s.action === "repeat" ? (met ? "现在就会停" : "会接着重复") : (met ? "会往下做" : "会跳过");
  return `<div class="ctl-now ${met ? "" : "no"}"><i></i><span>现在${found ? `有 <b>${CTL.count} 处</b>` : "没有"}，${then}</span></div>`;
}

// 控制步骤的面板：和别的步骤一样是一行一项的表单（标签在上，下面按钮 / 输入框），不把输入框塞进句子里
const ctlSeg = (opts, tone = "") => `<div class="seg ctl-seg ${tone}">${opts.map(([v, t, on]) => `<button type="button" class="${on ? "on" : ""}" data-ui="input" data-tok-set="${v}">${escapeHtml(t)}</button>`).join("")}</div>`;
const ctlBox = (s, path, hint, rows = 1) => (rows > 1
  ? `<textarea class="input ctl-area" rows="${rows}" data-tok-text="${path}" placeholder="${escapeHtml(hint)}">${escapeHtml(getPath(s, path) || "")}</textarea>`
  : `<input type="text" class="input ctl-area" data-tok-text="${path}" value="${escapeHtml(getPath(s, path) || "")}" placeholder="${escapeHtml(hint)}">`);
const ctlPickBtn = (path) => (CTL.pick === path
  ? `<span class="loc-status info">在左边画面上点一段字</span>`
  : `<button type="button" class="btn sm" data-ui="input" data-tok-pick="${path}">${icon("pointer")}在画面上选</button>`);
// 在哪看 + 有没有 + 要找的字：判断和「重复直到看到某段字」共用
function condFields(s, has, hasNot, hint) {
  const c = s.cond || {};
  return field("在哪看", ctlSeg([["where:screen", "这一屏", !c.region], ["where:region", c.region ? "框的这块" : "框一块区域", !!c.region]]))
    + field("条件", ctlSeg([["has:1", has, c.has !== false], ["has:0", hasNot, c.has === false]]))
    + `<label>要找的字</label><div class="row ctl-find">${ctlBox(s, "cond.text", hint)}${ctlPickBtn("cond.text")}</div>${ctlNow(s)}`;
}
function ctrlFields(s) {
  const more = [];
  const note = ["备注", `<input type="text" class="input" data-f="note" value="${escapeHtml(s.note || "")}" placeholder="可选" style="flex:1">`];
  let html = "";
  if (s.action === "if") {
    html = condFields(s, "有", "没有", "比如 Sign in");
    more.push(["否则", `<button type="button" class="btn sm" data-ui="input" data-ctl-else>${icon("plus")}加「否则」要做的步骤</button>`, "不满足条件时要做的事；不加就什么都不做，接着往下"], note);
  } else if (s.action === "repeat") {
    const until = s.until || "end";
    html = field("一直重复，直到", ctlSeg([["until:end", "滚不动了", until === "end"], ["until:time", "满多久", until === "time"], ["until:count", "做够多少次", until === "count"], ["until:see", "看到某段字", until === "see"]]));
    if (until === "time") html += field("多久", `${num("minutes", s.minutes ?? 15, 1)}<span class="muted">分钟</span>`);
    if (until === "count") html += field("多少次", `${num("times", s.times ?? 20, 1)}<span class="muted">次</span>`);
    if (until === "see") html += condFields(s, "出现", "没有了", "看到这段字就停");
    if (until === "end" || until === "see") more.push(["最多", `<input type="number" class="input num" data-f="max_times" data-t="num" min="1" value="${s.max_times ?? 200}"><span class="muted">次，防止一直停不下来</span>`]);
    more.push(note);
  } else if (s.action === "end") {
    html = `<label>结束的原因</label>${ctlBox(s, "reason", "写一句为什么到这里就结束，运行记录里会显示", 3)}`
      + field("这样结束算", ctlSeg([["bad:0", "正常结束", s.bad === false], ["bad:1", "出问题", s.bad !== false]], s.bad === false ? "ok" : "bad"));
    more.push(note);
  } else {
    html = `<label>让 AI 做什么</label>${ctlBox(s, "goal", "比如 把弹出的广告关掉", 3)}`
      + `<label>看到什么就接着往下</label><div class="row ctl-find">${ctlBox(s, "done_text", "写做完后会出现的字，更准；可以不填")}${ctlPickBtn("done_text")}</div>`;
    more.push(["最多", `<input type="number" class="input num" data-f="max_steps" data-t="num" min="1" value="${s.max_steps ?? 8}"><span class="muted">步，做不到就停下告诉你</span>`], note);
  }
  return { html: `<div class="fields ctl-form">${html}</div>`, more };
}

// 判断、重复的条件：现在的画面上有几处。「展开 N 条回复」的 N 代表任意数字
function ctlPattern(text) {
  const clean = text.replace(/\s+/g, "");
  return new RegExp(clean.split("N").map((x) => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\d+"), "i");
}
function syncCond(s) {
  const text = s?.cond?.text;
  if (!text || !isBox(s) || S.frame === "shot" || !S.shownUrl) return void (CTL.count = null);
  const key = `${S.id}|${S.shownUrl}|${text}`;
  if (CTL.key === key) return;
  CTL.key = key;
  CTL.count = null;
  api("GET", `/api/workflows/${S.id}/texts?${new URLSearchParams(Object.entries(frameParams()).filter(([, v]) => v != null))}`).then((d) => {
    if (CTL.key !== key) return;
    const re = ctlPattern(text);
    CTL.count = d.boxes.filter((b) => re.test(b.text.replace(/\s+/g, ""))).length;
    renderStepPane();
  }).catch(() => {});  // 文字识别没装好：不显示这一行，不影响编辑
}

function ctlSet(v) {
  const [what, val] = v.split(":");
  ctlClose();
  if (what === "where" && val === "region") return setAnchorMode(true, "condRegion");
  mutate((sc) => {
    const st = sc.steps[S.selected];
    if (what === "where") { if (st.cond) delete st.cond.region; }
    else if (what === "has") (st.cond ||= {}).has = val === "1";
    else if (what === "bad") st.bad = val === "1";
    else if (what === "until") {
      st.until = val;
      if (val === "see" && !st.cond?.text) CTL.edit = "cond.text";
    }
  });
  ctlFocus();
}
function ctlCommit(el) {
  const path = el.dataset.tokText;
  const v = el.type === "number" ? Math.max(1, +el.value || 1) : el.value.trim();
  CTL.edit = null;
  if (v === "" && path !== "done_text") return renderStepPane();  // 空着 = 不改（「看到什么就接着往下」可以不填）
  if (getPath(S.workflow.steps[S.selected], path) === v) return renderStepPane();
  mutate((sc) => setPath(sc.steps[S.selected], path, v));
}
function ctlFocus() {
  const el = (CTL.edit && $(`#pane-step [data-tok-text="${CTL.edit}"]`)) || $("#pane-step [data-tok-text]");
  if (el) { el.focus(); el.select(); }
}
function setCondRegion(r) {
  setAnchorMode(false);
  mutate((sc) => { (sc.steps[S.selected].cond ||= {}).region = { x: r.x, y: r.y, w: r.w, h: r.h }; });
}
// 「否则」的步骤放在这个判断的最后面
function addElse() {
  const i = S.selected;
  addStep("click", blockEnd(S.workflow.steps, i) + 1, { inside: S.workflow.steps[i].id, other: true });
}

document.addEventListener("DOMContentLoaded", () => {
  const pane = $("#pane-step");
  pane.addEventListener("click", (e) => {
    const fix = e.target.closest('[data-fix^="ctl-edit:"]');
    if (fix) {
      e.stopPropagation();
      CTL.edit = fix.dataset.fix.slice(9);
      renderStepPane();
      return ctlFocus();
    }
    const t = e.target.closest("[data-tok-set],[data-tok-pick],[data-ctl-else]");
    if (!t) return;
    e.stopPropagation();
    if (t.dataset.tokSet) ctlSet(t.dataset.tokSet);
    else if (t.dataset.tokPick) { CTL.pick = t.dataset.tokPick; S.pickText = S.selected; CTL.edit = null; render(); }
    else addElse();
  }, true);
  $("#step-list").addEventListener("click", (e) => {
    const b = e.target.closest("[data-fold]");
    if (!b) return;
    e.stopPropagation();
    const s = S.workflow.steps[+b.dataset.fold];
    s.open = s.open === false;  // 只是收起展开，不算一次修改，不进撤销
    S.dirty = true;
    renderSteps();
    scheduleSave();
  }, true);
  pane.addEventListener("mousedown", (e) => {  // 点「在画面上选」时别先提交，免得面板重画按钮没了
    if (e.target.closest("[data-tok-pick]")) e.preventDefault();
  });
  pane.addEventListener("focusout", (e) => {  // 回车、点别处都保存，Esc 才是不改
    if (!e.target.dataset.tokText || e.target.dataset.cancel) return;
    ctlCommit(e.target);
  });
  pane.addEventListener("keydown", (e) => {
    if (!e.target.dataset?.tokText) return;
    e.stopPropagation();
    if (e.key === "Enter") { e.target.dataset.ok = "1"; e.target.blur(); }
    if (e.key === "Escape") { e.target.dataset.cancel = "1"; CTL.edit = null; renderStepPane(); }
  });
});
