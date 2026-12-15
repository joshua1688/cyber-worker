// 人格页：设定里的小部件：个性格子、属性图、口头禅标签、兴趣格子、边界一排、卡片下面那行字
"use strict";

// 个性卡上的一行：每条各自的档名，再带一个口头禅
// 表情的档名单独看不懂（「不用」什么？），卡片上带上「表情」
const EMOJI_SHORT = ["不用表情", "少用表情", "有时用表情", "常用表情", "狂用表情"];
// 边界卡片下面那一行：事情直接列（「不聊」放在「深夜消息」「砍一刀」前面不通），人另起「不理张三」
function lineText(p) {
  const parts = [p.noTopics.join("、"), p.noPeople.length ? `不理${p.noPeople.join("、")}` : ""].filter(Boolean);
  return parts.join(" · ") || "还没设";
}
// 个性卡片下面那一行：人格名 + 最突出的两项（离中间最远、不是「正常」的）；七项都正常就只写人格名
function voiceText(p) {
  const odd = STAT_ROWS.map(([k]) => [k, statOf(p, k)]).filter(([, v]) => Math.ceil(v / 2) !== 3)
    .sort((a, b) => Math.abs(b[1] - 5.5) - Math.abs(a[1] - 5.5)).slice(0, 2).map(([k, v]) => (k === "emoji" ? EMOJI_SHORT[Math.ceil(v / 2) - 1] : tierOf(k, v)));
  return [p.typeName, ...odd].filter(Boolean).join(" · ") || "七项都正常";
}
function strip(on, cls = "", hours = "") {
  return `<div class="pn-strip ${cls}" ${hours ? `data-hours="${hours}"` : ""}>${Array.from({ length: 24 }, (_, h) => `<i class="${on.includes(h) ? "on" : ""}" data-h="${h}" data-tip="${hourTip(h, on.includes(h))}"></i>`).join("")}</div>`;
}
function stat(key, name, v) {
  return `<div class="pn-stat"><b>${name}</b><div class="pn-pips">${Array.from({ length: 10 }, (_, i) => `<button type="button" class="${i < v ? "on" : ""}" data-command="persona.stat" data-args='{"field":"${key}","value":${i + 1}}' aria-label="${name} ${i + 1}"></button>`).join("")}</div><span>${tierOf(key, v)}</span></div>`;
}
// 七条个性的属性图：一眼看出它是什么样的人。个性弹窗和鉴定报告共用
function radar(p) {
  const R = 110, C = 150, n = STAT_ROWS.length;
  const pt = (i, r) => { const a = -Math.PI / 2 + i * 2 * Math.PI / n; return [(C + r * Math.cos(a)).toFixed(1), (C + r * Math.sin(a)).toFixed(1)]; };
  const ring = (f) => STAT_ROWS.map((_, i) => pt(i, R * f).join(",")).join(" ");
  const at = (i, key) => pt(i, R * statOf(p, key) / 10);
  return `<svg class="pn-radar" viewBox="-44 0 388 300" role="img" aria-label="个性图">
    ${[0.2, 0.4, 0.6, 0.8, 1].map((f) => `<polygon class="ring" points="${ring(f)}"/>`).join("")}
    ${STAT_ROWS.map((_, i) => { const [x, y] = pt(i, R); return `<line x1="${C}" y1="${C}" x2="${x}" y2="${y}"/>`; }).join("")}
    <polygon class="shape" points="${STAT_ROWS.map(([k], i) => at(i, k).join(",")).join(" ")}"/>
    ${STAT_ROWS.map(([k], i) => { const [x, y] = at(i, k); return `<circle cx="${x}" cy="${y}" r="3.5"/>`; }).join("")}
    ${STAT_ROWS.map(([k, name], i) => { const [x, y] = pt(i, R + 26); return `<text x="${x}" y="${y}">${name}<tspan dx="4">${tierOf(k, statOf(p, k))}</tspan></text>`; }).join("")}
  </svg>`;
}
// 口头禅这类短词：小标签，点字就地改，× 删掉
function chips(list, key, total = 5) {
  const items = list.map((t, i) => (S.slotEdit === `${key}#${i}`
    ? `<span class="pn-chip editing"><input id="slot-edit" data-key="${key}" data-i="${i}" maxlength="8" value="${esc(t)}" autocomplete="off"></span>`
    : `<span class="pn-chip" data-slot-edit="${key}#${i}" title="点一下改"><b>${esc(t)}</b><button type="button" data-command="persona.remove" data-args="${esc(JSON.stringify({ field: key, value: t }))}" aria-label="去掉${esc(t)}">×</button></span>`)).join("");
  const add = S.adding === key
    ? `<span class="pn-chip editing"><input id="slot-input" data-add="${key}" maxlength="8" placeholder="写一个" autocomplete="off"></span>`
    : list.length < total ? `<button class="pn-chip add" type="button" data-ui="input" data-adding="${key}">＋ 加一个</button>` : "";
  return `<div class="pn-chips">${items}${add}</div>`;
}
function slots(list, key, cls = "", total = 5, custom = false) {
  // 点字就地改（回车或点别处保存，Esc 不改），× 删掉
  const items = list.map((t, i) => (S.slotEdit === `${key}#${i}`
    ? `<div class="pn-slot ${cls} editing"><span>${iconOf(t)}</span><input id="slot-edit" data-key="${key}" data-i="${i}" maxlength="8" value="${esc(t)}" autocomplete="off"></div>`
    : `<div class="pn-slot ${cls}" data-slot-edit="${key}#${i}" title="点一下改"><span>${iconOf(t)}</span><small>${esc(t)}</small><button type="button" data-command="persona.remove" data-args="${esc(JSON.stringify({ field: key, value: t }))}" aria-label="去掉${esc(t)}">×</button></div>`)).join("");
  const blank = Math.max(1, total - list.length);
  const adding = S.adding === key ? `<div class="pn-slot blank"><input id="slot-input" data-add="${key}" maxlength="8" placeholder="写一个"></div>` : "";
  if (custom) return `<div class="pn-slots">${items}${adding || customSlot(key)}</div>`;
  return `<div class="pn-slots">${items}${adding}${Array.from({ length: S.adding === key ? blank - 1 : blank }, () => `<button class="pn-slot blank" type="button" data-ui="input" data-adding="${key}" aria-label="添加">＋</button>`).join("")}</div>`;
}
const customSlot = (key) => `<button class="pn-slot blank" type="button" data-ui="input" data-adding="${key}"><span>＋</span><small>自定义</small></button>`;
// 兴趣：常见的全摆出来，点一下选上、再点取消（和人格测试里一样）；最后一格自定义
function pickGrid(choices, list, key, cls = "") {
  const all = [...new Set([...choices, ...list])];
  const cells = all.map((t) => `<button class="pn-slot ${cls} ${list.includes(t) ? "picked" : ""}" type="button" data-command="persona.${list.includes(t) ? "remove" : "add"}" data-args="${esc(JSON.stringify({ field: key, value: t }))}"><span>${iconOf(t)}</span><small>${esc(t)}</small></button>`).join("");
  const add = S.adding === key ? `<div class="pn-slot blank"><input id="slot-input" data-add="${key}" maxlength="8" placeholder="写一个"></div>` : customSlot(key);
  return `<div class="pn-slots wide">${cells}${add}</div>`;
}
// 边界：平时只看已经设了的；常见的排成一排小标签，点一下加上
function pickRow(choices, list, key) {
  const left = choices.filter((t) => !list.includes(t));
  return left.length ? `<div class="pn-chips pn-pickrow"><span>点一下加上：</span>${left.map((t) => `<button class="pn-chip add" type="button" data-command="persona.add" data-args="${esc(JSON.stringify({ field: key, value: t }))}">${iconOf(t)} ${esc(t)}</button>`).join("")}</div>` : "";
}
