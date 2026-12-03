// 审核页：模型拟的回复一条条看，可以改，确认后才发（交给助手去发，发之前照样核对对象）。
let ITEMS = [];  // 待审队列里的（/api/review）
const DONE = { pending: undefined, approved: "sending", sending: "sending", sent: "sent", failed: "failed", rejected: "no" };

function ago(at) {
  const min = Math.round((Date.now() - new Date(at).getTime()) / 60000);
  if (!Number.isFinite(min)) return "";
  if (min < 1) return "刚刚";
  if (min < 60) return `${min} 分钟前`;
  if (min < 60 * 24) return `${Math.round(min / 60)} 小时前`;
  return `${Math.round(min / 60 / 24)} 天前`;
}

function fromServer(r) {
  return { id: r.id, who: r.to || "（没写对象）", where: r.app || "", when: ago(r.created_at), said: r.said || "",
    why: r.why || "", reply: r.draft, draft: r.final || undefined, done: DONE[r.status], reason: r.reason,
    result: r.result, changed: r.edited };
}

async function load() {
  try {
    const got = await api("GET", "/api/review");
    const keep = new Map(ITEMS.map((i) => [i.id, i.draft]));  // 正在改的字不被刷新冲掉
    ITEMS = [...got.todo, ...got.sent, ...got.no].map(fromServer);
    for (const i of ITEMS) if (!i.done && keep.has(i.id) && keep.get(i.id) !== undefined) i.draft = keep.get(i.id);
    if (S.at == null || !ITEMS.some((i) => i.id === S.at)) S.at = todo()[0]?.id ?? ITEMS[0]?.id ?? null;
  } catch (e) {
    toast(advise(e) || "读不到待审队列", true);
  }
  save();
  render(document.activeElement?.id === "rv-reply");
}
const REASONS = [["不该回", "这类以后别挑出来"], ["不像我", "这种说法以后别用"], ["跳过", "只是这条先不回"]];
const S = { tab: "todo", at: null, refusing: false };

const esc = (s) => { const d = document.createElement("div"); d.textContent = s; return d.innerHTML; };
const todo = () => ITEMS.filter((i) => !i.done);
const inTab = () => ITEMS.filter((i) => (S.tab === "todo" ? !i.done : S.tab === "sent" ? ["sent", "sending", "failed"].includes(i.done) : i.done === "no"));

function save() {
  sessionStorage.setItem("cw.sample.review", String(todo().length));
}

function itemHtml(i) {
  const tail = i.done === "sent" ? (i.changed ? "改过后发送" : "已发送") : i.done === "sending" ? "正在发送…"
    : i.done === "failed" ? "没发成" : i.done === "no" ? i.reason : i.when;
  return `<button class="rv-item ${i.id === S.at ? "on" : ""}" type="button" data-ui="nav" data-id="${i.id}">
    <span class="rv-who"><span class="rv-avatar">${esc(i.who[0])}</span>${esc(i.who)}<small>${esc(tail)}</small></span>
    <span class="rv-said">${esc(i.said)}</span></button>`;
}

function detailHtml(i) {
  if (!i) {
    return `<div class="rv-empty">${S.tab === "todo" ? QUIPS.pick(QUIPS.reviewDone) : "这里还没有内容"}</div>`;
  }
  const locked = !!i.done;
  const actions = locked
    ? `<div class="rv-result">${i.done === "sent" ? `${icon("check")}已发送${i.result ? `：${esc(i.result)}` : ""}` : i.done === "sending" ? `${icon("spark")}交给助手去发了，正在发…` : i.done === "failed" ? `${icon("minus")}没发成：${esc(i.result || "原因不明")}` : `${icon("minus")}没回：${esc(i.reason)}`}</div>`
    : S.refusing
      ? `<div class="rv-refuse"><span>为什么不回？</span>${REASONS.map(([r, tip]) => `<button class="btn sm" type="button" data-command="review.skip" data-args='{"id":${i.id},"reason":"${r}"}' title="${tip}">${r}</button>`).join("")}<span class="grow"></span><button class="btn sm ghost" type="button" data-ui="close" data-cancel>取消</button></div>`
      : `<div class="rv-acts"><button class="btn primary" type="button" data-command="review.send" data-args='{"id":${i.id}}'>确认发送<kbd>${navigator.platform.includes("Mac") ? "⌘" : "Ctrl+"}↵</kbd></button><span class="grow"></span><button class="btn" type="button" data-ui="toggle" data-refuse>不回<kbd>N</kbd></button><button class="btn ghost" type="button" data-ui="nav" data-next>下一条 ›</button></div>`;
  return `<div class="rv-context">${esc(i.where)} · ${esc(i.when)}</div>
    <div class="rv-quote"><span class="rv-avatar lg">${esc(i.who[0])}</span><div><b>${esc(i.who)}</b><p>${esc(i.said)}</p></div></div>
    <div class="rv-why">${icon("spark")}${esc(i.why)}</div>
    <label class="rv-label" for="rv-reply">拟的回复${locked ? "" : "（可以直接改）"}</label>
    <textarea class="rv-reply" id="rv-reply" rows="3" ${locked ? "readonly" : ""}>${esc(i.draft ?? i.reply)}</textarea>
    ${actions}`;
}

