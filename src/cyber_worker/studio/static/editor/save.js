// 流程编辑页：打开流程、告诉服务端开着哪个、改完自动写回
"use strict";

// ---------------- 加载 ----------------

async function loadList(selectId) {
  S.list = await api("GET", "/api/flows");
  // 记住的流程可能已经被删了：按顺序找第一个还存在的
  const exists = (x) => x && S.list.some((s) => s.id === x);
  const id = [selectId, S.id, remembered(), S.list[0]?.id].find(exists);
  if (id) {
    await open(id);
  } else {
    S.id = null;
    S.flow = null;
    S.detail = null;
    reportCurrent();
    render();
    await showFrame();
  }
}

async function open(id) {
  let d = await api("GET", `/api/flows/${id}/detail`);
  if (d.draft) {
    // 不再有「未保存」的草稿：新建的流程一打开就存进流程库，之后的修改自动保存
    d = await api("POST", `/api/flows/${id}/commit`);
    id = d.id;
    S.list = await api("GET", "/api/flows");
  }
  S.id = id;
  S.undo = [];
  S.redo = [];
  S.runMarks = {};
  S.selected = -1;
  S.shot = null;
  S.checked.clear();
  $("#run-log").innerHTML = "";
  try { localStorage.setItem("cw.flow", id); } catch {}
  history.replaceState(null, "", `/?flow=${encodeURIComponent(id)}`);
  reportCurrent();
  applyDetail(d);
  S.win = null;
  S.frame = d.frames.reference.main ? "reference" : "latest";
  S.auto = null;
  S.autoShow = null;
  loadAuto();
  await showFrame();
}

// 告诉服务端界面上开着哪个流程、填了哪些变量、有没有没保存的修改：按录制 / 空跑快捷键时用的就是它们
function currentBody(dirty = S.dirty) {
  return { flow_id: S.id, variables: S.id ? savedVars() : {}, dirty: !!S.id && dirty, page: PAGE_ID };
}
function reportCurrent() {
  S.reportedDirty = S.dirty;
  api("POST", "/api/current", currentBody()).catch(() => {});
}

// 「宏」改叫「流程」以前的链接、本地记录：?macro=、cw.macro，流程 id 里是 templates/（现在是 flows/）
const fromLegacy = (id) => id && id.replace("/templates/", "/flows/");

function remembered() {
  try { return fromLegacy(localStorage.getItem("cw.flow") || localStorage.getItem("cw.macro")); } catch { return null; }
}

function applyDetail(d) {
  S.detail = d;
  S.flow = structuredClone(d.flow);
  S.dirty = false;
  if (S.selected >= S.flow.steps.length) S.selected = -1;
  render();
}

// 自动保存：改完停一下就写回，没有「保存」按钮。撤销 / 重做照样在页面里
let saveTimer = null;
function scheduleSave() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => ensureSaved(), 600);
}

// 把页面上的修改写回。写的这段时间里又改了：页面上的留着，稍后再存一次
async function writeBack() {
  const sent = JSON.stringify(S.flow);
  const d = await attempt(() => api("PUT", `/api/flows/${S.id}/detail`, S.flow));
  if (!d) return d;
  if (JSON.stringify(S.flow) === sent) {
    const keep = S.selected;
    applyDetail(d);
    S.selected = keep < d.flow.steps.length ? keep : -1;
    showFrame(); // 撤销换回了原来的录制画面时，画布跟着换（同一张图不会重新加载）
  } else {
    S.detail = { ...d, flow: S.detail.flow };
    scheduleSave();
  }
  render();
  return d;
}

// 需要服务端读流程的操作（录制、截图、锚点、执行、切换流程）之前，先把还没写回的修改写回
async function ensureSaved() {
  clearTimeout(saveTimer);
  if (!S.dirty) return true;
  return !!(await writeBack());
}
