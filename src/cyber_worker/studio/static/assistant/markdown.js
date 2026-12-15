// 回答里的排版：模型写的 Markdown（CommonMark / GFM 常用的那一小部分）换成积木，用 blocks.js 画在气泡里。
// 不认 HTML（照字显示），只认：# 小标题、单独一行的 **小标题**、1. / - 列表（条目下面的「> 原话」归这一条）、
// > 引用、> [!WARNING] 提示框（GitHub 写法，也认中文「注意」「提示」）、``` 代码块、| 表格 |、行内 **加粗** `代码` [字](网址)。
import { note } from "./bubbles.js";
import { esc } from "./core.js";

const HEADING = /^#{1,6}\s+(.+?)\s*#*$/;
const BOLD_LINE = /^\*\*([^*\n]{1,30})\*\*\s*[:：]?\s*$/;          // 单独一行的 **分析**：当小标题
const LIST = /^\s*(?:(\d+)[.、．)）]|[-*•·])\s+(.*)$/;
const FENCE = /^\s*```\s*([\w+-]*)\s*$/;
const ALERT = /^>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION|说明|提示|小贴士|重要|注意|警告|小心)\]\s*(.*)$/i;
const TONE = { note: "note", 说明: "note", tip: "tip", 提示: "tip", 小贴士: "tip", important: "important", 重要: "important",
  warning: "warning", 注意: "warning", 警告: "warning", caution: "caution", 小心: "caution" };
// 「**注意**：……」「风险提示：……」这样开头的一段也是提示框
const LABELED = /^\*{0,2}(注意|风险提示|风险|提醒|小心|警告|小贴士|提示)\*{0,2}\s*[:：]\s*(.+)$/;
const LABEL_TONE = { 注意: "warning", 风险提示: "warning", 风险: "warning", 提醒: "warning", 警告: "warning", 小心: "caution", 小贴士: "tip", 提示: "tip" };
const TABLE_SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const RULE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;

const DEPTH = 3;  // 分点最多几层
const indentOf = (line) => line.match(/^[ \t]*/)[0].replace(/\t/g, "    ").length;
const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

// 写了排版的回答：整段放一个气泡、照积木画；没写就照旧一句一句发
export function isRich(text) {
  const lines = String(text || "").split("\n");
  return lines.some((l, i) => HEADING.test(l) || BOLD_LINE.test(l) || FENCE.test(l) || ALERT.test(l)
    || (l.includes("|") && TABLE_SEP.test(lines[i + 1] || "")))
    || lines.filter((l) => LIST.test(l)).length >= 2;
}

// 一条列表：「**名字**：说明」拆成名字 + 说明
function itemOf(text) {
  const m = text.match(/^\*\*([^*]{1,30})\*\*\s*[:：]?\s*(.*)$/);
  return m ? { title: m[1], ...(m[2] ? { text: m[2] } : {}) } : { text };
}

export function parse(text) {
  const lines = String(text || "").replace(/\r/g, "").split("\n");
  const out = [];
  let para = [], list = null, inItem = false;  // inItem：上一行是列表条目（或它的续行）
  let stack = [];  // 嵌套列表：每一层的缩进和那一层的清单，最外层在前
  const flushPara = () => { if (para.length) out.push({ type: "text", text: para.join("\n") }); para = []; };
  const flushList = () => { if (list) out.push(list); list = null; stack = []; };
  const flush = () => { flushPara(); flushList(); };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    let m;
    if (!line.trim()) { flushPara(); inItem = false; continue; }  // 空行：段落断开，列表还能接着
    if ((m = line.match(FENCE))) {
      flush();
      const code = [];
      for (i++; i < lines.length && !FENCE.test(lines[i]); i++) code.push(lines[i]);
      out.push({ type: "code", text: code.join("\n"), ...(m[1] ? { lang: m[1] } : {}) });
      continue;
    }
    if (RULE.test(line)) { flush(); continue; }
    if ((m = line.match(HEADING)) || (m = line.match(BOLD_LINE))) { flush(); out.push({ type: "heading", text: m[1] }); continue; }
    if ((m = line.match(ALERT))) {
      flush();
      const body = m[2] ? [m[2]] : [];
      for (; i + 1 < lines.length && /^>/.test(lines[i + 1]); i++) body.push(lines[i + 1].replace(/^>\s?/, ""));
      out.push({ type: "callout", tone: TONE[m[1].toLowerCase()] || TONE[m[1]] || "note", text: body.join("\n").trim() });
      continue;
    }
    if (/^\s*>/.test(line)) {
      const q = [line.replace(/^\s*>\s?/, "")];
      for (; i + 1 < lines.length && /^\s*>/.test(lines[i + 1]); i++) q.push(lines[i + 1].replace(/^\s*>\s?/, ""));
      const last = stack.at(-1)?.list.items.at(-1);
      if (last && !para.length && !last.quote) { last.quote = q.join("\n").trim(); continue; }  // 列表里这一条的原话
      flush();
      out.push({ type: "quote", text: q.join("\n").trim() });
      continue;
    }
    if (line.includes("|") && TABLE_SEP.test(lines[i + 1] || "")) {
      flush();
      const columns = cells(line), rows = [];
      for (i += 2; i < lines.length && lines[i].includes("|") && lines[i].trim(); i++) rows.push(cells(lines[i]));
      i--;
      out.push({ type: "table", columns, rows, plain: true });
      continue;
    }
    if ((m = line.match(LIST))) {
      flushPara();
      const ordered = !!m[1];
      const indent = indentOf(line);
      // 比上一层的标记往里缩了（至少两格）：是上一条下面的小点（CommonMark 的嵌套列表），最多三层
      while (stack.length > 1 && indent < stack[stack.length - 1].indent) stack.pop();
      const top = stack[stack.length - 1];
      const parent = top?.list.items[top.list.items.length - 1];
      if (top && parent && indent >= top.indent + 2 && stack.length < DEPTH) {
        // 这一条自己就是下一层的清单：items 是它下面的小点（和积木里的写法一样）
        Object.assign(parent, { ordered, items: [], ...(ordered && +m[1] > 1 ? { start: +m[1] } : {}) });
        stack.push({ indent, list: parent });
      } else if (stack.length <= 1) {
        if (list && list.ordered !== ordered) flushList();
        // 编号接着写：中间夹了一段话断开的「3. …」从 3 数起（CommonMark 的起始编号）
        if (!list) {
          list = { type: "list", ordered, items: [], ...(ordered && +m[1] > 1 ? { start: +m[1] } : {}) };
          stack = [{ indent, list }];
        }
      }
      stack[stack.length - 1].list.items.push(itemOf(m[2].trim()));
      inItem = true;
      continue;
    }
    if ((m = line.trim().match(LABELED)) && !para.length) { flush(); out.push({ type: "callout", tone: LABEL_TONE[m[1]], text: m[2] }); continue; }
    const last = stack.at(-1)?.list.items.at(-1);
    // 条目下面缩进的续行，或紧挨着条目、没空行的下一行（CommonMark 的懒续行：「1. **名字**」换行写说明）
    if (last && (/^\s{2,}\S/.test(line) || inItem) && !para.length) { last.text = last.text ? `${last.text}\n${line.trim()}` : line.trim(); continue; }
    flushList();
    inItem = false;
    para.push(line.trim());
  }
  flush();
  return out;
}

// 行内：先转义，再认 `代码`、**加粗**、[字](网址)；代码里的星号不当加粗
export function inline(s) {
  const codes = [];
  let h = esc(s ?? "").replace(/`([^`\n]+)`/g, (_, c) => `\u0000${codes.push(c) - 1}\u0000`);
  h = h.replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  return h.replace(/\u0000(\d+)\u0000/g, (_, k) => `<code>${esc(codes[+k])}</code>`);
}

// 发到别处、复制成纯文字时：标记去掉，提示框写成「注意：…」
export function plainOf(text) {
  return String(text || "").replace(/^\s*```.*$/gm, "").replace(/^>\s*\[!(\w+|[一-龥]+)\]\s*/gm, (_, t) => `${TONE_WORD[TONE[t.toLowerCase()] || TONE[t]] || "注意"}：`)
    .replace(/^#{1,6}\s+/gm, "").replace(/\*\*([^*\n]+)\*\*/g, "$1").replace(/`([^`\n]+)`/g, "$1");
}
export const TONE_WORD = { note: "说明", tip: "小贴士", important: "重要", warning: "注意", caution: "小心" };
