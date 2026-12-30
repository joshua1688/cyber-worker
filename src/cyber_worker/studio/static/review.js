// 审核页：模型拟的回复一条条看，可以改，确认后才发（交给助手去发，发之前照样核对对象）。
let ITEMS = [];  // 待审队列里的（/api/review）
let PV = null;  // 评论、发帖、朋友圈的样子（post-view.js，和聊天卡片共用）
import("/static/post-view.js").then((m) => {
  PV = m;
  PV.bindMine($("#review-main"), () => load());
  render();
});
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
  return { id: r.id, who: r.meta?.wingman || r.to || "（没写对象）", where: r.app || "", when: ago(r.created_at), said: r.said || "",
    why: r.why || "", reply: r.draft, draft: r.final || undefined, done: DONE[r.status], reason: r.reason,
    result: r.result, changed: r.edited, meta: r.meta || {}, after: r.send_after || "",
    occasion: r.meta?.occasion || "", post: r.meta?.post ? { ...r.meta.post, pics: (r.meta.post.pics || []).length } : null };
}

// 代聊：阶段一串圆角标签，走过的浅一点、现在的亮
const stageHtml = (stages, at) => stages.map((s, n) => `<i class="${n === at ? "on" : n < at ? "past" : ""}">${esc(s)}</i>`).join("<s></s>");
const TREND = { 1: ["up", "▲ 比前几天热"], "-1": ["down", "▼ 比前几天冷"] };

const waiting = (i) => i.done === "sending" && i.after && new Date(i.after) > new Date();

function judgeHtml(i) {
  const m = i.meta;
  if (!m.wingman) return `<div class="rv-why">${icon("spark")}${esc(i.why)}</div>`;
  const tr = TREND[m.trend];
  const sig = `${tr ? `<span class="${tr[0]}">${tr[1]}</span>，` : ""}${esc(m.signals)}`;
  return `<div class="rv-judge${m.hold ? " hold" : ""}">
    <div class="rv-judge-hd">${icon("spark")}<b>${m.hold ? "之前先没回" : "我的判断"}</b><span class="grow"></span>代聊第 ${(m.days || 0) + 1} 天</div>
    <div class="rv-stage">${stageHtml(m.stages || [], m.stage)}</div>
    <div class="rv-jrow"><span>对方的信号</span><div>${sig}</div></div>
    <div class="rv-jrow"><span>这一步</span><div class="rv-next">${esc(m.plan)}</div></div></div>`;
}

// 点了确认以后等几分钟再发（跟她回你的速度差不多）；已确认还没到点的，写什么时候发
function paceHtml(i) {
  const m = i.meta;
  if (!m.wingman || m.hold) return "";
  if (waiting(i)) {
    return `<div class="rv-pace">${icon("clock")}<b>${i.after.slice(11, 16)}</b> 发出去（不秒回）<span class="grow"></span><button class="btn sm ghost" type="button" data-command="review.now" data-args='{"id":${i.id}}'>现在就发</button></div>`;
  }
  if (i.done || !m.wait_min) return "";
  return `<div class="rv-pace">${icon("clock")}确认后 <b>${waitText(m.wait_min)}</b>发出去（${m.lively ? "你们正聊得来，很快接上" : "跟对方回你的速度差不多，不秒回"}）<span class="grow"></span><button class="btn sm ghost" type="button" data-command="review.send" data-args='{"id":${i.id},"now":true}'>现在就发</button></div>`;
}

// 在助手那边选过「先不发」的：还在待处理，写出来是你选的、什么时候选的
const putOffHtml = (i) => (i.meta.put_off && !i.done
  ? `<div class="rv-why">${icon("clock")}你选了先不发（${ago(i.meta.put_off)}），想发的时候再点确认</div>` : "");

