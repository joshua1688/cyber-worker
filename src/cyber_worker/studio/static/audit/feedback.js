// 反馈问题的预览：抹掉的地方是色块（点一下恢复，密钥、证件号、银行卡号不能恢复），选中字能再抹。
// 看过以后打开填好的 GitHub 页面，由用户自己点提交；网址带不了图片：打好码先复制，再由程序贴到那个页面里（贴不了就请用户自己粘贴）。
"use strict";

const Feedback = (() => {
  // 单色的品牌图标（brands/），跟着按钮文字的颜色
  const BRANDS = { GitHub: "github", QQ: "qq", 微信: "wechat" };
  const logo = (name) => `<span class="fb-logo ${BRANDS[name]}" aria-hidden="true"></span>`;
  const mask = (p) => p.locked
    ? `<span class="fb-mask locked" title="这一处不能恢复">${icon("lock")}${escapeHtml(p.mask)}</span>`
    : `<button type="button" class="fb-mask" data-ui="toggle" data-raw="${escapeHtml(p.text)}" data-kind="${escapeHtml(p.mask)}" title="点一下恢复">${escapeHtml(p.mask)}</button>`;
  const html = (pieces) => pieces.map((p) => (p.mask ? mask(p) : `<span>${escapeHtml(p.text)}</span>`)).join("");
  // 发出去的字：色块写成 [叫什么]
  const textOf = (el) => [...el.childNodes].map((n) => (n.classList?.contains("fb-mask") ? `[${n.dataset.kind || n.textContent.trim()}]` : n.textContent)).join("").trim();

  function open(id, note = "", shot = null) {
    const dlg = document.createElement("dialog");
    dlg.className = "fb-dialog";
    dlg.innerHTML = `<div class="dialog-head"><h3>反馈问题</h3><p class="fb-count">正在抹掉隐私信息…</p></div>
      <div class="dialog-body fb-body"><div class="fb-paper busy"></div></div>
      <div class="dialog-foot"><span class="fb-hint"></span><span class="grow"></span>
        <button type="button" class="btn" data-ui="close" data-close>取消</button>
        <button type="button" class="btn" data-ui="open" data-group hidden disabled></button>
        <button type="button" class="btn primary" data-command="task.report_send" disabled>${logo("GitHub")}去 GitHub 提交</button></div>`;
    document.body.append(dlg);
    dlg.addEventListener("close", () => dlg.remove());
    let masking = null, turn = 0, checked = true, picture = null, group = null, canvas = null;
    api("GET", "/api/tasks/group").then((g) => {
      group = g;
      const btn = dlg.querySelector("[data-group]");
      btn.innerHTML = `${logo(g.app)}发到交流群`;
      btn.hidden = !g.svg;
    }, () => {});  // 查不到就只有 GitHub

    const count = () => {
      const n = dlg.querySelectorAll(".fb-mask").length;
      dlg.querySelector(".fb-count").innerHTML = `${icon("shield")}<b>${n ? `已自动抹掉 ${n} 处隐私信息` : "没发现隐私信息"}</b>`
        + `<span>${checked ? "发之前再看一眼，发出去谁都能看到" : "这次没法细查，你的原话先整段抹掉了，点色块能恢复"}</span>`;
      dlg.querySelector(".fb-hint").textContent = dlg.querySelector("button.fb-mask") ? "点色块恢复，选中文字可以再抹掉" : "选中文字可以抹掉";
    };
    const draw = (r) => {
      checked = r.checked;
      dlg.querySelector(".fb-body").innerHTML = `<div class="fb-paper"><h4 data-part="title">${html(r.title)}</h4>
          ${r.fields.map((f) => `<div class="fb-row"><span>${f.label}</span><div data-part="${f.id}">${html(f.pieces)}</div></div>`).join("")}</div>
        <textarea class="fb-note" data-ui="input" rows="1" maxlength="300" placeholder="想补充什么，写在这里（可以不写）">${escapeHtml(note)}</textarea>
        ${shot ? `<div class="fb-shot"><label class="switch"><input type="checkbox" data-ui="toggle" checked><span></span></label>带上截图<small></small>
            <span class="grow"></span><button type="button" class="link" data-ui="toggle" data-unmask hidden>撤销</button></div>
          <div class="fb-picture" hidden></div>` : ""}`;
      dlg.querySelectorAll(".dialog-foot [disabled]").forEach((b) => (b.disabled = false));
      count();
      if (shot) masking = picking(true);  // 默认带上：看报告的时候就在打码
    };
    const parts = () => {
      const fields = {};
      let title = "";
      dlg.querySelectorAll("[data-part]").forEach((el) => {
        if (el.dataset.part === "title") title = textOf(el); else fields[el.dataset.part] = textOf(el);
      });
      fields.note = dlg.querySelector(".fb-note").value.trim();
      return { title, fields };
    };
    const picking = async (on) => {
      const box = dlg.querySelector(".fb-picture"), tip = dlg.querySelector(".fb-shot small");
      box.hidden = !on;
      picture = canvas = null;
      const mine = ++turn;
      const undo = dlg.querySelector("[data-unmask]");
      undo.hidden = true;
      tip.textContent = on ? "正在抹掉手机号、证件号这些隐私…" : "手机号、证件号、住址这些会打码";
      if (!on) return;
      try {
        const r = await fetch(shot);
        if (!r.ok) throw new Error((await r.json()).detail);
        const blob = await r.blob();
        if (box.hidden || mine !== turn) return;  // 等的时候又关掉、重开了
        canvas = await RedactCanvas.mount(box, blob, (b, n) => { picture = b; undo.hidden = !n; });
        picture = blob;
        tip.textContent = r.headers.get("X-Masked") === "all" ? "这次没法细查，整张打了码" : "要紧的隐私已打码，还想盖住哪里就拖一下";
      } catch (e) {
        if (mine !== turn) return;
        box.hidden = true;
        dlg.querySelector(".fb-shot input").checked = false;
        tip.textContent = e.message || "截图打不了码，这次先不带";
      }
    };
    // 发到群里的几行话
    const copy = async () => navigator.clipboard.writeText((await Commands.call("task.report_text", { fields: parts().fields })).data.text);
    // 选中的字再抹掉：只在一段没抹过的字里面选才算
    const maskPicked = () => {
      const sel = getSelection(), word = sel.toString();
      const at = sel.anchorNode?.parentElement;
      if (!word.trim() || sel.anchorNode !== sel.focusNode || at?.tagName !== "SPAN" || !at.parentElement?.dataset.part) return;
      const from = Math.min(sel.anchorOffset, sel.focusOffset), all = at.textContent;
      at.outerHTML = html([{ text: all.slice(0, from) }, { mask: "已抹掉", text: word }, { text: all.slice(from + word.length) }]
        .filter((p) => p.mask || p.text));
      sel.removeAllRanges();
      count();
    };

    dlg.addEventListener("mouseup", () => setTimeout(maskPicked));
    dlg.addEventListener("change", (e) => { if (e.target.closest(".fb-shot")) masking = picking(e.target.checked); });
    dlg.addEventListener("click", (e) => {
      if (e.target === dlg || e.target.closest("[data-close]")) return dlg.close();
      const m = e.target.closest("button.fb-mask");
      if (m) {
        const span = document.createElement("span");
        span.textContent = m.dataset.raw;
        m.replaceWith(span);
        return count();
      }
      if (e.target.closest("[data-unmask]")) return canvas?.undo();
      if (e.target.closest("[data-group]")) joinGroup(group, copy);
    });
    Object.assign(dlg, { send: async () => {
      await masking;  // 码还没打完就点了提交：等它，不能悄悄少了截图
      if (picture) {
        try { await navigator.clipboard.write([new ClipboardItem({ "image/png": picture })]); } catch {
          throw new Error("截图没复制上：先关掉「带上截图」再提交，或者自己截一张贴上去");
        }
      }
      const got = await Commands.call("task.report_send", { ...parts(), picture: !!picture });
      dlg.close();
      if (got.data?.mark !== undefined) attempt(async () => toast(await Commands.server("task.report_paste", got.data), "info"));
      return got.say;
    } });
    dlg.showModal();
    attempt(async () => {
      try { draw(await api("GET", `/api/tasks/report?id=${encodeURIComponent(id)}`)); } catch (e) { dlg.close(); throw e; }
    });
    return dlg;
  }
  // 交流群：和「连手机」同一个扫码弹窗（css/phone-link.css）。扫码、群号、直接打开 QQ 三种进群方式
  function joinGroup(g, copy) {
    const box = document.createElement("dialog");
    box.className = "phl grp";
    box.innerHTML = `<div class="phl-h"><b>交流群</b><button class="icon-btn" type="button" data-ui="close" data-close title="关闭" aria-label="关闭">${icon("x")}</button></div>
      <div class="phl-b"><div class="phl-qr">${g.svg}<img src="/static/app-icon.png" alt=""></div>
        <h4>${g.app === "QQ" ? "手机 QQ " : "手机微信"}扫码进群</h4>
        ${g.number ? `<div class="grp-no">群号 <b>${g.number}</b><button class="icon-btn" type="button" data-ui="copy" data-copy-no title="复制群号" aria-label="复制群号">${icon("copy")}</button></div>` : ""}
        ${g.join ? `<a class="btn" href="${escapeHtml(g.join)}" target="_blank" rel="noopener">${logo("QQ")}打开 QQ 加群</a>` : ""}</div>
      <div class="phl-list grp-foot"><small>进群后把反馈内容发出来</small><button class="btn sm" type="button" data-ui="copy" data-copy-report>${icon("copy")}复制反馈内容</button></div>`;
    document.body.append(box);
    box.addEventListener("click", (e) => {
      if (e.target === box || e.target.closest("[data-close]")) return box.close();
      if (e.target.closest("[data-copy-no]")) attempt(async () => { await navigator.clipboard.writeText(g.number); toast("群号复制好了", "info"); });
      if (e.target.closest("[data-copy-report]")) attempt(async () => { await copy(); toast("反馈内容复制好了", "info"); });
    });
    box.addEventListener("close", () => box.remove());
    box.showModal();
  }
  return { open };
})();

Commands.on("task.report_send", async () => {
  const dlg = document.querySelector(".fb-dialog");
  if (!dlg) throw new Error("先打开反馈的预览");
  toast(await dlg.send(), "info");
  return "";
});
