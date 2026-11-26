// 人格页：晒图（1080×1440）
"use strict";

// 二维码占位：样子像，但扫不出东西。有了公开页面再换成真的
function drawFakeQr(g, x, y, size) {
  const n = 25, cell = (size - 12) / n, r = seeded("赛博打工人");
  g.fillStyle = "#fff"; g.fillRect(x, y, size, size);
  g.fillStyle = "#111";
  const finder = (cx, cy) => (cx < 8 && cy < 8) || (cx > n - 9 && cy < 8) || (cx < 8 && cy > n - 9);
  for (let cy = 0; cy < n; cy++) {
    for (let cx = 0; cx < n; cx++) {
      if (!finder(cx, cy) && r() < 0.48) g.fillRect(x + 6 + cx * cell, y + 6 + cy * cell, cell + 0.3, cell + 0.3);
    }
  }
  [[0, 0], [n - 7, 0], [0, n - 7]].forEach(([cx, cy]) => {
    const px = x + 6 + cx * cell, py = y + 6 + cy * cell;
    g.fillStyle = "#111"; g.fillRect(px, py, cell * 7, cell * 7);
    g.fillStyle = "#fff"; g.fillRect(px + cell, py + cell, cell * 5, cell * 5);
    g.fillStyle = "#111"; g.fillRect(px + cell * 2, py + cell * 2, cell * 3, cell * 3);
  });
}
// 晒图的画面，每个境界照人设页的舞台画，只有头像不变灰（晒图要好看，人设页的炼气才是灰的）：炼气素净；筑基绿光；金丹一道、元婴两道金环；化神金圈，光芒在圈里；飞升长光和翅膀
// 晒图 1080×1440（3:4）：小红书竖图的标准比例，朋友圈、微博也不变形。下面的坐标都按 750×1000 写，画的时候放大
const SHARE_PX = 1080, SHARE_W = 750, SHARE_H = 1000;
const SHARE_X = 375, SHARE_Y = 270;
function shareGlow(g, x, y, rx, ry, rgb, alpha) {
  g.save();
  g.translate(x, y);
  g.scale(1, ry / rx);
  const r = g.createRadialGradient(0, 0, 0, 0, 0, rx);
  r.addColorStop(0, `rgba(${rgb},${alpha})`);
  r.addColorStop(1, `rgba(${rgb},0)`);
  g.fillStyle = r;
  g.fillRect(-rx, -rx, rx * 2, rx * 2);
  g.restore();
}
function shareOrbit(g, rx, ry, color) {
  g.save();
  g.lineWidth = 2.5;
  g.strokeStyle = color;
  g.shadowBlur = 14;
  g.shadowColor = color;
  g.beginPath();
  g.ellipse(SHARE_X, SHARE_Y + 6, rx, ry, 0, 0, Math.PI * 2);
  g.stroke();
  g.restore();
}
// 光芒从头像往外射，在标题之前淡完：单独画一层再盖上去，不然会漏到下面的字上
function shareRays(g, rgb, alpha) {
  const R = 470, n = 24;
  const o = document.createElement("canvas");
  o.width = g.canvas.width;
  o.height = g.canvas.height;
  const k = o.getContext("2d");
  const zoom = SHARE_PX / SHARE_W;
  k.scale(zoom, zoom);
  const wedge = (r, t, w) => {
    k.beginPath();
    k.moveTo(0, 0);
    k.lineTo(r * Math.cos(t - w), r * Math.sin(t - w));
    k.lineTo(r * Math.cos(t + w), r * Math.sin(t + w));
    k.closePath();
    k.fill();
  };
  k.translate(SHARE_X, SHARE_Y);
  const body = k.createRadialGradient(0, 0, 150, 0, 0, R);
  body.addColorStop(0, `rgba(${rgb},${alpha})`);
  body.addColorStop(0.55, `rgba(${rgb},${alpha * 0.55})`);
  body.addColorStop(1, `rgba(${rgb},0)`);
  k.fillStyle = body;
  for (let i = 0; i < n; i += 2) wedge(R, i / n * Math.PI * 2, Math.PI / n);
  k.setTransform(zoom, 0, 0, zoom, 0, 0);
  k.globalCompositeOperation = "destination-in";
  const mask = k.createLinearGradient(0, 400, 0, 500);
  mask.addColorStop(0, "#000");
  mask.addColorStop(1, "transparent");
  k.fillStyle = mask;
  k.fillRect(0, 0, SHARE_W, SHARE_H);
  g.drawImage(o, 0, 0, SHARE_W, SHARE_H);
}
function shareWing(g, side) {
  g.save();
  g.translate(SHARE_X + side * 57, SHARE_Y + 6);
  g.scale(side * 5.2, 5.2);
  g.shadowBlur = 14;
  g.shadowColor = "rgba(150,180,255,.7)";
  [[40, 35, 6], [26, 33, 6.5], [11, 29, 6.5], [-5, 24, 6], [-22, 17, 5]].forEach(([a, l, r]) => {
    g.save();
    g.rotate(-a * Math.PI / 180);
    const f = g.createLinearGradient(0, 0, l, 0);
    f.addColorStop(0, "#fff");
    f.addColorStop(0.7, "#e6f0ff");
    f.addColorStop(1, "#c4bcff");
    g.fillStyle = f;
    g.beginPath();
    g.ellipse(l / 2, 0, l / 2, r, 0, 0, Math.PI * 2);
    g.fill();
    g.restore();
  });
  g.restore();
}
function shareStage(g, level, light) {
  const gold = light ? "#c9920f" : "#e8b64c";
  const violet = light ? "170,130,255" : "150,100,255", blue = light ? "110,180,255" : "70,130,240", green = light ? "47,201,142" : "52,211,153";
  if (level >= 2) shareGlow(g, 90, 60, 430, 300, violet, [0, 0, 0.28, 0.5, 0.5, 0.6][level]);
  if (level >= 3) shareGlow(g, 690, 160, 400, 280, blue, [0, 0, 0, 0.42, 0.2, 0.5][level]);
  if (level === 1) shareGlow(g, SHARE_X, 280, 310, 230, green, 0.3);
  if (level >= 1 && level <= 3) shareGlow(g, SHARE_X, 400, 156, 31, green, level === 1 ? 0.55 : 0.4);
  if (level === 2) shareOrbit(g, 185, 44, gold);
  if (level === 3) { shareOrbit(g, 262, 70, gold); shareOrbit(g, 189, 46, gold); }
  if (level === 4) {  // 和人设页一样：光芒都在金圈里面
    const r = 170, step = 20, wide = 8;  // 和舞台一样：每 20 度一道，每道 8 度
    g.save();
    g.beginPath();
    g.arc(SHARE_X, SHARE_Y, r, 0, Math.PI * 2);
    g.clip();
    g.fillStyle = light ? "rgba(214,150,20,.5)" : "rgba(232,182,76,.5)";
    for (let d = 0; d < 360; d += step) {
      const t = d * Math.PI / 180, w = wide / 2 * Math.PI / 180;
      g.beginPath();
      g.moveTo(SHARE_X, SHARE_Y);
      g.lineTo(SHARE_X + r * Math.cos(t - w), SHARE_Y + r * Math.sin(t - w));
      g.lineTo(SHARE_X + r * Math.cos(t + w), SHARE_Y + r * Math.sin(t + w));
      g.closePath();
      g.fill();
    }
    g.restore();
    g.save();
    g.lineWidth = 6;
    g.strokeStyle = gold;
    g.shadowBlur = 40;
    g.shadowColor = gold;
    g.beginPath();
    g.arc(SHARE_X, SHARE_Y, r, 0, Math.PI * 2);
    g.stroke();
    g.restore();
  }
  if (level === 5) {
    shareRays(g, light ? "165,125,245" : "255,235,170", light ? 0.36 : 0.34);
    shareWing(g, -1);
    shareWing(g, 1);
  }
}
// 深色、浅色都适配。d.level：人设页的晒图，跟境界变；新手测试结束那张没有 level，内容始终是最初的样子
async function drawShare(d) {
  const level = d.level ?? null, light = document.documentElement.dataset.theme === "light";
  const ink = light ? "33,29,22" : "255,255,255";
  const W = SHARE_W, H = SHARE_H, gold = light ? "#a97b12" : "#e8b64c", font = '"PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
  const c = document.createElement("canvas");
  c.width = SHARE_PX; c.height = SHARE_PX * H / W;
  const g = c.getContext("2d");
  g.scale(SHARE_PX / W, SHARE_PX / W);
  const bg = g.createLinearGradient(0, 0, W * 0.4, H);
  bg.addColorStop(0, light ? "#fff4d9" : "#2c1f4d"); bg.addColorStop(0.72, light ? "#f8f6f1" : "#0d0e10");
  g.fillStyle = bg; g.fillRect(0, 0, W, H);
  const glow = g.createRadialGradient(W / 2, SHARE_Y + 10, 20, W / 2, SHARE_Y + 10, 310);
  glow.addColorStop(0, `rgba(232,182,76,${level === null ? 0.38 : [0, 0, 0.26, 0.3, 0.4, 0.4][level]})`); glow.addColorStop(1, "rgba(232,182,76,0)");
  g.fillStyle = glow; g.fillRect(0, 0, W, 660);
  if (level !== null) shareStage(g, level, light);
  g.textBaseline = "alphabetic";
  g.fillStyle = `rgba(${ink},.8)`; g.font = `30px ${font}`; g.textAlign = "left";
  g.fillText("🤖 赛博打工人", 54, 66);
  g.textAlign = "center";
  if (d.portrait?.startsWith("data:")) {
    const img = await new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = no; i.src = d.portrait; });
    g.save(); g.beginPath(); g.arc(W / 2, SHARE_Y, 138, 0, Math.PI * 2); g.clip();
    const s = Math.max(276 / img.width, 276 / img.height);
    g.drawImage(img, W / 2 - img.width * s / 2, SHARE_Y - img.height * s / 2, img.width * s, img.height * s);
    g.restore();
  } else {
    g.font = `210px "Apple Color Emoji", "Segoe UI Emoji", "Noto Color Emoji", ${font}`;
    g.fillStyle = "#fff"; g.fillText(d.portrait || "🤖", W / 2, SHARE_Y + 74);
  }
  g.fillStyle = gold; g.font = `bold 78px ${font}`;
  let size = 78;
  while (g.measureText(d.type).width > W - 90 && size > 40) { size -= 4; g.font = `bold ${size}px ${font}`; }
  g.fillText(d.type, W / 2, 520);
  g.fillStyle = `rgb(${ink})`; g.font = `33px ${font}`;
  let y = 586;
  wrapText(g, d.summary, W - 120).slice(0, 3).forEach((t) => { g.fillText(t, W / 2, y); y += 44; });
  if (d.verdict) {
    g.fillStyle = gold; g.font = `29px ${font}`;
    y += 2;
    wrapText(g, d.verdict, W - 120).slice(0, 2).forEach((t) => { g.fillText(t, W / 2, y); y += 38; });
  }
  y = Math.max(y + 16, 690);
  d.marks.slice(0, 3).forEach(([name, n]) => {
    g.textAlign = "left"; g.fillStyle = `rgba(${ink},.85)`; g.font = `31px ${font}`; g.fillText(name, 70, y);
    g.textAlign = "right"; g.font = `33px ${font}`;
    g.fillStyle = `rgba(${ink},.22)`; g.fillText("★★★★★", W - 70, y);
    const full = g.measureText("★★★★★").width, part = full * n / 5;
    g.save(); g.beginPath(); g.rect(W - 70 - full, y - 40, part, 56); g.clip();
    g.fillStyle = gold; g.fillText("★★★★★", W - 70, y); g.restore();
    y += 44;
  });
  g.textAlign = "left"; g.fillStyle = `rgb(${ink})`; g.font = `bold ${level === null ? 36 : 34}px ${font}`; g.fillText(level === null ? "快来领取你的赛博牛马" : QUIPS.shareCard.lines[level], 70, H - 92);
  g.fillStyle = `rgba(${ink},.65)`; g.font = `27px ${font}`; g.fillText(level === null ? "扫码看看你是哪种牛马" : QUIPS.shareCard.invite, 70, H - 48);
  drawFakeQr(g, W - 70 - 124, H - 164, 124);
  return c;
}
function shareDialog() {
  return `<div class="pn-dialog" data-close><div class="pn-panel pn-share"><h2>晒一下</h2><div class="pn-share-pic">${S.shareUrl ? `<img src="${S.shareUrl}" alt="分享图">` : ""}</div>
    <div class="pn-foot"><button class="btn ghost" type="button" data-close>算了</button><span class="grow"></span><button class="btn" type="button" data-share-copy>复制图片</button><button class="btn primary" type="button" data-share-save>保存图片</button></div></div></div>`;
}
async function openShare() {
  S.dialog = "share";
  try {
    S.shareCanvas = await drawShare(shareData());
    S.shareUrl = S.shareCanvas.toDataURL("image/png");
  } catch (e) {
    S.dialog = null;
    toast("分享图没做出来：换一张形象再试试", true);
  }
  render();
}
function saveShare() {
  const a = document.createElement("a");
  a.href = S.shareUrl;
  a.download = `赛博打工人-${shareData().type}.png`;
  a.click();
  toast("图片已保存，去发朋友圈吧", "info");
}
async function copyShare() {
  try {
    const blob = await new Promise((ok) => S.shareCanvas.toBlob(ok, "image/png"));
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    toast("图片已复制，快去分享吧", "info");
  } catch (e) {
    toast("这个浏览器不让复制图片：点「保存图片」吧", true);
  }
}

