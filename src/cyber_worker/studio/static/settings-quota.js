// 设置 › 模型服务最下面的「用量」：订阅按额度算，每个额度一张卡片（剩余、进度条、恢复时间）；
// API 和本地模型按 Token 算，今天、本月各一张，能查余额的云端再写余额。服务商列表里不放数字。
// 查一次要两三秒：页面先画好空位，查到了就地填上，不重画（正在填的地址不会丢）。
const LOW = 20;  // 剩不到这么多就用提醒色
let quota = {};  // 服务商 → [{ name, left, resets }]
let money = { id: "", text: "" };  // 选中的那家云端账户的余额
let busy = true;  // 还没查到第一次：写「正在查…」
let ctx = null;  // { dlg }

const tone = (left) => (left <= 0 ? "out" : left < LOW ? "low" : "");

// 一张卡片，从上往下：哪一段时间（右上角可以带一样顺带看的）、大号数字、下面的细节
const card = (name, aside, big, unit, foot, mood = "") => `
  <div class="quota-card ${mood}">
    <div class="quota-line"><span>${name}</span><span>${aside}</span></div>
    <div class="quota-big">${big}${unit ? `<small>${unit}</small>` : ""}</div>
    ${foot}
  </div>`;

function full(id) {
  return (quota[id] || []).map((w) => card(escapeHtml(w.name), "", w.left <= 0 ? "已用完" : `${w.left}%`, w.left <= 0 ? "" : "剩余",
    `<div class="quota-bar" role="meter" aria-label="${escapeHtml(w.name)}剩余" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${w.left}"><i style="width:${w.left}%"></i></div>
    <div class="quota-line">${w.resets ? `${escapeHtml(w.resets)} 恢复` : ""}</div>`, tone(w.left))).join("");
}

export const detail = (id) => `<div class="quota${busy ? " busy" : ""}" data-quota-full="${id}">${full(id)}</div>`;

export function tokens(id, u) {
  const one = (name, x) => card(name, `${shortCount(x.asks)} 次请求`, shortCount(x.input + x.output), "Token",
    `<div class="quota-line">输入 ${shortCount(x.input)} · 输出 ${shortCount(x.output)}</div>`);
  const cards = u ? `<div class="quota">${one("今天", u.today)}${one("本月", u.month)}</div>` : `<span class="llm-stat muted">本月还没用过</span>`;
  return `${cards}<span class="llm-stat muted" data-money="${id}">${money.id === id ? money.text : ""}</span>`;
}

// 近 30 天每天一根柱子；鼠标放上去（或键盘移过去）写那天用了多少
export function chart(u, own) {
  const days = u?.days || [], top = Math.max(0, ...days);
  if (!top) return "";
  const name = (back) => { const d = new Date(); d.setDate(d.getDate() - back); return `${d.getMonth() + 1} 月 ${d.getDate()} 日`; };
  const bars = days.map((n, i) => {
    const back = days.length - 1 - i, tip = `${back ? name(back) : "今天"} ${shortCount(n)} Token`;
    return `<span class="use-day" tabindex="0" role="img" aria-label="${tip}"><i style="height:${n ? Math.max(3, (n / top) * 100) : 0}%"></i><b>${tip}</b></span>`;
  }).join("");
  return `<div class="use-chart">
    <div class="quota-line"><span>近 30 天每天用量${own ? "（只算在这里用的）" : ""}</span><span>最多一天 ${shortCount(top)} Token</span></div>
    <div class="use-bars">${bars}</div>
    <div class="quota-line"><span>${name(days.length - 1)}</span><span>今天</span></div>
  </div>`;
}

export async function loadMoney(id) {
  const got = await api("GET", "/api/llm/balance").catch(() => null);
  money = { id, text: got?.balance ? `账户余额 ${escapeHtml(got.balance)}` : "" };
  const el = ctx.dlg.querySelector(`[data-money="${id}"]`);
  if (el) el.innerHTML = money.text;
}

export async function load() {
  const got = await api("GET", "/api/llm/usage").catch(() => null);
  busy = false;
  quota = got || quota;
  for (const el of ctx.dlg.querySelectorAll("[data-quota-full]")) {
    el.classList.remove("busy");
    el.innerHTML = full(el.dataset.quotaFull);
  }
}

export function init(c) {
  ctx = c;
  return { detail, load, tokens, chart, loadMoney };
}
