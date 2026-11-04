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
  { id: 9, who: "张三", where: "家庭群", when: "6 小时前", said: "下周爸生日，礼物买了吗", why: "在问你正事", reply: "买了，周末带回去。" },
  { id: 10, who: "李四", where: "周末徒步群", when: "6 小时前", said: "这次要带登山杖吗", why: "在问装备", reply: "带上吧，下山省膝盖。" },
  { id: 11, who: "王五", where: "周末徒步群", when: "6 小时前", said: "有人拼车吗", why: "在找人拼车", reply: "我开车，还能坐两个。" },
  { id: 12, who: "赵六", where: "家庭群", when: "6 小时前", said: "妈的药吃完了吗", why: "在问家里的事", reply: "还有几天的，我周末去买。" },
  { id: 13, who: "孙七", where: "周末徒步群", when: "7 小时前", said: "新人能跟吗，我体力一般", why: "新人在问，回一句比较好", reply: "能，这条线不累。" },
  { id: 14, who: "周八", where: "家庭群", when: "7 小时前", said: "过年回来吗", why: "直接在问你", reply: "回，票还没买。" },
  { id: 15, who: "吴九", where: "周末徒步群", when: "7 小时前", said: "下雨还去吗", why: "在问安排", reply: "小雨照去，大雨改期。" },
  { id: 16, who: "郑十", where: "家庭群", when: "7 小时前", said: "那个电饭煲怎么用来着", why: "在问你", reply: "按煮饭键就行。" },
  { id: 17, who: "张三", where: "周末徒步群", when: "8 小时前", said: "你那双鞋防水吗", why: "在问你东西", reply: "防水，踩水坑没事。" },
  { id: 18, who: "李四", where: "家庭群", when: "8 小时前", said: "周日几点吃饭", why: "在问时间", reply: "中午十二点吧。" },
  { id: 19, who: "王五", where: "周末徒步群", when: "8 小时前", said: "照片里那个山叫什么", why: "在问你", reply: "香山，就在城西。" },
  { id: 20, who: "赵六", where: "周末徒步群", when: "8 小时前", said: "午饭怎么解决", why: "在问安排", reply: "自带，山上没东西卖。" },
  { id: 21, who: "孙七", where: "家庭群", when: "9 小时前", said: "手机怎么又连不上网了", why: "长辈在求助", reply: "重启一下路由器试试。" },
  { id: 22, who: "周八", where: "周末徒步群", when: "9 小时前", said: "集合点在哪", why: "在问地点", reply: "地铁站 A 口。" },
  { id: 23, who: "吴九", where: "家庭群", when: "9 小时前", said: "你最近忙不忙", why: "在关心你", reply: "还行，周末有空。" },
  { id: 24, who: "郑十", where: "周末徒步群", when: "9 小时前", said: "能带狗吗", why: "在问规则", reply: "可以，牵好绳就行。" },
  { id: 25, who: "张三", where: "家庭群", when: "10 小时前", said: "这个周末回来吃饭吗", why: "在约你", reply: "回，周六到。" },
  { id: 26, who: "李四", where: "周末徒步群", when: "10 小时前", said: "下次去哪", why: "在问安排", reply: "还没定，等投票。" },
  { id: 27, who: "王五", where: "家庭群", when: "10 小时前", said: "快递是你买的吗", why: "在问你", reply: "是我的，帮我放门口。" },
  { id: 28, who: "赵六", where: "周末徒步群", when: "10 小时前", said: "要带多少水", why: "在问装备", reply: "两瓶够了。" },
  { id: 29, who: "孙七", where: "周末徒步群", when: "11 小时前", said: "路线难不难", why: "在问路线", reply: "不难，全程有台阶。" },
  { id: 30, who: "周八", where: "家庭群", when: "11 小时前", said: "晚上视频吗", why: "在约你", reply: "今晚有事，明晚吧。" },
  { id: 31, who: "吴九", where: "周末徒步群", when: "11 小时前", said: "帮我占个名额", why: "在找你帮忙", reply: "行，记上了。" },
  { id: 32, who: "郑十", where: "家庭群", when: "11 小时前", said: "空调遥控器放哪了", why: "在问你", reply: "电视柜第二层。" },
  { id: 33, who: "张三", where: "周末徒步群", when: "12 小时前", said: "几点能下山", why: "在问时间", reply: "下午三点左右。" },
  { id: 34, who: "李四", where: "家庭群", when: "12 小时前", said: "记得交电费", why: "在提醒你", reply: "交了，昨天交的。" },
  { id: 35, who: "王五", where: "周末徒步群", when: "12 小时前", said: "有防晒吗，我忘带了", why: "在找你帮忙", reply: "有，到了给你。" },
  { id: 36, who: "赵六", where: "家庭群", when: "12 小时前", said: "今年体检去了吗", why: "在关心你", reply: "还没，下个月去。" },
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
    return `<div class="rv-empty">${S.tab === "todo" ? QUIPS.pick(QUIPS.reviewDone) : "这里还没有内容"}</div>`;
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
  Growth.reviewed(i.reply, text, i.who);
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
    if (t.dataset.reason === "不像我") Growth.reviewed(cur.reply, null, cur.who);
    finish(ITEMS.find((x) => x.id === S.at), { done: "no", reason: t.dataset.reason }, t.dataset.reason === "不像我" ? QUIPS.pick(QUIPS.notLikeMe) : `记下了：${t.dataset.reason}`);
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
