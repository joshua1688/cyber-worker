// 替你拟好的回复：她说了什么、要回的那句（直接改）、确认发送 / 不回；确认以后写几点发、发出去没有。
// 在审核页、聊天软件里处理的，后台推来新样子，这里原地换
import { note } from "./bubbles.js";
import { el, esc, PHONE, S, SCENE } from "./core.js";
import { body, fab } from "./dom.js";
import { enterChat } from "./window.js";

const args = (c, more = {}) => esc(JSON.stringify({ id: c.id, ...more }));
const SAVE_AFTER_MS = 300;
const link = (id, c, text) => `<button type="button" data-command="${id}" data-args="${args(c)}">${text}</button>`;

// 「16:59」；不是今天的带上日子
function clockOf(iso) {
  const d = new Date(iso), hm = iso.slice(11, 16);
  return d.toDateString() === new Date().toDateString() ? hm : `${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
}

function stateHtml(c) {
  const line = (ic, text, extra = "", cls = "") => `<div class="st ${cls}">${icon(ic)}${esc(text)}${extra}</div>`;
  if (c.status === "approved") {
    const later = c.send_after && new Date(c.send_after) > new Date();
    if (!later) return line("clock", "马上发");
    return c.auto ? line("clock", `${clockOf(c.send_after)} 自动发`, link("review.withdraw", c, "先别发"))
      : line("clock", `${clockOf(c.send_after)} 发出去`, link("review.now", c, "现在就发"));
  }
  if (c.status === "sending") return line("clock", "正在发…");
  if (c.status === "sent") return line("check", `${c.sent_at ? `${clockOf(c.sent_at)} ` : ""}${c.auto ? "自动" : ""}发出去了`, "", "ok");
  if (c.status === "failed") return line("minus", `没发成：${c.result || "原因不明"}`);
  return line("minus", c.result || "不回了");
}

function draw(n, c) {
  n.card = c;
  if (c.status === "pending") n.sent = null;
  const open = c.status === "pending";
  n.classList.toggle("done", !open);
  const area = n.querySelector("textarea");
  if (open && area && document.activeElement === area) return;  // 正在改：不重画
  n.innerHTML = `<h5><span class="rv-avatar">${esc([...c.who][0] || "")}</span>回${esc(c.who)}<small>${esc(c.app)}</small></h5>
    ${c.said ? `<div class="said">${esc(c.said)}</div>` : ""}
    ${open ? `<textarea class="mine" rows="1" data-ui="input" aria-label="要回的话">${esc(c.text)}</textarea>` : `<div class="mine">${esc(c.text)}</div>`}
    ${open && c.check ? `<div class="st">发之前看一眼：${esc(c.check)}</div>` : ""}
    ${open ? `<div class="acts"><button class="btn primary" type="button" data-command="review.send" data-args="${args(c, { text: c.text })}">确认发送</button>
      <button class="btn" type="button" data-command="review.skip" data-args="${args(c)}">不回</button>${c.wait_min ? `<small>${waitText(c.wait_min)}发</small>` : ""}</div>` : stateHtml(c)}`;
  // 听在这一排按钮上：做完时卡片常常已经重画过，按钮不在卡片里了，事件冒不到卡片
  n.querySelector(".acts")?.addEventListener("cw:command", (e) => done(n, c, e.detail));
}

function done(n, c, { id, undo }) {
  if (Commands.handlers[id]) return;  // 审核页自己提示、自己记
  if (id === "review.skip") undoToast({ undo }, "不回了");
  if (id === "review.send" && !PHONE) Growth.reviewed(c.draft, n.sent ?? c.text, c.who);  // 照你怎么改的学说话的样子
}

export function draftCard(c) {
  const n = el(`<div class="assist-draft" data-draft="${c.id}"></div>`);
  draw(n, c);
  n.addEventListener("input", (e) => {  // 确认时发的就是框里现在的字
    const send = n.querySelector('[data-command="review.send"]'), text = e.target.value.trim();
    send.dataset.args = JSON.stringify({ id: c.id, text });
    send.disabled = !text;
  });
  n.addEventListener("change", (e) => {  // 改了没马上发：存着，审核页看到的也是改过的
    const text = e.target.value.trim();
    setTimeout(() => {  // 点「确认发送」也会先离开输入框：那次由发送带着新字，不另存
      if (!text || n.sent != null || n.card.status !== "pending" || text === n.card.text) return;
      Commands.call("review.edit", { id: c.id, text }).catch((err) => toast(err.message, true));
    }, SAVE_AFTER_MS);
  });
  n.addEventListener("click", (e) => {
    const send = e.target.closest('[data-command="review.send"]');
    if (send) n.sent = JSON.parse(send.dataset.args).text;
  }, true);
  return n;
}

// 后台推来的：已经有的原地换样子，刚写好的加在最后
export function draftChanged({ card, fresh, text }) {
  const have = body.querySelectorAll(`.assist-draft[data-draft="${card.id}"]`);
  if (have.length) { have.forEach((n) => draw(n, card)); return; }
  if (!fresh || SCENE) return;
  body.querySelector(".assist-empty")?.remove();
  const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  if (text) note(text, "", null, true);
  body.append(draftCard(card));
  if (keep) body.scrollTop = body.scrollHeight;
  if (!S.open && text) {  // 窗口收着：头像点个头冒个气泡，点了打开聊天
    const face = fab.querySelector(".assist-face");
    if (face) Greet.ack(face, face, (spot) => enterChat(spot), text);
  }
}