function render(keepFocus = false) {
  const list = inTab();
  if (!list.some((i) => i.id === S.at)) S.at = list[0]?.id ?? null;
  const cur = ITEMS.find((i) => i.id === S.at);
  const count = (f) => ITEMS.filter(f).length;
  const left = todo().length;
  $("#review-main").innerHTML = `<div class="rv-head"><h1>审核</h1><p>${left ? `还有 ${left} 条等你决定` : "都处理完了"}</p><span class="grow"></span>
      <div class="seg rv-tabs" role="tablist">${[["todo", `待处理 ${left}`], ["sent", `已发送 ${count((i) => ["sent", "sending", "failed"].includes(i.done))}`], ["no", `没回 ${count((i) => i.done === "no")}`]].map(([k, t]) => `<button type="button" role="tab" data-ui="nav" class="${S.tab === k ? "active on" : ""}" aria-selected="${S.tab === k}" data-tab="${k}">${t}</button>`).join("")}</div></div>
    <div class="rv-body"><div class="rv-list">${list.map(itemHtml).join("") || `<div class="rv-empty">没有内容</div>`}</div>
      <section class="rv-detail">${detailHtml(cur)}</section></div>`;
  if (keepFocus) document.getElementById("rv-reply")?.focus();
}

function move(step) {
  const list = inTab();
  const i = list.findIndex((x) => x.id === S.at);
  const next = list[(i + step + list.length) % list.length];
  if (next) { S.at = next.id; S.refusing = false; render(); }
}

function finish(i, patch, msg) {
  const list = inTab();
  const after = list[list.indexOf(i) + 1] || list[list.indexOf(i) - 1];
  Object.assign(i, patch);
  S.at = after?.id ?? null;
  S.refusing = false;
  save();
  render();
  toast(msg, "info");
}

// 确认发送（review.send）、不回（review.skip）：按钮和助手走同一条命令；页面上做的再记下你改了什么（人格学说话的样子）
Commands.on("review.send", async (args) => {
  const i = ITEMS.find((x) => x.id === Number(args.id));
  if (!i || i.done) return "";
  const text = String(args.text ?? i.draft ?? i.reply).trim();
  if (!text) throw new Error("回复是空的：写点什么，或者点「不回」");
  await Commands.server("review.send", { id: i.id, text });
  Growth.reviewed(i.reply, text, i.who);
  finish(i, { done: "sending", changed: text !== i.reply }, "交给助手去发了，发之前它会再核对一遍对象");
  load();
  return "";
});
Commands.on("review.skip", async (args) => {
  const cur = ITEMS.find((x) => x.id === Number(args.id));
  if (!cur || cur.done) return "";
  const reason = args.reason || "跳过";
  await Commands.server("review.skip", { id: cur.id, reason });
  if (reason === "不像我") Growth.reviewed(cur.reply, null, cur.who);
  finish(cur, { done: "no", reason }, reason === "不像我" ? QUIPS.pick(QUIPS.notLikeMe) : `记下了：${reason}`);
  return "";
});
const send = () => { if (S.at != null) Commands.run("review.send", { id: S.at }).catch((e) => toast(advise(e) || e.message, true)); };

$("#review-main").addEventListener("click", (e) => {
  const t = e.target.closest("button");
  if (!t) return;
  if (t.dataset.tab) { S.tab = t.dataset.tab; S.refusing = false; render(); }
  else if (t.dataset.id) { S.at = Number(t.dataset.id); S.refusing = false; render(); }
  else if (t.hasAttribute("data-refuse")) { S.refusing = true; render(); }
  else if (t.hasAttribute("data-cancel")) { S.refusing = false; render(); }
  else if (t.hasAttribute("data-next")) move(1);
});
$("#review-main").addEventListener("input", (e) => {
  if (e.target.id !== "rv-reply") return;
  ITEMS.find((x) => x.id === S.at).draft = e.target.value;
});
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && S.tab === "todo") { e.preventDefault(); send(); return; }
  if (e.target.matches("input, textarea, select")) return;
  if (S.tab === "todo" && (e.key === "n" || e.key === "N")) { S.refusing = true; render(); }
  if (e.key === "ArrowDown" || e.key === "j") { e.preventDefault(); move(1); }
  if (e.key === "ArrowUp" || e.key === "k") { e.preventDefault(); move(-1); }
  if (e.key === "Escape" && S.refusing) { S.refusing = false; render(); }
});

connectEvents((ev) => { if (ev.type === "settings") Settings.applyRemote(ev); });
hydrateIcons();
render();
load();
setInterval(() => { if (ITEMS.some((i) => i.done === "sending") || !document.hidden) load(); }, 3000);  // 发送结果自己刷出来

function startTour() {
  Tour.start([
    { el: ".rv-list", title: "一条条看", body: "等你决定的回复都在这里。点一条看详情，也可以按 ↑ ↓ 切换。" },
    { el: ".rv-reply", title: "可以直接改", body: "这是拟好的回复，不满意就直接改，改完再发。" },
    { el: ".rv-acts", title: "发送或不回", body: "确认没问题就点确认发送。不想回就点不回，选一个原因，以后它会学着改。" },
  ], "cw.tour.review");
}
Commands.on("page.tour", () => { startTour(); return ""; });
if (!Tour.seen("cw.tour.review")) startTour();
