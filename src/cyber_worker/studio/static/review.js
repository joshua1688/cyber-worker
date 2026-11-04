// 审核页：模型拟的回复一条条看，可以改，确认后才发。现在还是示例数据，什么都不会真的发出去。
const ITEMS = [
  { id: 1, who: "张三", where: "周末徒步群", when: "10 分钟前", said: "周六去哪条线？我想带小孩一起", why: "想问你具体路线，值得回", reply: "这周六走东湖绿道吧，路平，带小孩没问题。" },
  { id: 2, who: "李四", where: "家庭群", when: "32 分钟前", said: "妈问你今晚回不回来吃饭", why: "直接在问你", reply: "今晚不回来吃了，明天回。" },
  { id: 3, who: "王五", where: "周末徒步群", when: "1 小时前", said: "上次你推荐的那双鞋叫什么来着", why: "在问你之前说过的东西", reply: "我回头找一下发你。" },
  { id: 4, who: "赵六", where: "家庭群", when: "2 小时前", said: "这个周末有空吗", why: "在约你", reply: "周六有空，周日不行。" },
  { id: 5, who: "孙七", where: "周末徒步群", when: "2 小时前", said: "下次活动算我一个", why: "想参加，回一句比较礼貌", reply: "好，到时候叫你。" },
  { id: 6, who: "周八", where: "周末徒步群", when: "3 小时前", said: "你们一般几点出发", why: "在问时间", reply: "一般早上 8 点集合。" },
  { id: 7, who: "吴九", where: "家庭群", when: "4 小时前", said: "照片发我一下", why: "在找你要东西", reply: "晚上回去发你。" },
  { id: 8, who: "郑十", where: "周末徒步群", when: "5 小时前", said: "上次的路线图还有吗", why: "在找你要东西", reply: "有的，我发群里。" },
];
const REASONS = [["不该回", "这类以后别挑出来"], ["不像我", "这种说法以后别用"], ["跳过", "只是这条先不回"]];
const S = { tab: "todo", at: ITEMS[0].id, refusing: false };

const esc = (s) => { const d = document.createElement("div"); d.textContent = s; return d.innerHTML; };
const todo = () => ITEMS.filter((i) => !i.done);
const inTab = () => ITEMS.filter((i) => (S.tab === "todo" ? !i.done : S.tab === "sent" ? i.done === "sent" : i.done === "no"));

function save() {
  sessionStorage.setItem("cw.sample.review", String(todo().length));
}

function itemHtml(i) {
  const tail = i.done === "sent" ? (i.changed ? "改过后发送" : "已发送") : i.done === "no" ? i.reason : i.when;
  return `<button class="rv-item ${i.id === S.at ? "on" : ""}" type="button" data-id="${i.id}">
    <span class="rv-who"><span class="rv-avatar">${esc(i.who[0])}</span>${esc(i.who)}<small>${esc(tail)}</small></span>
    <span class="rv-said">${esc(i.said)}</span></button>`;
}

function detailHtml(i) {
  if (!i) {
    return `<div class="rv-empty">${S.tab === "todo" ? "都处理完了" : "这里还没有内容"}</div>`;
  }
  const locked = !!i.done;
  const actions = locked
    ? `<div class="rv-result">${i.done === "sent" ? `${icon("check")}示例：已确认发送` : `${icon("minus")}没回：${esc(i.reason)}`}</div>`
    : S.refusing
      ? `<div class="rv-refuse"><span>为什么不回？</span>${REASONS.map(([r, tip]) => `<button class="btn sm" type="button" data-reason="${r}" title="${tip}">${r}</button>`).join("")}<span class="grow"></span><button class="btn sm ghost" type="button" data-cancel>取消</button></div>`
      : `<div class="rv-acts"><button class="btn primary" type="button" data-send>确认发送<kbd>${navigator.platform.includes("Mac") ? "⌘" : "Ctrl+"}↵</kbd></button><span class="grow"></span><button class="btn" type="button" data-refuse>不回<kbd>N</kbd></button><button class="btn ghost" type="button" data-next>下一条 ›</button></div>`;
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
  $("#review-main").innerHTML = `<div class="rv-head"><h1>审核</h1><p>${left ? `还有 ${left} 条等你决定 · 09:00 那次看了 200 条评论` : "都处理完了"}</p><span class="grow"></span>
      <div class="seg rv-tabs" role="tablist">${[["todo", `待处理 ${left}`], ["sent", `已发送 ${count((i) => i.done === "sent")}`], ["no", `没回 ${count((i) => i.done === "no")}`]].map(([k, t]) => `<button type="button" role="tab" class="${S.tab === k ? "active on" : ""}" aria-selected="${S.tab === k}" data-tab="${k}">${t}</button>`).join("")}</div></div>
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

function send() {
  const i = ITEMS.find((x) => x.id === S.at);
  if (!i || i.done) return;
  const text = (i.draft ?? i.reply).trim();
  if (!text) { toast("回复是空的：写点什么，或者点「不回」", true); return; }
  Growth.reviewed(i.reply, text);
  finish(i, { done: "sent", changed: text !== i.reply }, "示例：没有真的发送");
}

$("#review-main").addEventListener("click", (e) => {
  const t = e.target.closest("button");
  if (!t) return;
  if (t.dataset.tab) { S.tab = t.dataset.tab; S.refusing = false; render(); }
  else if (t.dataset.id) { S.at = Number(t.dataset.id); S.refusing = false; render(); }
  else if (t.hasAttribute("data-send")) send();
  else if (t.hasAttribute("data-refuse")) { S.refusing = true; render(); }
  else if (t.hasAttribute("data-cancel")) { S.refusing = false; render(); }
  else if (t.hasAttribute("data-next")) move(1);
  else if (t.dataset.reason) {
    const cur = ITEMS.find((x) => x.id === S.at);
    if (t.dataset.reason === "不像我") Growth.reviewed(cur.reply, null);
    finish(ITEMS.find((x) => x.id === S.at), { done: "no", reason: t.dataset.reason }, `记下了：${t.dataset.reason}`);
  }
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
save();
render();

function startTour() {
  Tour.start([
    { el: ".rv-list", title: "一条条看", body: "等你决定的回复都在这里。点一条看详情，也可以按 ↑ ↓ 切换。" },
    { el: ".rv-reply", title: "可以直接改", body: "这是拟好的回复，不满意就直接改，改完再发。" },
    { el: ".rv-acts", title: "发送或不回", body: "确认没问题就点确认发送。不想回就点不回，选一个原因，以后它会学着改。" },
  ], "cw.tour.review");
}
$("#btn-tour").addEventListener("click", startTour);
if (!Tour.seen("cw.tour.review")) startTour();
