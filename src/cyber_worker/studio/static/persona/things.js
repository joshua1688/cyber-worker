// 人格页：记忆里「画面上的东西」（打游戏时认出来的）：按类别分组、看大图
"use strict";

// ---------- 画面上的东西（打游戏时认出来的）：按类别分小组，同一家一行，点类别标签改它是什么 ----------
const THING_ORDER = ["危险", "敌人", "奖励", "障碍", "没用的"];
const THING_ROOT = "画面上的东西";
function thingFolded(key, kind) {  // 「没用的」默认收着，点一下展开；别的默认展开
  const flip = S.memFold.has(key);
  return kind === "没用的" ? !flip : flip;
}
function thingPic(lk, big, view) {  // view：「程序|id|第几种」，给了就能点开看大图
  const sz = big === "lg" ? 240 : big ? 36 : 24, cls = `pn-th-pic${big === "lg" ? " lg" : big ? " big" : ""}`;
  const rgb = String(lk?.sig || "").match(/^\((\d+),\s*(\d+),\s*(\d+)\)$/);  // 只有颜色的（纯色方块）：画一个色块
  const pic = lk?.pic ? `<img class="${cls}" src="${esc(lk.pic)}" alt="" width="${sz}" height="${sz}">`
    : `<span class="${cls}" style="${rgb ? `background:rgb(${rgb[1]},${rgb[2]},${rgb[3]})` : ""}"></span>`;
  return view ? `<button type="button" class="pn-th-view" data-ui="view" data-thing-view="${esc(view)}" aria-label="看大图">${pic}</button>` : pic;
}
// 看大图（lightbox）：页面中间一张大图，背景变暗；一家有好几种样子时左右翻，下面一排能直接点；拆成单独一类的按钮也在这里
function thingLightbox() {
  const v = S.thingView;
  if (!v || !S.mem) return "";
  const x = (S.mem.things || []).find((t) => t.program === v.program && t.id === v.id);
  if (!x) { S.thingView = null; return ""; }
  const looks = x.looks || [], i = Math.min(v.i, looks.length - 1), lk = looks[i], many = looks.length > 1;
  const strip = many ? `<div class="pn-lb-strip">${looks.map((l, n) => `<button type="button" class="${n === i ? "on" : ""}" data-ui="view" data-thing-go="${n}" aria-label="第 ${n + 1} 种">${thingPic(l)}</button>`).join("")}</div>` : "";
  const nav = (d, ic, label) => many ? `<button type="button" class="pn-lb-nav ${d < 0 ? "prev" : "next"}" data-ui="view" data-thing-step="${d}" aria-label="${label}">${icon("chevron", ic)}</button>` : "";
  return `<div class="pn-lb" role="dialog" aria-label="看大图"><div class="pn-lb-box">
    <button type="button" class="pn-lb-x" data-ui="close" data-thing-close aria-label="关掉">${icon("x")}</button>
    <div class="pn-lb-stage">${nav(-1, "", "上一种")}${thingPic(lk, "lg")}${nav(1, "", "下一种")}</div>
    <div class="pn-lb-cap"><b>${esc(x.name || "没起名的东西")}</b><span>${esc(x.kind)}</span><span>${many ? `第 ${i + 1} / ${looks.length} 种 · ` : ""}碰过 ${lk.n || 0} 回</span></div>
    ${strip}${many ? `<button type="button" class="btn" data-command="thing.split" data-args="${esc(JSON.stringify({ program: x.program, id: String(x.id), sig: lk.sig }))}">把这一种单独拿出来</button>` : ""}
  </div></div>`;
}
function thingHow(text) {  // 「（和你说的不一样：…）」标成提醒色
  const i = text.indexOf("（和你说的不一样");
  return i < 0 ? esc(text) : `${esc(text.slice(0, i))}<span class="pn-th-warn">${esc(text.slice(i))}</span>`;
}
function thingRows(sel, program) {
  const all = (memGroups(S.mem).things[program] || []);
  const q = (S.memQ || "").trim();
  const list = all.filter((x) => !q || `${x.name}${x.kind}${x.how}`.includes(q));
  if (!list.length) return "";
  const rootKey = `${sel}|${THING_ROOT}`, rootFold = S.memFold.has(rootKey) && !q;
  let html = `<tr class="pn-mt-g"><td colspan="5"><button type="button" data-ui="toggle" data-mem-fold="${esc(rootKey)}">${icon("chevron", rootFold ? "" : "open")}${THING_ROOT}<i>${list.length}</i></button></td></tr>`;
  if (rootFold) return html;
  const kinds = (S.mem.thing_kinds || []);
  const howOf = (k) => kinds.find((x) => x.kind === k)?.how || "";
  for (const kind of THING_ORDER) {
    const rows = list.filter((x) => x.kind === kind).sort((a, b) => (b.touched || 0) - (a.touched || 0));
    if (!rows.length) continue;
    const key = `${sel}|thing:${kind}`, fold = thingFolded(key, kind) && !q;
    html += `<tr class="pn-mt-g sub"><td colspan="5"><button type="button" data-ui="toggle" data-mem-fold="${esc(key)}">${icon("chevron", fold ? "" : "open")}${esc(kind)}<i>${rows.length}</i></button></td></tr>`;
    if (fold) continue;
    html += rows.map((x) => {
      const key2 = `~${program}|${x.id}`, looks = x.looks || [], fam = looks.length > 1, open = fam && S.thingOpen.has(key2);
      const editing = S.memEdit === `${key2}#name`;
      const name = x.name || "没起名的东西";
      const nameHtml = editing ? `<textarea class="pn-mt-ed" data-mem-field="name" rows="1">${esc(x.name || "")}</textarea>`
        : `<span class="pn-th-name" data-mem-cell="name" title="${esc(name)}">${memHit(name)}</span>`;
      const caret = fam ? `<button type="button" class="pn-th-car" data-ui="toggle" data-thing-open="${esc(key2)}" aria-label="${open ? "收起" : "展开"}">${icon("chevron", open ? "open" : "")}</button>` : `<span class="pn-th-car"></span>`;
      const pics = `<span class="pn-th-pics">${looks.slice(0, 3).map((lk, n) => thingPic(lk, false, `${program}|${x.id}|${n}`)).join("")}${looks.length > 3 ? `<i>+${looks.length - 3}</i>` : ""}</span>`;  // 等距叠三张，最前面是碰得最多的那种；多的写 +N，点开看全部
      const picking = S.thingPick === key2;
      const menu = picking ? `<div class="menu pn-th-menu" role="listbox">${kinds.map((k) => `<button type="button" class="ctx-item dd-item ${k.kind === x.kind ? "on" : ""}" role="option" data-command="thing.kind" data-args="${esc(JSON.stringify({ program, id: String(x.id), kind: k.kind }))}"><span><b>${esc(k.kind)}</b><small>${esc(k.how)}</small></span>${k.kind === x.kind ? icon("check") : ""}</button>`).join("")}</div>` : "";
      const chip = `<span class="pn-th-k"><button type="button" class="pn-th-chip${picking ? " on" : ""}" data-ui="toggle" data-thing-kind="${esc(key2)}">${esc(x.kind)}${icon("chevron", "open")}</button>${menu}</span>`;
      const n = x.touched || 0;
      let tr = `<tr class="pn-th-r${editing ? " editing" : ""}" data-mem-row="${esc(key2)}"><td class="s th${editing ? " editing" : ""}">${caret}${pics}${nameHtml}</td><td class="ar">→</td>
        <td class="a th"><div class="pn-th-a">${chip}<span class="pn-th-how" title="${esc(x.how || howOf(x.kind))}">${thingHow(x.how || howOf(x.kind))}</span></div></td>
        <td class="n${n >= 3 ? " many" : ""}">${n ? `${n} 回` : "—"}</td><td class="d"><div class="pn-mt-end">${memWhen(x.created || x.last_seen, x.last_seen)}${memDel(key2)}</div></td></tr>`;
      if (open) {
        tr += `<tr class="pn-th-x"><td colspan="5"><div class="pn-th-tiles">${looks.map((lk, n) => `<button type="button" class="pn-th-tile" data-ui="view" data-thing-view="${esc(`${program}|${x.id}|${n}`)}">${thingPic(lk, true)}<span>${lk.n || 0} 回</span></button>`).join("")}</div><p>点图看大图，某一种特殊可以在大图下面把它单独拿出来</p></td></tr>`;
      }
      return tr;
    }).join("");
  }
  return html;
}
function thingStep(d) {  // 大图里左右翻，到头了从另一头接上
  const x = (S.mem?.things || []).find((t) => t.program === S.thingView.program && t.id === S.thingView.id);
  const n = x?.looks?.length || 1;
  S.thingView.i = (S.thingView.i + d + n) % n; render();
}
