// 「你可能要发送的照片 / 链接」：刚截的图、刚复制的链接，壳子发现了告诉这里，气泡浮在加号上面，点一下就发出去。
// 没有叉：点别处、开始打字、过一会儿自己消失
import { shownUrl } from "../markdown.js";
import { start } from "../composer.js";
import { el, esc, S } from "../core.js";
import { assist, input } from "../dom.js";

const STAY_MS = 20000;
let bubble = null, timer = 0;

export function dropHint() {
  clearTimeout(timer);
  bubble?.remove();
  bubble = null;
}

// 能不能现在提示：正打着字、开着别的页面、看着直播时不打扰
const busy = () => !!input.value || S.full || !!document.querySelector(".ph-page, .ph-sheet:not([hidden]), .ph-drawer:not([hidden]), .va-lb");

function show(title, html, send) {
  if (busy()) return false;
  dropHint();
  bubble = el(`<button class="ph-hint" type="button" data-ui="open"><small>${title}</small>${html}</button>`);
  bubble.addEventListener("click", () => { dropHint(); send(); });
  assist.querySelector(".assist-foot").append(bubble);
  timer = setTimeout(dropHint, STAY_MS);
  return true;
}

export function setupHints(sendFiles) {
  // 回 true = 提示出来了；壳子据此记下，同一张图、同一个链接不再提示
  window.cwShot = (id) => show("你可能要发送的照片：", `<img src="/__shot/${id}" alt="刚截的图">`, async () => {
    try {
      const got = await fetch(`/__shot/${id}`);
      if (!got.ok) throw new Error();
      sendFiles([new File([await got.blob()], "截图.png", { type: got.headers.get("Content-Type") || "image/png" })]);
    } catch {
      toast("这张图打不开了，从相册里选吧", true);
    }
  });
  window.cwLink = (url) => show("你可能要发送的链接：", `<b>${esc(shownUrl(url))}</b>`, () => start(url));
  document.addEventListener("pointerdown", (e) => { if (bubble && !e.target.closest(".ph-hint")) dropHint(); });
  input.addEventListener("input", dropHint);
}