async function load() {
  try {
    const got = await api("GET", "/api/review");
    const keep = new Map(ITEMS.filter((i) => i.typed).map((i) => [i.id, i.draft]));  // 这里改了还没存上的字不被刷新冲掉
    ITEMS = [...got.todo, ...got.sent, ...got.no].map(fromServer);
    for (const i of ITEMS) {
      const mine = keep.get(i.id);
      if (!i.done && mine !== undefined && mine.trim() !== (i.draft ?? i.reply).trim()) Object.assign(i, { draft: mine, typed: true });
    }
    if (S.at == null || !ITEMS.some((i) => i.id === S.at)) S.at = todo()[0]?.id ?? ITEMS[0]?.id ?? null;
  } catch (e) {
    toast(advise(e) || "读不到待审队列", true);
  }
  save();
  if (document.activeElement?.matches(".pv-mine [data-field]:not(#rv-reply)")) return;  // 正在改标题、话题：不重画
  render(document.activeElement?.id === "rv-reply");
}
const REASONS = [["不该回", "这类以后别挑出来"], ["不像我", "这种说法以后别用"], ["跳过", "只是这条先不回"]];
const S = { tab: "todo", at: null, refusing: false, open: new Set() };  // open：代聊里展开了以前小结的人
let WM = { stages: [], people: [] };  // 代聊的人（/api/review/wingman）

async function loadWingman() {
  try { WM = await api("GET", "/api/review/wingman"); } catch { return; }
  if (S.tab === "wm" || WM.people.length) render(document.activeElement?.id === "rv-reply");
}

// 今天、昨天写到几点几分，再早只写哪天
function dayOf(at) {
  const d = new Date(at), day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const gap = Math.round((day(new Date()) - day(d)) / 86400000);
  return gap < 2 ? `${gap ? "昨天" : "今天"} ${at.slice(11, 16)}` : `${d.getMonth() + 1}月${d.getDate()}日`;
}

// 聊完一段的小结：最近一段直接写出来，等你办的单独亮着，以前的展开看
function recapHtml(p) {
  const [last, ...older] = p.notes || [];
  if (!last) return "";
  const open = S.open.has(p.who), more = older.length || p.about;
  const line = (n, tail = "") => `<div class="rv-recap-line"><time>${dayOf(n.at)}</time><span>${esc(n.talked)}</span>${tail}</div>`;
  const toggle = more ? `<button class="rv-more" type="button" data-ui="toggle" data-recap="${escapeHtml(p.who)}" aria-expanded="${open}">${
    open ? "收起" : older.length ? `更早 ${older.length} 段` : "展开"}${icon("chevron")}</button>` : "";
  const todo = p.notes.filter((n) => n.todo && !n.done).map((n) => `<div class="rv-owe"><b>要你办</b><span>${esc(n.todo)}</span>
    <button class="btn sm ghost" type="button" data-command="wingman.done" data-args="${escapeHtml(JSON.stringify({ who: p.who, at: n.at }))}">办好了</button></div>`).join("");
  const about = open && p.about ? `<div class="rv-about"><b>${esc(p.who)}</b>${esc(p.about)}</div>` : "";
  return `<div class="rv-recap">${line(last, toggle)}${todo}${about}${open ? older.map((n) => line(n)).join("") : ""}</div>`;
}

function wingmanHtml() {
  if (!WM.people.length) return `<div class="rv-empty">还没有在代聊谁。跟助手说「帮我跟某某聊，慢慢熟起来」就行</div>`;
  return WM.people.map((p) => {
    let last = p.signals ? `${p.at ? `${ago(p.at)} · ` : ""}${p.signals}` : "还没等到对方的新消息";
    if (p.aside) last += " · 你自己在聊，我先不插话";
    if (p.held) last += ` · 留着一句开头，${p.held.slice(5, 10).replace("-", "月")}日 ${p.held.slice(11, 16)} 对方还没来找你再给你看`;
    const who = escapeHtml(JSON.stringify({ who: p.who }));
    const cmd = p.on ? "wingman.pause" : "wingman.resume";
    return `<div class="rv-person${p.on ? "" : " off"}"><span class="rv-avatar">${esc(p.who[0])}</span>
      <div><b>${esc(p.who)}</b><small>${esc(p.app || "")}${p.app ? " · " : ""}${esc(last)}</small>
      <div class="rv-stage">${stageHtml(WM.stages, p.stage)}</div></div>
      <div class="rv-person-acts"><label class="rv-auto">自动发<span class="switch"><input type="checkbox" data-command="wingman.auto" data-args="${who}" ${p.auto ? "checked" : ""}><span></span></span></label>
      <button class="btn sm ghost" type="button" data-command="${cmd}" data-args="${who}">${p.on ? "暂停" : "继续"}</button></div>${recapHtml(p)}</div>`;
  }).join("");
}

