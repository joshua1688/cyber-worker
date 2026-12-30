// 视频页的空间：每栏占多少（规则放在鼠标悬停的提示里），磁盘快满时露出磁盘那一段、提醒挑几个删，下载放不下时拦一下。
// 在 videos.js 之前加载：这里只定义函数，用到的 R、size、api 等都在调用时才取。

const DISK_LATER = "cw.diskLater";  // 点过「先不管」：磁盘回到不紧张之前不再在顶上提示

const bytesOf = (list) => list.reduce((n, it) => n + (it.bytes || 0), 0);

// 几个、多大：各一个浅底小块；tip = 鼠标悬停时写的规则
function metaChips(parts, tip) {
  return `<span class="vid-chips"${tip ? ` data-tip="${tip}"` : ""}>${parts.map((x) => `<span>${x}</span>`).join("")}</span>`;
}

// 标签那一行右边：这一栏几个、占多少（录像写上限）
function tabMeta(tab, shelf) {
  let own;
  if (tab === "rec") {
    const used = bytesOf(R.items), max = R.maxBytes || 0;
    own = metaChips([`${R.items.length} 个`, size(used) + (max ? ` / ${fileSize(max)}` : "")], "满了自动删最旧的");
  } else {
    const list = tab === "dl" ? R.videos : R.edits;
    own = metaChips([`${tab === "dl" ? shelf.length : list.length} 个`, size(bytesOf(list))], "不会自动删");
  }
  return metaLine(own, { dl: R.videos, rec: R.items, cut: R.edits }[tab].length > 0);
}
// 几个、多大，后面接「管理」（some：有东西可管）；磁盘紧张时中间写「磁盘剩 N」，字变黄 / 变红。标签那一行和点开的剧共用
function metaLine(own, some) {
  const d = R.disk, manage = some ? `<span class="vid-bar-sep"></span>${Manage.button()}` : "";
  if (!d || d.level === "ok" || !d.total) return own + manage;
  const tone = d.level === "full" ? "bad" : "warn";
  return `${own}<span class="vid-sep"></span><span class="vid-disk ${tone}"><em>磁盘剩 ${size(d.free)}</em></span>${manage}`;
}

// 磁盘快没了：标签下面一条提示（点过「先不管」就收起，直到磁盘不紧张了再重新算）
function diskBanner() {
  const d = R.disk;
  if (!d || d.level !== "full") {
    try { localStorage.removeItem(DISK_LATER); } catch { /* 没存成也只是多提醒一次 */ }
    return "";
  }
  try { if (localStorage.getItem(DISK_LATER)) return ""; } catch { /* 读不到就照常提示 */ }
  return `<div class="vid-banner"><span>电脑磁盘只剩 ${size(d.free)} 了</span><span class="grow"></span>
    <button type="button" class="btn" data-command="video.clean">挑几个删</button><button type="button" class="btn ghost" data-ui="close" data-act="disk-later">先不管</button></div>`;
}

// 页面上的点击：处理了回 true
function spaceClick(act) {
  if (act === "disk-later") {
    try { localStorage.setItem(DISK_LATER, "1"); } catch { /* 记不住：下次刷新还会提示 */ }
    render();
    return true;
  }
  return false;
}

async function loadDisk() {
  R.disk = await api("GET", "/api/videos/storage").catch(() => null);
}

// 挑几个删：下载的和剪好的放一起，最占地方、最久没看的排前面；默认都不勾，勾上的才挪进废纸篓
function pickOrder() {
  const now = Date.now();
  const lastSeen = (it) => watchOf(it)?.at || Date.parse(it.at) || now;
  const score = (it) => (it.bytes || 0) * (1 + Math.max(0, now - lastSeen(it)) / 86400000);
  return [...R.videos, ...R.edits].sort((a, b) => score(b) - score(a));
}

function pickLine(it) {
  const w = watchOf(it);
  const seen = w ? (w.done ? "看完了" : `看到 ${clock(w.t)}`) : "没看过";
  const day = (it.at || "").slice(0, 10);
  return `${day ? `${dayLabel(day)}${it.cut ? "剪好" : "下载"} · ` : ""}${seen}`;
}

function pickToDelete() {
  const list = pickOrder();
  if (!list.length) return toast("没有下载的或剪好的视频可以删", "info");
  const on = new Set();
  const dlg = document.createElement("dialog");
  dlg.className = "vid-dialog vid-clean";
  const d = R.disk;
  dlg.innerHTML = `<div class="vc-head"><h3>挑几个删掉，腾点地方</h3>
      <p>${d?.level === "full" ? `电脑磁盘只剩 ${size(d.free)} 了。` : ""}最占地方、最久没看的排在前面；勾上的才删，删的放进废纸篓，还能找回来。</p></div>
    <div class="vc-list">${list.map((it, i) => `<button type="button" class="vc-row" data-ui="pick" data-i="${i}" aria-pressed="false">
      <span class="vc-ck">${icon("check")}</span>
      <span class="vc-th">${it.thumb ? `<img src="${thumbUrl(it)}" alt="" loading="lazy">` : ""}</span>
      <span class="vc-t"><b title="${escapeHtml(it.title)}">${escapeHtml(it.title)}</b><small>${pickLine(it)}${it.shots ? '<span class="vc-tag">分析过</span>' : ""}</small></span>
      <span class="vc-sz">${size(it.bytes)}</span></button>`).join("")}</div>
    <div class="vc-foot"><span class="muted vc-sum"></span><span class="grow"></span>
      <button type="button" class="btn" data-ui="close" data-act="keep">都留着</button><button type="button" class="btn primary" data-command="video.trash" disabled>移到废纸篓</button></div>`;
  const sum = () => {
    const picked = [...on].map((i) => list[i]);
    dlg.querySelector(".vc-sum").textContent = picked.length ? `勾了 ${picked.length} 个 · ${size(bytesOf(picked))}` : "";
    const go = dlg.querySelector("[data-command='video.trash']");
    go.disabled = !picked.length;
    go.dataset.args = JSON.stringify({ ids: picked.map((it) => `${it.cut ? "cut" : "dl"}:${it.id}`) });
  };
  dlg.addEventListener("click", (e) => {
    if (backdropClick(e, dlg)) return dlg.close();
    const row = e.target.closest(".vc-row");
    if (row) {
      const i = Number(row.dataset.i);
      if (on.has(i)) on.delete(i); else on.add(i);
      row.classList.toggle("on", on.has(i));
      row.setAttribute("aria-pressed", String(on.has(i)));
      return sum();
    }
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (act === "keep") return dlg.close();
  });
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  hydrateIcons(dlg);
  dlg.showModal();
}

// 下载放不下：拦一下（每一项只说一次），能直接去挑几个删
function noSpace(q) {
  const dlg = document.createElement("dialog");
  dlg.className = "vid-dialog vid-nospace";
  dlg.innerHTML = `<h3>放不下这个视频</h3>
    <p>这个视频大约 ${size(q.nospace)}，电脑磁盘只剩 ${size(q.free)} 了。删掉几个视频再下，已经下的那部分会接着下。</p>
    <div class="vc-foot"><span class="grow"></span><button type="button" class="btn ghost" data-ui="close" data-act="no">算了</button>
      <button type="button" class="btn primary" data-command="video.clean" data-act="pick">挑几个删</button></div>`;
  dlg.addEventListener("click", (e) => {
    if (backdropClick(e, dlg)) return dlg.close();
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (act) dlg.close();  // 「挑几个删」是命令（video.clean），关掉这个再打开挑的窗口
  });
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
}
