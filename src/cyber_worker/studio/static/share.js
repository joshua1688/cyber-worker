// 分享窗口：视频页、人格页共用（设计图 https://claude.ai/artifact/1FbUsau8PdMGiPF2Z36djh 方案 A）。
// 选平台 → 助手按那个平台的写法写好文案，能改、能换一版 → 「去小红书发布」：助手打开它的上传页填好，聊天里等你点发布。
// ShareDialog.open({ kind: "video" / "image", pic 或 pics（几张图）, source: 编号或（现取编号的函数）, about, note: 发布按钮上面提醒一句, alt: 底下两个小按钮 })
"use strict";

const ShareDialog = (() => {
  const LAST = "cw.share.last";
  const PAST = 40;  // 换一版时记着写过的几版
  let places = null;  // 平台清单（后台给）
  const load = () => places ||= api("GET", "/api/share/platforms").catch((e) => { places = null; throw e; });
  const last = () => { try { return localStorage.getItem(LAST) || ""; } catch { return ""; } };
  const tagsOf = (s) => s.split(/[\s#＃,，]+/).map((t) => t.trim()).filter(Boolean);

  async function open(o) {
    let list;
    try { list = (await load())[o.kind]; } catch (e) { return toast(e.message, true); }
    const seen = {};  // 平台 → 谁可以看（没选过就是第一个：公开）
    const drafts = {};  // 平台 → {text, title, tags, state: writing / ready / failed, why, past: 写过的几版}
    let now = list.find((p) => p.name === last()) || list[0], sending = false;
    const pics = o.pics || (o.pic ? [o.pic] : []), many = pics.length > 1;
    const dlg = document.createElement("dialog");
    dlg.className = `vid-dialog share-dialog ${o.kind}`;
    dlg.innerHTML = `<div class="vid-head"><b>分享</b><span class="grow"></span>
        <button type="button" class="icon-btn" data-ui="close" data-act="close" title="关闭 (Esc)">${icon("x")}</button></div>
      <div class="share-body"><div class="share-pic${many ? " many" : ""}">${pics.map((src, i) => `<figure><img src="${escapeHtml(src)}" alt="" onload="this.classList.toggle('long', this.naturalHeight > this.naturalWidth * 3)">${many
          ? `<button type="button" data-ui="view" data-page="${i}" title="看${i + 1 < pics.length ? "下一张" : "第一张"}">${i + 1}/${pics.length}${icon("chevron")}</button>` : ""}</figure>`).join("")}</div>
        <div class="share-side"><div class="share-places" role="radiogroup" aria-label="发到哪个平台">${list.map((p) =>
          `<button type="button" role="radio" data-ui="pick" data-place="${escapeHtml(p.name)}"><img src="/api/brand-icon/${encodeURIComponent(p.icon)}" alt="">${escapeHtml(p.short)}</button>`).join("")}</div>
          <div class="share-copy"></div>
          <div class="share-who"></div>
          ${o.note ? `<p class="share-note">${icon("info")}<span>${escapeHtml(o.note)}</span></p>` : ""}
          <button type="button" class="btn primary share-go" data-command="share.publish"></button>
          <div class="share-alt">${o.alt || ""}</div></div></div>`;
    hydrateIcons(dlg);
    const box = dlg.querySelector(".share-copy"), go = dlg.querySelector(".share-go"), who = dlg.querySelector(".share-who");
    const source = async () => (typeof o.source === "function" ? (o.source = await o.source()) : o.source);

    // 谁可以看：这个平台能选才有这一行
    const drawWho = (open = false) => {
      const all = now.audiences || [], on = seen[now.name] || all[0];
      who.hidden = !all.length;
      who.innerHTML = all.length ? `${icon("eye")}<span id="share-who-name">谁可以看</span>
        <button type="button" class="share-who-now" data-ui="toggle" data-act="who" aria-haspopup="listbox" aria-expanded="${open}" aria-describedby="share-who-name">${escapeHtml(on)}${icon("chevron")}</button>
        ${open ? `<div class="share-who-pop" role="listbox" aria-labelledby="share-who-name">${all.map((w) =>
          `<button type="button" role="option" data-ui="pick" data-who="${escapeHtml(w)}" aria-selected="${w === on}">${escapeHtml(w)}${w === on ? icon("check") : ""}</button>`).join("")}</div>` : ""}` : "";
      if (open) who.querySelector('[aria-selected="true"]').focus({ preventScroll: true });
    };
    const whoOpen = () => !!who.querySelector(".share-who-pop");
    const closeWho = () => { drawWho(); who.querySelector(".share-who-now")?.focus({ preventScroll: true }); };

    const fit = (t) => { t.style.height = "auto"; t.style.height = `${t.scrollHeight}px`; };
    const draw = () => {
      if (now.chat) return drawChat();
      const d = drafts[now.name] || { state: "writing" };
      dlg.querySelectorAll("[data-place]").forEach((b) => {
        const on = b.dataset.place === now.name;
        b.classList.toggle("on", on);
        b.setAttribute("aria-checked", on);
      });
      const writing = d.state === "writing";
      box.classList.toggle("writing", writing);
      box.innerHTML = writing ? `<div class="share-wait"><i></i><i></i><i></i></div><footer><span>正在写${escapeHtml(now.short)}的文案…</span></footer>`
        : `${now.title ? `<input class="share-title" data-ui="input" data-field="title" maxlength="${now.title}" placeholder="标题" value="${escapeHtml(d.title || "")}">` : ""}
          <textarea class="share-text" data-ui="input" data-field="text" rows="1" maxlength="${now.max}" placeholder="写点什么">${escapeHtml(d.text || "")}</textarea>
          ${now.tags ? `<input class="share-tags" data-ui="input" data-field="tags" placeholder="#话题" value="${escapeHtml((d.tags || []).map((t) => `#${t}`).join(" "))}">` : ""}
          <footer><span class="${d.state === "failed" ? "bad" : ""}">${d.state === "failed" ? escapeHtml(d.why) : "点一下就能改"}</span>
            <button type="button" data-command="share.write">${icon("refresh")}换一版</button></footer>`;
      const text = box.querySelector("textarea");
      if (text) fit(text);
      go.textContent = sending ? "正在交给助手…" : `去${now.short}发布`;
      go.disabled = sending || writing;
    };

    // 微信、QQ：发给谁、顺便说一句，不用写文案
    const drawChat = () => {
      const d = drafts[now.name];
      dlg.querySelectorAll("[data-place]").forEach((b) => { const on = b.dataset.place === now.name; b.classList.toggle("on", on); b.setAttribute("aria-checked", on); });
      box.classList.remove("writing");
      box.innerHTML = `<input class="share-to" data-ui="input" data-field="to" maxlength="40" placeholder="发给谁：名字或群名" aria-label="发给谁" value="${escapeHtml(d.to || "")}">
        <textarea class="share-text" data-ui="input" data-field="text" rows="1" maxlength="${now.max}" placeholder="顺便说一句（可以不写）">${escapeHtml(d.text || "")}</textarea>`;
      go.textContent = sending ? "正在交给助手…" : "发送";
      go.dataset.command = "share.send";
      go.disabled = sending || !d.to?.trim();
    };
    const write = async () => {  // 再写一版：以前的几版都带上，免得换来换去还是那几句
      const p = now, old = drafts[p.name], text = old?.text?.trim() || "";
      const past = [...(old?.past || []).filter((t) => t !== text), ...(text ? [text] : [])].slice(-PAST);
      drafts[p.name] = { state: "writing", past };
      draw();
      let d;
      try {
        const got = (await Commands.call("share.write", { platform: p.name, source: await source(), past })).data;
        d = { ...got, state: "ready", past };
      } catch (e) { d = { text, title: old?.title || "", tags: old?.tags || [], state: "failed", why: e.message, past }; }
      drafts[p.name] = d;
      if (dlg.isConnected && now === p) draw();
    };
    const pick = (p) => {
      now = p;
      drawWho();
      try { localStorage.setItem(LAST, p.name); } catch {}
      go.dataset.command = "share.publish";
      if (p.chat) drafts[p.name] ||= { to: "", text: "", state: "ready" };
      if (drafts[p.name]) draw(); else write();
    };
    const send = async () => {
      if (sending) return;
      const p = now, d = drafts[p.name] || {};
      sending = true;
      draw();
      try {
        const got = p.chat ? await Commands.call("share.send", { app: p.name, to: d.to.trim(), text: d.text || "", source: await source() })
          : await Commands.call("share.publish", { platform: p.name, source: await source(), text: d.text || "", title: d.title || "", tags: d.tags || [],
          ...(p.audiences?.length ? { audience: seen[p.name] || p.audiences[0] } : {}) });
        dlg.close();
        toast(got.say, "info");
        window.Assistant?.open?.();
      } catch (e) { sending = false; draw(); toast(e.message, true); }
    };

    Object.assign(dlg, { share: { write, send, copy: () => copyText() } });
    const copyText = async () => {
      const d = drafts[now.name] || {};
      const all = [d.title, d.text, (d.tags || []).map((t) => `#${t}`).join(" ")].filter(Boolean).join("\n");
      try { await navigator.clipboard.writeText(all); toast("文案复制好了", "info"); } catch { toast("这个浏览器不让复制，选中文字自己复制吧", true); }
    };
    dlg.addEventListener("input", (e) => {
      const f = e.target.dataset.field, d = drafts[now.name];
      if (!f || !d) return;
      d[f] = f === "tags" ? tagsOf(e.target.value) : e.target.value;
      if (f === "text") fit(e.target);
      if (f === "to") go.disabled = sending || !d.to.trim();
    });
    dlg.addEventListener("click", (e) => {
      if (backdropClick(e, dlg)) return dlg.close();
      const b = e.target.closest("button");
      if (whoOpen() && !e.target.closest(".share-who")) drawWho();  // 点别处收起来
      if (!b) return;
      if (b.dataset.page) return dlg.querySelectorAll(".share-pic figure")[(+b.dataset.page + 1) % pics.length].scrollIntoView({ block: "start" });
      if (b.dataset.act === "who") return whoOpen() ? closeWho() : drawWho(true);
      if (b.dataset.who) { seen[now.name] = b.dataset.who; return closeWho(); }
      if (b.dataset.act === "close") dlg.close();
      else if (b.dataset.act === "copy-text") copyText();
      else if (b.dataset.place) pick(list.find((p) => p.name === b.dataset.place));
    });
    dlg.addEventListener("cancel", (e) => { if (whoOpen()) { e.preventDefault(); closeWho(); } });  // Esc 先收小菜单
    who.addEventListener("keydown", (e) => {
      const step = { ArrowDown: 1, ArrowUp: -1 }[e.key], all = [...who.querySelectorAll("[data-who]")];
      if (!step || !all.length) return;
      e.preventDefault();
      all[(all.indexOf(document.activeElement) + step + all.length) % all.length].focus();
    });
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
    dlg.querySelector(`[data-place="${CSS.escape(now.name)}"]`)?.focus({ preventScroll: true });
    pick(now);
    return dlg;
  }

  // 窗口里的两个按钮走命令；内容在窗口手上，所以由它带上
  const mine = (el) => el?.closest(".share-dialog")?.share;
  Commands.on("share.write", async (args, el) => { await mine(el)?.write(); return ""; });
  Commands.on("share.publish", async (args, el) => { await mine(el)?.send(); return ""; });
  Commands.on("share.send", async (args, el) => { const d = mine(el); if (d) await d.send(); else return Commands.server("share.send", args); return ""; });
  return { open };
})();
