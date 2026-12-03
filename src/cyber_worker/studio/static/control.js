// 控制步骤：判断、重复、结束、AI 操作。步骤还是一条平铺的列表，里面的步骤用 inside 记外面那一步的编号，紧跟在它后面。
// 面板就是一句话，点带虚线的词改。运行逻辑还没做（runner 会拒绝运行并说明）。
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
  if (s.action === "ai" && !s.done_text) out.push(["还没写看到什么算做完", "写上做完以后画面上会出现的字，看到它就接着往下。", fill("done_text")]);
  if (isBox(s) && blockEnd(steps, i) === i) out.push(["里面还没有步骤", "右键这一行，选「在后面添加」，步骤就会放进里面。", []]);
  return out;
}

const CTL = { open: null, edit: null, pick: null, count: null };
const getPath = (o, path) => path.split(".").reduce((x, k) => x?.[k], o);
function setPath(o, path, v) {
  const keys = path.split(".");
  let x = o;
  for (const k of keys.slice(0, -1)) x = x[k] ||= {};
  x[keys[keys.length - 1]] = v;
}
const ctlClose = () => { CTL.open = null; CTL.edit = null; };

// 带虚线的词：选项
function ctlChoice(name, label, options, key = false) {
  const open = CTL.open === name;
  return `<span class="ctl-dd"><button type="button" class="ctl-tok ${key ? "key" : ""}" data-ui="input" data-tok="${name}">${escapeHtml(label)}</button>${open
    ? `<div class="menu dd-pop" role="listbox">${options.map(([v, t, on]) => `<button type="button" class="ctx-item dd-item ${on ? "on" : ""}" data-ui="input" data-tok-set="${v}"><span>${escapeHtml(t)}</span></button>`).join("")}</div>` : ""}</span>`;
}
// 带虚线的词：直接改的字
function ctlText(s, path, hint, key = true, type = "text") {
  const v = getPath(s, path);
  if (CTL.edit === path) {
    return `<input class="ctl-input ${type === "number" ? "num" : ""}" type="${type}" min="1" data-tok-text="${path}" value="${escapeHtml(String(v ?? ""))}" placeholder="${escapeHtml(hint)}">`;
  }
  return `<button type="button" class="ctl-tok ${key ? "key" : ""} ${v === "" || v == null ? "empty" : ""}" data-ui="input" data-tok-edit="${path}">${escapeHtml(String(v === "" || v == null ? hint : v))}</button>`;
}
function condSay(s) {
  const c = s.cond || {};
  return ctlChoice("where", c.region ? "框的这块" : "这一屏",
    [["where:screen", "这一屏", !c.region], ["where:region", "框一块区域", !!c.region]]);
}
function ctlNow(s) {
  const c = s.cond;
  if (!c?.text || CTL.count == null) return "";
  const found = CTL.count > 0;
  const met = found === (c.has !== false);
  const then = s.action === "repeat" ? (met ? "现在就会停" : "会接着重复") : (met ? "会往下做" : "会跳过");
  return `<div class="ctl-now ${met ? "" : "no"}"><i></i><span>现在${found ? `有 <b>${CTL.count} 处</b>` : "没有"}，${then}</span></div>`;
}
const ctlPick = (path) => (CTL.pick === path
  ? `<div class="ctl-pick"><span class="loc-status info">在左边画面上点一段字</span></div>`
  : `<div class="ctl-pick"><button type="button" class="btn sm" data-ui="input" data-tok-pick="${path}">${icon("pointer")}在画面上选</button></div>`);

