// 设置 › MCP：接上别人做好的工具（MCP 服务器），助手就多会这些事。
// 三页：列表（一行一个服务器、状态、开关）/ 添加（上面一排常用的，最后一格「自定义」粘贴配置、命令、网址）/
// 点进去（它能做的事，每个工具标「只看」或「先问你」，可以单独关掉）。加、删、开关、重连走命令（studio/commands/mcp.py）。
// settings.js 第一次打开这一栏时 import 进来，init 给它画页面要用的几样。

const SHOWN = 5;  // 点进去时先列几个工具，后面的「还有 N 个」展开
const st = { data: null, view: "list", key: null, pick: null, busy: false, all: false };
let ctx = null;  // { render, row, body() }

const esc = (s) => escapeHtml(String(s ?? ""));
const sw = (on, args) => `<label class="switch"><input type="checkbox" data-command="mcp.set" data-args='${esc(JSON.stringify(args))}' ${on ? "checked" : ""}><span></span></label>`;
const entryOf = (id) => st.data?.catalog.find((e) => e.id === id);
const serverOf = (key) => st.data?.servers.find((s) => s.key === key);

function logo(x, big = false) {
  const cls = `bot-logo${big ? " big" : ""}`;
  if (x.icon) return brandIcon({ icon: x.icon }, cls);
  return `<span class="${cls} plain" aria-hidden="true">${icon(x.symbol || entryOf(x.catalog)?.symbol || "puzzle")}</span>`;
}

function state(s) {
  if (s.state === "ok") return `<span class="bot-st ok">已连接 · ${s.tools.length} 个工具</span>`;
  if (s.state === "error") return `<span class="bot-st bad" title="${esc(s.error)}"><span class="bot-st-t">${esc(s.error || "连不上")}</span></span>`;
  if (s.state === "off") return `<span class="bot-st">关着</span>`;
  return `<span class="bot-st warn">正在连接…</span>`;
}

export function init(c) { ctx = c; }

export async function load() {
  const r = await api("GET", "/api/mcp").catch(() => null);
  if (!r) return;
  st.data = r;
  st.pick = st.pick || r.catalog[0]?.id || "custom";
  ctx.render();
}

export function back() { st.view = "list"; st.all = false; ctx.render(); load(); }

export function crumb() {
  if (!st.data) return "";
  if (st.view === "add") return "添加";
  const s = st.view === "server" && serverOf(st.key);
  return s ? s.title : "";
}

export function view() {
  if (!st.data) return `<p class="muted">正在读取…</p>`;
  if (st.view === "add") return add();
  const s = st.view === "server" && serverOf(st.key);
  return s ? server(s) : list();
}

function list() {
  const rows = st.data.servers.map((s) => `
    <div class="push-row mcp-row" role="button" tabindex="0" data-ui="nav" data-mcp-server="${esc(s.key)}">
      ${logo(s)}<span class="push-name"><b>${esc(s.title)}</b>${state(s)}</span>${sw(s.on, { server: s.key })}${icon("chevron")}
    </div>`).join("");
  return `
    <div class="set-group push-list">
      <p class="mcp-lead">${rows ? "接上别人做好的工具（MCP），助手就多会这些事。会改东西、发东西的，它用之前先问你"
        : "接上别人做好的工具（MCP），助手就多会这些事：查地图、管 GitHub、读写笔记……会改东西、发东西的，它用之前先问你。"}</p>
      ${rows}
      <button type="button" class="btn push-add" data-ui="nav" data-mcp-new>${icon("plus")}添加工具</button>
    </div>`;
}

const stepHtml = (t, links) => links.reduce((h, [text, url]) => h.replace(esc(text),
  `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(text)}</a>`), esc(t));

function add() {
  const cards = [...st.data.catalog, { id: "custom", name: "自定义", blurb: "粘贴配置、命令或网址", symbol: "plus" }].map((e) => `
    <button type="button" class="push-card ${e.id === st.pick ? "on" : ""}" data-ui="pick" data-mcp-pick="${e.id}" aria-pressed="${e.id === st.pick}">
      ${logo(e, true)}<b>${esc(e.name)}</b><small>${esc(e.blurb)}</small>
    </button>`).join("");
  const e = entryOf(st.pick);
  const go = (label) => `<button type="button" class="btn primary push-go" data-command="mcp.add" ${st.busy ? "disabled" : ""}>${st.busy ? "正在连接…" : label}</button>`;
  const how = e ? `
      <ol class="push-steps">${e.steps.map((t) => `<li>${stepHtml(t, e.links)}</li>`).join("")}</ol>
      ${e.fields.map((f) => `<label class="push-f"><span>${esc(f.label)}</span>
        <input class="input" data-mcp-f="${f.key}" ${f.secret ? 'type="password"' : ""} spellcheck="false" autocomplete="off"
          placeholder="${esc(f.placeholder)}" value="${esc(f.default)}"></label>`).join("")}
      ${go("连接")}${e.fields.some((f) => f.secret) ? `<p class="muted push-note">密钥只存在本机</p>` : ""}` : `
      <ol class="push-steps"><li>把工具说明里给的配置、命令或网址整段粘进来（常见的 JSON 配置、<code>npx …</code> 命令、https 网址都认）</li>
        <li>自动认出来、连上，列出它能做的事</li></ol>
      <textarea class="mcp-paste" data-mcp-paste spellcheck="false" placeholder='{ "mcpServers": { … } }　或　npx -y …　或　https://…'></textarea>
      ${go("添加")}`;
  return `<p class="muted push-lead">选一个，或者自定义</p><div class="push-grid">${cards}</div>${how}`;
}

