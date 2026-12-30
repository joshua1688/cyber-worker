// 电脑磁盘快没了：头像冒个气泡，点气泡去视频页挑几个删。一次快满只说一次（磁盘不紧张了再重新算）；
// 视频页自己顶上有提示，那里不冒；窗口开着、正在干活时等下一次再看。
import { active, face, PHONE, S, SCENE } from "./core.js";
import { fab } from "./dom.js";

const SAID = "cw.diskSaid";
const CHECK_MS = 10 * 60 * 1000;
const FIRST_MS = 4000;  // 进页面先让打招呼说完
const gb = (b) => fileSize(b).replace(" ", "\u00a0");  // 气泡一个字一个字排，普通空格会塌掉

async function check() {
  if (document.hidden) return;
  let d;
  try { d = await api("GET", "/api/videos/storage"); } catch { return; }
  if (d.level !== "full") {
    try { localStorage.removeItem(SAID); } catch { /* 没删成也只是少提醒一次 */ }
    return;
  }
  if (location.pathname.startsWith("/videos")) return;
  try { if (localStorage.getItem(SAID)) return; } catch { /* 读不到就照常提醒 */ }
  if (S.open || (S.run && active(S.run.data)) || fab.hidden) return;
  const face = fab.querySelector(".assist-face");
  if (!face) return;
  Greet.stop();  // 刚进页面的招呼还冒着：收起来再说，不叠两个气泡
  Greet.ack(face, face, () => { location.href = "/videos?clean=1"; }, `电脑磁盘只剩\u00a0${gb(d.free)}\u00a0了，点这里挑几个视频删`);
  try { localStorage.setItem(SAID, "1"); } catch { /* 记不住：下次还会提醒 */ }
}

if (!SCENE && !PHONE) {
  setTimeout(check, FIRST_MS);
  setInterval(check, CHECK_MS);
}
