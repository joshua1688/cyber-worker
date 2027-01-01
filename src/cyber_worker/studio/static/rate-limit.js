// 限制一件事做得太勤的三种办法，全站共用，不要在页面里自己写计时器：
//   debounce（防抖）：连着来就一直往后推，停下来才做一次。输入框停手再存、滚动停了再对齐
//   throttle（节流）：马上做一次，之后每隔一会儿最多一次，最后一下一定做。滚动、改窗口大小时重新摆位置
//   singleFlight（请求去重）：同一件事还没做完又来一次，不再做，等同一个结果。按钮连点（common.js 的 runFrom 统一用上）
"use strict";

// 返回的函数带 cancel()（不做了）和 flush()（等着的马上做，比如关页面前）
function debounce(fn, ms) {
  let timer = 0, args = null;
  const run = () => { const a = args; timer = 0; args = null; return fn(...a); };
  const later = (...a) => { args = a; clearTimeout(timer); timer = setTimeout(run, ms); };
  later.cancel = () => { clearTimeout(timer); timer = 0; args = null; };
  later.flush = () => { if (timer) { clearTimeout(timer); run(); } };
  return later;
}

// 用计时器不用 requestAnimationFrame：录像用的网页窗口看不见，那里不会有下一帧
function throttle(fn, ms = 16) {
  let timer = 0, args = null;
  const tick = () => {
    timer = 0;
    if (args) { const a = args; args = null; timer = setTimeout(tick, ms); fn(...a); }
  };
  const often = (...a) => {
    if (timer) { args = a; return; }
    timer = setTimeout(tick, ms);
    fn(...a);
  };
  often.cancel = () => { clearTimeout(timer); timer = 0; args = null; };
  return often;
}

// key 一样就是同一件事；做完（成功或出错）以后再来才重新做
const flights = new Map();
function singleFlight(key, fn) {
  if (flights.has(key)) return flights.get(key);
  const p = (async () => fn())().finally(() => flights.delete(key));  // 马上就做：弹键盘、复制这些要在点击的当下
  flights.set(key, p);
  return p;
}
