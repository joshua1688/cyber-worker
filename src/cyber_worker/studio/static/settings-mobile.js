// 设置 › 功能组件「移动设备」那一行的说明：接上了写设备名，插着没允许提示点允许，没接说明 + ⓘ 怎么连。
"use strict";

const MOBILE_HOW = "1. 用数据线把手机或平板接到电脑上\n2. 设置 › 关于手机，连点「版本号」7 次\n3. 在开发者选项里打开「USB 调试」\n小米等机型还要打开「USB 调试（安全设置）」";

function mobileState(f, ready) {
  if (ready && f.device) {  // 接了几台就几行，每台一个绿点，不挤在一行里折断
    return f.device.split("、").map((d) => `<span class="bot-st ok">${escapeHtml(d)}</span>`).join("");
  }
  if (ready && f.waiting) return `<span class="bot-st warn">在手机或平板上点「允许 USB 调试」</span>`;
  return `<small>${escapeHtml(f.text)}<span class="ml-q" data-tip="${escapeHtml(MOBILE_HOW)}" aria-label="${escapeHtml(MOBILE_HOW)}" role="img">${icon("info")}</span></small>`;
}
