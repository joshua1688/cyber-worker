// 导出聊天截图时按日期选：快捷几项常驻一排，「选日期」弹出月历，点一天是那天，再点一天是一段。只管选哪几天，勾哪些由 chat-share.js 接
import { el } from "./core.js";

const DAY = /^(\d+)-(\d+)-(\d+)$/;
const WEEK_DAYS = 7;
const two = (n) => String(n).padStart(2, "0");
export const dayOf = (d) => `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
const back = (n) => { const d = new Date(); d.setDate(d.getDate() - n); return dayOf(d); };

/** 12月26日 / 12月23–26日 / 11月28日–12月3日；不是今年的带上年份 */
export function rangeText([from, to]) {
  const [, y1, m1, d1] = DAY.exec(from).map(Number), [, y2, m2, d2] = DAY.exec(to).map(Number);
  const year = (y) => (y === new Date().getFullYear() && y1 === y2 ? "" : `${y}年`);
  const start = `${year(y1)}${m1}月${d1}`;
  if (from === to) return `${start}日`;
  if (y1 === y2 && m1 === m2) return `${start}–${d2}日`;
  return `${start}日–${y1 === y2 ? "" : year(y2)}${m2}月${d2}日`;
}

/** 常驻的快捷几项：[名字, [从, 到]] */
export const quickRanges = () => [["今天", [back(0), back(0)]], ["昨天", [back(1), back(1)]], ["近 7 天", [back(WEEK_DAYS - 1), back(0)]]];
export const sameRange = (a, b) => !!a && !!b && a[0] === b[0] && a[1] === b[1];

/** 月历弹层。days：聊过的日子 → 那天最早一条；range：现在选着的 [从, 到]；pick(range)：选了 */
export function daysPop({ days, range, pick }) {
  const had = Object.keys(days), all = [had[0], had.at(-1)];
  const inside = (day, r) => !!r && day >= r[0] && day <= r[1];
  const n = el(`<div class="ex-pop" role="dialog" aria-label="选日期"></div>`);
  let now = range, half = false;  // half：刚点了一天，再点一天就是一段
  let month = Calendar.monthOf(range?.[1] || all[1]);

  function render() {
    n.innerHTML = Calendar.html({ month, min: Calendar.monthOf(all[0]), max: Calendar.monthOf(all[1]), mark: (day) => ({
        cls: [days[day] && "has", now && (day === now[0] || day === now[1]) ? "on" : inside(day, now) && "in"].filter(Boolean).join(" "),
        off: !days[day] }) });
  }
  n.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.cal) { month = Calendar.shift(month, +b.dataset.cal); render(); return; }
    const day = b.dataset.day;
    now = half ? [now[0], day].sort() : [day, day];
    half = !half;
    render();
    pick(now);
  });
  render();
  return n;
}
