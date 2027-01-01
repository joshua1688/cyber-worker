// 新手引导第一步「接上大脑」：还没接模型的人先选一种接法，照着做，连上了才往下走（onboard.js 用）。
// 接口和 设置 › 模型服务 是同一套；这里只放常用的几家，别的到设置里填。
import { esc } from "./core.js";
import { installProgram } from "/static/model-install.js";

const WAYS = [["key", "link", "用密钥连接", "去官网领一串密钥贴进来，用多少付多少", "cloud"],
  ["member", "user", "我有 Claude 或 ChatGPT 会员", "登录账号就能用，用会员里的额度", "subscription"],
  ["local", "screen", "模型装在我自己的电脑上", "不花钱，要先装好模型", "local"]];
const SAY = { key: "选一家，没有账号就去官网注册一个", member: "选你有的那家，登录一下就行。", local: "选你装的那个，我去找找看。" };
const SLOW = 800;  // 毫秒：连别的电脑，这么久还没连上，多半是系统正在问能不能访问本地网络
const LOGIN_WAIT = 180000, POLL = 2000;  // 点了登录以后最多等这么久，每隔一会儿查一次

let root = null, next = null, data = null;
let way = "", chosen = "", check = null, busy = "", error = "", menu = false, turn = 0, blind = false, asking = false;

export const brainless = () => !!data && !data.model;
export async function lacksModel() {
  data = await api("GET", "/api/llm").catch(() => null);
  return brainless();
}
const listed = () => data.providers.filter((p) => p.kind === WAYS.find(([id]) => id === way)[4]);
const provider = () => data.providers.find((p) => p.id === chosen);
const brand = (p) => p.name.replace(/ 订阅$/, "");
const logo = (p) => `<img src="/static/providers/${p.logo}.svg" alt="">`;

const ways = () => `<div class="ob-hello"><i>${icon("brain")}</i><b>先给我接上大脑</b><span>我靠 AI 模型想事情，接一次就行，以后随时能换</span></div>
  ${WAYS.map(([id, ic, name, small, kind], i) => `<button type="button" data-ui="nav" class="ob-row${i ? "" : " main"}" data-br-way="${id}"><i>${icon(ic)}</i>
    <span>${name}${i ? "" : `<em>推荐</em>`}<small>${small}</small></span><span class="ob-logos">${data.providers.filter((p) => p.kind === kind).slice(0, 3).map(logo).join("")}</span></button>`).join("")}
  <p class="ob-hint">密钥和登录信息只存在这台电脑上</p>`;