const esc = (s) => { const d = document.createElement("div"); d.textContent = s; return d.innerHTML; };
const todo = () => ITEMS.filter((i) => !i.done);
// 新手引导用的示例：没有待处理的时候摆一条，看完就收走。不在 ITEMS 里，所以存不下、也发不出去
const SAMPLE = { id: 0, who: "张三", where: "微信", when: "示例", said: "周六一起去爬山吗？", why: "熟人约你周末出门，答应下来，顺口问时间", reply: "好呀，几点出发？", meta: {} };
const inTab = () => ITEMS.filter((i) => (S.tab === "todo" ? !i.done : S.tab === "sent" ? ["sent", "sending", "failed"].includes(i.done) : i.done === "no"));

function save() {
  sessionStorage.setItem("cw.sample.review", String(todo().length));
}

function itemHtml(i) {
  const tail = i.done === "sent" ? (i.changed ? "改过后发送" : "已发送") : waiting(i) ? `${i.after.slice(11, 16)} 发` : i.done === "sending" ? "正在发送…"
    : i.done === "failed" ? "没发成" : i.done === "no" ? i.reason : i.meta.put_off ? "先不发" : i.when;
  return `<button class="rv-item ${i === SAMPLE || i.id === S.at ? "on" : ""}" type="button" data-ui="nav" data-id="${i.id}">
    <span class="rv-who"><span class="rv-avatar">${esc(i.who[0])}</span>${esc(i.who)}${PV ? PV.chip(i.occasion) : ""}<small>${esc(tail)}</small></span>
    <span class="rv-said">${esc(i.said || i.draft || i.reply)}</span></button>`;
}

// 评论：被评论的那条摆出来；朋友圈、帖子：照发出去的样子（字、标题、话题、图和视频都能改）
function writtenHtml(i, actions) {
  const name = PV.occName(i.occasion), where = i.meta.platform || i.where;
  const head = `<div class="rv-context">${esc([where, name, i.when].filter(Boolean).join(" · "))}</div>`;
  if (i.occasion === "comment") {
    return `${head}${PV.postHtml(i.id, i.post || { who: i.who, text: i.said })}${i.why ? `<div class="rv-why">${icon("spark")}${esc(i.why)}</div>` : ""}
      <label class="rv-label" for="rv-reply">我的评论</label>
      <textarea class="rv-reply" id="rv-reply" rows="2" ${i.done ? "readonly" : ""}>${esc(i.draft ?? i.reply)}</textarea>${actions}`;
  }
  const card = PV.mineHtml({ id: i.id, occasion: i.occasion, platform: where, text: i.draft ?? i.reply, title: i.meta.title,
    tags: i.meta.tags, media: i.meta.media || [], audience: i.meta.audience || "" }, { locked: !!i.done }).replace('class="pv-text"', 'class="pv-text" id="rv-reply"');
  return `${head}${i.why ? `<div class="rv-why">${icon("spark")}${esc(i.why)}</div>` : ""}
    <label class="rv-label">要发的${i.occasion === "moments" ? "朋友圈" : "帖子"}</label>${card}${actions}`;
}

