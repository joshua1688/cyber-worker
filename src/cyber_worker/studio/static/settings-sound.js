// 设置 › 通用「声音」：夜间免打扰和几个提示音开关。settings.js 打开设置时 import 进来，init 给它画页面要用的几样。
const TIMES = { quiet_from: "从几点开始", quiet_to: "到几点结束" };
let ctx = null;   // { dlg, update, render }
let pick = null;  // 正在选的时间 { key, from, value }：点开别处才存，选的过程中不来回写

function timeBox(data, key) {
  const open = pick?.key === key, value = open ? pick.value : data[key];
  return `<span class="qh-pick">
    <button type="button" class="input qh-time" data-ui="toggle" data-quiet="${key}" aria-haspopup="dialog" aria-expanded="${open}" aria-label="${TIMES[key]}">${icon("clock")}<span>${value}</span></button>
    ${open ? `<div class="menu tp-pop qh-pop" role="dialog" aria-label="${TIMES[key]}">${TimePicker.html(value)}</div>` : ""}</span>`;
}

export function view(data, row, sw) {
  const about = data.quiet_now ? `<span class="qh-on">免打扰中，${data.quiet_to} 恢复声音</span>` : "这段时间里，所有声音都静音";
  return `<div class="set-group">
    <div class="set-group-head"><b>声音</b></div>
    ${row("夜间免打扰", about, sw("quiet_hours"))}
    ${data.quiet_hours ? row("时段", "", `<span class="qh-range">${timeBox(data, "quiet_from")}<span class="muted">到</span>${timeBox(data, "quiet_to")}</span>`, "qh-row") : ""}
    ${row("录制提示音", "开始、停止录制时「叮」一声", sw("record_chime"))}
    ${row("执行提示音", "空跑、执行开始时「叮」一声", sw("run_chime"))}
    ${row("操作音效", "执行时给点击、打字、滚轮配上声音", sw("play_sounds"))}
    ${row("助手音效", "助手自己发出的各种声音", sw("assistant_sounds"))}
  </div>`;
}

export function drawn() {  // 页面画好以后：时间列表滚到选中的那一行
  const pop = ctx.dlg.querySelector(".qh-pop");
  if (!pop) return;
  fitDropdown(pop, ctx.dlg.querySelector("#set-body"));  // 靠近底边就往上展开
  TimePicker.bind(pop, (part, v) => {
    const [h, m] = pick.value.split(":");
    pick.value = part === "h" ? `${v}:${m}` : `${h}:${v}`;
    ctx.dlg.querySelector(`[data-quiet="${pick.key}"] span`).textContent = pick.value;
  });
}

function close(save) {
  const was = pick;
  pick = null;
  if (was && save && was.value !== was.from) ctx.update({ [was.key]: was.value });
  else ctx.render();
}

export async function init(given) {
  ctx = given;
  await loadScript("/static/time-picker.js");
  ctx.dlg.addEventListener("click", (e) => {
    const key = e.target.closest("[data-quiet]")?.dataset.quiet;
    if (!pick && !key) return;
    if (pick && !clickedOutside(e, ".qh-pop")) return;
    const was = pick?.key;
    if (pick) close(true);
    if (!key || key === was) return;
    const from = ctx.dlg.querySelector(`[data-quiet="${key}"] span`).textContent;
    pick = { key, from, value: from };
    ctx.render();
  });
  ctx.dlg.addEventListener("cancel", (e) => { if (pick) { e.preventDefault(); close(false); } });  // Esc 只收起，不改
  ctx.dlg.addEventListener("close", () => { if (pick) close(true); });
  return { view, drawn };
}
