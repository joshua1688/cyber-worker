// 它干活时你插的话从发送键上方冒出来、它的回话从头像冒出来，头像上的「思考中」
import { active, el, face, me, S, SCENE } from "./core.js";
import { assist, fab, fsBar, fsSend, sendBtn } from "./dom.js";
import { fsAva, setChat } from "./fullscreen.js";
import { sceneChats, spoken } from "./history.js";
import { saidHere } from "./scene.js";
import { fresh } from "./voice.js";
import { enterChat } from "./window.js";
import { wkBusy } from "./workers.js";
// 你在干活时插的话：从发送键上方冒出来（尖角对着发送键），念完收走（不进聊天记录）。收走了才 resolve：它这时才开口
export let speaking = Promise.resolve();
export function mine(text) {
  document.querySelectorAll(".assist-mine").forEach((n) => n.remove());
  const b = el(`<div class="greet-bubble assist-mine" role="status"></div>`);
  b.textContent = text;
  document.body.append(b);
  const bar = S.full && !S.chat;  // 全屏时冒在底下那个输入框上方
  const box = (bar ? fsBar : assist.querySelector(".assist-form")).getBoundingClientRect();
  const send = (bar ? fsSend : sendBtn).getBoundingClientRect();
  const cx = send.left + send.width / 2, w = b.offsetWidth;
  // 气泡多大就多大，只挪尖角：尖角靠右下对着发送键，气泡往左长；气泡窄时尖角往中间收，不出边框
  const size = 6, half = size / 2;  // 小尖角：一个字的气泡也不显得尖角太宽
  const tip = Math.min(22, (w - size) / 2);  // 尖角左边离气泡右边多远
  const left = Math.min(Math.max(16, cx + tip + half - w), innerWidth - 16 - w);
  b.style.left = `${left}px`;
  b.style.bottom = `${innerHeight - box.top + 10}px`;
  b.style.setProperty("--tip-size", `${size}px`);
  b.style.setProperty("--tip", `${Math.min(Math.max(8, left + w - cx - half), w - 8 - size)}px`);
  const show = Math.min(3000, Math.max(1500, [...text].length * 120));  // 一个字约 0.12 秒，念得完
  speaking = new Promise((done) => setTimeout(() => {
    b.classList.add("greet-bye");
    setTimeout(() => { b.remove(); done(); }, 340);
  }, show));
  return speaking;
}
// 干活时它回话从哪个头像冒、点气泡做什么。全屏、聊天窗收着：右下角头像藏起来了，冒在底栏左边的头像上，点它推出聊天窗
// 全屏推出了聊天窗：回的话聊天记录里就有，不再从右上角的头像冒气泡
export function talkFace() {
  if (S.full) return S.chat ? [null, null] : [fsAva, () => setChat(true)];
  return S.open ? [assist.querySelector(".assist-me"), () => {}] : [fab.querySelector(".assist-face"), (spot) => enterChat(spot)];
}
// 模型读到插的话、想好下一步了：头像点一下头，把它回的那句冒在头顶（没回就说「收到」）
export function heard(run, d) {
  // 录像、直播用的场景页：你插的话是在你那一页发送时自己冒的，这里只能从记录里看到，照样冒出来，回的话排在它后面。
  // 刚打开时已经回完（或想完不回）的：你的话和它的回话都不再冒；还没回的照样先冒你的话，
  // 不然录像开始前说的那句没了，只剩它的回话，像它自己冒出来的
  if (SCENE) {
    sceneChats(run, d);
    const fresh = !run.mined;
    run.mined ||= new Set();
    run.bubbled ||= new Set();
    (d.talk || []).forEach((t, i) => {
      if (run.mined.has(i)) return;
      run.mined.add(i);
      if (t.answer) { saidHere(t.you); saidHere(t.shown); return; }  // 回答它的问题：发出时已经冒过，这里只把记号用掉
      if (fresh && (t.reply || t.settled)) { run.bubbled.add(i); return; }
      if (!saidHere(t.you) && !saidHere(t.shown)) mine(t.shown || t.you).then(ponder);
    });
  }
  // 排着队的那句被当成了回答（它想完接着问了个问题）：不再是「排队中」
  (d.talk || []).filter((t) => t.answer).forEach((t) => {
    const at = S.queue.findIndex((q) => q.text === t.you);
    if (at >= 0) { S.queue.splice(at, 1)[0].tag.remove(); run.answered = (run.answered || 0) + 1; }
  });
  let settled = false, replied = false;
  // 这一页头一回看到这件事（刚开的全屏窗口、刷新过）：之前已经回过的话别处冒过了，不再冒；
  // 这一页被盖住、看不见时回的：只记下看过，不冒（不然回到这页时又冒一遍）
  const first = !run.talkSeen;
  run.talkSeen = true;
  const unseen = quietPage();
  (d.talk || []).forEach((t, i) => {
    run.bubbled ||= new Set();
    if (!SCENE && (first || unseen) && (t.reply || t.settled)) { run.bubbled.add(i); return; }
    if (run.bubbled.has(i) || !t.heard || t.answer) return;
    if (!t.reply && !t.settled && active(d)) return;  // 还在想怎么回：后台想完会标 settled
    run.bubbled.add(i);
    settled = true;
    if (!t.reply || !active(d) || !me()) return;  // 没回这句、活干完了（回答在聊天框的结果里）：不冒「收到」这种空话
    replied = true;
    const who = wkBusy().length >= 2 ? S.workers.find((w) => (w.run?.id || (w.focus && S.run?.id)) === run.id)?.icon : "";
    speaking.then(() => {  // 你的话还没说完，它不抢话
      const [face, open] = talkFace();
      const parts = spoken(t.reply, t.sticker);
      if (parts && who && parts[0].text) parts[0] = { text: `${who} ${parts[0].text}` };  // 几个帮手在干：开头是哪个帮手
      if (face) Greet.ack(face, face, open, who ? `${who} ${t.reply}` : t.reply, parts);
    });
  });
  // 你又说了、它还没想完的：「思考中」留着；回完上一句还有没想完的，等回的那句念完再冒「思考中」
  const pending = active(d) && (d.talk || []).some((t) => !t.answer && !t.settled && !t.reply);
  if (replied && pending) {
    const said = (d.talk || []).filter((t) => t.reply).pop()?.reply || "";
    speaking.then(() => setTimeout(ponder, Greet.speakMs(spoken(said, null) || [{ text: said }])));
  } else if ((settled || !active(d)) && !replied && !pending) speaking.then(() => Greet.unthink());  // 想完了没回话：收掉
}
const quietPage = () => document.hidden || !!S.covered;  // 这一页现在没人看得到
// 头像上的「思考中」：和窗口里那行一样，字一个个跳、亮光扫过、三个点闪
export function ponder() {
  const [face, open] = talkFace();
  if (!S.full || !face || !S.run || !active(S.run.data)) return;
  const now = performance.now() / 1000, ago = (period) => `${-(now % period).toFixed(3)}s`;
  Greet.think(face, open, `<span class="assist-wave" style="--hop-at:${ago(1.2)};--sweep-at:${ago(1.8)}">${
    [..."思考中"].map((c, i) => `<i style="--i:${i}">${c}</i>`).join("")}<span class="assist-dots">${
    [3, 4, 5].map((i) => `<b style="--i:${i}"></b>`).join("")}</span></span>`);
}