function detailHtml(i) {
  if (!i) {
    return `<div class="rv-empty">${S.tab === "todo" ? QUIPS.pick(QUIPS.reviewDone) : "这里还没有内容"}</div>`;
  }
  const locked = !!i.done;
  const actions = putOffHtml(i) + (locked
    ? `<div class="rv-result">${i.done === "sent" ? `${icon("check")}已发送${i.result ? `：${esc(i.result)}` : ""}` : waiting(i) ? `${icon("check")}${i.meta.auto ? "自动发" : "确认了"}，到点交给助手去发` : i.done === "sending" ? `${icon("spark")}交给助手去发了，正在发…` : i.done === "failed" ? `${icon("minus")}没发成：${esc(i.result || "原因不明")}<span class="grow"></span><button class="btn sm" type="button" data-command="review.resend" data-args='{"id":${i.id}}'>再发一次</button>` : `${icon("minus")}没回：${esc(i.reason)}`}</div>`
    : S.refusing
      ? `<div class="rv-refuse"><span>为什么不回？</span>${REASONS.map(([r, tip]) => `<button class="btn sm" type="button" data-command="review.skip" data-args='{"id":${i.id},"reason":"${r}"}' title="${tip}">${r}</button>`).join("")}<span class="grow"></span><button class="btn sm ghost" type="button" data-ui="close" data-cancel>取消</button></div>`
      : `<div class="rv-acts"><button class="btn primary" type="button" data-command="review.send" data-args='{"id":${i.id}${i.meta.hold ? ',"now":true' : ""}}'>${i.meta.hold ? "现在就发" : i.occasion === "comment" ? "确认评论" : "确认发送"}<kbd>${navigator.platform.includes("Mac") ? "⌘" : "Ctrl+"}↵</kbd></button><span class="grow"></span><button class="btn" type="button" data-ui="toggle" data-refuse>${i.occasion === "comment" ? "不评" : PV?.written(i.occasion) ? "不发" : "不回"}<kbd>N</kbd></button><button class="btn ghost" type="button" data-ui="nav" data-next>下一条 ›</button></div>`);
  if (PV?.written(i.occasion)) return writtenHtml(i, actions);
  return `<div class="rv-context">${esc(i.where)} · ${esc(i.when)}</div>
    <div class="rv-quote"><span class="rv-avatar lg">${esc(i.who[0])}</span><div><b>${esc(i.who)}</b><p>${esc(i.said || (i.meta.opener ? "没来消息，这次你先开口" : ""))}</p></div></div>
    ${judgeHtml(i)}
    <label class="rv-label" for="rv-reply">${i.meta.hold || i.meta.opener ? "想好的开头" : "拟的回复"}</label>
    <textarea class="rv-reply" id="rv-reply" rows="3" ${locked ? "readonly" : ""}>${esc(i.draft ?? i.reply)}</textarea>
    ${paceHtml(i)}${actions}`;
}

function render(keepFocus = false) {
  const list = S.sample ? [SAMPLE] : inTab();
  if (!S.sample && !list.some((i) => i.id === S.at)) S.at = list[0]?.id ?? null;
  const cur = S.sample ? SAMPLE : ITEMS.find((i) => i.id === S.at);
  const count = (f) => ITEMS.filter(f).length;
  const left = todo().length;
  const tabs = [["todo", `待处理 ${left}`], ["sent", `已发送 ${count((i) => ["sent", "sending", "failed"].includes(i.done))}`], ["no", `没回 ${count((i) => i.done === "no")}`]];
  if (WM.people.length || S.tab === "wm") tabs.push(["wm", `代聊 ${WM.people.filter((p) => p.on).length}`]);
  const body = S.tab === "wm" ? `<div class="rv-wm">${wingmanHtml()}</div>`
    : `<div class="rv-body"><div class="rv-list">${list.map(itemHtml).join("") || `<div class="rv-empty">没有内容</div>`}</div>
      <section class="rv-detail">${detailHtml(cur)}</section></div>`;
  paint(`<div class="rv-head"><h1>审核</h1><p>${left ? `还有 ${left} 条等你决定` : S.sample ? "下面这条是示例，看完就收走" : "都处理完了"}</p><span class="grow"></span>
      <div class="seg rv-tabs" role="tablist">${tabs.map(([k, t]) => `<button type="button" role="tab" data-ui="nav" class="${S.tab === k ? "active on" : ""}" aria-selected="${S.tab === k}" data-tab="${k}">${t}</button>`).join("")}</div></div>
    ${body}`);
  if (keepFocus) document.getElementById("rv-reply")?.focus();
}

