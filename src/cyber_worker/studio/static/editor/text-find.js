// 工作流编辑页：按文字找：认画面上的字、挑能拿来找的、点一段字换成按它找
"use strict";

// ---------------- 按文字找 ----------------

const ELLIPSIS = ["…", "...", "⋯"];  // 名字太长显示不全时末尾的省略号（同 locator/text.ELLIPSIS）
const ROW_REACH = 120;  // 点在同一行、离字这么近也算点的是这段字（同 locator/text.ROW_REACH）
const ICON_PREFIX = /^[A-Za-z]\s+(?=[^\x00-\x7f])/u;  // 开头单独一个字母再空格、后面是中文：多半是图标被认成了字母（同 locator/text.ICON_PREFIX）
const HAS_VAR = /\{[^{}]+\}/u;
// 每次都不一样的字（时间、日期、未读数）和太短的（头像常被认成「0」）不拿来找（同 locator/text.usable）
const DAY_WORDS = /昨天|今天|前天|刚刚|(星期|周)[一二三四五六日天]|上午|下午|中午|晚上|凌晨|早上|(秒|分钟|小时|天)前/gu;
const volatile = (t) => /^[\d\s:：/.\-+%·]*$/u.test(t.replace(DAY_WORDS, ""));
const usable = (text) => {
  const t = targetOf({ text, x: 0, y: 0, w: 0, h: 0 }).text;
  return t.normalize("NFKC").replace(/\s+/gu, "").length >= 2 && !volatile(t);
};

// 按这一段字找：显示不全（末尾省略号）的去掉省略号、改成「包含」（同 locator/text.target_of）
function targetOf(box, old = {}) {
  // 去掉的部分（图标、省略号）连同它在框里占的宽度一起去掉（按字宽算，同 locator/text.target_of）：
  // 执行时「包含」点的是剩下这几个字的中间，两边得是同一个参照
  const width = (t) => [...t].reduce((n, c) => n + (/[\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe4f\uff00-\uff60\uffe0-\uffe6]/u.test(c) ? 2 : 1), 0);
  const line = box.text.trim(), unit = box.w / Math.max(width(line), 1);
  let text = line, match = "exact", x = box.x;
  const icon = ICON_PREFIX.exec(text);
  if (icon) {
    x = Math.round((box.x + width(icon[0]) * unit) * 10) / 10;
    [text, match] = [text.slice(icon[0].length), "contains"];
  }
  const e = ELLIPSIS.find((t) => text.endsWith(t));
  if (e) [text, match] = [text.slice(0, -e.length).trimEnd(), "contains"];
  const w = text === line ? box.w : Math.round(width(text) * unit * 10) / 10;
  const keep = { timeout: old.timeout, region: old.region };
  return { ...Object.fromEntries(Object.entries(keep).filter(([, v]) => v != null)), text, match,
    x, y: box.y, w, h: box.h };
}

// 点 (x, y) 点的是哪段字：点在字上，或同一行、离字不远；只看能拿来找的字（同 locator/text.text_at）
function textAt(boxes, x, y) {
  const gap = (b) => Math.max(b.x - x, 0, x - (b.x + b.w));
  const near = boxes.filter((b) => b.y - 4 <= y && y <= b.y + b.h + 4 && gap(b) <= ROW_REACH && usable(b.text));
  const box = near.sort((a, b) => gap(a) - gap(b) || Math.abs(a.y + a.h / 2 - y) - Math.abs(b.y + b.h / 2 - y))[0];
  return box ? titleOf(box, boxes) : null;
}

// 这一项的第一行：正上方紧挨着、左边对齐的那行字（会话名字在最后一条消息上面）（同 locator/text.title_of）
function titleOf(box, boxes) {
  for (;;) {
    const above = boxes.filter((b) => b !== box && usable(b.text) && Math.abs(b.x - box.x) <= 8
      && Math.abs(box.y - (b.y + b.h)) <= 6 && b.y < box.y);
    if (!above.length) return box;
    box = above.sort((a, b) => b.y - a.y)[0];
  }
}

