// 工作流编辑页：点击 / 悬停的定位：按图找 / 按文字找 / 固定坐标，目标框选、点击位置跟着目标走
"use strict";

// 序号跟着定位走：换了要找的图 / 字（或者切到按图找 / 按文字找）时，点击位置不在它上面就移到它正中间；
// 本来就在上面的不动（录制时点在按钮偏左的地方，照旧点那里）。规则同服务端 routes/edit.follow_target
function followTarget(st, box) {
  if (!box || box.w == null) return;
  const inside = box.x <= st.x && st.x <= box.x + box.w && box.y <= st.y && st.y <= box.y + box.h;
  if (!inside) Object.assign(st, { x: Math.round((box.x + box.w / 2) * 10) / 10, y: Math.round((box.y + box.h / 2) * 10) / 10 });
}

// 按图找的点击 / 悬停：点击位置离目标框太远，执行时会点到目标外面（规则同服务端 state.off_target）
const OFF_TARGET = ["点击位置不在目标图上", "执行时会先找到目标图，再偏出去这么远点下去，会点到目标外面。"
  + "点「移回目标中心」，或者把画面上的编号标记拖回橙色框里。", [["移回目标中心", "snap-target"]]];
function offTarget(s) {
  const t = s.target;
  if (!t || locateMode(s) !== "image" || (s.action !== "click" && s.action !== "hover")) return false;
  const m = 24;  // 差不多半个按钮
  return s.x < t.x - m || s.x > t.x + t.w + m || s.y < t.y - m || s.y > t.y + t.h + m;
}

// 定位方式：按文字找 / 按图找 / 固定坐标（没写 locate 的旧步骤看 target / use_target）
function locateMode(s) {
  if (s.locate) return s.locate;
  return s.target && s.use_target !== false ? "image" : "coord";
}

// 「重新框选目标」框好了：直接存成这一步的目标图
const saveTarget = (r) => singleFlight("editor.target", () => saveTargetNow(r));
async function saveTargetNow(r) {
  const step = S.workflow.steps[S.selected];
  if (!step || (step.action !== "click" && step.action !== "hover")) return setAnchorMode(false);
  if (!(await ensureSaved())) return;
  const d = await attempt(() => api("POST", `/api/workflows/${S.id}/targets`,
    { ...frameParams(), step_id: step.id, shot_of: frameParams().step_id, ...r }));
  setAnchorMode(false);
  if (d) {
    const keep = S.selected;
    applyDetail(d);
    S.selected = keep;
    render();
    toast(`第 ${actionNo(S.workflow.steps, keep)} 步改成按这块图找`);
  }
}

// 点击 / 悬停的「定位」：按图找 / 按文字找 / 固定坐标，三种都是「目标 + 最多等」这一套：
// 按图找的目标是一块图（重新框选），按文字找的目标是一段字（点它改字、换一段字）。不常用的放进这一步的「更多」
function locateField(s, more) {
  const mode = locateMode(s);
  const has = !!s.target;
  const url = S.detail?.targets?.[s.id];
  const seg = `<div class="seg" data-seg="locate">
      <button type="button" data-ui="input" data-v="image" class="${mode === "image" ? "on" : ""}">按图找</button>
      <button type="button" data-ui="input" data-v="text" class="${mode === "text" ? "on" : ""}">按文字找</button>
      <button type="button" data-ui="input" data-v="fixed" class="${mode === "coord" ? "on" : ""}">固定坐标</button></div>`;
  const help = mode === "image" ? "执行时先在窗口里找这块图，找到了点在它上面；界面变了（列表多了一条）也能点中，找不到就等，超时中止"
    : mode === "text" ? "执行时先认出窗口里的字，找到这段字才点；样子一样、只有字不同（会话列表里的名字、菜单项）也能点对，列表换了顺序也不怕"
    : has ? "按录制时的坐标点，界面一变就可能点错"
    : "录制时这里认不出来（空白、纯色），所以按坐标点；可以改成按文字找，或者自己框一块目标图";
  let html = field("定位", seg, help);
  if (S.pickText === S.selected) {
    html += field("", `<span class="loc-status info">在左边画面上点一段字</span>`);
  } else if (mode === "text") {
    html += textTarget(s, more);
  } else if (mode === "image") {
    html += field("目标", `<span class="target-thumb">${url ? `<img src="${url}" alt="目标图">` : ""}</span>
        <button type="button" class="btn sm" data-ui="input" data-reframe>${icon("scan")}重新框选</button>`,
        "按钮样子变了一点时，执行中会自动记住它的新样子；真的找不到了才需要「重新框选」")
      + field("最多等", `${num("target.timeout", s.target.timeout ?? 5, 1)}<span class="muted">秒，找不到就中止</span>`);
  } else if (!has) {
    html += field("", `<button type="button" class="btn sm" data-ui="input" data-reframe>${icon("scan")}在画面上框一块目标</button>`);
  }
  return html;
}

// 按文字找的「目标」：紫框里是要找的字（点一下就地改）、换一段字；下面一行说当前画面里找不找得到
function textTarget(s, more) {
  const t = s.text_target;
  const chip = S.editText === S.selected
    ? `<input type="text" class="input text-chip editing" data-f="text_target.text" value="${escapeHtml(t.text)}" aria-label="要找的字">`
    : `<button type="button" class="text-chip" data-ui="input" data-edit-text title="点一下改字">${escapeHtml(t.text)}</button>`;
  let status;
  if (S.frame === "shot") status = ["muted", "切到「录制画面」或「当前画面」，看看找不找得到"];
  else if (HAS_VAR.test(t.text)) status = ["muted", "带变量：执行时才知道找哪段字"];
  else if (S.texts?.error) status = ["warn", S.texts.error];
  else if (!S.texts?.data) status = ["muted", "正在认画面上的字…"];
  else {
    const n = S.texts.data.hits.length;
    status = n === 0 ? ["warn", "当前画面里没找到：画面不是这一步的样子，或者字和画面上的不一样"]
      : n === 1 ? ["ok", "当前画面里找得到，只有 1 处"]
      : ["info", `当前画面里有 ${n} 处，执行时点离录制位置最近的那处`];
  }
  more.unshift(
    ["包含就算", toggle("text_target.match", t.match === "contains", "这一行里包含这段字就算对上"),
      "名字太长显示不全（「张三丰的小…」）时勾上；不勾就要整段字一样（不管空格、全角半角、大小写）"],
    ["在哪找", t.region
      ? `<span class="muted">只在框出的那块里找</span><button type="button" class="link" data-ui="input" data-clear-region>改成整个窗口</button>`
      : `<button type="button" class="btn sm" data-ui="input" data-text-region>${icon("scan")}框一块区域</button>`,
      "只认这一块：更快，也不会被窗口里别处同样的字带偏"]);
  return field("目标", `${chip}<button type="button" class="btn sm" data-ui="input" data-pick-text>${icon("pointer")}换一段字</button>`,
      "要找的字可以写 {好友} 这样的变量，每次执行找不同的人；「换一段字」是在左边画面上点一段")
    + field("", `<span class="loc-status ${status[0]}">${escapeHtml(status[1])}</span>`)
    + field("最多等", `${num("text_target.timeout", t.timeout ?? 5, 1)}<span class="muted">秒，找不到就中止</span>`);
}