const line = (n, text, extra = "") => `<div class="ob-li"><u>${n}</u><span>${text}</span>${extra}</div>`;
function how(p) {
  if (p.kind === "cloud") {
    return line(1, "去官网登录，新建一个密钥", `<a class="btn sm" href="${esc(p.key_url)}" target="_blank" rel="noopener">打开官网</a>`)
      + line(2, "复制那串字，贴到这里") + `<input class="input" type="password" data-br-key aria-label="密钥" placeholder="sk-…" autocomplete="off">`;
  }
  if (p.kind === "local") return line(1, `打开 ${esc(p.name)}，让它开着`) + line(2, "地址不对的话改一下") + `<input class="input" data-br-url aria-label="地址" value="${esc(data.base_url)}" spellcheck="false" autocomplete="off">`;
  const state = check?.account?.state;
  if (!state || state === "in") return "";
  if (state === "missing") return line(1, `先安装 ${brand(p)} 的官方程序`, `<button type="button" class="btn sm" data-ui="input" data-br-install ${busy ? "disabled" : ""}>${busy === "install" ? "正在安装…" : "帮我安装"}</button>`) + line(2, "装好以后登录");
  return line(1, "在打开的网页里登录，登好回到这里", `<button type="button" class="btn sm primary" data-ui="input" data-br-login ${busy ? "disabled" : ""}>${busy === "login" ? "等你登录…" : `用 ${brand(p)} 账号登录`}</button>`);
}
function status() {
  if (busy === "check") return asking ? `<div class="ob-st warn"><i class="ob-turn"></i><span>正在连接… 弹窗问「本地网络」就点允许</span></div>` : `<div class="ob-st">正在连接…</div>`;
  if (error) return `<div class="ob-st bad">${icon("alert")}<span>${esc(error)}</span>${provider().kind === "local" ? `<button type="button" class="link" data-ui="input" data-br-again>再试一次</button>` : ""}</div>`;
  if (!check?.ok) return "";
  const many = check.models.length > 1;
  return `<div class="ob-st ok">${icon("check")}<span>${linkedText(check.ms || 0)}</span></div>${many ? `<div class="dd"><button type="button" class="dd-trigger" data-ui="toggle" data-br-menu aria-haspopup="listbox" aria-expanded="${menu}"><span class="mono">${esc(check.model)}</span>${icon("chevron")}</button>
    <div class="menu dd-pop llm-pop" role="listbox" ${menu ? "" : "hidden"}>${check.models.map((m) => `<button type="button" class="ctx-item dd-item ${m === check.model ? "on" : ""}" role="option" data-ui="pick" data-br-model="${esc(m)}"><span class="mono">${esc(m)}</span>${m === check.model ? icon("check") : ""}</button>`).join("")}</div></div>` : ""}${blind ? `<div class="ob-st warn">${icon("alert")}<span>这个模型看不了图，能聊天，但操作电脑会很吃力。最好换一个能看图的</span></div>` : ""}`;
}
const details = () => `<button type="button" class="ob-back" data-ui="nav" data-br-way="">‹ 换一种</button><p class="ob-say">${SAY[way]}</p>
  <div class="ob-brands n${listed().length}">${listed().map((p) => `<button type="button" data-ui="pick" class="${p.id === chosen ? "on" : ""}" aria-pressed="${p.id === chosen}" data-br-pick="${p.id}">${logo(p)}${esc(brand(p))}</button>`).join("")}</div>
  ${chosen ? `<div class="ob-how"><b>接上 ${esc(brand(provider()))}</b>${how(provider())}${status()}</div>` : ""}
  <div class="ob-bar"><button type="button" class="btn primary ob-next" data-ui="tour" data-br-next ${check?.ok ? "" : "disabled"}>下一步</button></div>`;

function draw() {
  if (!root?.querySelector(".ob-brain")) return;  // 已经翻到别的步骤了
  const key = root.querySelector("[data-br-key]")?.value || "";
  const url = root.querySelector("[data-br-url]:focus"), typed = url && [url.value, url.selectionStart, url.selectionEnd];
  root.querySelector(".ob-brain").innerHTML = way ? details() : ways();
  const input = root.querySelector("[data-br-key]");
  if (input) input.value = key;
  const again = typed && root.querySelector("[data-br-url]");  // 正在改地址：重画以后接着改
  if (again) { again.value = typed[0]; again.focus(); again.setSelectionRange(typed[1], typed[2]); }
}
const reset = () => { turn++; check = null; busy = error = tried = ""; menu = blind = false; };

