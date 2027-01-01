// 审计页的任务：列表上的一行、右边的详情（原因、每一步、当时的画面或回答）、三个按钮。
// 工作流跑一次也是一件，多出来的几句话（怎么修、拿不准的步骤）在 audit/workflow-run.js。
"use strict";

const Tasks = {
  items: [],     // 这一天的任务，新的在前
  current: "",   // 右边正在看的那件的编号
  detail: null,
  step: 0,
  open: false,   // 步骤展开着没有：没做成的一打开就展开，别的收成一行
  shown: "",     // 上一次打开的那件的编号
  answerAt: -1,  // 回答在第几行；没有回答、没做成（上面已经写了原因）是 -1
};
const ANSWERED = "回答了你";
const TASK_WORD = { done: "办成了", failed: "失败", unmet: "没办成", stopped: "停止" };
const TASK_TONE = { done: "ok", failed: "bad", unmet: "warn", stopped: "stop" };
const ADVICE = "点「再试一次」重做一遍；还是不行，点「让助手看看原因」。";

const taskNeedsLook = (t) => t.status === "failed" || t.status === "unmet";
function took(sec) {
  const s = Math.round(sec || 0);
  return s < 60 ? `${s} 秒` : s % 60 ? `${Math.floor(s / 60)} 分 ${s % 60} 秒` : `${s / 60} 分钟`;
}
const reasonOf = (t) => (t.workflow ? WorkflowRun.why(t) : t.reason) || "没说原因";
function taskSummary(t) {
  return (t.status === "unmet" ? "做完了但没办成" : reasonOf(t)).split("\n")[0];
}

function taskRow(row, i, on) {
  const t = row.tasks[0], look = taskNeedsLook(t);  // 没做成的多一行写原因，别的一行
  return `<li><button type="button" data-ui="nav" class="run-row ${look ? "" : "brief"} ${on ? "on" : ""}" data-row="${i}">
    <span class="dot ${TASK_TONE[t.status]}" role="img" aria-label="${TASK_WORD[t.status]}" title="${TASK_WORD[t.status]}"></span>
    <span class="run-main">
      <span class="run-line"><b class="task-name">${escapeHtml(t.title)}</b>
        ${row.tasks.length > 1 ? `<span class="times" title="这一天同样的错 ${row.tasks.length} 次">×${row.tasks.length}</span>` : ""}
        <span class="grow"></span><span class="time">${t.at.slice(11, 16)}</span></span>
      ${look ? `<span class="run-sum">${escapeHtml(taskSummary(t))}</span>` : ""}
    </span></button></li>`;
}

// 这件事里跑过的工作流：它自己的每一步插在用它的那一步下面（sub），画面从那次运行里取（from）
function withInner(d) {
  const steps = [];
  const put = (after) => (d.inner || []).filter((r) => r.after === after).forEach((r) => {
    if (!r.listed) steps.push({ did: `用工作流「${r.title}」`, ok: r.status === "done", sec: r.sec });
    steps.push(...r.steps.map((s, i) => ({ ...s, sub: true, workflow: r.workflow, from: { id: r.id, step: i } })));
  });
  let stop = d.stop;
  put(-1);
  d.steps.forEach((s, i) => {
    if (i === d.stop) stop = steps.length;
    steps.push({ ...s, from: { id: d.id, step: i } });
    put(i);
  });
  return { ...d, steps, stop };
}
const shotUrl = (s) => `/api/tasks/${s.from.id}/shot?step=${s.from.step}`;

async function openTask(id) {
  Tasks.current = id;
  Tasks.detail = null;
  const before = Tasks.shown;
  const got = withInner(await api("GET", `/api/tasks/${encodeURIComponent(id)}`));
  if (Tasks.current !== id) return;  // 等的时候点了别的
  Tasks.detail = got;
  Tasks.shown = id;
  if (before !== id) Tasks.open = taskNeedsLook(got);  // 刷新时还是这一件：展开着的不收起来
  const last = got.steps.length - 1;
  Tasks.answerAt = !got.answer || taskNeedsLook(got) ? -1 : got.steps[last]?.did === ANSWERED ? last : last + 1;
  Tasks.step = got.status === "done" && Tasks.answerAt >= 0 ? Tasks.answerAt : Math.max(0, got.stop);
  renderTask();
}

