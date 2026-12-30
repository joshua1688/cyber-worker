// 助手窗、直播窗、全屏底栏这些元素（一开始就建好，各部分往上挂事件）
import { el, PHONE } from "./core.js";

export const fab = el(`<button class="assist-fab" type="button" data-ui="toggle" aria-label="打开助手"></button>`);
export const assist = el(`<section class="dock-win assist-win" aria-label="助手" hidden>
  <header class="assist-head"><span class="assist-spark" aria-hidden="true">✦</span>助手<button class="icon-btn" type="button" data-ui="toggle" data-more title="更多" aria-label="更多" aria-haspopup="menu" aria-expanded="false">${icon("more")}</button><button class="icon-btn" type="button" data-ui="close" data-close title="收起" aria-label="收起助手">${icon("x")}</button></header>
  <div class="assist-menu" role="menu" hidden>
    <button type="button" role="menuitem" data-command="live.view" data-args='{"size":"show"}' data-live-item>${icon("screen")}<span>打开直播窗</span></button>
    <button type="button" role="menuitem" data-command="phone.link" data-phone-item>${icon("phone")}<span>连手机</span></button>
    <button type="button" role="menuitem" data-command="assistant.teach" data-phone-item>${icon("help")}<span>教我怎么用</span></button>
    <button type="button" role="menuitem" data-command="chat.select">${icon("image")}<span>导出聊天截图</span></button>
    <button type="button" role="menuitem" class="danger" data-command="chat.clear" data-clear>${icon("broom")}<span>清空聊天记录</span></button>
  </div>
  <div class="assist-body" aria-live="polite"><div class="assist-empty"><span data-empty-line>说一句话，让它帮你做事</span><button class="assist-example" type="button" data-ui="input" data-example>比如：打开 GitHub，给本项目点个赞</button></div></div>
  <footer class="assist-foot"><button class="assist-jump" type="button" hidden data-ui="nav" title="回到最新消息" aria-label="回到最新消息">${icon("down")}<span></span></button><form class="assist-form"><input placeholder="让它做点什么…" aria-label="让它做点什么" autocomplete="off"><button class="assist-send" type="submit" data-ui="input" aria-label="发送" disabled>${icon("up")}</button></form></footer>
</section>`);
export const live = el(`<section class="dock-win live-win idle" aria-label="直播" hidden>
  <header class="live-head"><span class="live-dot"></span>直播<button class="icon-btn live-voice" type="button" data-command="setting.set" data-voice hidden></button><span class="live-state"></span><span class="tools">
    <button class="go-live live-take" type="button" data-take data-command="live.take" hidden title="助手停下来，它正在用的窗口挪到你的屏幕上，你自己操作">✋ <span>我来操作</span></button>
    <button class="go-live" type="button" data-command="stream.start" data-go hidden><i class="go-dot"></i><span>开播</span></button>
    <span class="live-seg" role="group" aria-label="直播窗大小"><button type="button" data-size="side" data-command="live.view" data-args='{"size":"side"}' title="并排" aria-label="并排小窗">${icon("side")}</button><button type="button" data-size="center" data-command="live.view" data-args='{"size":"center"}' class="on" title="居中" aria-label="居中中窗">${icon("center")}</button><button type="button" data-full data-command="live.view" data-args='{"size":"full"}' title="全屏" aria-label="全屏看直播">${icon("fullscreen")}</button></span><span class="live-sep"></span>
    <button class="icon-btn" type="button" data-min data-command="live.view" data-args='{"size":"hide"}' title="收起" aria-label="收起直播">${icon("minus")}</button></span></header>
  <canvas class="live-screen"></canvas>
  <div class="lv-none" hidden><div>${icon("screen")}<b>现在没在操作电脑</b>开始干活时画面会出现在这里<small>也可以把程序图标拖进来打开</small></div></div>
  <div class="lv-drop" hidden><span>松手就在这里打开</span></div>
  <div class="lv-rest" hidden><span class="lr-p"><i></i>空闲中 · 等你说下一个目标</span><span class="lr-s"></span></div>
  <div class="live-held" hidden><div><span class="held-ico">🖐️</span><b>窗口在${PHONE ? "电脑" : "你的"}屏幕上</b>
    <small>弄好以后点「交还给助手」，它挪回来接着做。这段时间助手停着，不看画面。</small>
    <button type="button" class="btn primary" data-command="live.give_back" data-handback>交还给助手</button></div></div>
</section>`);
export const chip = el(`<button class="live-chip" type="button" data-command="live.view" data-args='{"size":"show"}' hidden aria-label="打开直播"><span class="live-dot"></span>直播</button>`);
export const snap = el(`<div class="live-snap" hidden></div>`);
// 全屏看直播：画面铺满，底下一个输入框，上面是字幕（做完的两步、正在做的这一步、两行思考逐字打出）。
// 点输入框右边的聊天按钮，聊天窗从右边推出来、画面往左让；点画面收回。Esc 退出全屏
export const fsBar = el(`<form class="fs-bar" hidden><span class="fs-ava"></span><input autocomplete="off" aria-label="让它做点什么"><button class="assist-send" type="submit" data-ui="input" aria-label="发送" disabled>${icon("up")}</button><span class="fs-sep"></span><button class="icon-btn fs-chat" type="button" title="聊天" data-ui="toggle" aria-label="打开聊天">${icon("chat")}</button></form>`);
export const fsCap = el(`<div class="fs-cap" hidden aria-live="polite"><div class="fs-done d2"></div><div class="fs-done d1"></div><div class="fs-now"><i class="fs-spin"></i><i class="fs-end"></i><span></span></div><div class="fs-win"><div class="fs-txt"></div></div></div>`);
export const fsInput = fsBar.querySelector("input"), fsSend = fsBar.querySelector(".assist-send");
export const body = assist.querySelector(".assist-body");
export const input = assist.querySelector("input");
// 发送键：没打字时是话筒（用不了麦克风的是灰的发送），有字变绿 ↑；干活时有字照样发，插话给正在做的事
export const sendBtn = assist.querySelector(".assist-send");
export const assistHead = assist.querySelector(".assist-head");
export const canvas = live.querySelector("canvas");
export const head = live.querySelector(".live-head");

// ---------- 开合 ----------
export const closeBtn = assist.querySelector("[data-close]");
export const clearBtn = assist.querySelector("[data-clear]");
// 右上角 ⋯：打开 / 收起直播窗、清空聊天记录。点一项或点别处、按 Esc 收起
export const moreBtn = assist.querySelector("[data-more]"), moreMenu = assist.querySelector(".assist-menu");
export const liveItem = moreMenu.querySelector("[data-live-item]");
