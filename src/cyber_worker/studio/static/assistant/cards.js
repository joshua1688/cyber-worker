// 聊天里的几种卡片：设置改了（可撤销）、记忆更新、你给的保密内容
import { jumpTo, quoted } from "./bubbles.js";
import { seek } from "./older.js";
import { toYou } from "./chain.js";
import { settleChoice } from "./choices.js";
import { active, el, esc, me, PHONE, S } from "./core.js";
import { body } from "./dom.js";
import { STATE } from "./publish-card.js";
import { viewImages } from "./viewer.js";
import { bindMine, mineHtml, postHtml } from "/static/post-view.js";

// ---------------- 让你挑一个（选择题） ----------------
// 问题 + 一项一块按钮（圆圈序号、做法、一句说明），最可能的在最上面。点一下 = 回答；回序号、回名字也行（后台认）。
// 答过以后按钮不能再点，选中的那项标出来
// 「设置改了」：哪一项 旧 → 新，右上角「撤销」（点了改回去，卡片划掉、写「已撤销」）
export function settingsCard(c) {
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
// 账号 / 密码 / 验证码：填的时候明文（看得清打对没有），填完不走对话，只交给这件事；
// 你那条画成小条（账号、验证码照写，密码是圆点），助手只拿到代号
export function secretForm(n, b, kinds) {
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
// 聊天软件发来的图：编号写在你那句话后面（「（附图：截图编号 chat/…jpg，附图：截图编号 …）」，助手看图用）。
// 页面上图单独一条（像手机上先发图再打字），字是跟着的气泡，最后一行小字「来自 Telegram」；只发了图的不画「看看这张图」
const FILES = /（附件：([^）]+)）\s*$/;  // 手机发来的文件：写着它在电脑上的完整路径，只给你看名字
const ATTACHED = /（(附图：截图编号 [^）]+)）\s*$/;
const ONLY_PICTURE = "看看这张图";
const ONLY_FILE = "看看这个文件";
// 聊天软件里引用回复：「（引用助手说的：「…」）你的话」→ 气泡上面一个引用框
const QUOTED = /^（引用(助手|我自己)?(?:说)?的：「([\s\S]*?)」）/;
const QUOTE_WHO = { 我自己: "你" };
const PRELUDE = /^【前情：[^【】]*】/; // 引用链补的前情：给助手看的，页面上不显示
function quoteBox(who, words) {
  const q = el(`<button type="button" class="assist-quote still" data-ui="nav" title="跳到原消息"><b></b><span></span></button>`);
  q.firstChild.textContent = who === "助手" ? me()?.name || "助手" : QUOTE_WHO[who] || "引用";
  q.lastChild.textContent = words;
  q.addEventListener("click", async (e) => {
    e.stopPropagation();
    const find = () => quoted(words, q.closest(".assist-you"));
    const src = find();
    if (src) jumpTo(src); else jumpTo(await seek(words, find), true);
  });
  return q;
}
// 带着图、文件的一句话，只写得下字的地方（冒出来的气泡、排队那行）怎么写
export function wordsOf(text) {
  text = text.replace(QUOTED, "").replace(PRELUDE, "");
  const bare = text.replace(FILES, "").replace(ATTACHED, "").trim();
  if (bare === text.trim() || (bare && bare !== ONLY_PICTURE && bare !== ONLY_FILE)) return bare;
  return bare === ONLY_FILE ? "发了一个文件" : "发了一张图";
}
export function youNodes(text, source = "") {
  const qm = QUOTED.exec(text || "");
  if (qm) text = text.slice(qm[0].length).replace(PRELUDE, "");
  const fm = FILES.exec(text || "");
  const files = fm ? fm[1].split("，附件：") : [];
  if (fm) text = text.slice(0, fm.index);
  const m = ATTACHED.exec(text || "");
  const rels = m ? m[1].split("，").map((x) => x.replace("附图：截图编号 ", "").trim()).filter(Boolean) : [];
  const words = m ? text.slice(0, m.index).trim() : text || "";
  const nodes = [];
  if (rels.length) {
    const pics = rels.map((rel) => ({ store: "captures", image: rel, source: "chat" }));
    rels.forEach((rel, k) => {
      const b = el(`<button type="button" class="assist-sticker assist-pic" data-ui="view" aria-label="看大图"><img alt="" loading="lazy"></button>`);
      b.firstChild.src = `/api/images/file/${rel.split("/").map(encodeURIComponent).join("/")}`;
      b.addEventListener("click", () => viewImages({ title: "你发来的图", pics }, "one", k));
      nodes.push(b);
    });
  }
  for (const path of files) {
    const b = el(`<div class="assist-you assist-file">${icon("page")}<span></span></div>`);
    b.lastChild.textContent = path.split("/").pop();
    nodes.push(b);
  }
  const said = words && !(rels.length && words === ONLY_PICTURE) && !(files.length && words === ONLY_FILE) ? words : "";
  if (said || qm) {
    const you = el(`<div class="assist-you"></div>`);
    if (qm) you.append(quoteBox(qm[1], qm[2]));
    you.append(said);
    nodes.push(you);
  }
  if (source) {
    const from = el(`<div class="assist-from"></div>`);
    from.textContent = `来自 ${source}`;
    nodes.push(from);
  }
  return nodes;
}
// 你给的保密内容：一样一个气泡（账号、验证码照写，密码只画圆点，不露长度）
const SECRET_ICON = { 账号: "user", 密码: "lock", 验证码: "shield" };
export function youLines(t) {
  const one = (html) => {
    const you = el(`<div class="assist-you sec"></div>`);
    you.innerHTML = html;
    return you;
  };
  if (!t?.secrets?.length) return youNodes(t?.shown || t?.you || "");
  return t.secrets.map((c) => one(`${icon(SECRET_ICON[c.kind] || "lock")}${esc(c.kind)}<b>${c.text ? esc(c.text) : "••••••"}</b>`));
}

// ---------------- 记忆更新 ----------------
// 记忆里记下、改了、忘了什么：聊天里一张小卡片，每条一行（改了的把旧内容划掉），右上角去人格页管理
const MEMO_OP = { add: "记住", update: "改了", forget: "忘了" };
// 它说的一句下面带的按钮（更新）：电脑上才有，手机上说一声就行
export const actionRow = (a) => (a && !PHONE
  ? [el(`<div class="assist-act"><button type="button" class="btn sm primary" data-command="${esc(a.command)}" data-toast>${esc(a.title)}</button></div>`)] : []);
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

// 评论、发帖、朋友圈写好了：照发出去的样子给你看（和审核页同一个样子），字和图都能直接在这里改；
// 发不发、什么时候发在下面的选项里问（ask_user），改的随时存进审核那一条
export function postCard(c) {
  const n = el(`<div class="assist-post" data-item="${c.id}"></div>`);
  const draw = () => {
    const mine = mineHtml({ ...c, occasion: c.occasion }, { locked: !!c.locked });
    n.innerHTML = c.occasion === "comment" ? `${postHtml(c.id, c.post || {})}${mine}` : mine;
  };
  draw();
  bindMine(n, (media) => { if (media) { c.media = media.map((m) => ({ kind: m.kind })); draw(); } });
  // 和审核页是同一条：那边改了字、发了、不发了，这里跟着变（正在这里打字时先不动）
  n.sync = async () => {
    let got;
    try { got = await api("GET", `/api/share/card/${c.id}`); } catch { return; }
    if (n.contains(document.activeElement) && document.activeElement.matches("[data-field]")) return;
    const open = got.status === "pending";
    Object.assign(c, { text: got.text, title: got.title, tags: got.tags, media: got.media, locked: !open, state: open ? "" : STATE[got.status]?.[0] || "" });
    draw();
  };
  if (!c.locked) n.sync();  // 给聊天软件截图的那张是锁着的，照原样画
  return n;
}

export function postChanged(id) {
  document.querySelectorAll(`.assist-post[data-item="${Number(id)}"]`).forEach((n) => n.sync());
}
