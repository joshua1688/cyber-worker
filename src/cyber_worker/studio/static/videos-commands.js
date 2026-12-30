// 视频页的命令（按钮和助手说的走同一条，docs/commands.md）：放、换栏、挑几个删、分享、看分镜、分析 / 剪辑、下载、删。
// 接在 videos.js 后面加载，用它的 R、openPlayer、load 这些
"use strict";

const tabTo = (tab) => {
  R.tab = tab;
  R.series = "";
  try { localStorage.setItem("cw.videoTab", tab); } catch { /* 记不住：下次默认看下载的视频 */ }
  render();
};
// 找视频：页面上点的带编号和是哪一栏；助手说的按名字找（下载的、录像、剪好的都找）
function findVideo({ id, kind, name }) {
  const lists = { dl: R.videos, rec: R.items, cut: R.edits };
  if (id) return (kind ? lists[kind] : [...R.videos, ...R.items, ...R.edits]).find((x) => x.id === id) || null;
  const key = String(name || "").trim();
  if (!key) return null;
  const all = [...R.videos, ...R.edits, ...R.items];
  return all.find((x) => fullTitle(x) === key || x.title === key) || all.find((x) => fullTitle(x).includes(key)) || null;
}
function mustFind(args) {
  const it = findVideo(args);
  if (!it) throw new Error(args.name ? `视频页上没有叫「${args.name}」的视频` : "这个视频不在了，可能已经删掉");
  return it;
}
Commands.on("video.play", (args) => {
  const it = mustFind(args);
  openPlayer(it, args.at == null ? undefined : Number(args.at));
  return `在放「${fullTitle(it)}」`;
});
Commands.on("video.tab", ({ tab }) => { tabTo(tab); return ""; });
Commands.on("video.open_series", ({ name }) => {
  const key = String(name || "").trim();
  if (R.tab !== "dl") tabTo("dl");
  const s = key && shelves().find((x) => x.eps && (x.title === key || x.name === key || x.title.includes(key)));
  if (key && !s) throw new Error(`视频页上没有叫「${key}」的剧`);
  closeDialogs();
  R.series = s ? s.name : "";
  render();
  return s ? `打开了「${s.title}」，一共 ${s.eps.length} 集` : "";
});
Commands.on("recording.filter", ({ tag }) => {
  const key = String(tag || "").trim(), hit = key && R.tags.find((t) => t.name === key || t.name.includes(key));
  if (key && !hit) throw new Error(`录像里没有「${key}」这一类，有：${R.tags.map((t) => t.name).join("、") || "还没归类"}`);
  tabTo("rec");
  R.tag = hit ? hit.name : "";
  render();
  return "";
});
// 正在放的那个标签页先接，再是开着播放器的；都没有时最后才由没播放器的页面回一句
Commands.urgency["video.control"] = () => (!VideoPlayer.now.player ? 600 : VideoPlayer.now.player.v.paused ? 150 : 0) + Commands.turn() / 10;
Commands.on("video.control", async ({ do: act, value }) => {
  const p = VideoPlayer.now.player;
  if (!p) throw new Error("现在没有在放的视频：先用 video.play 打开一个");
  const { v } = p, need = () => { if (value == null) throw new Error("value 要写一个数"); return Number(value); };
  const acts = {
    play: () => v.play(), pause: () => v.pause(), skip: () => p.skip(need()),
    seek: () => { v.currentTime = Math.min(v.duration || Infinity, Math.max(0, need())); },
    rate: () => {
      const want = need(), r = p.rates.reduce((a, b) => (Math.abs(b - want) < Math.abs(a - want) ? b : a));
      p.setRate(r); p.say(`${r}×`);
      return `现在是 ${r} 倍速${r === want ? "" : `（能选的：${p.rates.join("、")}）`}`;
    },
    volume: () => { p.setVolume(need() / 100); p.say(`音量 ${Math.round(v.volume * 100)}%`); },
    louder: () => p.nudge(1, .2), quieter: () => p.nudge(-1, .2),
    mute: () => { if (!v.muted) p.toggleMute(); }, unmute: () => { if (v.muted || !v.volume) p.toggleMute(); },
    next: () => { if (!p.hasNext()) throw new Error("没有下一集了"); p.goNext(); },
    restart: p.restart, close: () => p.dlg.close(),
    full: async () => {
      if (!document.fullscreenElement) await p.full();
      if (!document.fullscreenElement) throw new Error("浏览器只让你自己点才能全屏：双击画面，或者按 F");
    },
    exit_full: () => document.fullscreenElement && document.exitFullscreen(),
  };
  return (await acts[act]()) || "";
});
Commands.on("video.clean", () => { pickToDelete(); return "打开了「挑几个删」"; });
Commands.on("recording.share", (args) => {
  const it = mustFind({ ...args, kind: args.kind || "rec" });
  closeDialogs();
  openShare(it);
  return "打开了分享窗口";
});
Commands.on("video.shots", async (args) => {
  const it = mustFind({ ...args, kind: args.id ? "dl" : undefined });
  if (!it.shots) throw new Error(`「${it.title}」还没做过视频分析`);
  const c = await api("GET", `/api/videos/card/${enc(it.id)}`);
  closeDialogs();
  window.ShotViewer?.open(c);
  return "打开了分镜和文字稿";
});
// 视频分析、自动剪辑：替你跟助手说一句，做的过程和结果在聊天里。
// 说文件位置不说标题：录像的标题是当时任务的原话（「打开 http://…」），模型会当成要做的事
const tellAssistant = (what) => (args) => {
  const it = mustFind(args);
  closeDialogs();
  window.Assistant?.say(it.path ? `把这个视频${what}：${it.path}` : `把「${fullTitle(it)}」${what}`);
  return "";
};
Commands.on("video.analyse", tellAssistant("做一下视频分析"));
Commands.on("video.autocut", tellAssistant("自动剪一下"));
Commands.on("video.download", async (args) => {
  await startDownload(args.url ? [args.url] : oneLink($("#dl-text")?.value));
  return "";
});
// 删除：后台删，页面关掉播放器、说一声、重新拉列表（助手删的也会推事件过来刷新）
const dropped = (id, text) => Commands.on(id, async (args) => {
  const got = await Commands.call(id, args);
  closeDialogs();
  undoToast(got, text);
  attempt(load);
  return "";
});
document.addEventListener("cw:command", (e) => { if (e.detail?.id === "action.undo") attempt(load); });  // 撤销了删除
dropped("video.delete", "已删除这个视频");
dropped("recording.delete", "已删除这段录像");
dropped("edit.delete", "已删除剪好的视频（原片没动）");
Commands.on("video.trash", async (args, el) => {
  const n = args.ids?.length, got = await Commands.call("video.trash", args);
  el?.closest("dialog")?.close();
  Manage.end();
  undoToast(got, n && !/没删成/.test(got.say) ? `已删除 ${n} 个视频` : got.say);
  await load();
  return "";
});