// 画到页面上：每 3 秒刷一次，没变的一点不动，变了的只改那一处（整页重画的话视频会黑一下、列表会跳回顶上）
let painted = "";
function paint(html) {
  const main = $("#review-main");
  if (html === painted) return;
  const next = document.createElement("template");
  next.innerHTML = html;
  // 换了一条、换了一栏：右边从头画，左边的列表照样不动
  const key = `${S.tab}#${S.sample ? "sample" : S.at}`;
  if (main.dataset.key !== key) main.querySelector(".rv-detail")?.replaceWith(next.content.querySelector(".rv-detail")?.cloneNode(true) || "");
  main.dataset.key = key;
  painted = html;
  patch(main, next.content);
}
function patch(old, now) {
  const was = [...old.childNodes], want = [...now.childNodes];
  want.forEach((n, i) => {
    const o = was[i];
    if (!o) old.append(n);
    else if (o.nodeType !== n.nodeType || o.nodeName !== n.nodeName || (n.nodeName === "IMG" && o.getAttribute("src") !== n.getAttribute("src"))) {
      // 封面没有、已经换成视频画面的那一张：还是同一个文件就留着
      if (!(o.nodeName === "VIDEO" && n.dataset?.video && o.getAttribute("src").startsWith(`${n.dataset.video}#`))) o.replaceWith(n);
    }
    else if (n.nodeType !== 1) { if (o.data !== n.data) o.data = n.data; }
    else {
      const value = o.getAttribute("value");
      for (const a of [...o.attributes]) if (!n.hasAttribute(a.name)) o.removeAttribute(a.name);
      for (const a of n.attributes) if (o.getAttribute(a.name) !== a.value) o.setAttribute(a.name, a.value);
      patch(o, n);
      if (o.nodeName === "TEXTAREA") { if (o !== document.activeElement && o.value !== o.textContent) o.value = o.textContent; }
      else if (o.nodeName === "INPUT" && o.type === "checkbox") o.checked = o.hasAttribute("checked");
      else if (o.nodeName === "INPUT" && o.type !== "file" && o !== document.activeElement && value !== o.getAttribute("value")) o.value = o.getAttribute("value");
    }
  });
  was.slice(want.length).forEach((o) => o.remove());
}

