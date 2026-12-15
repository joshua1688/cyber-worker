// 流程编辑页：流程选择器（Ctrl/⌘+K），应用包导出 / 导入（选文件或拖进页面）
"use strict";

// ---------------- 事件 ----------------

// ---------------- 流程选择器：可搜索、按平台分组、草稿置顶、键盘可用 ----------------

const MP = { open: false, q: "", active: 0, items: [] };

function highlight(text, q) {
  const safe = escapeHtml(text);
  if (!q) return safe;
  const i = text.toLowerCase().indexOf(q.toLowerCase());
  if (i < 0) return safe;
  return escapeHtml(text.slice(0, i)) + `<mark>${escapeHtml(text.slice(i, i + q.length))}</mark>` +
    escapeHtml(text.slice(i + q.length));
}

function renderPickerTrigger() {
  const cur = S.list.find((x) => x.id === S.id);
  const av = $("#mp-avatar");
  if (!cur) {
    av.className = "mp-avatar none";
    av.textContent = "+";
    av.style.removeProperty("--h");
    $("#mp-name").textContent = S.list.length ? "选择一个流程" : "还没有流程";
    $("#mp-sub").textContent = S.list.length ? "" : "点这里新建";
    $("#mp-badge").innerHTML = "";
    return;
  }
  av.className = "mp-avatar";
  av.style.setProperty("--h", hueOf(cur.platform));
  const appName = S.flow?.window.title || S.flow?.window.app || cur.platform;  // 和应用页一样：窗口标题
  // 和应用页、审计页一样：有图标就盖在字母上面，没有（404）就露出字母
  av.innerHTML = `${escapeHtml(([...appName][0] || "?").toUpperCase())}<img class="app-icon" src="/api/app-icon/${encodeURIComponent(cur.platform)}" alt="" draggable="false">`;
  $("#mp-name").innerHTML = `<span class="mp-app">${escapeHtml(appName)}</span><span class="mp-sep">›</span>${escapeHtml(S.flow?.name || cur.name)}`;
  $("#mp-back").href = `/apps?app=${encodeURIComponent(cur.platform)}`;
  $("#mp-back").title = `回到 ${appName} 的首页`;
  const w = S.flow?.window;
  $("#mp-sub").textContent = S.dirty ? "正在保存…" : "已自动保存";
  $("#mp-sub").title = w ? `${w.app}${w.title ? " · " + w.title : ""} · ${w.width} × ${w.height}` : "";
  $("#mp-badge").innerHTML = "";
}

function renderPickerList() {
  const q = MP.q.trim().toLowerCase();
  const hits = S.list.filter((x) => !q || [x.name, x.platform, x.platform_title || ""].some((t) => t.toLowerCase().includes(q)));
  const groups = [];
  const drafts = hits.filter((x) => x.draft);
  if (drafts.length) groups.push(["未保存", drafts]);
  const byPlatform = {};
  hits.filter((x) => !x.draft).forEach((x) => (byPlatform[x.platform] ||= []).push(x));
  // 分组标题用应用的显示名（QQ），不是目录名（qq）；导出还是按目录名
  Object.keys(byPlatform).sort().forEach((p) => groups.push([byPlatform[p][0].platform_title || p, byPlatform[p]]));

  MP.items = groups.flatMap(([, xs]) => xs);
  MP.active = Math.min(MP.active, Math.max(0, MP.items.length - 1));
  let i = 0;
  $("#mp-list").innerHTML = MP.items.length ? groups.map(([title, xs]) => `
    <div class="mp-group"><span>${escapeHtml(title)}</span><span class="mp-group-r">${xs.length}${xs[0].draft ? ""
      : `<button type="button" class="btn sm mp-export" data-command="app.export" data-args="${escapeHtml(JSON.stringify({ app: xs[0].platform }))}" title="把这个应用的所有流程导出成一个 .cwpack 文件，别人导入后就能直接使用">${icon("download")}导出</button>`}</span></div>
    ${xs.map((x) => {
      const idx = i++;
      return `<button type="button" class="mp-item ${idx === MP.active ? "active" : ""}" data-ui="nav" data-mp="${idx}"
          role="option" aria-selected="${x.id === S.id}">
        ${avatar(x.platform, "sm", x.platform_title || x.platform)}
        <span class="t">${highlight(x.name, MP.q.trim())}</span>
        ${x.id === S.id ? `<span class="ok">${icon("check")}</span>` : ""}
      </button>`;
    }).join("")}`).join("")
    : `<div class="mp-empty">${q ? `没有找到「${escapeHtml(MP.q.trim())}」` : "还没有流程"}</div>`;
  $(`#mp-list [data-mp="${MP.active}"]`)?.scrollIntoView({ block: "nearest" });
}