function renderTask() {
  const v = $("#viewer"), d = Tasks.detail;
  if (!d) {
    v.innerHTML = Tasks.current ? `<div class="empty"><p>正在打开…</p></div>` : `<div class="empty"><div class="empty-ico">${icon("image", "lg")}</div>
      <h3>没有选中的任务</h3><p>左边选一件，看它的每一步。</p></div>`;
    return;
  }
  const look = taskNeedsLook(d), fix = d.workflow && look ? WorkflowRun.fix(d) : null;
  const twins = Tasks.items.filter((t) => t.cause && t.cause === d.cause && t.id !== d.id);
  // 最后一步不是「回答了你」（做完卡片就结束、中途停下）：补一行放回答
  const rows = Tasks.answerAt < d.steps.length ? d.steps : [...d.steps, { did: d.status === "stopped" ? "停下了" : ANSWERED, ok: true }];
  const toneOf = (s, i) => (i === Tasks.answerAt ? TASK_TONE[d.status] : s.ok ? (s.unsure ? "warn" : "ok")
    : look && i === d.stop ? "bad" : d.workflow || s.sub ? "stop" : "warn");
  const only = rows.length === 1 && Tasks.answerAt === 0;  // 只有回答这一步：不用列步骤
  const did = rows.filter((s) => !s.sub).length - (Tasks.answerAt >= 0 ? 1 : 0);
  v.innerHTML = `<div class="scroller task-body">
      <div class="task-head"><h2 class="task-title">${escapeHtml(d.title)}</h2>
        <span class="pill ${TASK_TONE[d.status]}">${TASK_WORD[d.status]}</span>
        <span class="grow"></span><span class="task-when">${d.at.slice(11, 16)}${d.sec ? ` · ${took(d.sec)}` : ""}</span></div>
      ${d.text === d.title ? "" : `<div class="task-ask"><p>${escapeHtml(d.text)}</p>
        <button type="button" data-ui="view" class="link" data-ask aria-expanded="false" hidden>展开</button></div>`}
      ${twins.length ? `<p class="twins">同样的错还有 ${twins.slice(0, 6).map((t) =>
          `<button type="button" data-ui="nav" class="link" data-task="${t.id}">${t.at.slice(11, 16)}</button>`).join(" ")}</p>` : ""}
      ${look ? `<div class="task-why ${d.status === "unmet" ? "warn" : ""}"><b>没做成的原因</b><p>${escapeHtml(reasonOf(d))}</p>
          <small>${escapeHtml(fix ? fix.text : d.hint || ADVICE)}</small></div>` : ""}
      <div class="task-run" ${rows.length ? "" : "hidden"}>
        <div class="task-chain" ${only ? "hidden" : ""}>
          <div class="chain-bar">
            <button type="button" data-ui="toggle" class="chain-toggle" data-chain>${icon("chevron")}<span>做了 ${did} 步</span><span class="chain-now"></span></button>
            <span class="chain-nav" ${rows.length > 1 ? "" : "hidden"}>
              <button type="button" data-ui="nav" class="icon-btn" data-go="-1" aria-label="上一步" title="上一步">${icon("chevron")}</button>
              <span class="chain-at"></span>
              <button type="button" data-ui="nav" class="icon-btn" data-go="1" aria-label="下一步" title="下一步">${icon("chevron")}</button></span></div>
        <ol class="task-steps" aria-label="每一步">${rows.map((s, i) => `
          <li${s.sub ? ` class="sub"` : ""}><button type="button" data-ui="nav" class="${i === Tasks.step ? "on" : ""}" data-step="${i}">
            <span class="dot ${toneOf(s, i)}"></span><span>${escapeHtml(s.did)}</span>
            <small>${s.sec ? `${s.sec} 秒` : ""}</small></button></li>`).join("")}</ol></div>
        <div class="task-shot"></div>
      </div>
    </div>
    ${look ? `<div class="review-actions">
      ${fix?.edit ? `<a class="btn primary" href="${escapeHtml(fix.edit)}">${icon("edit")}去修改</a>`
        : d.workflow && !d.workflow.id ? "" : `<button type="button" class="btn primary" data-command="task.retry">${icon("replay")}再试一次</button>`}
      <button type="button" class="btn" data-command="task.explain">${icon("spark")}让助手看看原因</button>
      <button type="button" class="btn" data-ui="open" data-feedback="${d.id}">${icon("bug")}反馈问题</button>
      <span class="safe-tip">${icon("shield")}会自动抹掉隐私信息</span></div>` : ""}`;
  foldAsk();
  drawChain();
  drawShot();
}

