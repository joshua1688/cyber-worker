// 记忆弹窗 › 一个游戏的「规则」一组（engine/rulebook）：表格最上面，一条一行。
// 一句话、按键：点字就地改；一排选项：点一下开 / 关（游戏不认的会自己关掉，虚线划掉）；数：加减框；开关：直接拨。
"use strict";

function ruleRows(sel, program, q) {
  const rows = (S.mem.rules?.[program] || []).filter((r) => !q || `${r.label}${ruleText(r)}`.includes(q));
  if (!rows.length) return "";
  const key = `${sel}|规则`, fold = S.memFold.has(key) && !q;
  const head = `<tr class="pn-mt-g"><td colspan="5"><button type="button" data-ui="toggle" data-mem-fold="${esc(key)}">${icon("chevron", fold ? "" : "open")}规则<i>${rows.length}</i></button></td></tr>`;
  if (fold) return head;
  return head + rows.map((r) => {
    const row = `#${program}|${r.key}`;
    return `<tr class="pn-rec pn-rule" data-mem-row="${esc(row)}"><td class="s">${memHit(r.label)}</td><td class="ar">→</td>${ruleCell(program, r, row)}
      <td class="d"><div class="pn-mt-end"><span class="when">${memDay(r.at)}</span></div></td></tr>`;
  }).join("");
}
function ruleText(r) {  // 搜索、改字时用的那段字
  if (r.type === "choices") return r.value.map((o) => o.name).join(" ");
  if (r.type === "keys") return r.value.join(" ");
  if (r.type === "switch") return r.value ? r.on_text || "是" : r.off_text || "不";
  return String(r.value ?? "");
}
function ruleCell(program, r, row) {
  const args = (extra) => esc(JSON.stringify({ program, key: r.key, ...extra }));
  if (r.type === "choices") {
    const fixed = new Set(r.fixed || []);
    const chips = r.value.map((o) => fixed.has(o.name)
      ? `<span class="pn-rule-chip">${memHit(o.name)}</span>`
      : `<button type="button" class="pn-rule-chip${o.on ? "" : " off"}" data-command="rule.option" data-args="${args({ option: o.name, on: !o.on })}" aria-pressed="${!!o.on}" title="${o.on ? "点一下关掉" : "点一下打开"}">${memHit(o.name)}</button>`).join("");
    return `<td class="a pn-rule-v" colspan="2"><div class="pn-rule-chips">${chips}</div></td>`;
  }
  if (r.type === "switch") {
    return `<td class="a pn-rule-v" colspan="2"><span class="pn-rule-sw"><button class="sched-sw ${r.value ? "on" : ""}" type="button" role="switch" aria-checked="${!!r.value}" aria-label="${esc(r.label)}" data-command="rule.set" data-args="${args({ value: !r.value })}"></button>${memHit(ruleText(r))}</span></td>`;
  }
  if (r.type === "number") {
    return `<td class="a pn-rule-v" colspan="2"><span class="pn-rule-num"><input type="number" min="1" max="99" value="${Number(r.value) || 1}" data-ui="input" data-rule-num="${esc(JSON.stringify({ program, key: r.key }))}" aria-label="${esc(r.label)}">${esc(r.unit || "")}</span></td>`;
  }
  const editing = S.memEdit === `${row}#value`;
  if (editing) return `<td class="a editing" colspan="2" data-mem-cell="value"><textarea class="pn-mt-ed" data-mem-field="value" rows="1">${esc(ruleText(r))}</textarea></td>`;
  if (r.type === "keys") {
    return `<td class="a pn-rule-v" colspan="2" data-mem-cell="value" title="点一下改${r.order ? `（按 ${esc(r.order)} 的顺序）` : ""}"><div class="pn-rule-chips">${r.value.map((k) => `<span class="pn-rule-chip key">${memHit(k)}</span>`).join("")}</div></td>`;
  }
  return `<td class="a" colspan="2" data-mem-cell="value" title="${esc(ruleText(r))}">${memHit(ruleText(r))}</td>`;
}
function ruleSave(row, value) {  // 一句话 / 按键改完回车
  const cut = row.lastIndexOf("|"), program = row.slice(1, cut), key = row.slice(cut + 1);
  return ruleCall({ program, key, value });
}
async function ruleCall(args, id = "rule.set") {
  try {
    const got = await Commands.call(id, args);
    if (got.data && got.data.lessons) S.mem = got.data;
  } catch (e) { toast(advise(e) || e.message || "没改成，再试一次", true); }
  render();
}
MAIN.addEventListener("change", (e) => {  // 加减框：松手时存一次
  const spec = e.target.dataset?.ruleNum;
  if (!spec) return;
  ruleCall({ ...JSON.parse(spec), value: Number(e.target.value) });
});
