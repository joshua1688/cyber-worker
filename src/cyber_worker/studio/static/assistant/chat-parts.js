// 聊天里的一条记录分成两块：你说的、助手答的（和后台 engine/chat_pick 的编号一致：记录编号:you / :it）。挑选界面和截图页共用
const YOU = ":you", IT = ":it";

/** 画出来的聊天 → [{key, nodes, when}]，按先后；when：哪时候说的（秒）。正在做的、以前的聊天截图不算。 */
export function partsIn(body) {
  const out = [];
  let id = "", when = 0, run = "", you = null, it = null;
  for (const n of body.children) {
    if (n.dataset.entry) { id = n.dataset.entry; when = +n.dataset.when || 0; run = ""; you = it = null; }
    if (!id || n.matches(".assist-time, .assist-older, .assist-slot, .assist-undo, .assist-queued, .assist-shot, .ex-tick")) continue;
    if (n.dataset.run) {  // 混进来的别的事（正在做的那件）
      run ||= n.dataset.run;
      if (n.dataset.run !== run) continue;
    }
    if (n.classList.contains("assist-you")) {
      if (!you) out.push(you = { key: id + YOU, when, nodes: [] });
      you.nodes.push(n);
    } else {
      if (!it) out.push(it = { key: id + IT, when, nodes: [] });
      it.nodes.push(n);
    }
  }
  return out;
}
