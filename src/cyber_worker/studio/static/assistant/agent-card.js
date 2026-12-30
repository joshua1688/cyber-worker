// 派给别的智能体（Claude Code、Codex……）的活：聊天里一张任务卡。上面是它做到哪，干完了下面列改了哪些文件，点开看改的那几行
import { active, el, esc } from "./core.js";
import { body } from "./dom.js";
import { place } from "./chain.js";
import { diffHtml } from "./diff-view.js";
import { keepEnd } from "./scroll.js";

const TICK_MS = 1000;
const span = (s) => s < 60 ? `${s} 秒` : `${Math.floor(s / 60)} 分${s % 60 ? ` ${s % 60} 秒` : ""}`;
const WORD = { wait: "等你", stopped: "停下了", failed: "没做成" };

export function agentCard(c, live) {
  const n = el(`<div class="agent-card"></div>`), open = new Set();
  let undone = null, timer = 0;
  const back = new Set();  // 单独退回了的文件
  const secs = () => c.state === "run" && live ? Math.max(0, Math.round(Date.now() / 1000 - c.began)) : c.secs;
  const status = () => c.state === "run" && !live ? "stopped" : c.state;
  const head = () => {
    const s = status();
    return `<span class="ag-s ${s}">${s === "done" ? icon("check") : `<i></i>`}<span>${WORD[s] || span(secs())}</span></span>`;
  };
  const step = (s) => {
    const state = s.state === "run" && status() !== "run" && status() !== "wait" ? "todo" : s.state;
    return `<li class="${state}"><span class="ag-k">${state === "done" ? icon("check") : state === "failed" ? icon("x") : state === "skip" ? "<i></i>" : ""}</span><span>${esc(s.text)}</span></li>`;
  };
  const num = (f) => `<span class="ag-n">${f.added ? `<b>+${f.added}</b>` : ""}${f.removed ? `<s>−${f.removed}</s>` : ""}</span>`;
  const revert = (args, redo) => `<button type="button" data-command="agent.revert" data-args='${esc(JSON.stringify({ change: c.change, ...args, redo }))}'>`;
  // 改了不止一个文件时，点开的那个能单独退
  const one = (f) => c.change && undone !== null && c.files.length + c.files_more > 1
    ? `<div class="ag-one">${revert({ file: f.path }, back.has(f.path))}${back.has(f.path) ? "重新改回去" : "只退回这个文件"}</button></div>` : "";
  const file = (f, i) => {
    const lines = f.lines || [], on = open.has(i);
    const cut = (f.added + f.removed) - lines.filter(([s]) => s === "+" || s === "-").length;
    return `<div class="ag-file${on ? " on" : ""}${back.has(f.path) ? " undone" : ""}"><button type="button" data-ui="toggle" data-file="${i}" aria-expanded="${on}" ${lines.length ? "" : "disabled"}>
        <span class="ag-t"><b title="${esc(f.path)}">${esc(f.path)}</b><small>${esc(f.note)}</small></span>${num(f)}${lines.length ? icon("chevron") : ""}</button>
      ${on ? diffHtml(f.path, lines) + (cut > 0 ? `<p class="ag-cut">还有 ${cut} 行没列</p>` : "") + one(f) : ""}</div>`;
  };
  const foot = () => {
    if (status() === "run" || status() === "wait") return "";
    const open = c.session ? `<button type="button" class="ag-open" data-command="agent.open_terminal" data-args="${esc(JSON.stringify({ agent: c.agent, session: c.session }))}" data-toast>在终端里打开</button>` : "";
    if (!c.files.length && !c.made) return open && `<div class="ag-foot"><span>没有改文件</span>${open}</div>`;
    const total = c.files.length + c.files_more;
    const all = c.change && undone !== null ? `${revert({}, undone)}${undone ? "重新改回去" : "退回改动"}</button>` : "";
    return `<div class="ag-files">${c.files.map(file).join("")}</div>
      <div class="ag-foot"><span>${undone ? "已退回到改之前" : `改了 ${total} 个文件${c.made ? `，另有 ${c.made} 个顺带生成的` : ""}${back.size ? `，退回了 ${back.size} 个` : ""}`}</span>${open}${all}</div>`;
  };
  const draw = () => {
    n.innerHTML = `<div class="ag-head"><span class="ag-logo"><img src="/static/providers/${esc(c.icon)}.svg" alt=""></span>
        <span class="ag-t"><b>${esc(c.title)}</b><small>${esc(c.folder)}</small></span>${head()}</div>
      ${c.steps.length ? `<ul class="ag-steps">${c.more ? `<li class="more">前面做了 ${c.more} 步</li>` : ""}${c.steps.map(step).join("")}</ul>` : ""}${foot()}`;
  };
  const tick = () => {
    clearInterval(timer);
    if (c.state !== "run" || !live) return;
    timer = setInterval(() => {
      if (!n.isConnected) return clearInterval(timer);
      n.querySelector(".ag-s").outerHTML = head();
    }, TICK_MS);
  };
  const take = (got) => {
    undone = got?.undone ?? null;
    back.clear();
    for (const path of got?.files || []) back.add(path);
    draw();
  };
  const ask = async () => {  // 退回过没有：换页、刷新以后也对得上
    if (!c.change || undone !== null) return;
    const got = await api("GET", `/api/agents/changes/${c.change}`).catch(() => null);
    take(got);
  };
  n.update = (next, on) => {
    if (JSON.stringify(next) === JSON.stringify(c) && on === live) return;
    c = next;
    live = on;
    draw();
    tick();
    ask();
  };
  n.addEventListener("click", (e) => {
    const t = e.target.closest("[data-file]");
    if (!t) return;
    const i = Number(t.dataset.file);
    open.has(i) ? open.delete(i) : open.add(i);
    draw();
  });
  n.addEventListener("agent-reverted", (e) => take(e.detail));
  n.dataset.change = c.change || "";
  draw();
  tick();
  ask();
  return n;
}

// 这件事里派出去的几件活：第一次出现就放进聊天，之后原地更新
export function placeAgents(run, d) {
  for (const c of d.cards || []) {
    if (c.kind !== "agent") continue;
    const have = (run.agentCards ||= {})[c.id];
    if (have) { have.update(c, active(d)); have.dataset.change = c.change || ""; continue; }
    place(run.agentCards[c.id] = agentCard(c, active(d)), run);
    keepEnd();
  }
}

Commands.on("agent.revert", async (args) => {
  try {
    const got = await Commands.call("agent.revert", args);
    body.querySelectorAll(`.agent-card[data-change="${CSS.escape(args.change)}"]`).forEach((n) =>
      n.dispatchEvent(new CustomEvent("agent-reverted", { detail: got.data })));
    toast(got.say);
  } catch (err) {
    toast(err.message, true);
  }
  return "";
});