function move(step) {
  const list = inTab();
  const i = list.findIndex((x) => x.id === S.at);
  const next = list[(i + step + list.length) % list.length];
  if (next) { S.at = next.id; S.refusing = false; render(); $(".rv-item.on")?.scrollIntoView({ block: "nearest" }); }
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
  const mine = document.querySelector(`.pv-mine[data-post="${i.id}"]`);
  const media = (i.meta.media || []).length, title = mine?.querySelector(".pv-title")?.value.trim();
  if (!text && !(PV?.written(i.occasion) && (media || title))) throw new Error("内容是空的：写点什么，或者点「不发」");
  if (mine) {  // 标题、话题还没离开输入框就点了发：先存上
    const tags = mine.querySelector(".pv-tags")?.value;
    await api("POST", `/api/review/${i.id}/edit`, { text, ...(title != null ? { title } : {}),
      ...(tags != null ? { tags: tags.split(/[\s#＃,，]+/).filter(Boolean) } : {}) });
  }
  await Commands.server("review.send", { id: i.id, ...(text ? { text } : {}), now: !!args.now });
  Growth.reviewed(i.reply, text, i.who);
  const later = !args.now && i.meta.wingman && i.meta.wait_min;
  finish(i, { done: "sending", changed: text !== i.reply }, later ? `${waitText(i.meta.wait_min)}发` : "交给助手去发了，发之前它会再核对一遍对象");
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
  else if (t.dataset.recap) {
    if (!S.open.delete(t.dataset.recap)) S.open.add(t.dataset.recap);
    render();
  }
  else if (t.hasAttribute("data-refuse")) { S.refusing = true; render(); }
  else if (t.hasAttribute("data-cancel")) { S.refusing = false; render(); }
  else if (t.hasAttribute("data-next")) move(1);
});
$("#review-main").addEventListener("cw:command", (e) => {  // 现在就发、暂停代聊这类：做完刷一下
  if (e.detail.id === "wingman.done") undoToast(e.detail, "收走了");
  load();
});
$("#review-main").addEventListener("input", (e) => {
  if (e.target.id !== "rv-reply" || !S.at) return;
  Object.assign(ITEMS.find((x) => x.id === S.at), { draft: e.target.value, typed: true });
});
// 回复、评论改完离开输入框就存上，聊天里那张卡片跟着变（帖子、朋友圈由 post-view.js 存）
$("#review-main").addEventListener("change", (e) => {
  const i = ITEMS.find((x) => x.id === S.at), text = e.target.value?.trim();
  if (e.target.id !== "rv-reply" || e.target.dataset.field || !i || !text) return;
  setTimeout(() => {  // 点「确认发送」也会先离开输入框：那次由发送带着新字，不另存
    if (!ITEMS.find((x) => x.id === i.id)?.done) Commands.call("review.edit", { id: i.id, text }).catch((err) => toast(err.message, true));
  }, 300);
});
document.addEventListener("keydown", (e) => {
  if (Tour.els) return;  // 引导开着：快捷键不碰后面的内容
  if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && S.tab === "todo") { e.preventDefault(); send(); return; }
  if (e.target.matches("input, textarea, select")) return;
  if (S.tab === "todo" && (e.key === "n" || e.key === "N")) { S.refusing = true; render(); }
  if (e.key === "ArrowDown" || e.key === "j") { e.preventDefault(); move(1); }
  if (e.key === "ArrowUp" || e.key === "k") { e.preventDefault(); move(-1); }
  if (e.key === "Escape" && S.refusing) { S.refusing = false; render(); }
});

connectEvents((ev) => {
  if (ev.type === "settings") Settings.applyRemote(ev);
  if (ev.type === "wingman") loadWingman();
  if (ev.type === "review") load();  // 在助手那边改了、发了：马上跟着变
});
hydrateIcons();
render();
Commands.ready = load();
loadWingman();
setInterval(() => { if (ITEMS.some((i) => i.done === "sending") || !document.hidden) load(); }, 3000);  // 发送结果自己刷出来

function startTour() {
  Tour.stop(false);
  const tab = S.tab, main = $("#review-main");
  S.tab = "todo";
  S.refusing = false;
  S.sample = !todo().length;
  main.inert = S.sample;  // 示例只能看：按 Tab 也进不去
  render();
  Tour.start([
    { el: ".rv-list", title: "一条条看", body: "等你决定的回复都在这里。点一条看详情，也可以按 ↑ ↓ 切换。" },
    { el: ".rv-reply", title: "可以直接改", body: "这是拟好的回复，不满意就直接改，改完再发。" },
    { el: ".rv-acts", title: "发送或不回", body: "确认没问题就点确认发送。不想回就点不回，选一个原因，以后它会学着改。" },
  ], "cw.tour.review", () => {
    S.sample = main.inert = false;
    S.tab = tab;
    render();
  });
}
Commands.on("review.view", ({ tab, id }) => {
  const it = id == null ? null : ITEMS.find((x) => x.id === Number(id));
  if (id != null && !it) throw new Error(`审核里没有第 ${id} 条`);
  S.tab = it ? (!it.done ? "todo" : it.done === "no" ? "no" : "sent") : tab || S.tab;
  if (it) S.at = it.id;
  S.refusing = false;
  render();
  return "";
});
Commands.on("page.tour", () => { startTour(); return ""; });
