// 视频页的批量管理：点「管理」进来，点卡片是勾选，底下一条写选了几个、多大，一次删掉。
// 三栏都能用；一部剧勾一下是整部，点进剧里可以只勾几集。换栏、进出一部剧就退出，不会勾着看不见的东西。
// 在 videos.js 之前加载：这里只定义函数，用到的 R、size、render 等都在调用时才取。

const Manage = (() => {
  const picked = new Set();  // 「栏:编号」，和 video.trash 要的写法一样
  let on = false, place = "";
  const keyOf = (it) => `${kindOf(it)}:${it.id}`;
  const cards = () => $$("#vid-main .vid-card[data-keys]");
  const keysOf = (el) => JSON.parse(el.dataset.keys);
  const all = () => [...R.videos, ...R.items, ...R.edits];

  // 卡片按钮上的属性：平时是 normal（播放、打开这部剧），管理时点它是勾选
  const attrs = (items, normal) => `data-keys="${escapeHtml(JSON.stringify(items.map(keyOf)))}" ${on ? 'data-ui="pick" aria-pressed="false"' : normal}`;
  const mark = () => (on ? `<span class="vid-ck">${icon("check")}</span>` : "");  // 平时点卡片就是播放，不露圆圈
  const button = () => `<button type="button" class="vid-manage" data-ui="toggle" data-act="manage">${on ? "完成" : "管理"}</button>`;

  // 每次重画之前：换了地方就退出；已经不在的（删了、挪走了）不再算勾上
  function before(where) {
    if (where !== place) { on = false; picked.clear(); }
    place = where;
    const alive = new Set(all().map(keyOf));
    picked.forEach((k) => alive.has(k) || picked.delete(k));
  }

  // 重画之后、勾了一下之后：卡片和底下那条跟着变，不重画整页
  function paint() {
    $("#vid-main").classList.toggle("managing", on);
    let bar = $(".vid-bulk");
    if (!on) return void bar?.remove();
    for (const el of cards()) {
      const keys = keysOf(el), n = keys.filter((k) => picked.has(k)).length;
      el.classList.toggle("sel", n === keys.length);
      el.setAttribute("aria-pressed", String(n === keys.length));
    }
    if (!bar) {
      bar = document.createElement("div");
      bar.className = "vid-bulk";
      bar.setAttribute("role", "toolbar");
      bar.setAttribute("aria-label", "批量管理");
      bar.innerHTML = `<span class="vb-sum" aria-live="polite"></span><span class="vid-bar-sep"></span>
        <button type="button" class="vb-all" data-ui="pick" data-act="pick-all"></button>
        <button type="button" class="btn danger vb-del" data-command="video.trash">${icon("trash")}删除</button>`;
      document.body.append(bar);
    }
    const items = all().filter((it) => picked.has(keyOf(it)));
    bar.querySelector(".vb-sum").innerHTML = items.length ? `<b>选了 ${items.length} 个</b><small>${size(bytesOf(items))}</small>` : "点一下就勾上";
    bar.querySelector(".vb-all").textContent = everything() ? "全不选" : "全选";
    const go = bar.querySelector(".vb-del");
    go.disabled = !items.length;
    go.dataset.args = JSON.stringify({ ids: [...picked] });
  }

  const everything = () => { const list = cards(); return list.length > 0 && list.every((el) => keysOf(el).every((k) => picked.has(k))); };
  function flip(el) {
    const keys = keysOf(el), had = keys.every((k) => picked.has(k));
    keys.forEach((k) => (had ? picked.delete(k) : picked.add(k)));
  }
  function set(value) { on = value; picked.clear(); render(); }

  // 比页面自己的点击先接到：管理时点卡片是勾选，不播放
  document.addEventListener("click", (e) => {
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (act === "manage") return set(!on);
    if (act === "pick-all") {
      const had = everything();
      cards().forEach((el) => keysOf(el).forEach((k) => (had ? picked.delete(k) : picked.add(k))));
      return paint();
    }
    const el = e.target.closest("#vid-main .vid-card[data-keys]");
    if (!el || !on) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    flip(el);
    paint();
  }, true);

  return { attrs, mark, button, before, paint, end: () => on && set(false), get on() { return on; } };
})();