function openPicker() {
  if (MP.open) return;
  MP.open = true;
  MP.q = "";
  MP.active = 0;
  $("#mp-q").value = "";
  $("#mp-pop").hidden = false;
  $("#mp-trigger").setAttribute("aria-expanded", "true");
  renderPickerList();
  MP.active = Math.max(0, MP.items.findIndex((x) => x.id === S.id));
  renderPickerList();
  $("#mp-q").focus();
}

function closePicker() {
  if (!MP.open) return;
  MP.open = false;
  $("#mp-pop").hidden = true;
  $("#mp-trigger").setAttribute("aria-expanded", "false");
}

async function choose(id) {
  closePicker();
  if (!id || id === S.id) return;
  if (S.dirty && !(await ensureSaved())) return;
  await attempt(() => open(id));
}

$("#mp-trigger").addEventListener("click", () => (MP.open ? closePicker() : openPicker()));
$("#mp-trigger").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    openPicker();
  }
});
$("#mp-q").addEventListener("input", (e) => {
  MP.q = e.target.value;
  MP.active = 0;
  renderPickerList();
});
$("#mp-q").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const n = MP.items.length;
    if (n) MP.active = (MP.active + (e.key === "ArrowDown" ? 1 : -1) + n) % n;
    renderPickerList();
  } else if (e.key === "Enter") {
    e.preventDefault();
    choose(MP.items[MP.active]?.id);
  } else if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    closePicker();
    $("#mp-trigger").focus();
  }
});
$("#mp-list").addEventListener("mousemove", (e) => {
  const b = e.target.closest("[data-mp]");
  if (b && +b.dataset.mp !== MP.active) {
    MP.active = +b.dataset.mp;
    $$("#mp-list .mp-item").forEach((x) => x.classList.toggle("active", +x.dataset.mp === MP.active));
  }
});
$("#mp-list").addEventListener("click", (e) => {
  if (e.target.closest("[data-command]")) return;  // 导出走命令 app.export
  const b = e.target.closest("[data-mp]");
  if (b) choose(MP.items[+b.dataset.mp]?.id);
});
$("#mp-new").addEventListener("click", () => {
  closePicker();
  openNewDialog();
});

// ---------------- 平台包：一键导出 / 选文件或拖进页面导入，不弹确认 ----------------

async function importPack(file) {
  closePicker();
  if (S.dirty && !(await ensureSaved())) return;
  const r = await attempt(() => api("POST", "/api/packs", file));
  if (!r) return;
  toast(`已导入「${r.title || r.platform}」：${r.ids.length} 个流程`);
  await attempt(() => loadList(r.ids[0]));
}

$("#mp-import").addEventListener("click", () => $("#pack-file").click());
$("#pack-file").addEventListener("change", (e) => {
  const file = e.target.files[0];
  e.target.value = "";  // 同一个文件可以再导一次
  if (file) importPack(file);
});

// 拖文件进页面（步骤列表里拖动排序不是文件，不受影响）
let dragDepth = 0;
const isFileDrag = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
document.addEventListener("dragenter", (e) => {
  if (!isFileDrag(e)) return;
  dragDepth++;
  $("#drop-overlay").hidden = false;
});
document.addEventListener("dragleave", (e) => {
  if (isFileDrag(e) && --dragDepth <= 0) {
    dragDepth = 0;
    $("#drop-overlay").hidden = true;
  }
});
document.addEventListener("dragover", (e) => {
  if (isFileDrag(e)) e.preventDefault();
});
document.addEventListener("drop", (e) => {
  if (!isFileDrag(e)) return;
  e.preventDefault();
  dragDepth = 0;
  $("#drop-overlay").hidden = true;
  const file = e.dataTransfer.files[0];
  if (file) importPack(file);
});
document.addEventListener("mousedown", (e) => {
  if (MP.open && !e.target.closest("#mp")) closePicker();
});
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && !Tour.els) {
    e.preventDefault();
    MP.open ? closePicker() : openPicker();
  }
});