// 模型在局域网的另一台电脑上（只有 Mac 会弹窗问）
const elsewhere = (url) => IS_MAC && /^https?:\/\/(10|192\.168|172\.(1[6-9]|2\d|3[01]))\./.test(url);
async function connect() {
  const mine = ++turn;
  busy = "check"; error = ""; check = null; blind = asking = false;
  draw();
  const slow = elsewhere(data.base_url) && setTimeout(() => { asking = true; if (mine === turn) draw(); }, SLOW);
  const got = await api("POST", "/api/llm/check").catch((e) => ({ ok: false, error: e.message, models: [] }));
  clearTimeout(slow);
  if (mine !== turn) return null;  // 又换了别的
  busy = "";
  check = got;
  if (got.ok && !got.model) { check = { ...got, ok: false }; error = "连上了，但里面还没有模型：先下载一个，再试一次"; }
  else if (got.ok) { data.model = got.model; look(); }
  else if (!got.need_key) error = got.account?.state === "missing" ? "" : got.error || "";
  draw();
  return got;
}
// 连上了再试试能不能看图：看不了也让往下走，只是先说清楚
async function look() {
  const mine = turn, model = check.model;
  const { sees } = await api("POST", "/api/llm/sight").catch(() => ({ sees: null }));
  if (mine === turn && check?.model === model) { blind = sees === false; draw(); }
}
async function change(body) {
  const mine = ++turn;
  error = "";
  try { data = await api("PATCH", "/api/llm", body); } catch (e) { if (mine === turn) { error = e.message; draw(); } return false; }
  return mine === turn;
}
async function choose(id) {
  reset();
  chosen = id;
  const old = root.querySelector("[data-br-key]");
  if (old) old.value = "";  // 上一家的密钥不带过来
  draw();
  if (!await change({ provider: id })) return;
  if (provider().kind === "cloud") { draw(); root.querySelector("[data-br-key]")?.focus(); } else connect();
}
async function login() {
  error = "";
  try { await api("POST", "/api/llm/login"); } catch (e) { error = e.message; return draw(); }
  const mine = ++turn, until = Date.now() + LOGIN_WAIT;
  busy = "login";
  draw();
  while (mine === turn && Date.now() < until) {
    await new Promise((r) => setTimeout(r, POLL));
    const got = await api("POST", "/api/llm/check").catch(() => null);
    if (mine !== turn) return;
    if (got?.ok) return connect();
  }
  if (mine === turn) { busy = ""; error = "还没登录好：再点一次登录"; draw(); }
}
async function install() {
  const mine = ++turn;
  busy = "install"; error = "";
  draw();
  const said = await installProgram(chosen);
  if (mine !== turn) return;
  busy = "";
  if (said) { error = said; draw(); } else connect();
}
const key = (value) => value.trim() && singleFlight(`brain.key.${value}`, async () => { if (await change({ api_key: value.trim() })) await connect(); });

let tried = "";  // 刚试过的地址：粘贴时试过了，点到外面不再试一遍
async function address(value) {
  const url = value.trim();
  if (!url || url === tried) return;
  tried = url;
  if (await change({ base_url: url })) await connect();
}

function clicked(e) {
  const on = (name) => e.target.closest(`[data-br-${name}]`);
  let b;
  if (menu && !on("menu") && !on("model")) { menu = false; draw(); }
  if ((b = on("way"))) { reset(); chosen = ""; way = b.dataset.brWay; draw(); }
  else if ((b = on("pick"))) { if (b.dataset.brPick !== chosen) choose(b.dataset.brPick); }
  else if (on("login")) login();
  else if (on("install")) install();
  else if (on("again")) connect();
  else if (on("menu")) { menu = !menu; draw(); }
  else if ((b = on("model"))) { menu = blind = false; check.model = b.dataset.brModel; draw(); change({ model: b.dataset.brModel }).then((ok) => ok && look()); }
  else if (on("next")) next();
}

// 画在引导的那一页里；连上以后点「下一步」跑 done
export function drawBrain(page, done) {
  if (!root) {
    page.addEventListener("click", clicked);
    page.addEventListener("paste", (e) => {
      const box = e.target;
      if (box.matches("[data-br-key]")) setTimeout(() => key(box.value), 0);
      else if (box.matches("[data-br-url]")) setTimeout(() => address(box.value), 0);
    });
    page.addEventListener("change", (e) => {
      if (e.target.matches("[data-br-key]")) key(e.target.value);
      else if (e.target.matches("[data-br-url]")) address(e.target.value);
    });
  }
  root = page;
  next = done;
  reset();
  way = chosen = "";
  page.innerHTML = `<div class="ob-brain"></div>`;
  draw();
}
