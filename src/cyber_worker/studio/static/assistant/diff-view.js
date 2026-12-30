// 文件改动视图（unified diff）：行号、+ / −、语法配色，一行里真正改了的几个字底色更亮
import { esc } from "./core.js";

const KEYWORDS = new Set(("as assert async await break case catch class const continue def del do elif else enum except export extends final finally fn for from func function global if implements "
  + "import in instanceof interface is lambda let match new nonlocal not and or of package pass private protected public raise return static struct super switch then this throw throws try type "
  + "typeof var void when while with yield True False None true false null undefined nil self").split(" "));
const STRING = String.raw`"""[^]*?(?:"""|$)|'''[^]*?(?:'''|$)|"(?:\\.|[^"\\])*"?|'(?:\\.|[^'\\])*'?`;
const REST = String.raw`(?<num>#[\da-fA-F]{3,8}\b|\b\d[\w.%]*)|(?<word>[A-Za-z_$][\w$]*)`;
const grammar = (comment, string = STRING) => new RegExp(`(?<note>${comment})|(?<str>${string})|${REST}`, "g");
const HASH = grammar("#.*"), SLASH = grammar(String.raw`\/\/.*|\/\*.*?(?:\*\/|$)`, `${STRING}|\`(?:\\\\.|[^\`\\\\])*\`?`);
const CSS = grammar(String.raw`\/\*.*?(?:\*\/|$)`), SQL = grammar("--.*"), DATA = grammar("(?!)");
const MARKDOWN = /(?<word>^#{1,6} .*)|(?<str>`[^`]*`)/g;
const BY_EXT = Object.entries({ "py rb sh zsh bash yaml yml toml ini conf r pl": HASH, "js mjs ts tsx jsx java kt kts c h cpp cc cs go rs swift php dart": SLASH, "css scss less": CSS,
  sql: SQL, "json jsonl": DATA, "md markdown": MARKDOWN }).flatMap(([names, rule]) => names.split(" ").map((x) => [x, rule]));
const grammarOf = (path) => new Map(BY_EXT).get(path.split(".").pop().toLowerCase());

// 每个字的语法颜色
function colours(text, rule) {
  const out = Array(text.length).fill("");
  if (!rule) return out;
  for (const m of text.matchAll(rule)) {
    const g = m.groups;
    const kind = g.note ? "note" : g.str ? "str" : g.num ? "num" : rule === MARKDOWN || KEYWORDS.has(m[0]) ? "kw" : text[m.index + m[0].length] === "(" ? "call" : "";
    if (kind) out.fill(kind, m.index, m.index + m[0].length);
  }
  return out;
}

const CHANGED_MAX = 0.5;  // 改掉的超过一半：等于重写了一行，不再标哪几个字
const wordsOf = (text) => text.match(/\w+|\s+|[^\w\s]/gu) || [];
// 删的一行和加的一行，各自哪几个字不一样（最长公共子序列）
function changedWords(before, after) {
  const a = wordsOf(before), b = wordsOf(after);
  const best = Array.from({ length: a.length + 1 }, () => new Uint16Array(b.length + 1));
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) best[i][j] = a[i] === b[j] ? best[i + 1][j + 1] + 1 : Math.max(best[i + 1][j], best[i][j + 1]);
  const left = [], right = [];
  let i = 0, j = 0;
  const put = (side, word, on) => { for (let k = 0; k < word.length; k++) side.push(on); };
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) { put(left, a[i++], false); put(right, b[j++], false); }
    else if (j >= b.length || (i < a.length && best[i + 1][j] >= best[i][j + 1])) put(left, a[i++], true);
    else put(right, b[j++], true);
  }
  const share = [...left, ...right].filter(Boolean).length / (left.length + right.length || 1);
  return share > CHANGED_MAX ? [] : [left, right];
}
// 连着删的几行和紧跟着加的几行，按顺序一对一比
function pairs(lines) {
  const marks = new Map();
  for (let i = 0; i < lines.length;) {
    let mid = i;
    while (lines[mid]?.[0] === "-") mid++;
    let end = mid;
    while (lines[end]?.[0] === "+") end++;
    for (let k = 0; k < Math.min(mid - i, end - mid); k++) {
      const [l, r] = changedWords(lines[i + k][1], lines[mid + k][1]);
      if (l) { marks.set(i + k, l); marks.set(mid + k, r); }
    }
    i = Math.max(end, i + 1);
  }
  return marks;
}

function code(text, rule, mark, from) {
  const colour = colours(text, rule);
  let html = "";
  for (let i = from; i < text.length;) {
    let j = i + 1;
    while (j < text.length && colour[j] === colour[i] && !!mark?.[j] === !!mark?.[i]) j++;
    const cls = [colour[i] && `c-${colour[i]}`, mark?.[i] && "hit"].filter(Boolean).join(" ");
    html += cls ? `<em class="${cls}">${esc(text.slice(i, j))}</em>` : esc(text.slice(i, j));
    i = j;
  }
  return html;
}

const KIND = { "+": ["a", "+"], "-": ["r", "-"] };
const FOLDS = 40;  // 一行最多折成这么多行：每行前面都有 + / -
// lines：[+ / - / 空格是原文 / @ 是中间隔了一段, 内容, 行号]
export function diffHtml(path, lines) {
  const rule = grammarOf(path), marks = pairs(lines);
  const shared = Math.min(...lines.filter(([s, x]) => s !== "@" && x.trim()).map(([, x]) => x.search(/\S/)), 99);  // 共同的缩进不画，窄卡片里少折行
  const digits = Math.max(...lines.map((x) => String(x[2] || "").length), 1);
  return `<div class="ag-diff" style="--digits:${digits}">${lines.map(([sign, text, n], i) => {
    if (sign === "@") return `<div class="gap"><i>…</i></div>`;
    const [cls, mark] = KIND[sign] || ["", ""];
    return `<div class="${cls}"><i>${n || ""}</i><b${mark ? ` data-sign="${`${mark}\n`.repeat(FOLDS)}"` : ""}></b><span>${code(text, rule, marks.get(i), shared)}</span></div>`;
  }).join("")}</div>`;
}