function server(s) {
  const asks = s.tools.some((t) => !t.read_only);
  const sub = s.state === "ok" ? (asks ? "会改东西、发东西的，用之前先问你" : "都只是查、看，不改东西")
    : s.state === "error" ? s.error : s.how;
  const head = s.state === "error" ? `<span class="bot-st bad">连不上</span>` : state(s);
  const tools = (st.all ? s.tools : s.tools.slice(0, SHOWN)).map((t) => `
    <div class="mcp-tool"><span class="mcp-t"><b>${esc(t.title)}</b>${t.desc ? `<small>${esc(t.desc)}</small>` : ""}</span>
      <span class="mcp-tag ${t.read_only ? "" : "ask"}">${t.read_only ? "只看" : "先问你"}</span>${sw(t.on, { server: s.key, tool: t.name })}</div>`).join("");
  const more = !st.all && s.tools.length > SHOWN
    ? `<button type="button" class="mcp-tool mcp-more" data-ui="toggle" data-mcp-all>还有 ${s.tools.length - SHOWN} 个 ›</button>` : "";
  const retry = s.state === "error" ? `<button type="button" class="btn sm" data-command="mcp.retry" data-args='${esc(JSON.stringify({ server: s.key }))}' ${st.busy ? "disabled" : ""}>${st.busy ? "正在连接…" : "重试"}</button>` : "";
  return `
    <div class="push-head">${logo(s, true)}<span class="push-name">${head}<small class="push-sub">${esc(sub)}</small></span>
      <span class="push-acts">${sw(s.on, { server: s.key })}${retry}
        <button type="button" class="btn sm" data-command="mcp.delete" data-args='${esc(JSON.stringify({ server: s.key }))}'>删除</button></span></div>
    ${s.tools.length ? `<div class="set-group"><div class="set-group-head"><b>它能做的事</b></div><div class="mcp-tools">${tools}${more}</div></div>` : ""}`;
}

// 不走命令的点击：进哪一页、选哪一项。认了回 true
export function click(e) {
  const t = e.target;
  if (t.closest(".switch")) return true;  // 行里的开关：只开关，不点进去
  const row = t.closest("[data-mcp-server]");
  if (row) { st.view = "server"; st.key = row.dataset.mcpServer; st.all = false; ctx.render(); return true; }
  if (t.closest("[data-mcp-new]")) { st.view = "add"; ctx.render(); return true; }
  const pick = t.closest("[data-mcp-pick]");
  if (pick) { st.pick = pick.dataset.mcpPick; ctx.render(); return true; }
  if (t.closest("[data-mcp-all]")) { st.all = true; ctx.render(); return true; }
  return false;
}

async function run(id, args) {
  st.busy = true; ctx.render();
  try {
    const got = await Commands.call(id, args);
    if (got?.data) st.data = got.data;
    return got;
  } catch (err) {
    toast(err.message, true);
    return null;
  } finally {
    st.busy = false;
    ctx.render();
  }
}

Commands.on("mcp.add", async () => {
  const body = ctx.body();
  const args = st.pick === "custom" ? { text: body.querySelector("[data-mcp-paste]")?.value || "" }
    : { catalog: st.pick, values: Object.fromEntries([...body.querySelectorAll("[data-mcp-f]")].map((i) => [i.dataset.mcpF, i.value.trim()])) };
  const got = await run("mcp.add", args);
  const key = got?.data?.added?.[0];
  if (!key) return "";
  st.view = "server"; st.key = key; st.all = false;
  const s = serverOf(key);
  toast(s?.state === "error" ? `加上了，但还没连上：${s.error}` : got.say, s?.state === "error" ? true : false);
  ctx.render();
  return "";
});
Commands.on("mcp.set", async (args) => { await run("mcp.set", { server: args.server, tool: args.tool, on: !!args.value }); return ""; });
Commands.on("mcp.retry", async (args) => {
  const got = await run("mcp.retry", args);
  if (got) toast(got.say, serverOf(args.server)?.state !== "ok");
  return "";
});
Commands.on("mcp.delete", async (args) => {  // 点一下就删，提示里能撤销
  const got = await run("mcp.delete", args);
  if (got) { st.view = "list"; undoToast(got); ctx.render(); }
  return "";
});
document.addEventListener("cw:command", (e) => { if (e.detail?.id === "action.undo" && st.data) load(); });  // 撤销了删除
// 后台连上、断了、写好中文名字：开着这一栏就刷新
connectEvents((ev) => { if (ev.type === "mcp" && st.data && document.querySelector("#settings-dialog[open]")) load(); });