function ctrlFields(s) {
  const more = [];
  const note = ["备注", `<input type="text" class="input" data-f="note" value="${escapeHtml(s.note || "")}" placeholder="可选" style="flex:1">`];
  let say = "";
  let below = "";
  if (s.action === "if") {
    say = `如果${condSay(s)}${ctlChoice("has", s.cond?.has === false ? "没有" : "有", [["has:1", "有", s.cond?.has !== false], ["has:0", "没有", s.cond?.has === false]])}${ctlText(s, "cond.text", "点这里写要找的字")}`;
    if (CTL.edit === "cond.text" || CTL.pick === "cond.text") below += ctlPick("cond.text");
    below += ctlNow(s);
    more.push(["否则", `<button type="button" class="btn sm" data-ui="input" data-ctl-else>${icon("plus")}加「否则」要做的步骤</button>`, "不满足条件时要做的事；不加就什么都不做，接着往下"], note);
  } else if (s.action === "repeat") {
    const pick = ctlChoice("until", { end: "滚不动了", time: "满多久", count: "做够多少次", see: "看到某段字" }[s.until] || "滚不动了",
      [["until:end", "滚不动了", s.until === "end"], ["until:time", "满多久", s.until === "time"], ["until:count", "做够多少次", s.until === "count"], ["until:see", "看到某段字", s.until === "see"]], s.until === "end");
    say = `一直重复，直到${pick}`;
    if (s.until === "time") say = `一直重复，直到${pick}${ctlText(s, "minutes", "15", true, "number")}分钟`;
    if (s.until === "count") say = `一直重复，直到${pick}${ctlText(s, "times", "20", true, "number")}次`;
    if (s.until === "see") {
      say = `一直重复，直到${pick}<br>${condSay(s)}${ctlChoice("has", s.cond?.has === false ? "没有了" : "出现", [["has:1", "出现", s.cond?.has !== false], ["has:0", "没有了", s.cond?.has === false]])}${ctlText(s, "cond.text", "点这里写那段字")}`;
      if (CTL.edit === "cond.text" || CTL.pick === "cond.text") below += ctlPick("cond.text");
      below += ctlNow(s);
    }
    more.push(["最多", `<input type="number" class="input num" data-f="max_times" data-t="num" min="1" value="${s.max_times ?? 200}"><span class="muted">次，防止一直停不下来</span>`], note);
  } else if (s.action === "end") {
    say = `到这里结束，因为${ctlText(s, "reason", "点这里写原因")}，算${ctlChoice("bad", s.bad === false ? "正常结束" : "出问题", [["bad:1", "出问题", s.bad !== false], ["bad:0", "正常结束", s.bad === false]])}`;
    more.push(note);
  } else {
    say = `让 AI${ctlText(s, "goal", "点这里写要做什么")}<br>看到${ctlText(s, "done_text", "点这里写", false)}就接着往下`;
    if (CTL.edit === "done_text" || CTL.pick === "done_text") below += ctlPick("done_text");
    more.push(["最多", `<input type="number" class="input num" data-f="max_steps" data-t="num" min="1" value="${s.max_steps ?? 8}"><span class="muted">步，做不到就停下告诉你</span>`], note);
  }
  return { html: `<div class="ctl-say">${say}</div>${below}`, more };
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
  api("GET", `/api/flows/${S.id}/texts?${new URLSearchParams(Object.entries(frameParams()).filter(([, v]) => v != null))}`).then((d) => {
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
  if (v === "") return renderStepPane();  // 空着 = 不改
  if (getPath(S.flow.steps[S.selected], path) === v) return renderStepPane();
  mutate((sc) => setPath(sc.steps[S.selected], path, v));
}
function ctlFocus() {
  const el = $("#pane-step [data-tok-text]");
  if (el) { el.focus(); el.select(); }
}
function setCondRegion(r) {
  setAnchorMode(false);
  mutate((sc) => { (sc.steps[S.selected].cond ||= {}).region = { x: r.x, y: r.y, w: r.w, h: r.h }; });
}
// 「否则」的步骤放在这个判断的最后面
function addElse() {
  const i = S.selected;
  addStep("click", blockEnd(S.flow.steps, i) + 1, { inside: S.flow.steps[i].id, other: true });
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
    const t = e.target.closest("[data-tok],[data-tok-set],[data-tok-edit],[data-tok-pick],[data-ctl-else]");
    if (!t) return;
    e.stopPropagation();
    if (t.dataset.tok) { CTL.open = CTL.open === t.dataset.tok ? null : t.dataset.tok; CTL.edit = null; renderStepPane(); }
    else if (t.dataset.tokSet) ctlSet(t.dataset.tokSet);
    else if (t.dataset.tokEdit) { CTL.open = null; CTL.edit = t.dataset.tokEdit; renderStepPane(); ctlFocus(); }
    else if (t.dataset.tokPick) { CTL.pick = t.dataset.tokPick; S.pickText = S.selected; CTL.edit = null; render(); }
    else addElse();
  }, true);
  $("#step-list").addEventListener("click", (e) => {
    const b = e.target.closest("[data-fold]");
    if (!b) return;
    e.stopPropagation();
    const s = S.flow.steps[+b.dataset.fold];
    s.open = s.open === false;  // 只是收起展开，不算一次修改，不进撤销
    S.dirty = true;
    renderSteps();
    scheduleSave();
  }, true);
  pane.addEventListener("mousedown", (e) => {  // 点「在画面上选」时别先提交，免得面板重画按钮没了
    if (e.target.closest("[data-tok-pick]")) e.preventDefault();
  });
  pane.addEventListener("focusout", (e) => {  // 回车、点别处都保存，Esc 才是不改
    if (!e.target.dataset.tokText) return;
    if (CTL.edit != null || e.target.dataset.ok) ctlCommit(e.target);
  });
  pane.addEventListener("keydown", (e) => {
    if (!e.target.dataset?.tokText) return;
    e.stopPropagation();
    if (e.key === "Enter") { e.target.dataset.ok = "1"; e.target.blur(); }
    if (e.key === "Escape") { CTL.edit = null; renderStepPane(); }
  });
  document.addEventListener("mousedown", (e) => {
    if (CTL.open && !e.target.closest(".ctl-dd")) { CTL.open = null; renderStepPane(); }
  });
});
