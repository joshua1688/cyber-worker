// 手机看直播时右上角的小喇叭：手机念不念。图标、颜色、正在念的声波都和电脑直播窗上的一样（css/live.css）。电脑有自己的，两边互不影响；声音由电脑合成好传过来（live-audio.js）
import { el } from "../core.js";

export const speaker = el(`<button class="ph-speaker" type="button" data-command="voice.device" hidden></button>`);

export function drawSpeaker(s) {
  if (!s || s.voice_ready === undefined) return;
  speaker.hidden = !s.voice_ready;  // 组件要在电脑上下载：没下好就不放这个按钮
  const open = !!s.voice_broadcast && s.voice_device !== "computer";
  speaker.innerHTML = icon(open ? "speech" : "speech-off");
  speaker.dataset.args = JSON.stringify({ device: "phone", mode: open ? "off" : "on" });
  speaker.setAttribute("aria-pressed", String(open));
  speaker.setAttribute("aria-label", !open ? "把想法念出来" : s.quiet_now ? `免打扰中，${s.quiet_to} 恢复声音` : "不念了");
}
