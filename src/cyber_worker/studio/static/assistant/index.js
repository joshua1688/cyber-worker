// 助手窗（固定右下角，和 Agent 对话）+ 直播窗：每个文件一块功能（说明在各文件第一行）。
// 各块只声明、挂事件；要等各块都加载完才能做的，在这里按顺序开始。
import { COVER, PHONE, S, SCENE, SHOT, WORKER } from "./core.js";
import { assist, chip, fab, fsBar, fsCap, live, snap } from "./dom.js";
import { resetFx } from "./effects.js";
import { follow } from "./follow.js";
import { startCover } from "./fullscreen.js";
import { restore } from "./history.js";
import { greetOnApps } from "./reach.js";
import { teachNewcomer } from "./onboard.js";
import { tipOnPage } from "./page-tip.js";
import "./agent-term.js";
import { startScene } from "./scene.js";
import { loadGo } from "./stream.js";
import { sendReplyProfile } from "./voice.js";
import { hideUnderLook, resume } from "./resume.js";
import { openFromLink, restoreWindow, sync } from "./window.js";
// 各块（只挂事件、没人从里面拿东西的也要在这里列上才会加载）
import "./core.js";
import "./dom.js";
import "./voice.js";
import "./scroll.js";
import "./composer.js";
import "./reply.js";
import "./attach.js";
import "./chat-share.js";
import "./talk.js";
import "./workers.js";
import "./layout.js";
import "./header.js";
import "./window.js";
import "./drop.js";
import "./stream.js";
import "./fullscreen.js";
import "./caption.js";
import "./broadcast.js";
import "./chain.js";
import "./bubbles.js";
import "./stickers.js";
import "./effects.js";
import "./cursor.js";
import "./live-view.js";
import "./takeover.js";
import "./run.js";
import "./history.js";
import "./older.js";
import { showQueued, startCatchUp } from "./catch-up.js";
import "./follow.js";
import "./scene.js";
import "./reach.js";
import "./xp.js";
import "./cards.js";
import "./choices.js";
import "./video-cards.js";
import "./edit-review.js";
import "./show.js";
import "./viewer.js";
import "./goal.js";
import "./disk.js";
import "./phone-link.js";
import "./phone/index.js";
import { setupTalk } from "./hold-talk.js";
import "./voice-talk.js";

// 各块都加载完：按这个顺序开始
if (!SCENE) setupTalk();
if (!SCENE && !PHONE) loadGo();
resetFx();
if (!SCENE && !PHONE) sendReplyProfile();
S.booting = true;  // 正照上一页的样子恢复
(WORKER ? Promise.resolve() : restore()).catch(() => null).then(async (page) => {
  await follow();
  if (!WORKER && !SCENE) showQueued(page?.queued || []);
  await resume();
}).finally(() => {
  S.booting = false;
  if (!WORKER) startCatchUp(); });
document.body.append(snap, live, chip, assist, fab, fsCap, fsBar);
restoreWindow();
hideUnderLook();
sync();
startScene();
startCover();
if (!PHONE) {
  openFromLink();
  if (!SCENE && !SHOT && !COVER) { teachNewcomer(); tipOnPage(); }
  greetOnApps();
}
