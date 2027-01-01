// 工作流编辑页：新建工作流：点一下目标窗口（或从列表点一个）就建好
"use strict";

// 新建：点一下目标窗口（或从列表点一个）就直接创建，名字、标题、尺寸全部自动
const NF = { windows: [], picked: null };

async function openNewDialog() {
  NF.picked = null;
  ["#nf-name", "#nf-platform", "#nf-title", "#nf-width", "#nf-height"].forEach((s) => ($(s).value = ""));
  $("#nf-advanced").open = false;
  syncCreateButton();
  setPickCard(false);
  $("#new-dialog").showModal();
  await loadWindows();
}

async function loadWindows() {
  $("#win-list").innerHTML = `<div class="win-empty">正在读取窗口…</div>`;
  NF.windows = (await attempt(() => api("GET", "/api/windows"))) || [];
  renderWindows();
}

function renderWindows() {
  $("#win-list").innerHTML = NF.windows.length ? NF.windows.map((w, i) => `
    <button type="button" class="win-item ${NF.picked === i ? "on" : ""}" data-ui="pick" data-win="${i}" role="option" aria-selected="${NF.picked === i}">
      <span class="avatar">${escapeHtml((w.app[0] || "?").toUpperCase())}</span>
      <span><span class="t">${escapeHtml(w.title || w.app)}${w.minimized ? `<span class="tag">已最小化</span>` : ""}</span>
        <span class="s">${escapeHtml(w.app)} · ${w.width} × ${w.height}</span></span>
    </button>`).join("")
    : `<div class="win-empty">没有找到窗口。先把要操作的程序打开，再点「刷新」。</div>`;
}

// 自定义面板打开时，点列表只是选中（方便改名字再创建）；否则点了就建
function syncCreateButton() {
  const custom = $("#nf-advanced").open;
  $("#nf-create").hidden = !custom;
  $("#nf-create").disabled = NF.picked === null;
}

function fillAdvanced(w) {
  $("#nf-name").placeholder = w.suggested_name;
  $("#nf-platform").placeholder = w.platform;
  $("#nf-title").placeholder = w.match_title || "不需要";
  $("#nf-width").value = w.width;
  $("#nf-height").value = w.height;
}

const createFromWindow = (w, opts) => singleFlight("editor.create", () => createNow(w, opts));
async function createNow(w, { record = false } = {}) {
  const custom = $("#new-dialog").open && $("#nf-advanced").open;
  const body = {
    name: (custom && $("#nf-name").value.trim()) || w.suggested_name,
    app: w.app,
    title: (custom && $("#nf-title").value.trim()) || w.match_title,
    width: (custom && +$("#nf-width").value) || w.width,
    height: (custom && +$("#nf-height").value) || w.height,
    platform: (custom && $("#nf-platform").value.trim()) || S.newApp || null,
  };
  const d = await attempt(() => api("POST", "/api/workflows", body));
  if (!d) return false;
  if ($("#new-dialog").open) $("#new-dialog").close();
  await loadList(d.id);
  if (record) {
    await startRecording();
  } else {
    toast(`已新建「${body.name}」，点「录制」开始`);
  }
  return true;
}

// 等用户去点目标窗口。期间顶部一直有提示，点到 studio 自己不算
let picking = false;
async function pickByClick() {
  if (picking) return null;
  picking = true;
  const banner = document.createElement("div");
  banner.className = "pick-banner";
  banner.innerHTML = `${icon("pointer")}现在切到要操作的窗口，点一下它（20 秒内）`;
  document.body.append(banner);
  try {
    return await attempt(() => api("POST", "/api/windows/pick"));
  } finally {
    banner.remove();
    picking = false;
  }
}

function setPickCard(waiting) {
  $("#win-pick").classList.toggle("waiting", waiting);
  $("#win-pick-text").textContent = waiting ? "正在等你点击…" : "点一下目标窗口";
  $("#win-pick-sub").textContent = waiting
    ? "切到那个窗口（比如聊天窗口）点一下就行"
    : "点这里，然后切过去点一下那个窗口（比如聊天窗口）";
}

$("#win-refresh").addEventListener("click", loadWindows);
$("#nf-advanced").addEventListener("toggle", syncCreateButton);
$("#win-pick").addEventListener("click", async () => {
  setPickCard(true);
  const w = await pickByClick();
  setPickCard(false);
  if (!w) return;
  if ($("#nf-advanced").open) {
    // 自定义模式：把点到的窗口放进列表并选中，让用户改完再创建
    NF.windows = [w, ...NF.windows.filter((x) => !(x.app === w.app && x.title === w.title))];
    NF.picked = 0;
    fillAdvanced(w);
    renderWindows();
    syncCreateButton();
  } else {
    await createFromWindow(w);
  }
});
$("#win-list").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-win]");
  if (!b) return;
  const w = NF.windows[+b.dataset.win];
  if ($("#nf-advanced").open) {
    NF.picked = +b.dataset.win;
    fillAdvanced(w);
    renderWindows();
    syncCreateButton();
  } else {
    await createFromWindow(w);
  }
});
$("#new-form").addEventListener("submit", async (e) => {
  if (e.submitter?.value !== "ok") return;
  e.preventDefault();
  const w = NF.windows[NF.picked];
  if (w) await createFromWindow(w);
});

// 还没有工作流时的一键工作流：点窗口 → 建工作流 → 开始录制
async function quickStart() {
  const w = await pickByClick();
  if (w) await createFromWindow(w, { record: true });
}
