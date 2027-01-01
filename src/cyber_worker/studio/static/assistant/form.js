// 输入积木：停下来等你回应的那一类（输出积木在 blocks.js）。一次提问 = 几个要填的 + 一排按钮，名单和后台的 engine/form.py 一样。
// 回答是一段人看得懂的字：第一行是按钮，下面一行一个「名字：内容」，只写改过的；打字回答也走同一条。
import { blocksHtml } from "./blocks.js";
import { settleChoice } from "./choices.js";
import { start } from "./composer.js";
import { el, esc } from "./core.js";

const YES = "要", NO = "不要", SEP = "、";
const pills = (f, multi) => `<div class="fm-pills" role="${multi ? "group" : "radiogroup"}">${f.options.map((o) =>
  `<button type="button" data-ui="pick" data-o="${esc(o)}" role="${multi ? "checkbox" : "radio"}" aria-checked="${[].concat(f.value).includes(o)}">${esc(o)}</button>`).join("")}</div>`;
const chosen = (row) => [...row.querySelectorAll('[aria-checked="true"]')].map((b) => b.dataset.o);

const edge = (f, k) => (f[k] == null ? "" : `${k}="${esc(String(f[k]))}"`);
const box = (f, type) => `<input class="fm-in" type="${type}" data-ui="input" ${type === "number" ? `step="${Number(f.step) || 1}"` : ""} ${edge(f, "min")} ${edge(f, "max")} aria-label="${esc(f.label)}" value="${esc(String(f.value ?? ""))}">`;

// 每种：html 怎么画、get 现在填的是什么、show 写进回答的字。wide = 名字单独一行，下面铺满
export const KINDS = {
  toggle: {
    html: (f) => `<label class="switch"><input type="checkbox" data-ui="toggle" aria-label="${esc(f.label)}" ${f.value ? "checked" : ""}><span></span></label>`,
    get: (row) => row.querySelector("input").checked, show: (v) => (v ? YES : NO),
  },
  text: {
    wide: true,
    html: (f) => (f.lines
      ? `<textarea class="fm-in" data-ui="input" rows="3" maxlength="300" aria-label="${esc(f.label)}" placeholder="${esc(f.hint || "")}">${esc(f.value || "")}</textarea>`
      : `<input class="fm-in" type="text" data-ui="input" maxlength="300" aria-label="${esc(f.label)}" placeholder="${esc(f.hint || "")}" value="${esc(f.value || "")}">`),
    get: (row) => row.querySelector(".fm-in").value.trim().replace(/\s*\n\s*/g, " "), show: (v) => v || "",  // 回答一行一项：换行并成空格
  },
  number: { html: (f) => box(f, "number"), get: (row) => row.querySelector("input").value, show: (v) => String(v ?? "") },  // 加减框由 stepper.js 套上
  date: { html: (f) => box(f, "date"), get: (row) => row.querySelector("input").value, show: (v) => v || "" },
  time: { html: (f) => box(f, "time"), get: (row) => row.querySelector("input").value, show: (v) => v || "" },
  choice: { wide: true, html: (f) => pills(f), get: (row) => chosen(row)[0] || "", show: (v) => v },
  choices: { wide: true, html: (f) => pills(f, true), get: chosen, show: (v) => v.join(SEP) },
};

export function formBlock(question, actions, fields) {
  const n = el(`<div class="assist-result ask-opts form-ask"></div>`);
  n.dataset.q = question;
  n.innerHTML = `<p>${esc(question)}</p>${fields.map((f, i) => f.show ? `<div class="fm-show">${blocksHtml({ blocks: [f.show] })}</div>` : `<div class="fm-row ${KINDS[f.type].wide ? "wide" : ""}" data-f="${i}"><span>${esc(f.label)}${f.required ? "<em>必填</em>" : ""}</span>${KINDS[f.type].html(f)}</div>`).join("")}
    <div class="acts">${actions.map((a, i) => [a, i]).reverse().map(([a, i]) => `<button type="button" class="btn ${i ? "" : "primary"}" data-ui="pick" data-act="${i}">${esc(a.title)}</button>`).join("")}</div>`;
  n.addEventListener("click", (e) => {
    if (n.dataset.q == null) return;
    const o = e.target.closest("[data-o]");
    if (o) {
      const on = o.getAttribute("aria-checked") === "true";
      if (o.getAttribute("role") === "radio") o.parentElement.querySelectorAll("[data-o]").forEach((x) => x.setAttribute("aria-checked", "false"));
      o.setAttribute("aria-checked", String(o.getAttribute("role") === "radio" || !on));
      return;
    }
    const b = e.target.closest("[data-act]");
    if (!b) return;
    const act = Number(b.dataset.act);
    if (!act) {  // 必填的空着、超出范围：停在那一行，不发出去
      const bad = fields.map((f, i) => n.querySelector(`[data-f="${i}"]`)).filter((row, i) => {
        if (!row) return false;  // 给人看的那几块
        const k = KINDS[fields[i].type], input = row.querySelector("input.fm-in");
        const wrong = (fields[i].required && fields[i].type !== "toggle" && !k.show(k.get(row))) || (input && (input.validity.badInput || input.validity.rangeUnderflow || input.validity.rangeOverflow));
        row.classList.toggle("bad", wrong);
        return wrong;
      });
      if (bad.length) { bad[0].querySelector("input, textarea, button").focus(); return; }
    }
    const changed = act ? [] : fields.flatMap((f, i) => {
      if (f.show) return [];
      const k = KINDS[f.type], now = k.show(k.get(n.querySelector(`[data-f="${i}"]`)));
      return now === k.show(f.value) ? [] : [`${f.label}：${now}`];
    });
    settleChoice(n);
    start([actions[act].title, ...changed].join("\n"));
  });
  return n;
}
