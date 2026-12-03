// 设置：齿轮 ⚙ 打开。左边分类（通用 / 快捷键 / 录制与执行 / 模型服务 / 关于），右边设置项；改了立即生效并写进 config.toml。
// 页面加载时跟服务端对一次（服务端的配置为准），并在 document 上派发 "settings" 事件（detail 是全部设置）。
// 快捷键改了派发 "hotkeys" 事件（detail 是最新的快捷键列表）。
"use strict";

const Settings = (() => {
  // KeyboardEvent.code → 后端用的键名（按物理键认：macOS 上 ⌥R 打出来是 ®，code 仍是 KeyR）
  const CODE_NAMES = { ...KEY_CODE_NAMES, Insert: "insert", Pause: "pause", ScrollLock: "scroll_lock" };
  const MOD_KEYS = new Set(["Control", "Shift", "Alt", "Meta", "AltGraph", "OS"]);
  const STATUS_ICON = { ok: "check", unknown: "info", taken: "alert", reserved: "alert", duplicate: "alert", invalid: "alert" };
  const SECTIONS = [
    ["general", "sliders", "通用"],
    ["hotkeys", "keyboard", "快捷键"],
    ["run", "play", "录制与执行"],
    ["media", "video", "录像与直播"],
    ["parse", "link", "解析服务"],
    ["model", "brain", "模型服务"],
    ["models", "download", "功能组件"],
    ["push", "plug", "推送"],
    ["about", "info", "关于"],
  ];
  const OLD_SERVER = "程序后台还是旧版本：在终端里按 Ctrl+C 关掉，再运行 uv run cyber-worker studio";

  let data = null; // 服务端的设置
  let dlg = null;
  let section = "general";
  const hk = { items: [], msgs: {}, capturing: null };
  // 模型服务：data = GET /api/llm；check = 最近一次连接的结果；open = 展开着的下拉（provider / model）
  const llm = { data: null, check: null, open: null, seq: 0 };
  const strm = { data: null, open: false };  // 直播推流设置（GET /api/stream）
  // 解析服务：list = 地址列表（GET /api/parse）；checks[地址] = 检测结果；adding = 最下面多一行空框在填
  const prs = { list: null, checks: {}, adding: false };
  const mdl = { list: null, used: 0, timer: 0, was: {}, hold: {} };  // 功能组件：was = 上次的状态，hold = 刚下完满格停一下
  // 推送（通知渠道）：list 列表 / bot 管理一个 / add 添加
  const push = { data: null, view: "list", bot: null, plat: "feishu", busy: false };

  // ---------------- 同步 ----------------

  async function load() {
    const r = await api("GET", "/api/settings").catch(() => null);
    if (r) apply(r);
  }

  function apply(r) {
    data = r;
    if (Theme.pref !== r.theme) Theme.set(r.theme);
    document.dispatchEvent(new CustomEvent("settings", { detail: r }));
    if (dlg?.open) render();
  }

  async function update(patch) {
    try {
      apply(await api("PATCH", "/api/settings", patch));
    } catch (e) {
      toast(e.message, true);
    }
  }

  // ---------------- 弹窗 ----------------

  function build() {
    dlg = document.createElement("dialog");
    dlg.id = "settings-dialog";
    dlg.className = "settings";
    dlg.innerHTML = `
      <div class="set-shell">
        <nav class="set-nav" aria-label="设置">
          <div class="set-nav-title">设置</div>
          ${SECTIONS.map(([id, ic, name]) =>
            `<button type="button" data-ui="nav" data-sec="${id}">${icon(ic)}<span>${name}</span></button>`).join("")}
        </nav>
        <section class="set-main">
          <header class="set-head">
            <h3 id="set-title"></h3>
            <span class="grow"></span>
            <button type="button" class="icon-btn" data-ui="close" id="set-close" title="关闭 (Esc)">${icon("x")}</button>
          </header>
          <div class="set-body" id="set-body"></div>
        </section>
      </div>`;
    document.body.appendChild(dlg);
    dlg.querySelector("#set-close").addEventListener("click", () => dlg.close());
    // 录键时点录键框以外的地方 = Esc：只取消录键；点在遮罩上也不关窗口
    // （捕获阶段先停；点的若是另一个快捷键框 / 左边分区，后面的处理照常进行）
    dlg.addEventListener("click", (e) => {
      if (!hk.capturing || e.target.closest(".hk-field.capturing")) return;
      stopCapture();
      if (e.target === dlg) e.stopImmediatePropagation();
    }, true);
    dlg.addEventListener("click", (e) => {
      if (backdropClick(e, dlg)) dlg.close(); // 点遮罩关闭（在里面按下、拖到遮罩上松开不算）
      const sec = e.target.closest("[data-sec]");
      if (sec) show(sec.dataset.sec);
    });
    dlg.addEventListener("close", stopCapture);
    dlg.addEventListener("cancel", (e) => {
      if (hk.capturing) e.preventDefault(); // 录键时 Esc 只取消录键，不关窗口
      const pin = document.activeElement?.closest?.(".px-in");
      if (pin) { e.preventDefault(); pin.value = pin.defaultValue; prs.adding = false; pin.blur(); render(); } // 改地址时 Esc：放弃这次修改
      if (llm.open) { e.preventDefault(); llm.open = null; render(); } // 下拉开着：Esc 只收起下拉
    });
    const body = dlg.querySelector("#set-body");
    body.addEventListener("click", onBodyClick);
    body.addEventListener("change", onBodyChange);
    body.addEventListener("focusout", (e) => {  // 新加的一行什么都没填就点开了：不留
      if (e.target.dataset?.parseI === "new" && !e.target.value.trim()) setTimeout(() => { prs.adding = false; render(); });
    });
    // 捕获阶段拦下按键：录键时 Ctrl+S、Delete 之类不能再触发页面自己的快捷键
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("keyup", (e) => {
      if (!hk.capturing) return;
      e.preventDefault(); // 单按 Alt 松开时 Windows 会把焦点移到浏览器菜单
      e.stopImmediatePropagation();
      if (MOD_KEYS.has(e.key)) preview(mods(e));
    }, true);
  }

  async function open(sec = "general") {
    if (!dlg) build();
    if (!data) await load();
    if (!data) return toast(OLD_SERVER, true);
    await loadHotkeys();
    section = sec;
    render();
    if (sec === "model") loadLlm();
    if (sec === "parse") loadParse();
    if (sec === "models") loadModels();
    if (sec === "media") loadStream();
    if (sec === "push") loadPush();
    if (!dlg.open) dlg.showModal();
  }

  function show(sec) {
    stopCapture();
    llm.open = null;
    strm.open = false;
    prs.adding = false;
    section = sec;
    render();
    prs.adding = false;
    section = sec;
    render();
    if (sec === "model") loadLlm();
    if (sec === "parse") loadParse();
    if (sec === "models") loadModels();
    if (sec === "media") loadStream();
    if (sec === "push") { push.view = "list"; loadPush(); }
  }

  async function loadPush() {
    const r = await api("GET", "/api/notify").catch(() => null);
    if (!r) return;
    push.data = r;
    if (section === "push" && dlg?.open) render();
  }

  async function loadStream() {
    const r = await api("GET", "/api/stream").catch(() => null);
    if (!r) return;
    strm.data = r;
    if (section === "media" && dlg?.open) render();
  }

  async function patchStream(body) {
    try {
      strm.data = await api("PATCH", "/api/stream", body);
    } catch (e) {
      toast(e.message, true);
    }
    strm.open = false;
    render();
  }

  function render() {
    dlg.querySelectorAll("[data-sec]").forEach((b) => b.classList.toggle("on", b.dataset.sec === section));
    dlg.querySelector("#set-title").textContent = SECTIONS.find((x) => x[0] === section)[2];
    dlg.querySelector("#set-body").innerHTML = { general, hotkeys, run, media, parse: parseView, model, models: modelsView, push: pushView, about }[section]();
  }

  const row = (title, desc, control, cls = "") => `
    <div class="set-row ${cls}">
      <div class="set-label"><b>${title}</b>${desc ? `<small>${desc}</small>` : ""}</div>
      <div class="set-ctl">${control}</div>
    </div>`;

  const sw = (key) => `<label class="switch"><input type="checkbox" data-command="setting.set" data-args='{"key":"${key}"}' data-set="${key}" ${data[key] ? "checked" : ""}><span></span></label>`;

  const days = (key, min, max) => `<span class="num-unit"><input type="number" class="input" data-set="${key}"
    min="${min}" max="${max}" step="1" value="${data[key]}"><span class="muted">天</span></span>`;
  const secs = (key, min, max, step) => `<span class="num-unit"><input type="number" class="input" data-set="${key}"
    min="${min}" max="${max}" step="${step}" value="${data[key]}"><span class="muted">秒</span></span>`;

  // ---------------- 通用 ----------------

  function general() {
    const themes = [["dark", "深色"], ["light", "浅色"], ["system", "跟随系统"]];
    return `
      <div class="set-group">
        <div class="set-label"><b>外观</b><small>选「跟随系统」会随系统的深色 / 浅色模式自动切换</small></div>
        <div class="theme-cards" role="radiogroup" aria-label="外观">
          ${themes.map(([v, name]) => `
            <button type="button" class="theme-card ${data.theme === v ? "on" : ""}" data-command="setting.set" data-args='{"key":"theme","value":"${v}"}' data-theme-pref="${v}" role="radio"
                aria-checked="${data.theme === v}">
              <span class="tc-preview ${v}"><i></i><i></i><i></i></span>
              <span class="tc-name">${data.theme === v ? icon("check") : ""}${name}</span>
            </button>`).join("")}
        </div>
      </div>
      <div class="set-group">
        <div class="set-group-head"><b>声音</b></div>
        ${row("录制提示音", "开始、停止录制时「叮」一声，用快捷键录制时能听出按成功了没有", sw("record_chime"))}
        ${row("执行提示音", "点空跑 / 执行（或按空跑快捷键）时「叮」一声，表示已经排上队", sw("run_chime"))}
        ${row("操作音效", "执行和空跑时给操作配上声音：单击、双击是鼠标按键声，滚轮「咔咔」，打字是青轴机械键盘声，Enter 是键盘回车大键。晚上无人值守时可以只关声音、保留画面效果", sw("play_sounds"))}
        ${row("助手音效", "助手放招、飞进聊天窗时的声音", sw("assistant_sounds"))}
      </div>
      <div class="set-group">
        <div class="set-group-head"><b>审计</b></div>
        ${row("审计记录保留", "更早的审计记录和截图，下次启动程序时自动删掉。想马上删某一天，在审计页右上角点垃圾桶「清空这一天」", days("audit_keep_days", 1, 3650))}
      </div>
      <div class="set-group">
        <div class="set-group-head"><b>开发者</b></div>
        ${row("调试模式", "打开后显示调试用的界面，比如助手玩游戏时另开一个窗口，看游戏控制器认出了什么、为什么这么走，旁边滚着日志。这些窗口会弹到最前面、把你的全屏顶掉，平时关着。下一局开始生效", sw("debug_mode"))}
      </div>`;
  }

  // ---------------- 快捷键 ----------------

  async function loadHotkeys() {
    const r = await api("GET", "/api/hotkeys").catch(() => null);
    if (r) hk.items = r.items;
  }

  // 页面内快捷键按页面分块：每块一个小标题
  const LOCAL_KEYS = [
    ["流程设计页", [
      ["Ctrl / ⌘ + K", "打开流程选择器"],
      ["Ctrl / ⌘ + Enter 按两次", "执行（会真的发送，所以要按两次）"],
      ["Ctrl / ⌘ + S", "立刻保存（平时改完会自动保存）"],
      ["Ctrl / ⌘ + Z", "撤销"],
      ["Ctrl / ⌘ + Shift + Z", "重做"],
      ["Delete", "删除勾选（或选中）的步骤"],
      ["↑ / ↓", "上下切换步骤"],
      ["Esc", "退出框选 / 取消选中"],
    ]],
    ["审计页", [
      ["↑ / ↓", "上下切换运行"],
      ["← / →", "切换这次运行的步骤"],
      ["1 / 2", "看过了 / 有问题，要修（再按一次撤销）"],
    ]],
    ["视频播放", [
      ["空格", "播放 / 暂停"],
      ["F", "全屏（双击画面也行）"],
      ["← / →", "后退 / 快进 5 秒"],
      ["< / >", "调慢 / 调快播放速度"],
      ["↑ / ↓", "音量调大 / 调小"],
      ["M", "静音 / 取消静音"],
    ]],
    ["助手", [
      ["Tab", "输入框里填入灰色的建议"],
      ["← / →", "看分镜：上一个 / 下一个镜头"],
      ["Esc", "关掉看分镜、看大图；直播窗退出全屏"],
    ]],
  ];

  function hotkeys() {
    const rows = hk.items.map((it) => {
      const cap = hk.capturing === it.name;
      const m = hk.msgs[it.name] || (it.note ? { status: "unknown", text: it.note } : null);
      return `
        <div class="set-row hk-row">
          <div class="set-label"><b>${escapeHtml(it.label)}</b><small>在任何窗口里都能按</small></div>
          <div class="set-ctl hk-ctl">
            <button type="button" class="hk-field${cap ? " capturing" : ""}${m?.bad ? " bad" : ""}" data-ui="input" id="hk-${it.name}"
                data-name="${it.name}" title="点一下，然后按下新的组合键">
              <span class="hk-keys">${cap ? `<span class="muted" data-preview>请按下组合键…</span>` : kbds(it.combo)}</span>
              ${it.combo !== it.default && !cap ? `<span class="hk-default" title="默认：${escapeHtml(prettyKey(it.default))}">已改</span>` : ""}
            </button>
            ${m ? `<div class="hk-msg ${m.status}">${icon(STATUS_ICON[m.status] || "info")}<span>${escapeHtml(m.text)}</span></div>` : ""}
          </div>
        </div>`;
    }).join("");
    const changed = hk.items.some((it) => it.combo !== it.default);
    return `
      <div class="set-group">
        <div class="set-group-head"><b>全局快捷键</b>
          <button type="button" class="btn ghost sm" data-ui="input" id="hk-reset" ${changed ? "" : "disabled"}>${icon("refresh")}恢复默认</button></div>
        <p class="set-note">点一下输入框，直接按下想要的组合键；能用就立即生效。跟其他软件或系统冲突会当场提示，不会改。</p>
        ${rows}
      </div>
      <div class="set-group">
        <div class="set-group-head"><b>页面内快捷键</b></div>
        ${LOCAL_KEYS.map(([page, keys]) => `<h4 class="key-page">${page}</h4>
          <dl class="key-list">${keys.map(([k, what]) => `<dt><kbd>${escapeHtml(k)}</kbd></dt><dd>${what}</dd>`).join("")}</dl>`).join("")}
      </div>`;
  }

  function kbds(combo) {
    return combo ? prettyKey(combo).split(IS_MAC ? "" : "+").map((k) => `<kbd>${escapeHtml(k)}</kbd>`).join("") : "";
  }

  function keyName(e) {
    const c = e.code || "";
    if (/^Key[A-Z]$/.test(c)) return c.slice(3).toLowerCase();
    if (/^Digit\d$/.test(c)) return c.slice(5);
    if (/^F\d{1,2}$/.test(c)) return c.toLowerCase();
    return CODE_NAMES[c] || null;
  }

  function mods(e) {
    return [e.ctrlKey && "ctrl", e.shiftKey && "shift", e.altKey && "alt", e.metaKey && "cmd"].filter(Boolean);
  }

  function preview(m) {
    const el = dlg.querySelector("[data-preview]");
    if (el) el.textContent = m.length ? `${prettyKey(m.join("+"))}${IS_MAC ? "" : "+"}…` : "请按下组合键…";
  }

  async function startCapture(name) {
    hk.capturing = name;
    delete hk.msgs[name];
    render();
    dlg.querySelector(`#hk-${name}`)?.focus();
    // 先放开全局快捷键：不然按下现在正在用的键会被系统拦走，浏览器收不到
    await api("POST", "/api/hotkeys/suspend").catch(() => {});
  }

  function stopCapture() {
    if (!hk.capturing) return;
    hk.capturing = null;
    api("POST", "/api/hotkeys/resume").catch(() => {});
    if (dlg.open) render();
  }

  function onKey(e) {
    if (!hk.capturing || !dlg?.open) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    if (MOD_KEYS.has(e.key)) return preview(mods(e));
    if (e.code === "Escape" && !mods(e).length) return stopCapture();
    const name = hk.capturing;
    const key = keyName(e);
    stopCapture();
    if (!key) {
      hk.msgs[name] = { status: "invalid", bad: true, text: "这个键不能做全局快捷键，换一个" };
      return render();
    }
    tryHotkey(name, [...mods(e), key].join("+"));
  }

  // 检查一下：能用就立即生效；有冲突只提示，不改
  async function tryHotkey(name, combo) {
    const r = await api("POST", "/api/hotkeys/check", { name, combo }).catch((e) => (toast(e.message, true), null));
    if (!r) return;
    const current = hk.items.find((it) => it.name === name)?.combo;
    if (r.blocking) {
      hk.msgs[name] = { status: r.status, bad: true,
        text: `${prettyKey(r.combo)}：${r.message}。没有改动，仍是 ${prettyKey(current)}` };
      return render();
    }
    if (r.combo === current) return render();
    await saveHotkeys({ [name]: r.combo }, name, r.status === "unknown" ? r.message : null);
  }

  async function saveHotkeys(body, name, hint) {
    try {
      const r = await api("PUT", "/api/hotkeys", body);
      hk.items = r.items;
      hk.msgs = {};
      if (name) hk.msgs[name] = { status: "ok", text: hint || "已生效" };
      announce(r);
    } catch (e) {
      toast(e.message, true);
    }
    render();
  }

  function announce(r) {
    document.dispatchEvent(new CustomEvent("hotkeys", { detail: r }));
  }

  // ---------------- 录制与执行 ----------------

  function run() {
    return `
      <div class="set-group">
        <div class="set-group-head"><b>录制</b></div>
        ${row("录制延迟", "把操作之间的间隔录成单独的延迟行，回放节奏和你操作时一样。录制按钮旁的 ▾ 里也能切换", sw("record_delays"))}
        ${row("重新录制时接在后面", "新步骤接在已有步骤后面。关着时替换掉旧步骤，录完按 Ctrl+Z 能找回。录制按钮旁的 ▾ 里也能切换", sw("record_append"))}
      </div>
      <div class="set-group">
        <div class="set-group-head"><b>应用包</b></div>
        ${row("导出时带上截图", "导出应用包时带上录制时的窗口截图（参考图、每一步的画面），别人导入后能看到每一步在哪操作。截图里可能有聊天内容，不想分享就关掉；执行不受影响", sw("pack_screenshots"))}
      </div>
      <div class="set-group">
        <div class="set-group-head"><b>执行</b></div>
        ${row("显示操作效果", "执行、空跑和直播小窗里，鼠标变成一个绿色光标，顺着圆滑的路线游过去，到了才点；每一下点击（双击两圈、右键橙色）、长按、拖动轨迹、滚动和按键 / 输入的内容也都画出来，看得清它在做什么。只是画出来，点不到也截不进截图。关掉后鼠标直接快速移过去，执行更快", sw("show_effects"))}
        ${row("开始前等你停手", "点空跑 / 执行后，等你停手才开始，免得跟你抢着操作", secs("run_idle_sec", 0, 60, 0.5))}
        ${row("任务结束后保留虚拟显示器", "助手做完一件事后，虚拟显示器和上面打开的程序都留着，下一件事直接接着用，直播窗也一直能看。关掉后每件事做完就关掉虚拟显示器，打开的程序放回原处再关", sw("keep_virtual_display"))}
        ${row("你在用电脑时让开", "先等你停手再开始；跑起来以后你一动鼠标或键盘就停下。关掉就完全不管你在不在用", sw("pause_on_user_input"))}
        ${row("无人值守时等你停手多久", "无人值守执行开始前，要等你停手才开始（在页面上点的空跑 / 执行，看上面的「开始前等你停手」）", secs("resume_after_idle_sec", 0, 3600, 5),
          data.pause_on_user_input ? "" : "disabled")}
      </div>`;
  }


  // ---------------- 解析服务 ----------------
  // 公开视频直接下不了时，下载会把链接交给这些地址一起解析，先挑最清楚的、再挑最快的。
  // ---------------- 功能组件 ----------------
  // 一行一个功能（不写模型名字）：图标 · 名字和一句话 · 大小 · 状态 · 删除 / 停下。
  // 下载中不另起一行写进度（会把这一行撑高，开头几秒估的时间也不准）：按钮自己在涨，百分比在鼠标提示里
  // 下载按钮和视频页「下载视频」一样：下载时按钮本身从左往右涨满，箭头一直往下掉，下好满格停一下再变「已下好」
  const DONE_HOLD = 1200;
  const mbOf = (n) => `${Math.max(1, Math.round(n / 1e6))} MB`;
  const dlFace = (label) => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path class="dl-arrow" d="M12 3v12M7 10l5 5 5-5"/><path d="M5 21h14"/></svg><span>${label}</span>`;

  function modelsView() {
    if (!mdl.list) return `<p class="muted">正在读取…</p>`;
    const rows = mdl.list.map((f) => {
      const held = mdl.hold[f.id], going = f.state === "go" || held;
      const p = held ? 100 : f.state === "go" && f.total ? (100 * f.got) / f.total : 0;
      const pct = Math.floor(p);
      const sub = f.state === "bad" ? `<span class="ml-eta bad" title="${escapeHtml(f.error)}">下不下来，看看网络再试一次</span>` : "";
      const cell = f.state === "ok" && !held ? `<span class="ml-st">${icon("check")}已下好</span>`
        : `<button type="button" class="btn primary dl-open ml-dl ${going ? "going" : ""}" data-command="model.download" data-args='{"feature":"${f.id}"}' data-model-dl="${f.id}" style="--p:${p.toFixed(1)}%"
            ${going ? "disabled" : ""} title="${going ? `正在下载 ${pct}%` : ""}" aria-label="${going ? `正在下载 ${pct}%` : `下载${f.title}`}">${dlFace(going ? "下载中" : f.state === "bad" ? "重试" : "下载")}<span class="dl-fill" aria-hidden="true">${dlFace("下载中")}</span></button>`;
      const end = f.state === "go" ? `<button type="button" class="icon-btn ml-x" data-command="model.stop" data-args='{"feature":"${f.id}"}' title="停下">${icon("x")}</button>`
        : f.state === "ok" && !held ? `<button type="button" class="icon-btn ml-x ml-del" data-command="model.delete" data-args='{"feature":"${f.id}"}' title="删除">${icon("trash")}</button>` : `<span></span>`;
      return `<div class="ml-row"><span class="ml-ic" aria-hidden="true">${f.icon}</span>
        <div class="ml-main"><b>${escapeHtml(f.title)}</b><small>${escapeHtml(f.text)}</small>${sub}</div>
        <div class="ml-cols"><span class="ml-size">${mbOf(f.size)}</span>${cell}${end}</div></div>`;
    }).join("");
    return `<div class="set-group ml">
        <p class="muted px-lead">有的功能要在这台电脑上跑一个小模型。第一次用到时会问你要不要下；也可以在这里先下好，或者删掉腾地方。</p>
        ${rows}
        ${mdl.used ? `<div class="ml-sum">占用空间 <b>${mbOf(mdl.used)}</b></div>` : ""}
      </div>`;
  }

  async function loadModels() {
    clearTimeout(mdl.timer);
    const r = await api("GET", "/api/models").catch(() => null);
    if (!r) return toast(OLD_SERVER, true);
    for (const f of r.features) {  // 刚下完：按钮满格停一下
      if (mdl.was[f.id] === "go" && f.state === "ok") {
        mdl.hold[f.id] = true;
        setTimeout(() => { delete mdl.hold[f.id]; if (section === "models" && dlg?.open) render(); }, DONE_HOLD);
      }
      mdl.was[f.id] = f.state;
    }
    mdl.list = r.features;
    mdl.used = r.used;
    if (section === "models" && dlg?.open) {
      render();
      if (r.features.some((f) => f.state === "go")) mdl.timer = setTimeout(loadModels, 700);  // 下载中：一直刷新进度
    }
  }

  async function modelCall(method, url) {
    await api(method, url).catch((e) => toast(e.message || "没做成，再试一次", true));
    loadModels();
  }

  // 一行一个：状态圆点 · 地址（点一下就能改，回车或点别处保存并检测）· 连接时间 · 上次解出的清晰度 · 删除

  async function loadParse() {
    const r = await api("GET", "/api/parse").catch(() => null);
    if (!r) return toast(OLD_SERVER, true);
    prs.list = r.services;
    if (section === "parse" && dlg?.open) render();
    prs.list.forEach((s) => checkParse(s.url));
  }

  async function checkParse(url) {
    prs.checks[url] = { state: "checking" };
    redrawParse();
    const r = await api("POST", "/api/parse/check", { url }).catch((e) => ({ ok: false, error: e.message }));
    prs.checks[url] = r.ok ? { state: "ok", ms: r.ms } : { state: "bad", error: r.error };
    redrawParse();
  }

  // 检测结果是陆续回来的：重画时正在填的那一格保住（内容、光标）
  function redrawParse() {
    if (section !== "parse" || !dlg?.open) return;
    const a = document.activeElement?.closest?.(".px-in");
    const keep = a && { i: a.dataset.parseI, v: a.value, s: a.selectionStart, e: a.selectionEnd, d: a.defaultValue };
    render();
    if (!keep) return;
    const b = dlg.querySelector(`.px-in[data-parse-i="${keep.i}"]`);
    if (!b) return;
    b.value = keep.v;
    b.defaultValue = keep.d;
    b.focus();
    b.setSelectionRange(keep.s, keep.e);
  }

  async function saveParse(urls, changed) {
    try {
      prs.list = (await api("PUT", "/api/parse", { urls })).services;
    } catch (e) {
      toast(e.message, true);
    }
    prs.adding = false;
    render();
    if (changed && prs.list.some((s) => s.url === changed)) checkParse(changed);
  }

  function parseView() {
    if (!prs.list) return `<p class="muted">正在读取…</p>`;
    const top = Math.max(0, ...prs.list.map((s) => (prs.checks[s.url]?.state === "ok" ? s.height || 0 : 0)));
    const input = (i, v) => `<input class="px-in" data-parse-i="${i}" value="${escapeHtml(v)}" title="${escapeHtml(v)}"
      spellcheck="false" autocomplete="off" placeholder="粘贴解析地址，例如 https://…/?url=">`;
    const del = (i) => `<button type="button" class="icon-btn px-del" data-command="parse.save" data-args="${escapeHtml(JSON.stringify({ urls: prs.list.map((s) => s.url).filter((_, n) => n !== i) }))}" title="删除">${icon("trash")}</button>`;
    const rows = prs.list.map((s, i) => {
      const c = prs.checks[s.url] || { state: "checking" };
      const cells = c.state === "ok"
        ? `<span class="px-num">${c.ms}<small>毫秒</small></span>
           <span class="px-num ${s.height ? (s.height === top ? "best" : "") : "dim"}" ${s.at ? `title="上次解出：${escapeHtml(s.at.replace("T", " "))}"` : ""}>${s.height ? `${s.height}p` : "—"}</span>`
        : `<span class="px-msg ${c.state === "bad" ? "" : "wait"}">${c.state === "bad" ? escapeHtml(c.error || "连不上，检查地址") : "正在检测…"}</span>`;
      return `<div class="px-row"><span class="px-dot ${c.state}"></span>${input(i, s.url)}${cells}${del(i)}</div>`;
    }).join("");
    const adding = prs.adding ? `<div class="px-row"><span class="px-dot"></span>${input("new", "")}<span></span><span></span><span></span></div>` : "";
    const head = rows || adding ? `<div class="px-head"><span></span><span>地址</span><span>连接时间</span><span>清晰度</span><span></span></div>` : "";
    return `
      <div class="set-group px">
        <p class="muted px-lead">公开视频直接下不了时，所有地址一起解析：先挑最清楚的，再挑最快的</p>
        ${head}${rows}${adding}
        <button type="button" class="btn px-add" data-ui="input" data-parse-add>${icon("plus")}添加解析地址</button>
      </div>`;
  }

  function onParseChange(e) {
    const i = e.target.dataset.parseI;
    const urls = prs.list.map((s) => s.url);
    const v = e.target.value.trim();
    if (i === "new") {
      if (!v) { prs.adding = false; return render(); }
      urls.push(v);
    } else if (v) {
      if (v === urls[i]) return;
      urls[i] = v;
    } else {
      urls.splice(i, 1);  // 改成空 = 不要这一个
    }
    return saveParse(urls, v);
  }

  // ---------------- 模型服务 ----------------
  // 只做两件事：选服务商、填地址（本地）或密钥（云端）。填完自动连，模型自动列出、自动选上（只有一个就一项）

  const LINK_ICON = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 7H6a5 5 0 0 0 0 10h3M15 7h3a5 5 0 0 1 0 10h-3M8 12h8"/></svg>`;
  const GROUPS = [["local", "本地"], ["cloud", "云端"], ["custom", "其他"]];

  async function loadLlm() {
    const r = await api("GET", "/api/llm").catch(() => null);
    if (!r) return toast(OLD_SERVER, true);
    llm.data = r;
    if (section === "model" && dlg?.open) render();
    checkLlm();
  }

  async function checkLlm() {
    const seq = ++llm.seq; // 连着改了几次：只认最后一次的结果
    llm.check = { state: "checking" };
    if (section === "model") render();
    const r = await api("POST", "/api/llm/check").catch((e) => ({ ok: false, error: e.message, models: [] }));
    if (seq !== llm.seq) return;
    llm.check = { state: r.ok ? "ok" : r.need_key ? "need_key" : "error", ...r };
    if (r.ok && llm.data) llm.data.model = r.model;
    if (section === "model" && dlg?.open) render();
  }

  async function patchLlm(body) {
    try {
      llm.data = await api("PATCH", "/api/llm", body);
    } catch (e) {
      toast(e.message, true);
      return render();
    }
    llm.open = null;
    render();
    checkLlm();
  }

  function provLogo(p) {
    return p.logo ? `<span class="prov-logo"><img src="/static/providers/${p.logo}.svg" alt=""></span>`
      : `<span class="prov-logo plain">${LINK_ICON}</span>`;
  }

  function provSub(p) {
    return p.kind === "custom" ? "任何 OpenAI 兼容的地址" : "";
  }

  function model() {
    const d = llm.data;
    if (!d) return `<div class="set-group"><span class="muted">正在读取…</span></div>`;
    const p = d.providers.find((x) => x.id === d.provider);
    const c = llm.check || {};
    const item = (x) => `
      <button type="button" class="ctx-item dd-item ${x.id === p.id ? "on" : ""}" role="option" data-command="llm.set" data-args='{"provider":"${x.id}"}'>
        ${provLogo(x)}<span class="prov-name">${escapeHtml(x.name)}${provSub(x) ? `<small>${provSub(x)}</small>` : ""}</span>
        ${x.id === p.id ? icon("check") : ""}</button>`;
    const provMenu = GROUPS.map(([kind, title]) => {
      const xs = d.providers.filter((x) => x.kind === kind);
      return xs.length ? `<div class="llm-group">${title}</div>${xs.map(item).join("")}` : "";
    }).join("");
    const status = {
      checking: `<span class="llm-stat muted">正在连接…</span>`,
      ok: `<span class="llm-stat ok">已连上 · 用时 ${(c.ms || 0) < 100 ? "不到 0.1" : ((c.ms || 0) / 1000).toFixed(1)} 秒</span>`,
      need_key: `<span class="llm-stat muted">${escapeHtml(c.error || "")}</span>`,
      error: `<span class="llm-stat bad">${icon("alert")}${escapeHtml(c.error || "")}</span>`,
    }[c.state] || "";
    const models = c.state === "ok" ? c.models : [];
    const modelMenu = models.map((m) => `
      <button type="button" class="ctx-item dd-item ${m === d.model ? "on" : ""}" role="option" data-command="llm.set" data-args="${escapeHtml(JSON.stringify({ model: m }))}">
        <span class="mono">${escapeHtml(m)}</span>${m === d.model ? icon("check") : ""}</button>`).join("");
    const keyPh = d.has_key ? `已保存${d.key_tail ? `（尾号 ${escapeHtml(d.key_tail)}）` : ""}，要换就贴新的` : "sk-…";
    const field = (label, html) => `<div class="llm-f"><label>${label}</label>${html}</div>`;
    return `
      <div class="set-group llm">
        ${field("服务商", `<div class="dd">
          <button type="button" class="dd-trigger" data-ui="toggle" data-llm-dd="provider" aria-haspopup="listbox"
            aria-expanded="${llm.open === "provider"}">${provLogo(p)}<span>${escapeHtml(p.name)}</span>${icon("chevron")}</button>
          <div class="menu dd-pop llm-pop" role="listbox" ${llm.open === "provider" ? "" : "hidden"}>${provMenu}</div></div>`)}
        ${p.kind !== "cloud" ? field("API 地址", `<input class="input" data-llm="base_url" value="${escapeHtml(d.base_url)}"
            spellcheck="false" autocomplete="off" placeholder="${escapeHtml(p.base_url)}">${p.kind === "local" ? status : ""}`) : ""}
        ${p.kind !== "local" ? field(`API 密钥${p.key_url ? ` <a href="${escapeHtml(p.key_url)}" target="_blank" rel="noopener">去 ${escapeHtml(p.name)} 官网获取 ›</a>` : ""}`,
            `<input class="input" type="password" data-llm="api_key" placeholder="${keyPh}" autocomplete="off">${status}`)
          : ""}
        ${field("模型", `<div class="dd">
          <button type="button" class="dd-trigger" data-ui="toggle" data-llm-dd="model" aria-haspopup="listbox" aria-expanded="${llm.open === "model"}"
            ${models.length ? "" : "disabled"}><span class="${models.length ? "mono" : "muted"}">${models.length ? escapeHtml(d.model) : "连上以后自动列出"}</span>${icon("chevron")}</button>
          <div class="menu dd-pop llm-pop" role="listbox" ${llm.open === "model" ? "" : "hidden"}>${modelMenu}</div></div>`)}
      </div>`;
  }

  // ---------------- 关于 ----------------

  // ---------------- 录像与直播 ----------------

  function media() {
    const gb = `<span class="num-unit"><input type="number" class="input" data-set="recording_max_gb"
      min="1" max="2000" step="1" value="${data.recording_max_gb}"><span class="muted">GB</span></span>`;
    return `
      <div class="set-group">
        <div class="set-group-head"><b>录像</b></div>
        ${row("自动录像", "玩游戏时每一局自动录一个视频，存在本机。录下来的就是直播窗口里看到的样子，右上角带「赛博打工人」水印", sw("recording_enabled"))}
        ${row("最多占用", "录像加起来超过这么大，从最旧的删起", gb)}
        ${row("存放位置", `<span title="${escapeHtml(`${data.user_data}/recordings`)}">${escapeHtml(`${String(data.user_data).split(/[\\/]/).pop()}/recordings`)}</span>`,
          `<button type="button" class="btn sm" data-command="recording.reveal">打开文件夹</button>`)}
      </div>
      ${streamGroup()}`;
  }

  function streamGroup() {
    const d = strm.data;
    if (!d) return "";
    const p = d.platforms.find((x) => x.id === d.platform) || d.platforms[0];
    const items = platMenu(d.platforms, d.platform, "data-stream-plat", "stream.set");
    const plat = `<div class="dd stream-dd"><button type="button" class="dd-trigger" data-ui="toggle" data-stream-dd aria-haspopup="listbox"
        aria-expanded="${strm.open}">${platLogo(p)}<span>${escapeHtml(p.name)}</span>${icon("chevron")}</button>
        <div class="menu dd-pop" role="listbox" ${strm.open ? "" : "hidden"}>${items}</div></div>`;
    const keyPh = d.has_key ? `••••••••${d.key_tail || ""}` : "粘贴推流码";
    const get = p.key_link ? ` · <a href="${escapeHtml(p.key_link)}" target="_blank" rel="noopener">${escapeHtml(p.key_label)} ›</a>` : "";
    const qNote = d.qualities.map((x) => `${x.label} ${x.note}`).join(" · ");
    const live = ["connecting", "live", "reconnecting", "switching"].includes(d.status?.state);
    return `
      <div class="set-group">
        <div class="set-group-head"><b>直播</b></div>
        ${row("直播平台", "开播时推到这里", plat)}
        ${row("推流地址", `在直播平台的开播设置里复制${get}`, `<input class="input stream-in" data-stream="url" spellcheck="false" autocomplete="off" placeholder="${escapeHtml(`例如 ${p.example || p.url}`)}" value="${escapeHtml(d.url)}">`)}
        ${row("推流码", `只存在本机，不会显示出来${get}`, `<input class="input stream-in" type="password" data-stream="key" autocomplete="off" placeholder="${escapeHtml(keyPh)}">`)}
        ${row("清晰度", live ? `${qNote}；直播中点一下就换，会断一两秒` : qNote,
          `<div class="seg" role="radiogroup" aria-label="清晰度">${d.qualities.map((x) => `<button type="button" data-command="stream.set" data-args='{"quality":"${x.id}"}' class="${x.id === d.quality ? "on" : ""}">${escapeHtml(x.label)}</button>`).join("")}</div>`)}
      </div>`;
  }

  // ---------------- 推送 ----------------

  const botLogo = (p, big = false) => brandIcon(p, `bot-logo${big ? " big" : ""}`);
  const platOf = (id) => push.data.platforms.find((p) => p.id === id) || push.data.platforms[0];
  const botTitle = (b) => { const p = platOf(b.platform); return b.name && b.name !== p.name ? `${p.name} · ${b.name}` : p.name; };
  function botState(b) {
    if (b.state === "error") return `<span class="bot-st bad">${escapeHtml(b.note || "连不上")}</span>`;
    if (b.state === "binding") return `<span class="bot-st warn">${escapeHtml(b.note || "等你绑定")}</span>`;
    return `<span class="bot-st ok">${b.two_way ? "双向" : "仅推送"}</span>`;
  }

  function pushView() {
    if (!push.data) return `<p class="muted">正在读取…</p>`;
    if (push.view === "add") return pushAdd();
    const bot = push.view === "bot" && push.data.bots.find((b) => b.id === push.bot);
    if (bot) return pushBot(bot);
    const rows = push.data.bots.map((b) => `
      <button type="button" class="push-row" data-ui="nav" data-push-bot="${escapeHtml(b.id)}">
        ${botLogo(platOf(b.platform))}<span class="push-name"><b>${escapeHtml(botTitle(b))}</b>${botState(b)}</span>${icon("chevron")}
      </button>`).join("");
    return `
      <div class="set-group push-list">
        ${rows || `<p class="muted push-empty">把助手连到你常用的聊天软件：它问你问题、审核里有待处理的、任务做完了，都推给你；双向的还能直接在里面回答、派活。</p>`}
        <button type="button" class="btn push-add" data-ui="nav" data-push-new>${icon("plus")}添加机器人</button>
      </div>`;
  }

  function pushBot(b) {
    const p = platOf(b.platform);
    const status = b.state === "connected" ? `<span class="bot-st ok">已连接 · ${b.two_way ? "双向" : "仅推送"}</span>` : botState(b);
    const kinds = push.data.kinds.map((k) => row(escapeHtml(k.title), escapeHtml((b.two_way ? k.two_way : k.push_only).replace("{name}", p.name)),
      `<label class="switch"><input type="checkbox" data-command="push.set" data-args='{"bot":"${escapeHtml(b.id)}","event":"${k.id}"}' data-push-ev="${k.id}" ${b.events.includes(k.id) ? "checked" : ""}><span></span></label>`)).join("");
    return `
      <button type="button" class="push-back" data-ui="nav" data-push-back>${icon("chevron")}推送</button>
      <div class="push-head">${botLogo(p, true)}<span class="push-name"><b>${escapeHtml(botTitle(b))}</b>${status}</span>
        <span class="push-acts"><button type="button" class="btn sm" data-command="push.test" data-args='{"bot":"${escapeHtml(push.bot)}"}' ${push.busy ? "disabled" : ""}>发测试消息</button>
        <button type="button" class="btn sm" data-command="push.delete" data-confirm="确认删除" data-args='{"bot":"${escapeHtml(push.bot)}"}'>删除</button></span></div>
      <div class="set-group"><div class="set-group-head"><b>推什么</b></div>${kinds}</div>
      ${b.two_way ? `<div class="set-group"><div class="set-group-head"><b>回过来</b></div>
        ${row(`在${escapeHtml(p.name)}里给助手派任务`, "像在助手小窗里说话一样：派活、回答它的问题、批准审核",
          `<label class="switch"><input type="checkbox" data-command="push.set" data-args='{"bot":"${escapeHtml(b.id)}","field":"inbound"}' data-push-in ${b.inbound ? "checked" : ""}><span></span></label>`)}</div>` : ""}`;
  }

  function pushAdd() {
    const p = platOf(push.plat);
    const cards = push.data.platforms.map((x) => `
      <button type="button" class="push-card ${x.id === p.id ? "on" : ""}" data-ui="pick" data-push-plat="${x.id}" aria-pressed="${x.id === p.id}">
        ${botLogo(x, true)}<b>${escapeHtml(x.name)}</b><small>${x.two_way ? "双向" : "仅推送"}${x.recommended ? " · 推荐" : ""}</small>
      </button>`).join("");
    const fields = p.fields.map((f) => `<label class="push-f"><span>${escapeHtml(f.label)}</span>
      <input class="input" data-push-f="${f.key}" ${f.secret ? 'type="password"' : ""} spellcheck="false" autocomplete="off" placeholder="${escapeHtml(f.placeholder)}"></label>`).join("");
    return `
      ${push.data.bots.length ? `<button type="button" class="push-back" data-ui="nav" data-push-back>${icon("chevron")}推送</button>` : ""}
      <p class="muted push-lead">选一个你常用的聊天软件</p>
      <div class="push-grid">${cards}</div>
      <ol class="push-steps">${p.steps.map((t) => `<li>${escapeHtml(t)}</li>`).join("")}</ol>
      ${fields}
      <button type="button" class="btn primary push-go" data-command="push.add" ${push.busy ? "disabled" : ""}>${push.busy ? "正在连接…" : "连接"}</button>
      <p class="muted push-note">密钥只存在本机。推送的内容（截图、对话）会经过${escapeHtml(p.name)}</p>`;
  }

  async function pushCall(method, path, body) {
    push.busy = true; render();
    try {
      return await api(method, path, body);
    } catch (e) {
      toast(e.message, true);
      return null;
    } finally {
      push.busy = false;
    }
  }

  async function onPushClick(e) {
    const t = e.target;
    const bot = t.closest("[data-push-bot]");
    if (bot) { push.view = "bot"; push.bot = bot.dataset.pushBot; return render(); }
    if (t.closest("[data-push-new]")) { push.view = "add"; return render(); }
    if (t.closest("[data-push-back]")) { push.view = "list"; return loadPush(); }
    const plat = t.closest("[data-push-plat]");
    if (plat) { push.plat = plat.dataset.pushPlat; return render(); }
  }

  function about() {
    const path = (p) => p ? `<code class="path">${escapeHtml(p)}</code>` : `<span class="muted">没有（只改内存）</span>`;
    return `
      <div class="set-group about-brand">
        <span class="about-logo" aria-hidden="true">🤖</span>
        <b class="about-name">赛博打工人 <span class="brand-tag">Studio</span></b>
        <span class="about-version">版本 ${escapeHtml(data.version)}</span>
        <p class="about-slogan">将另一个自己派去数字世界上班</p>
      </div>
      <div class="set-group">
        ${row("配置文件", "这里的设置都保存在这个文件里", path(data.config_path))}
        ${row("数据目录", "流程、截图、审计记录都在这里", path(data.user_data))}
        ${row("新手引导", "看过的引导不会再自动出现，可以在这里重新打开",
          `<button type="button" class="btn sm" data-ui="tour" id="tour-again">${icon("help")}重新看引导</button>`)}
      </div>`;
  }

  // ---------------- 交互 ----------------

  function onBodyClick(e) {
    if (e.target.closest("[data-command]")) return;  // 走命令的（见下面 Commands.on）
    if (e.target.closest("[data-parse-add]")) {
      prs.adding = true;
      render();
      dlg.querySelector('.px-in[data-parse-i="new"]')?.focus();
      return;
    }
    if (section === "push" && e.target.closest("[data-push-bot], [data-push-new], [data-push-back], [data-push-plat]")) {
      return onPushClick(e);
    }
    if (e.target.closest("[data-stream-dd]")) {
      strm.open = !strm.open;
      render();
      fitDropdown(dlg.querySelector(".stream-dd .dd-pop"), dlg.querySelector("#set-body"));  // 靠近底边就往上展开
      return;
    }
    if (strm.open && clickedOutside(e, ".stream-dd")) { strm.open = false; render(); }
    const dd = e.target.closest("[data-llm-dd]");
    if (dd) {
      llm.open = llm.open === dd.dataset.llmDd ? null : dd.dataset.llmDd;
      return render();
    }
    if (llm.open && clickedOutside(e, ".llm-pop")) { llm.open = null; render(); }
    const field = e.target.closest(".hk-field");
    if (field) return startCapture(field.dataset.name);
    if (e.target.closest("#hk-reset")) {
      return saveHotkeys(Object.fromEntries(hk.items.map((it) => [it.name, it.default])));
    }
    if (e.target.closest("#tour-again")) {
      try {
        Object.keys(localStorage).filter((k) => k.startsWith("cw.tour.")).forEach((k) => localStorage.removeItem(k));
      } catch {}
      dlg.close();
      if (Commands.handlers["page.tour"]) Commands.run("page.tour");
    }
  }

  function onBodyChange(e) {
    if (e.target.dataset.command) return;  // 走命令的开关
    if ("parseI" in e.target.dataset) return onParseChange(e);
    const sk = e.target.dataset.stream;
    if (sk === "url") return patchStream({ url: e.target.value });
    if (sk === "key") return e.target.value.trim() ? patchStream({ key: e.target.value }) : null;
    const lk = e.target.dataset.llm;
    if (lk === "base_url") return patchLlm({ base_url: e.target.value });
    if (lk === "api_key") return e.target.value.trim() ? patchLlm({ api_key: e.target.value }) : null;
    const key = e.target.dataset.set;
    if (!key) return;
    if (e.target.type === "checkbox") return update({ [key]: e.target.checked });
    const v = Number(e.target.value);
    const min = Number(e.target.min), max = Number(e.target.max);
    if (e.target.value === "" || Number.isNaN(v) || v < min || v > max) {
      toast(`请填 ${min}–${max} 之间的数`, true);
      e.target.value = data[key];
      return;
    }
    update({ [key]: v });
  }

  // ---------------- 命令：按钮和助手说的走同一条（docs/commands.md） ----------------
  // 设置页上点的就照以前的路走（页面状态跟着改）；助手说的在后台直接做（commands/setting.py、services.py）
  Commands.on("setting.set", async ({ key, value }) => {
    if (key === "theme") Theme.set(value);  // 先换上，不等服务端
    await update({ [key]: value });
    return "";
  });
  const modelGo = (id, method, tail) => async ({ feature }) => {
    if (id === "model.download") mdl.was[feature] = "go";
    await modelCall(method, `/api/models/${feature}${tail}`);  // 删了随时能再下回来：不用确认
    return "";
  };
  Commands.on("model.download", modelGo("model.download", "POST", ""));
  Commands.on("model.stop", modelGo("model.stop", "POST", "/cancel"));
  Commands.on("model.delete", modelGo("model.delete", "DELETE", ""));
  Commands.on("parse.save", async ({ urls }) => { await saveParse(urls); return ""; });
  Commands.on("llm.set", async (args) => {
    if (args.provider && args.provider === llm.data?.provider && !args.model) { llm.open = null; render(); return ""; }
    await patchLlm(args);
    return "";
  });
  Commands.on("stream.set", async (args) => {
    if (args.platform && args.platform === strm.data?.platform) { strm.open = false; render(); return ""; }
    await patchStream(args);
    return "";
  });
  Commands.on("push.add", async () => {
    const values = Object.fromEntries([...dlg.querySelectorAll("[data-push-f]")].map((i) => [i.dataset.pushF, i.value.trim()]));
    const r = await pushCall("POST", "/api/notify", { platform: push.plat, values });
    if (r) {
      toast(r.state === "binding" ? `连上了：${r.note}` : "连上了，发了一条测试消息");
      push.view = "bot"; push.bot = r.id;
      await loadPush();
    } else render();
    return "";
  });
  Commands.on("push.test", async ({ bot }) => {
    if (await pushCall("POST", `/api/notify/${bot}/test`, {})) toast("发了，去看看收到没有");
    await loadPush();
    return "";
  });
  Commands.on("push.delete", async ({ bot }) => {
    const r = await pushCall("DELETE", `/api/notify/${bot}`);
    if (r) { push.data = r; push.view = "list"; }
    render();
    return "";
  });
  // 勾选框：event = 推这件事（勾上加、取消去掉），field=inbound = 能不能从那边发话
  Commands.on("push.set", async ({ bot, event, field, value, events, inbound }) => {
    const b = push.data?.bots.find((x) => x.id === bot);
    if (!b) throw new Error("没找到这个推送");
    const body = field === "inbound" ? { inbound: !!value } : event !== undefined
      ? { events: value ? [...new Set([...b.events, event])] : b.events.filter((x) => x !== event) }
      : { events, inbound };
    try { Object.assign(b, await api("PATCH", `/api/notify/${b.id}`, body)); } catch (err) { render(); throw err; }
    return "";
  });

  return {
    open, update, announce, load,
    applyRemote: (ev) => { const { type, ...rest } = ev; apply(rest); },
    get data() { return data; },
  };
})();

document.addEventListener("DOMContentLoaded", () => {
  Settings.load();
});
