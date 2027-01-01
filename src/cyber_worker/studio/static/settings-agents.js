// 设置 › 智能体：能派活的命令行智能体（Claude Code、Codex……）。一行一个：可用的点进去改设置，未安装的安装，未登录的登录。
// 装、登录、卸掉、改设置都走命令（studio/commands/agents.py）。settings.js 第一次打开这一栏时 import 进来。
const ASK = [["none", "都不问"], ["commands", "只问命令"], ["all", "每次问我"]];
const st = { data: null, key: null, open: false };  // open = 模型下拉展开着
let ctx = null;  // { render, row, body() }

const esc = (s) => escapeHtml(String(s ?? ""));
const args = (o) => `data-args='${esc(JSON.stringify(o))}'`;
const one = () => st.data?.agents.find((a) => a.key === st.key);
const logo = (a, big) => `<span class="bot-logo agent-logo${big ? " big" : ""}"><img src="/static/providers/${esc(a.icon)}.svg" alt=""></span>`;

function state(a) {
  if (a.state === "installing") return `<span class="bot-st warn">正在安装…</span>`;
  if (a.state === "signing") return `<span class="bot-st warn">请在打开的窗口里登录，完成后自动更新</span>`;
  if (a.error) return `<span class="bot-st bad" title="${esc(a.error)}"><span class="bot-st-t">${esc(a.error)}</span></span>`;
  if (a.state === "ok") return `<span class="agent-st"><span class="bot-st ok">可用</span>${a.default ? `<span class="badge">默认</span>` : ""}</span>`;
  return `<span class="bot-st${a.state === "login" ? " warn" : ""}">${a.state === "login" ? "未登录" : "未安装"}</span>`;
}

const button = (a) => a.state === "no" ? `<button type="button" class="btn sm" data-command="agent.install" ${args({ agent: a.key })}>${a.error ? "重试" : "安装"}</button>`
  : a.state === "login" ? `<button type="button" class="btn sm" data-command="agent.login" ${args({ agent: a.key })}>登录</button>` : "";

export function init(c) { ctx = c; }

export async function load() {
  const r = await api("GET", "/api/agents").catch(() => null);
  if (!r) return;
  st.data = r;
  ctx.render();
}

export function back() { st.key = null; st.open = false; ctx.render(); load(); }

export function crumb() { return one()?.title || ""; }

export function view() {
  if (!st.data) return `<p class="muted">正在读取…</p>`;
  const a = one();
  return a ? detail(a) : list();
}

function list() {
  return `
    <div class="set-group push-list">
      <p class="mcp-lead">安装后就能让助手派活给它们，比如「让 Codex 给我做个好看的个人网站」</p>
      ${st.data.agents.map((a) => a.state === "ok" ? `
      <div class="push-row" role="button" tabindex="0" data-ui="nav" data-agent="${esc(a.key)}">
        ${logo(a)}<span class="push-name"><b>${esc(a.title)}</b>${state(a)}</span>${icon("chevron")}
      </div>` : `
      <div class="push-row agent-off">${logo(a)}<span class="push-name"><b>${esc(a.title)}</b>${state(a)}</span>${button(a)}</div>`).join("")}
    </div>`;
}

function detail(a) {
  const item = (id, name) => `<div class="menu-row dd-item ${id === a.model ? "on" : ""}" role="option" tabindex="0" aria-selected="${id === a.model}"
    data-command="agent.set" ${args({ agent: a.key, model: id })}><span>${esc(name)}</span>${id === a.model ? icon("check") : ""}</div>`;
  const now = a.models.find((m) => m.id === a.model)?.name || "默认";
  const model = `<div class="dd stream-dd"><button type="button" class="dd-trigger" data-ui="toggle" data-agent-dd aria-haspopup="listbox" aria-expanded="${st.open}">
      <span>${esc(now)}</span>${icon("chevron")}</button>
    <div class="menu dd-pop" role="listbox" ${st.open ? "" : "hidden"}>${item("", "默认")}${a.models.map((m) => item(m.id, m.name)).join("")}</div></div>`;
  const ask = `<span class="seg" role="group" aria-label="改文件、运行命令前">${ASK.map(([v, name]) => `<button type="button" class="${a.ask === v ? "on" : ""}"
    data-command="agent.set" ${args({ agent: a.key, ask: v })} aria-pressed="${a.ask === v}">${name}</button>`).join("")}</span>`;
  const main = `<label class="switch"><input type="checkbox" data-command="agent.set" ${args({ agent: a.key, default: true })} ${a.default ? "checked disabled" : ""}><span></span></label>`;
  return `
    <div class="push-head">${logo(a, true)}<span class="push-name">${state(a)}</span>
      <span class="push-acts">${button(a)}<button type="button" class="btn sm" data-command="agent.remove" ${args({ agent: a.key })}>卸载</button></span></div>
    ${a.state !== "ok" ? "" : `<div class="set-group">
      ${ctx.row("设为默认", "没指定智能体时，交给它", main)}
      ${ctx.row("用哪个模型", "", model)}
      ${ctx.row("改文件、运行命令前", "删东西、动这个文件夹以外的，还是会先问", ask)}
    </div>`}`;
}

// 不走命令的点击：点进哪一个、开合下拉。认了回 true
export function click(e) {
  const t = e.target;
  if (t.closest("[data-agent-dd]")) { st.open = !st.open; ctx.render(); return true; }
  if (st.open && !t.closest(".dd-pop")) { st.open = false; ctx.render(); }
  const row = t.closest("[data-agent]");
  if (!row) return false;
  st.key = row.dataset.agent;
  ctx.render();
  return true;
}

async function run(id, a) {
  st.open = false;
  try {
    const got = await Commands.call(id, a);
    if (got?.data) st.data = got.data;
    return got;
  } catch (err) {
    toast(err.message, true);
    return null;
  } finally {
    ctx.render();
  }
}

Commands.on("agent.install", async (a) => { await run("agent.install", a); return ""; });
Commands.on("agent.login", async (a) => { await run("agent.login", a); return ""; });
Commands.on("agent.set", async (a) => { const { value, ...rest } = a; await run("agent.set", rest); return ""; });
Commands.on("agent.remove", async (a) => {
  const got = await run("agent.remove", a);
  if (got) { st.key = null; undoToast(got); ctx.render(); }
  return "";
});
// 装好了、登录好了：开着这一栏就刷新
connectEvents((ev) => { if (ev.type === "agents" && st.data && document.querySelector("#settings-dialog[open]")) load(); });