// 步骤那一行：收着时写正在看哪一步，展开时步骤列在下面
function drawChain() {
  const box = $("#viewer .task-chain"), steps = $$("#viewer .task-steps button"), n = Tasks.step;
  if (!box) return;
  box.classList.toggle("open", Tasks.open);
  box.querySelector("[data-chain]").setAttribute("aria-expanded", String(Tasks.open));
  box.querySelector(".chain-now").textContent = Tasks.open ? "" : steps[n]?.children[1].textContent || "";
  box.querySelector(".chain-at").textContent = `${n + 1} / ${steps.length}`;
  box.querySelector('[data-go="-1"]').disabled = n <= 0;
  box.querySelector('[data-go="1"]').disabled = n >= steps.length - 1;
  steps.forEach((b, i) => b.classList.toggle("on", i === n));
  steps[n]?.scrollIntoView({ block: "nearest" });
}

// 原话先收成一行，一行放得下就没有「展开」
function foldAsk() {
  const box = $("#viewer .task-ask"), p = box?.querySelector("p");
  if (!box || box.classList.contains("open")) return;
  box.querySelector("[data-ask]").hidden = p.scrollWidth <= p.clientWidth;
}
function toggleAsk(btn) {
  const open = btn.closest(".task-ask").classList.toggle("open");
  btn.textContent = open ? "收起" : "展开";
  btn.setAttribute("aria-expanded", String(open));
}

const SECTION = /^[一二三四五六七八九十]+、[^\n]{1,24}$/;  // 单独一行的「一、普高」：当小标题
const answerBlocks = (blocks) => blocks.map((b) => (b.type === "text" && SECTION.test(b.text) ? { ...b, type: "heading" } : b));

function drawShot() {
  const box = $("#viewer .task-shot"), d = Tasks.detail, s = d?.steps[Tasks.step];
  if (!box) return;
  box.scrollTop = 0;
  if (Tasks.step === Tasks.answerAt) {
    attempt(async () => {
      const [{ parse }, { blocksHtml }] = await Promise.all([import("/static/assistant/markdown.js"), import("/static/assistant/blocks.js")]);
      if (box.isConnected && Tasks.step === Tasks.answerAt) box.innerHTML = `<div class="task-said">${blocksHtml({ blocks: answerBlocks(parse(d.answer)) })}</div>`;
    });
    return;
  }
  const doubt = s?.unsure ? `<p class="task-doubt">${icon("info")}<span>${escapeHtml(WorkflowRun.doubt(s))}${(s.workflow || d.workflow).id
    ? ` <a class="link" href="${escapeHtml(WorkflowRun.editUrl(s.sub ? s : d, s.step))}">去修改</a>` : ""}</span></p>` : "";
  if (!s?.pic) {
    box.innerHTML = `${doubt}<p class="no-shot">${icon("image")}这一步没有画面</p>`;
    return;
  }
  box.innerHTML = `${doubt}<button type="button" data-ui="view" data-shot aria-label="看大图"><img alt="这一步的画面" src="${shotUrl(s)}"></button>`;
  box.querySelector("img").addEventListener("error", () => {
    box.innerHTML = `<p class="no-shot">${icon("image")}画面打不开，录像可能已经删了</p>`;
  });
}

function pickStep(i) {
  if (!Tasks.detail?.steps[i] && i !== Tasks.answerAt) return;
  Tasks.step = i;
  drawChain();
  drawShot();
}

$("#viewer").addEventListener("click", (e) => {
  if (!Tasks.current) return;
  const twin = e.target.closest("[data-task]"), step = e.target.closest("[data-step]");
  if (twin) return attempt(() => openTask(twin.dataset.task));
  if (step) return pickStep(+step.dataset.step);
  const go = e.target.closest("[data-go]");
  if (go) return pickStep(Tasks.step + +go.dataset.go);
  if (e.target.closest("[data-chain]")) {
    Tasks.open = !Tasks.open;
    return drawChain();
  }
  const ask = e.target.closest("[data-ask]");
  if (ask) return toggleAsk(ask);
  if (e.target.closest("[data-shot]")) {
    attempt(async () => {
      const { viewImages } = await import("/static/assistant/viewer.js");
      const d = Tasks.detail, shots = d.steps.map((s, i) => ({ s, i })).filter((x) => x.s.pic);
      viewImages({ title: d.title, pics: shots.map((x) => ({ url: shotUrl(x.s), caption: x.s.did })) },
        "one", shots.findIndex((x) => x.i === Tasks.step));
    });
  }
});

function shownTask() {
  if (!Tasks.detail) throw new Error("审计页上没选中哪件任务");
  return Tasks.detail;
}
Commands.on("task.retry", () => { window.Assistant.say(shownTask().text); return "又交给助手做了"; });
Commands.on("task.explain", () => {
  const d = shownTask();
  window.Assistant.say(`「${d.text}」这件事没做成，当时说的原因是：${reasonOf(d)}。停在这一步：${d.steps[d.stop]?.did || "还没开始"}。`
    + "先别重做，告诉我可能是什么原因、怎么解决");
  return "";
});
