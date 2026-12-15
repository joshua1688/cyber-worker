// 月历：审计页选日期、定时任务选哪天共用一个样子（css/calendar.css）。只出 HTML，点哪天由各页自己接。
const Calendar = {
  dayStr(d) {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  },
  monthOf: (day) => day.slice(0, 7),
  shift(month, n) {
    const d = new Date(`${month}-01T00:00:00`);
    d.setMonth(d.getMonth() + n);
    return Calendar.dayStr(d).slice(0, 7);
  },
  // month YYYY-MM；selected 选中的那天；min / max 能翻到的最早 / 最晚月份；
  // mark(day) → {cls, tip, off}：cls 加在格子上（has / bad 带小圆点），off = 这天不能选；legend 放在最下面的说明
  html({ month, selected, min, max, mark = () => ({}), legend = "" }) {
    const today = Calendar.dayStr(new Date());
    const first = new Date(`${month}-01T00:00:00`);
    const blanks = (first.getDay() + 6) % 7;
    const count = new Date(first.getFullYear(), first.getMonth() + 1, 0).getDate();
    let cells = "<span></span>".repeat(blanks);
    for (let n = 1; n <= count; n++) {
      const day = `${month}-${String(n).padStart(2, "0")}`;
      const m = mark(day) || {};
      const cls = [day === selected && "on", day === today && "today", m.cls].filter(Boolean).join(" ");
      cells += `<button type="button" data-ui="pick" class="cal-day ${cls}" data-day="${day}"${m.tip ? ` title="${m.tip}"` : ""} ${m.off ? "disabled" : ""}>${n}<i></i></button>`;
    }
    const [y, mo] = month.split("-");
    return `
      <div class="cal-head">
        <button type="button" data-ui="nav" class="day-arrow" data-cal="-1" aria-label="上个月" ${min && month <= min ? "disabled" : ""}>${icon("chevron")}</button>
        <b>${y} 年 ${+mo} 月</b>
        <button type="button" data-ui="nav" class="day-arrow next" data-cal="1" aria-label="下个月" ${max && month >= max ? "disabled" : ""}>${icon("chevron")}</button>
      </div>
      <div class="cal-grid cal-week">${[..."一二三四五六日"].map((w) => `<span>${w}</span>`).join("")}</div>
      <div class="cal-grid">${cells}</div>${legend}`;
  },
};