/* ---------- 操作 ---------- */
function wizClick(t) {
  const w = S.wiz, d = t.dataset;
  const step = STEPS[w.step];
  if (d.wizGender) { w.gender = d.wizGender; followProfile(w); w.quip = react(w, QUIPS.gender[d.wizGender], d.wizGender); }
  else if (d.wizAge) { w.age = d.wizAge; followProfile(w); w.quip = react(w, QUIPS.age[d.wizAge], d.wizAge); }
  else if (d.wizAnswer) {
    w.answers = { ...w.answers, [step.id]: +d.wizAnswer };
    w.quip = react(w, questionOf(w, step.id).options[+d.wizAnswer].quip, step.id);
  } else if (d.wizLike) {
    const on = !w.likes.includes(d.wizLike);
    w.likes = on ? [...w.likes, d.wizLike] : w.likes.filter((x) => x !== d.wizLike);
    w.quip = !on ? "" : react(w, w.likes.length > 5 ? QUIPS.likeTooMany : (w.age === "18 岁以下" && QUIPS.likeMinor[d.wizLike]) || QUIPS.like[d.wizLike] || QUIPS.customLike, d.wizLike);
  } else if (d.wizNo) {
    const on = !w.noTopics.includes(d.wizNo);
    w.noTopics = on ? [...w.noTopics, d.wizNo] : w.noTopics.filter((x) => x !== d.wizNo);
    w.quip = on ? react(w, QUIPS.limit[d.wizNo] || QUIPS.customLimit, d.wizNo) : "";
  } else if (d.wizAdd) { w.adding = d.wizAdd; }
  else if ("wizBack" in d) { w.step = stepFrom(w, -1); w.quip = ""; }
  else if ("wizPaste" in d) { w.paste = ""; w.quip = ""; }
  else if ("wizSteps" in d) { w.paste = null; w.pasted = false; }
  else if ("wizDone" in d) { w.pasted = true; w.step = STEPS.findIndex((st) => st.group === "怎么做事"); w.quip = ""; }  // 贴的话看得出怎么说话，怎么做事还得答
  else if ("wizNext" in d) { if (w.step === STEPS.length - 1) w.view = "profile"; else w.step = stepFrom(w, 1); w.quip = ""; S.portraitTab = "推荐给你"; }
  else if ("wizEdit" in d) { w.view = null; w.step = 0; w.quip = ""; w.report = null; }
  else if ("wizYes" in d) {
    if (!(w.retest ? finishRetest(w) : Growth.save(characterOf(w)))) return;
    w.view = "card"; clearDraft(); Growth.sound("born");
  }
  else if ("wizCancel" in d) { clearDraft(); location.href = "/persona"; return; }
  else if ("wizStart" in d) {
    location.replace("/persona");
    return;
  } else return;
  renderWizard();
}
MAIN.addEventListener("click", (e) => {
  if (e.target.closest("[data-wiz-skip]")) localStorage.setItem("cw.persona.skip", "1");
  const cell = e.target.closest("[data-mem-cell]");
  if (cell && !cell.querySelector(".pn-mt-ed")) {  // 点那段字 = 就地改这一格
    const row = cell.closest("[data-mem-row]");
    if (row) { S.memEdit = `${row.dataset.memRow}#${cell.dataset.memCell}`; render(); memFocusEdit(); return; }
  }
  const t = e.target.closest("button, [data-slot-edit], [data-close], [data-play], [data-pick-move], .pn-ladder");
  if (S.thingPick && clickedOutside(e, ".pn-th-k")) { S.thingPick = null; memRefreshRows(); }  // 点别处：收起类别菜单
  if (S.thingView && e.target.classList?.contains("pn-lb") && backdropClick(e, e.target)) { S.thingView = null; render(); return; }  // 点大图外面的暗处：关掉
  if (S.memMenu && clickedOutside(e, ".pn-mem-more")) {  // 点别处：收起「⋯」菜单；点的是按钮就接着做那个按钮的事
    S.memMenu = null;
    render();
    if (!t?.matches("button")) return;
  }
  if (!t) return;
  const d = t.dataset;
  if (d.thingKind !== undefined) { S.thingPick = S.thingPick === d.thingKind ? null : d.thingKind; memRefreshRows(); return; }
  if (d.thingSet !== undefined && S.thingPick) {
    const key = S.thingPick, cut = key.lastIndexOf("|");
    S.thingPick = null;
    memDo("PUT", `/api/memory/things/${encodeURIComponent(key.slice(1, cut))}/${encodeURIComponent(key.slice(cut + 1))}`, { kind: d.thingSet });
    return;
  }
  if (d.thingView !== undefined) {
    const [program, id, i] = d.thingView.split("|");
    S.thingView = { program, id, i: Number(i) || 0 }; render(); return;
  }
  if (S.thingView && d.thingStep !== undefined) { thingStep(Number(d.thingStep)); return; }
  if (S.thingView && d.thingGo !== undefined) { S.thingView.i = Number(d.thingGo); render(); return; }
  if ("thingClose" in d) { S.thingView = null; render(); return; }
  if (d.thingOpen !== undefined) { S.thingOpen.has(d.thingOpen) ? S.thingOpen.delete(d.thingOpen) : S.thingOpen.add(d.thingOpen); memRefreshRows(); return; }
  if (d.thingSplit !== undefined) {
    const [program, id, ...sig] = d.thingSplit.split("|");
    S.thingView = null;
    memDo("POST", `/api/memory/things/${encodeURIComponent(program)}/${encodeURIComponent(id)}/split?sig=${encodeURIComponent(sig.join("|"))}`);
    return;
  }
  if ("close" in d) {
    if (t.classList.contains("pn-dialog") && !backdropClick(e, t)) return;  // 遮罩：按下和松开都在暗处才关
    dropPortraitChange();
    S.dialog = null; S.movePick = null; render();
    return;
  }
  if ("share" in d) { openShare(); return; }
  if (d.memTab !== undefined) { S.memTab = d.memTab; S.memQ = ""; S.memEdit = null; S.memAdding = false; render(); return; }
  if (d.memSel !== undefined) { S.memSel = d.memSel; S.memQ = ""; S.memEdit = null; S.memMenu = null; render(); document.querySelector(".pn-mt-b")?.scrollTo(0, 0); return; }
  if (d.memTree !== undefined) { S.memTreeFold.has(d.memTree) ? S.memTreeFold.delete(d.memTree) : S.memTreeFold.add(d.memTree); memRefreshTree(); return; }
  if (d.memSort !== undefined) {
    S.memSort = S.memSort.by === d.memSort ? { by: d.memSort, dir: -S.memSort.dir } : { by: d.memSort, dir: -1 };
    render(); return;
  }
  if (d.memFold !== undefined) { S.memFold.has(d.memFold) ? S.memFold.delete(d.memFold) : S.memFold.add(d.memFold); memRefreshRows(); return; }
  if ("memClear" in d) { S.memQ = ""; const q = document.getElementById("mem-q"); if (q) { q.value = ""; q.focus(); } memRefreshRows(); return; }
  if (d.memDel !== undefined) {
    const [store, i] = [d.memDel.slice(0, d.memDel.lastIndexOf("|")), d.memDel.slice(d.memDel.lastIndexOf("|") + 1)];
    const url = store === "about" ? `/api/memory/about/${i}`
      : store.startsWith("~") ? `/api/memory/things/${encodeURIComponent(store.slice(1))}/${encodeURIComponent(i)}`
      : `/api/memory/lessons/${encodeURIComponent(store)}/${i}`;
    confirmClick(t, "再点一下删除", () => memDo("DELETE", url));
    return;
  }
  if (d.memMore !== undefined) { S.memMenu = S.memMenu === d.memMore ? null : d.memMore; render(); return; }
  if (d.memForget !== undefined) {
    confirmClick(t, `确认删除这个应用的 ${d.count} 条记忆？`, () => (S.memMenu = null, memDo("DELETE", `/api/memory/apps/${encodeURIComponent(d.memForget)}`)));
    return;
  }
  if ("memAdding" in d) { S.memAdding = true; render(); document.getElementById("mem-input")?.focus(); return; }
  if (d.memKeep !== undefined) { memDo("POST", `/api/memory/pending/${encodeURIComponent(d.memKeep)}/${d.i}/keep`); return; }
  if (d.memReject !== undefined) { memDo("DELETE", `/api/memory/pending/${encodeURIComponent(d.memReject)}/${d.i}`); return; }
  if ("shareSave" in d) { saveShare(); return; }
  if ("shareCopy" in d) { copyShare(); return; }
  if (d.test) { testLevel(d.test === "up" ? 1 : d.test === "down" ? -1 : "reset"); return; }
  if ("log" in d) { S.logOpen = !S.logOpen; render(); return; }
  if (d.ptab) { S.portraitTab = d.ptab; render(); return; }
  if ("portraitUndo" in d) { undoUpload(); return; }
  if ("portraitOk" in d) { S.portraitOpen = null; S.dialog = null; render(); return; }
  if (d.portrait) { setPortrait(d.portrait); return; }
  if (d.play !== undefined) {
    const p = Growth.load();
    Greet.demo(Number(d.play), p.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : esc(p.portrait || "🤖"));
    return;
  }
  if (d.pickMove !== undefined) {  // 只是试：点「好了」才换上，所以直接改样子，不存
    S.movePick = Number(d.pickMove);
    const p = Growth.load(), using = Growth.moveOf(p);
    document.querySelectorAll("[data-pick-move]").forEach((n) => {
      const i = Number(n.dataset.pickMove);
      n.classList.toggle("now", i === S.movePick);
      n.querySelector("em").textContent = moveTag(i, using, S.movePick);
    });
    Greet.demo(S.movePick, p.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : esc(p.portrait || "🤖"));
    return;
  }
  if ("moveOk" in d) {
    const i = S.movePick;
    S.dialog = null;
    S.movePick = null;
    if (i === null || i === undefined) render();
    else update((p) => { p.move = i; });
    return;
  }
  if (d.dialog) { if (d.dialog === "memory") { S.memEdit = null; S.memAdding = false; S.memQ = ""; S.memAppQ = ""; } S.dialog = d.dialog; S.movePick = null; S.portraitOpen = d.dialog === "portrait" ? Growth.load().portrait : null; S.portraitTab = "推荐给你"; render(); return; }
  if (S.wiz) return wizClick(t);
  if ("retest" in d) { confirmClick(t, QUIPS.retest.confirm, () => { clearDraft(); location.href = "/init?reset=1"; }); return; }
  if (d.setGender) { update((p) => { p.gender = d.setGender; }); return; }
  if (d.setAge) { update((p) => { p.age = d.setAge; }); return; }
  if (d.slotEdit) { S.slotEdit = d.slotEdit; S.adding = null; render(); const box = document.getElementById("slot-edit"); fitInput(box); box?.focus(); box?.select(); return; }
  if (d.edit) { S.dialog = "edit"; S.edit = d.edit; S.adding = null; S.slotEdit = null; render(); document.getElementById("edit-name")?.focus(); return; }
  if (d.stat) update((p) => { p[d.stat] = +d.v; });
  else if (d.remove) update((p) => { p[d.remove].splice(+d.i, 1); });
  else if (d.toggle) update((p) => { const l = p[d.toggle] || (p[d.toggle] = []); const i = l.indexOf(d.v); if (i >= 0) l.splice(i, 1); else l.push(d.v); });
  else if (d.pick) update((p) => { const l = p[d.pick] || (p[d.pick] = []); if (!l.includes(d.v)) l.push(d.v); });
  else if (d.adding) { S.adding = d.adding; S.slotEdit = null; render(); }
});