function textParams(s) {
  const t = s.text_target?.text || "";
  const p = { ...frameParams(), text: HAS_VAR.test(t) ? "" : t, match: s.text_target?.match || "exact" };
  return new URLSearchParams(Object.entries(p).filter(([, v]) => v != null));
}

// 选中按文字找的步骤（或正在「换一段字」）：认出画面上的字，画布上框出来，面板里说当前画面找不找得到。
// 同一张画面、同一段字只认一次
function syncTexts() {
  const s = S.workflow?.steps[S.selected];
  const want = s && S.frame !== "shot" && S.shownUrl
    && ((s.action === "click" || s.action === "hover") ? (locateMode(s) === "text" || S.pickText === S.selected)
      : isCtrl(s) && S.pickText === S.selected);
  if (!want) {
    if (S.pickText != null && S.pickText !== S.selected) S.pickText = null;
    if (S.texts) {
      S.texts = null;
      stage.setTexts(null);
    }
    return;
  }
  const params = textParams(s);
  const key = `${S.id}|${S.shownUrl}|${params}`;
  if (S.texts?.key === key) return stage.setTexts(S.texts.data || null, S.pickText === S.selected);
  S.texts = { key };
  stage.setTexts(null, S.pickText === S.selected);
  api("GET", `/api/workflows/${S.id}/texts?${params}`).then((d) => {
    if (S.texts?.key !== key) return;
    S.texts.data = d;
    stage.setTexts(d, S.pickText === S.selected);
    renderStepPane();
  }).catch((e) => {
    if (S.texts?.key !== key) return;
    S.texts.error = e.message;
    renderStepPane();
  });
}

// 认出来的字（等它认完）：「按文字找」要在点击处找字时用
async function textsNow(s) {
  syncTexts();
  for (let i = 0; i < 100 && S.texts && !S.texts.data && !S.texts.error; i++) await new Promise((r) => setTimeout(r, 100));
  if (S.texts?.error) toast(S.texts.error, true);
  return S.texts?.data || null;
}

// 切到「按文字找」：已经有要找的字就直接切；没有就用点击处的那段字；点击处没有字就让人在画面上点一段
async function useText() {
  const i = S.selected, s = S.workflow.steps[i];
  if (s.text_target) return mutate((sc) => {
    sc.steps[i].locate = "text";
    followTarget(sc.steps[i], sc.steps[i].text_target);
  });
  S.pickText = i;
  render();
  const d = await textsNow(s);
  if (S.selected !== i || S.pickText !== i || !d) return;
  const box = textAt(d.boxes, s.x, s.y);
  if (box) return pickText(box);
  toast("点击处附近没认出字：在左边画面上点一段字", "info");
}

// 画面上点了一段字（「换一段字」时）：按它找
function pickText(box) {
  const i = S.pickText;
  if (i == null || !S.workflow?.steps[i]) return;
  S.pickText = null;
  if (isCtrl(S.workflow.steps[i])) {  // 判断、重复要找的字：数字会变，写成 N
    const path = CTL.pick;
    CTL.pick = null;
    return mutate((sc) => setPath(sc.steps[i], path, box.text.replace(/\d+/g, "N")));
  }
  mutate((sc) => {
    const st = sc.steps[i];
    st.text_target = targetOf(box, st.text_target || {});
    st.locate = "text";
    followTarget(st, st.text_target);
  });
}

function cancelPickText() {
  if (S.pickText == null) return false;
  S.pickText = null;
  CTL.pick = null;
  render();
  return true;
}

// 「只在一块区域里找」框好了
function setTextRegion(r) {
  setAnchorMode(false);
  const i = S.selected;
  if (!S.workflow?.steps[i]?.text_target) return;
  mutate((sc) => (sc.steps[i].text_target.region = { x: r.x, y: r.y, w: r.w, h: r.h }));
}
