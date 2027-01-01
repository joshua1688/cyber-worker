// 工作流设计页和审计页共用：图标、主题、请求封装、提示、WebSocket。
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

// ---------------- 滚动条：滚动时出现，停下一会儿淡出 ----------------

const SCROLLBAR_STAY_MS = 1000;  // 停下以后再留多久
const scrollbarOff = new WeakMap();  // 滚动框 → 停下后淡出
document.addEventListener("scroll", (e) => {
  const box = e.target === document ? document.documentElement : e.target;
  if (!(box instanceof Element)) return;
  box.classList.add("is-scrolling");
  if (!scrollbarOff.has(box)) scrollbarOff.set(box, debounce(() => box.classList.remove("is-scrolling"), SCROLLBAR_STAY_MS));
  scrollbarOff.get(box)();
}, { capture: true, passive: true });

// ---------------- 图标（24×24 线性图标，stroke 由 CSS 控制） ----------------

const ICON_PATHS = {
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c1.2-4.2 4.2-6 8-6s6.800 1.800 8 6"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  calendar: '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4"/>',
  keyboard: '<rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10"/>',
  pointer: '<path d="M5 3l6.5 17 2.4-7.1L21 10.5z"/>',
  scroll: '<path d="M12 3v18M8 7l4-4 4 4M8 17l4 4 4-4"/>',
  mouse: '<rect x="6" y="3" width="12" height="18" rx="6"/><path d="M12 7v4"/>',
  type: '<path d="M4 7V5h16v2M9 19h6M12 5v14"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  swap: '<path d="M7 4 3 8l4 4"/><path d="M3 8h14"/><path d="m17 12 4 4-4 4"/><path d="M21 16H7"/>',
  undo: '<path d="M9 14L4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/>',
  redo: '<path d="M15 14l5-5-5-5"/><path d="M20 9H9a5 5 0 0 0 0 10h3"/>',
  computer: '<rect x="3" y="4" width="18" height="12.5" rx="2"/><path d="M12 16.5V20M8.5 20h7"/>',
  devices: '<path d="M21 7.5V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v8.500a2 2 0 0 0 2 2h7.500M7 20h4.500"/><rect x="15" y="10.500" width="7" height="10.500" rx="1.800"/>',
  phone: '<rect x="6" y="3" width="12" height="18" rx="2.5"/><path d="M11 17.5h2"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
  cut: '<circle cx="6.5" cy="6.5" r="2.5"/><circle cx="6.5" cy="17.5" r="2.5"/><path d="M8.6 8L20 17M8.6 16L20 7"/>',
  broom: '<path d="M15 3.5L12.8 10"/><path d="M7 10h10l2 4-1 6.500H6L5 14z"/><path d="M10 15.5v5M14 15.5v5"/>',
  check: '<path d="M5 12l5 5L20 7"/>',
  minus: '<path d="M5 12h14"/>',
  maximize: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  side: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M14 5v14"/>',
  center: '<rect x="3" y="5" width="18" height="14" rx="2"/><rect x="7" y="8.5" width="10" height="7" rx="1"/>',
  rotate: '<g stroke-width="1.6"><rect x="1.4" y="3.2" width="11.3" height="17.6" rx="2.2"/><path d="M5 16.6h4.1M16 12.4h3.3a3.3 3.3 0 0 1 3.3 3.3v1.8a3.3 3.3 0 0 1-3.3 3.3H16"/></g>',
  fullscreen: '<path d="M3 8V6a3 3 0 0 1 3-3h2M16 3h2a3 3 0 0 1 3 3v2M21 16v2a3 3 0 0 1-3 3h-2M8 21H6a3 3 0 0 1-3-3v-2"/>',
  minimize: '<path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  skip: '<path d="M5 5l8 7-8 7zM19 5v14"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  up: '<path d="m5 12 7-7 7 7"/><path d="M12 19V5"/>',
  down: '<path d="m19 12-7 7-7-7"/><path d="M12 5v14"/>',
  square: '<rect width="18" height="18" x="3" y="3" rx="2"/>',
  diamond: '<path d="M12 3l9 9-9 9-9-9z"/>',
  star4: '<path d="M12 3l2 7 7 2-7 2-2 7-2-7-7-2 7-2z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
  contrast: '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3M12 17h.01"/>',
  voice: '<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 10.500v3"/>',
  micOff: '<path d="M9 9.500V11a3 3 0 0 0 4.700 2.460M15 10V6a3 3 0 0 0-5.800-1.050M5.500 11.500a6.500 6.500 0 0 0 10.400 5.200M18.500 11.500a6.500 6.500 0 0 1-.500 2.500M12 18v3M4 4l16 16"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.500 11.500a6.500 6.500 0 0 0 13 0M12 18v3"/>',
  bell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.500 2h-15zM10 21h4"/>',
  camera: '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
  scan: '<path d="M4 8V4h4M16 4h4v4M20 16v4h-4M8 20H4v-4"/><rect x="9" y="9" width="6" height="6" rx="1"/>',
  play: '<path d="M7 4l13 8-13 8z"/>',
  pause: '<path d="M8 5v14M16 5v14"/>',
  speech: '<g><circle cx="7.5" cy="7" r="4.5"/><path d="M1 21.5a6.5 6 0 0 1 13 0"/></g><path d="M16.32 5.21A4.2 4.2 0 0 1 16.32 9.79"/><path d="M19.28 2.09A8.6 8.6 0 0 1 19.28 12.91"/>',
  "speech-off": '<path d="M6.56 2.60A4.5 4.5 0 0 1 11.90 7.94M7.54 11.50A4.5 4.5 0 0 1 3.00 6.96M1.00 21.50A6.5 6 0 0 1 14.00 21.50M16.32 5.21A4.2 4.2 0 0 1 16.32 9.79M19.28 2.09A8.6 8.6 0 0 1 19.28 12.91M3 3L21 21"/>',
  volume: '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M19 5a10 10 0 0 1 0 14"/>',
  "volume-low": '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/>',
  "volume-off": '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="m22 9-6 6M16 9l6 6"/>',
  // 播放器底栏用的实心图标（视频网站的底栏都是实心的：线条的放在画面下面显得单薄）
  "play-solid": '<path fill="currentColor" stroke="none" d="M7.5 4.6c0-.9 1-1.5 1.8-1l10.3 6.6c.7.4.7 1.4 0 1.8L9.3 18.6c-.8.5-1.8-.1-1.8-1z"/>',
  "pause-solid": '<rect fill="currentColor" stroke="none" x="6" y="4.5" width="4" height="15" rx="1.2"/><rect fill="currentColor" stroke="none" x="14" y="4.5" width="4" height="15" rx="1.2"/>',
  "next-solid": '<path fill="currentColor" stroke="none" d="M5 6.2c0-.8.9-1.3 1.6-.9l8.5 5.8c.6.4.6 1.3 0 1.7l-8.5 5.8c-.7.5-1.6 0-1.6-.8z"/><rect fill="currentColor" stroke="none" x="16.5" y="5" width="2.6" height="14" rx="1.2"/>',
  "volume-solid": '<path fill="currentColor" stroke="none" d="M4 9.5h3.2L12 5.3c.6-.5 1.5-.1 1.5.7v12c0 .8-.9 1.2-1.5.7L7.2 14.5H4c-.6 0-1-.4-1-1v-3c0-.6.4-1 1-1z"/><path d="M16.2 8.7a4.6 4.6 0 0 1 0 6.6M18.8 6.2a8.2 8.2 0 0 1 0 11.6"/>',
  "volume-low-solid": '<path fill="currentColor" stroke="none" d="M4 9.5h3.2L12 5.3c.6-.5 1.5-.1 1.5.7v12c0 .8-.9 1.2-1.5.7L7.2 14.5H4c-.6 0-1-.4-1-1v-3c0-.6.4-1 1-1z"/><path d="M16.2 8.7a4.6 4.6 0 0 1 0 6.6"/>',
  "volume-off-solid": '<path fill="currentColor" stroke="none" d="M4 9.5h3.2L12 5.3c.6-.5 1.5-.1 1.5.7v12c0 .8-.9 1.2-1.5.7L7.2 14.5H4c-.6 0-1-.4-1-1v-3c0-.6.4-1 1-1z"/><path d="m22 9.5-5 5M17 9.5l5 5"/>',
  read: '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>',
  auto: '<path d="M3.5 12a8.5 8.5 0 1 0 2.5-6"/><path d="M3 3v4.5h4.5"/><path d="M12 8v4l3 2"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  flask: '<path d="M9 3h6M10 3v6L4.5 18.5A1.7 1.7 0 0 0 6 21h12a1.7 1.7 0 0 0 1.5-2.5L14 9V3"/><path d="M7 15h10"/>',
  alert: '<path d="M12 3L2 20h20z"/><path d="M12 10v4M12 17h.01"/>',
  grip: '<path d="M9 6h.01M15 6h.01M9 12h.01M15 12h.01M9 18h.01M15 18h.01" stroke-width="3"/>',
  chevron: '<path d="M6 9l6 6 6-6"/>',
  link: '<path d="M9 7H6a5 5 0 0 0 0 10h3M15 7h3a5 5 0 0 1 0 10h-3M8 12h8"/>',
  octagon: '<path d="M8 2h8l6 6v8l-6 6H8l-6-6V8z"/><path d="M12 8v5M12 16h.01"/>',
  layers: '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
  audit: '<path d="M3 6l2 2 3-3M3 13l2 2 3-3M11 7h10M11 14h10M11 20h10"/>',
  video: '<rect x="2" y="6" width="14" height="12" rx="2"/><path d="M16 10l6-3v10l-6-3z"/>',
  folder: '<path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h9A1.5 1.5 0 0 1 21 9.5v8A1.5 1.5 0 0 1 19.5 19h-15A1.5 1.5 0 0 1 3 17.5z"/>',
  terminal: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7.5 9.5l3 2.5-3 2.5"/><path d="M13 15h4"/>',
  puzzle: '<path d="M15.4 4.4a1 1 0 0 0 1.7-.5 2.5 2.5 0 1 1 3 3 1 1 0 0 0-.5 1.7l1.7 1.7a2.4 2.4 0 0 1 0 3.4l-1.7 1.7a1 1 0 0 1-1.7-.5 2.5 2.5 0 1 0-3 3 1 1 0 0 1 .5 1.7l-1.7 1.7a2.4 2.4 0 0 1-3.4 0l-1.7-1.7a1 1 0 0 0-1.7.5 2.5 2.5 0 1 1-3-3 1 1 0 0 0 .5-1.7l-1.7-1.7a2.4 2.4 0 0 1 0-3.4l1.7-1.7a1 1 0 0 1 1.7.5 2.5 2.5 0 1 0 3-3 1 1 0 0 1-.5-1.7l1.7-1.7a2.4 2.4 0 0 1 3.4 0z"/>',
  plug: '<path d="M9 2v6M15 2v6M6 8h12v3a6 6 0 0 1-12 0zM12 17v5"/>',
  sliders: '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
  send: '<path d="M22 2L11 13M22 2l-7 20-4-9-9-4z"/>',
  page: '<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5"/>',
  refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/>',
  mask: '<path d="M5 4.5c4.3 1.6 9.7 1.6 14 0V11a7 7 0 0 1-14 0z"/><path d="M8.3 10.2c.8-.6 1.6-.6 2.4 0M13.3 10.2c.8-.6 1.6-.6 2.4 0M9.5 14.2c1.5 1.3 3.5 1.3 5 0"/>',
  star: '<path d="M12 3.500l2.650 5.370 5.930.860-4.290 4.180 1.010 5.900L12 17.020l-5.300 2.790 1.010-5.900-4.290-4.180 5.930-.860z"/>',
  spark: '<path fill="currentColor" stroke="none" d="M12 2c.8 5.6 3.4 9.2 10 10-6.6.8-9.2 4.4-10 10-.8-5.6-3.4-9.2-10-10 6.6-.8 9.2-4.4 10-10z"/>',
  brain: '<path d="M12 5a3 3 0 1 0-5.997.125 4 4 0 0 0-2.526 5.77 4 4 0 0 0 .556 6.588A4 4 0 1 0 12 18Z"/><path d="M12 5a3 3 0 1 1 5.997.125 4 4 0 0 1 2.526 5.77 4 4 0 0 1-.556 6.588A4 4 0 1 1 12 18Z"/><path d="M15 13a4.5 4.5 0 0 1-3-4 4.5 4.5 0 0 1-3 4"/><path d="M17.599 6.5a3 3 0 0 0 .399-1.375"/><path d="M6.003 5.125A3 3 0 0 0 6.401 6.5"/><path d="M3.477 10.896a4 4 0 0 1 .585-.396"/><path d="M19.938 10.5a4 4 0 0 1 .585.396"/><path d="M6 18a4 4 0 0 1-1.967-.516"/><path d="M19.967 17.484A4 4 0 0 1 18 18"/>',
  workflow: '<rect x="3" y="3" width="6" height="6" rx="1.5"/><rect x="15" y="15" width="6" height="6" rx="1.5"/><path d="M9 6h4a3 3 0 0 1 3 3v6"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/>',
  braces: '<path d="M8 4c-2 0-3 1-3 3v2c0 1-1 3-2 3 1 0 2 2 2 3v2c0 2 1 3 3 3M16 4c2 0 3 1 3 3v2c0 1 1 3 2 3-1 0-2 2-2 3v2c0 2-1 3-3 3"/>',
  loop: '<path d="M17 2l4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4M21 13v2a3 3 0 0 1-3 3H3"/>',
  window: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/>',
  screen: '<rect x="3" y="4" width="18" height="12.5" rx="2"/><path d="M12 16.5V20M8.5 20h7"/><path d="M10.5 8l4 2.250-4 2.250z"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  pencil: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M14 6l4 4"/>',
  edit: '<path d="M4 6h11M4 12h7M4 18h4"/><path d="M19.4 10.6a1.9 1.9 0 0 1 2.7 2.7L15 20.4l-3.4.9.9-3.4z"/>',
  more: '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>',
  copy: '<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>',
  move: '<path d="M5 9l-3 3 3 3M9 5l3-3 3 3M15 19l-3 3-3-3M19 9l3 3-3 3M2 12h20M12 2v20"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
  logo: '<path d="M7 8l-3 4 3 4M17 8l3 4-3 4M14 5l-4 14"/>',
  download: '<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>',
  upload: '<path d="M12 21V9M7 14l5-5 5 5M5 3h14"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  wifi: '<path d="M2.5 9a14 14 0 0 1 19 0M5.500 12.500a9.500 9.500 0 0 1 13 0M8.500 16a5 5 0 0 1 7 0"/><path d="M12 19.500h.01"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
  bug: '<path d="M8.5 2.5l1.9 1.9M15.5 2.5l-1.9 1.9"/><path d="M8.5 8V7a3.5 3.5 0 0 1 7 0v1"/><path d="M12 20.5a6 6 0 0 1-6-6V12a4 4 0 0 1 4-4h4a4 4 0 0 1 4 4v2.5a6 6 0 0 1-6 6zM12 20.5V12"/><path d="M6 11L3 8.5M18 11l3-2.5M6 14.5H2M18 14.5h4M7 18l-3 2.5M17 18l3 2.5"/>',
  chat: '<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>',
  replay: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',  // 照存好的工作流再做一遍
};

// 音频焦点：这一页有视频正在出声地放着（视频页的播放器、核对剪辑），后台的操作音、提示音先不响；视频停了、关了照常
function mediaPlaying() {
  return [...document.querySelectorAll("video, audio")].some((m) => !m.paused && !m.ended && !m.muted && m.volume > 0);
}

function icon(name, cls = "") {
  return `<svg class="icon ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICON_PATHS[name] || ""}</svg>`;
}

// 空图占位：哪里缺画面都用它。不定大小，铺满外面的盒子；图标和字跟着盒子的短边缩放，太小只留图标（style.css .empty-pic）
function emptyPic(label = "没有画面") {
  return `<span class="empty-pic" role="img" aria-label="${escapeHtml(label)}"><span>${icon("image")}<small>${escapeHtml(label)}</small></span></span>`;
}

// 静态 HTML 里写 <i data-icon="xxx"></i>，页面加载时替换成 SVG
function hydrateIcons(root = document) {
  $$("i[data-icon]", root).forEach((el) => {
    el.outerHTML = icon(el.dataset.icon, el.className);
  });
}

// ---------------- 主题 ----------------
// 偏好：dark（默认）/ light / system。<head> 里的内联脚本已在首帧前设好 data-theme，这里负责切换和跟随系统。

const Theme = {
  pref: "dark",
  apply() {
    // 手机 App 里问壳子：有的网页内核不报系统的深浅
    this.paint(this.pref === "system" ? window.CwShell?.dark?.() ?? matchMedia("(prefers-color-scheme: dark)").matches : this.pref !== "light");
  },
  paint(dark) {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    document.dispatchEvent(new CustomEvent("themechange"));
  },
  set(pref) {
    this.pref = pref;
    try { localStorage.setItem("cw.theme", pref); } catch {}
    this.apply();
  },
  init() {
    try { this.pref = localStorage.getItem("cw.theme") || "dark"; } catch {}
    this.apply();
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
      if (this.pref === "system") this.apply();
    });
  },
};

// ---------------- 请求 / 提示 ----------------

// body 是 File / Blob 时原样上传（导入平台包），否则按 JSON 发
// 连不上后台（终端里的程序关了）：fetch 只给一句 Failed to fetch
const OFFLINE = "连不上程序后台：确认终端里的 uv run cyber-worker studio 还开着，再刷新页面";
async function api(method, url, body) {
  const raw = body instanceof Blob;
  const res = await fetch(url, {
    method,
    headers: body === undefined ? {} : { "Content-Type": raw ? "application/octet-stream" : "application/json" },
    body: body === undefined || raw ? body : JSON.stringify(body),
  }).catch(() => { throw new Error(OFFLINE); });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    let msg = data.detail ?? res.statusText;
    if (Array.isArray(msg)) msg = msg.map((e) => `${(e.loc || []).join(".")}: ${e.msg}`).join("；");
    // 前端是新的、后台还是升级前的旧进程（没重启）：说人话
    if (res.status === 404 && msg === "Not Found") msg = "程序后台还是旧版本：在终端里按 Ctrl+C 关掉，再运行 uv run cyber-worker studio";
    throw new Error(msg);
  }
  return data;
}

function toastBox() {
  let box = $(".toasts");
  if (!box) {
    box = document.createElement("div");
    box.className = "toasts";
    box.setAttribute("role", "status");
    box.popover = "manual";
    document.body.append(box);
  }
  try {  // 每次都挪到最顶层的最上面：之后打开的对话框、全屏也盖不住它
    if (box.matches(":popover-open")) box.hidePopover();
    box.showPopover();
  } catch {}
  return box;
}

// kind：true / "error" = 出错了（红色 ⚠）；"info" = 告诉你接下来怎么做（ⓘ）；其他 = 做完了（✓）。
// 停留时间按字数算，长的也读得完（中文大约每秒 6 个字）；鼠标放上去不消失
// action：{label, command, args}，提示后面带一个按钮（比如「撤销」），点了跑那条命令、提示收起；只在这个页面里做的事给 run 函数；ms = 停多久
function toast(msg, kind = false, action = null) {
  const error = kind === true || kind === "error";
  const box = toastBox();
  const el = document.createElement("div");
  el.className = "toast" + (error ? " error" : kind === "info" ? " info" : "");
  el.innerHTML = icon(error ? "alert" : kind === "info" ? "info" : "check") + `<span>${escapeHtml(msg)}</span>`
    + (action ? `<button class="toast-act" type="button" ${action.run ? `data-ui="view"` : `data-command="${escapeHtml(action.command)}" data-args="${escapeHtml(JSON.stringify(action.args || {}))}"`}>${escapeHtml(action.label)}</button>` : "");
  el.querySelector(".toast-act")?.addEventListener("click", () => { action.run?.(); setTimeout(() => el.remove(), 0); });
  box.append(el);
  while (box.children.length > 4) box.firstChild.remove();
  const ms = action?.ms || Math.min(15000, Math.max(error || action ? 6000 : 2600, String(msg).length * 170));
  let timer = setTimeout(() => el.remove(), ms);
  el.addEventListener("mouseenter", () => clearTimeout(timer));
  el.addEventListener("mouseleave", () => { timer = setTimeout(() => el.remove(), 2000); });
}

// 删了能撤销的：点一下就做，提示里带「撤销」（got = 后台命令回的 {say, undo}；没有 undo 就只弹提示）
function undoToast(got, msg) {
  toast(msg || got?.say || "删掉了", false, got?.undo ? { command: "action.undo", args: { id: got.undo }, label: "撤销" } : null);
}

// 出错统一弹提示，返回 undefined
async function attempt(fn) {
  try {
    return await fn();
  } catch (e) {
    toast(e.message || String(e), true);
  }
}

// 页面是不是旧的：studio 的前端文件改过（升级、改了代码）而这个页面没刷新。
// 第一次问到的指纹当作页面自己的；之后每次连上、切回这个标签页时再问一次，不一样就刷新。
// canReload()：页面上有要保住的东西（没保存的修改、撤销记录、正在录制 / 执行）时返回 false，改成提示用户自己点；
// beforeReload()：用户点「刷新」时先做的事（编辑页：把没保存的修改写回）
const Build = {
  id: null,
  canReload: () => true,
  beforeReload: async () => true,
  noticed: false,
  async check() {
    const r = await fetch("/api/build", { cache: "no-store" }).then((x) => x.json()).catch(() => null);
    if (!r?.build) return;
    if (this.id === null) this.id = r.build;
    if (r.build === this.id) return;
    if (this.canReload()) return location.reload();
    if (!this.noticed) {
      this.noticed = true;
      reloadNotice();
    }
  },
};
document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && Build.check());

// 不会自己消失的提示：页面旧了，点一下刷新
function reloadNotice() {
  const el = document.createElement("div");
  el.className = "toast";
  el.innerHTML = `${icon("info")}<span>程序更新了，这个页面还是旧版本。点「刷新」换成新的（修改会先保存，撤销记录会清空）</span>
    <button type="button" class="btn sm primary" data-ui="nav">刷新</button>`;
  el.querySelector("button").addEventListener("click", async () => {
    if (await Build.beforeReload()) location.reload();
  });
  toastBox().append(el);
}

// ---------- 「点外面」的统一规则：按下和松开都在外面才算 ----------
// 在弹窗 / 菜单里面按下、拖到外面才松开，浏览器也会发一次 click（落在两者共同的外层，比如遮罩上），那不算点外面。
// 所以记下每次按下时的位置，判断「点外面」时两头都看。
const Press = { path: [] };
document.addEventListener("pointerdown", (e) => { Press.path = e.composedPath(); }, true);
const inPath = (path, sel) => path.some((el) => el instanceof Element && (typeof sel === "string" ? el.matches(sel) : el === sel));
// 这次点击是不是点在 sel（选择器或元素）外面：按下和松开都不在它里面
function clickedOutside(e, sel) {
  return !inPath(e.composedPath(), sel) && !inPath(Press.path, sel);
}
// 点的是遮罩（弹窗外面的暗处）：按下和松开都直接落在遮罩元素本身
function backdropClick(e, mask) {
  return e.target === mask && Press.path[0] === mask;
}

// ---------- 夜间免打扰 ----------
const quietNow = () => typeof Settings !== "undefined" && !!Settings.data?.quiet_now;
// 助手自己的声音现在能不能响：「助手音效」开着、不在免打扰、没在看视频
const assistantSoundOn = () => !quietNow() && !mediaPlaying() && (typeof Settings === "undefined" || Settings.data?.assistant_sounds !== false);
// 播放器：免打扰时默认静音，点喇叭只让正在放的这个出声（不改存着的偏好）；到点静音，结束时照 prefers() 恢复
function quietVideo(v, prefers) {
  let was = quietNow();
  if (was) v.muted = true;
  const follow = () => {
    if (!v.isConnected) return document.removeEventListener("settings", follow);
    if (was === quietNow()) return;
    was = !was;
    v.muted = was || prefers();
  };
  document.addEventListener("settings", follow);
}

// 用到才加载的脚本：同一个只加载一次；没加载出来下次再试
const loadScript = (() => {
  const got = {};
  return (src) => got[src] ||= document.querySelector(`script[src="${src}"]`) ? Promise.resolve() : new Promise((ok, bad) => {
    const s = Object.assign(document.createElement("script"), { src });
    s.onload = () => ok();
    s.onerror = () => { delete got[src]; s.remove(); bad(new Error("播放器没加载出来，再点一次试试")); };
    document.head.append(s);
  });
})();

// ---------- 悬停提示：元素上写 data-tip="…" 就有，全站一个样子 ----------
// 停 DELAY 才出（划过不闪）；刚看过一个提示，移到下一个马上出。默认在下面，下面放不下翻到上面；左右贴边往里挪，尖角仍指着元素。
const Tip = {
  DELAY: 300, WARM: 500, GAP: 9, EDGE: 8,
  el: null, at: null, timer: 0, hiddenAt: 0,
  box() {
    if (!this.el) { this.el = document.createElement("div"); this.el.className = "tip"; this.el.setAttribute("role", "tooltip"); }
    return this.el;
  },
  show(target) {
    const text = target.dataset.tip;
    if (!text || !target.isConnected) return this.hide();
    this.at = target;
    const tip = this.box();
    tip.textContent = text;
    const host = target.closest("dialog[open]") || document.body;  // 模态弹窗在顶层，挂在 body 上会被它盖住
    if (tip.parentNode !== host) host.append(tip);
    const t = target.getBoundingClientRect(), r = tip.getBoundingClientRect();
    const x = Math.min(Math.max(this.EDGE, t.left + t.width / 2 - r.width / 2), innerWidth - r.width - this.EDGE);
    const up = t.bottom + this.GAP + r.height > innerHeight - this.EDGE && t.top - this.GAP - r.height > this.EDGE;
    tip.style.left = `${x}px`;
    tip.style.top = `${up ? t.top - this.GAP - r.height : t.bottom + this.GAP}px`;
    tip.style.setProperty("--ax", `${Math.min(Math.max(10, t.left + t.width / 2 - x), r.width - 10)}px`);
    tip.classList.toggle("up", up);
    tip.classList.add("on");
  },
  hide() {
    clearTimeout(this.timer);
    if (this.at) this.hiddenAt = Date.now();
    this.at = null;
    this.el?.classList.remove("on");
  },
  // 提示里的字变了（比如点一下切换了状态）：正在显示的跟着换
  refresh(target) { if (this.at && this.at === target) this.show(target); },
};
document.addEventListener("mouseover", (e) => {
  const target = e.target.closest?.("[data-tip]");
  if (target === Tip.at) return;
  Tip.hide();
  if (!target) return;
  const warm = Date.now() - Tip.hiddenAt < Tip.WARM;
  Tip.timer = setTimeout(() => Tip.show(target), warm ? 0 : Tip.DELAY);
});
document.addEventListener("mouseout", (e) => {
  const from = e.target.closest?.("[data-tip]");
  if (from && !from.contains(e.relatedTarget)) Tip.hide();
});
for (const kind of ["pointerdown", "keydown", "wheel"]) document.addEventListener(kind, () => Tip.hide(), true);
addEventListener("scroll", () => Tip.hide(), true);
addEventListener("blur", () => Tip.hide());

// onOpen：每次（重新）连上时调用。断线期间的事件会丢，调用方应借此跟服务端对一次状态
// 页面上的各个部分（页面自己、助手窗、角色成长）共用一条 WebSocket：第一次调用时连上，之后的只登记自己的回调
const Events = { listeners: [], opens: [], ws: null };
function connectEvents(onEvent, onOpen) {
  Events.listeners.push(onEvent);
  if (onOpen) Events.opens.push(onOpen);
  if (Events.ws) return;
  const proto = location.protocol === "https:" ? "wss" : "ws";
  let retry = 500;
  const open = () => {
    const ws = Events.ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      Events.listeners.forEach((fn) => { try { fn(ev); } catch (e) { console.error(e); } });
    };
    ws.onopen = () => {
      retry = 500;
      Build.check();
      Events.opens.forEach((fn) => { try { fn(); } catch (e) { console.error(e); } });
    };
    ws.onclose = () => { Events.lost?.(); setTimeout(open, (retry = Math.min(retry * 2, 8000))); };
  };
  open();
}

// 命令（docs/commands.md）：按钮写 data-command="编号"（参数 data-args='{"size":"side"}'），点了和助手说话走同一条。
// 页面命令在这里登记做法（Commands.on(id, (args, el) => …)，el 是点的那个按钮，助手发来的是 null）；
// 没登记做法的就是后台命令（POST /api/commands/run）。后台发来的页面命令（助手说「全屏」）由一个标签页做：
// 有焦点的马上做，看得见的稍等，藏着的再等（都一样就最近用过的先），先在 localStorage 占住这次的编号（idempotency key），
// 别的标签页就不做了。带 home 的（放视频）是要给你看的：你正看着的标签页不在那一页就自己跳过去，加载完再做（resume）；
// 不带的，这一页没有做法就马上说一声（miss），后台不用干等。
// 按钮上还能写：data-confirm="确认删除？"（点两次才做）、data-toast（做完把回的那句弹出来）。
// 开关、下拉框（input / select / textarea）写 data-command 的在 change 时做，参数里带 value（开关是 true / false）。
// 纯界面的按钮（关掉、展开、翻页、在表单里先选着）不写命令，写 data-ui="为什么"（契约测试认这两种）。
const PENDING = "cw.cmd.pending", PENDING_MS = 12000;  // 和 bridge.MOVE_WAIT 一样长：过了后台就不等了
const TAB_ID = Math.random().toString(36).slice(2);
const inFront = () => { try { localStorage.setItem("cw.tab.front", TAB_ID); } catch { /* 记不住就算了 */ } };
addEventListener("focus", inFront);
if (document.hasFocus()) inFront();
const Commands = {
  handlers: {},
  on(id, fn) { this.handlers[id] = fn; },
  async run(id, args = {}, el = null) {
    const fn = this.handlers[id];
    if (fn) return fn(args, el);
    return this.server(id, args);
  },
  async server(id, args = {}) { return (await this.call(id, args)).say; },
  call(id, args = {}) { return api("POST", "/api/commands/run", { id, args }); },  // {say, data}
  claim(key) {
    const k = `cw.cmd.${key}`;
    if (localStorage.getItem(k)) return false;
    localStorage.setItem(k, String(Date.now()));
    setTimeout(() => localStorage.removeItem(k), 60000);
    return true;
  },
  urgency: {},  // 命令 → () => 等几毫秒再抢：不看谁在前面、看谁手上有要管的东西（正在放的播放器先）
  ready: null,  // 这一页的数据读好了（Promise）：刚跳过来的命令等它
  turn() {
    if (document.hasFocus()) return 0;
    let last = false;
    try { last = localStorage.getItem("cw.tab.front") === TAB_ID; } catch { /* 没有记录就只看看不看得见 */ }
    return (document.visibilityState === "visible" ? 150 : 400) - (last ? 75 : 0);
  },
  async remote(ev) {
    const fn = this.handlers[ev.id];
    if (ev.home && new URLSearchParams(location.search).has("cover")) {  // 全屏直播窗盖着屏幕：让开，由浏览器里的标签页做
      window.webkit?.messageHandlers?.cover?.postMessage("close");
      return;
    }
    if (!fn && !ev.home) { api("POST", "/api/commands/miss", { key: ev.key }).catch(() => {}); return; }
    const wait = this.urgency[ev.id] ? this.urgency[ev.id]() : this.turn();
    if (wait) await new Promise((r) => setTimeout(r, wait));
    if (!this.claim(ev.key)) return;
    if (fn) return this.perform(ev);
    sessionStorage.setItem(PENDING, JSON.stringify({ key: ev.key, id: ev.id, args: ev.args, at: Date.now() }));
    await api("POST", "/api/commands/moving", { key: ev.key }).catch(() => {});
    location.href = `/${ev.home}`;
  },
  // 上一页接下、跳过来做的那一条
  async resume() {
    let ev = null;
    try { ev = JSON.parse(sessionStorage.getItem(PENDING)); sessionStorage.removeItem(PENDING); } catch { /* 没有 */ }
    if (!ev) return;
    setTimeout(() => localStorage.removeItem(`cw.cmd.${ev.key}`), 60000);  // 占住编号的那一页已经不在了
    if (Date.now() - ev.at < PENDING_MS) await this.perform(ev);
  },
  async perform(ev) {
    const fn = this.handlers[ev.id];
    let body = { key: ev.key, ok: true, say: "" };
    try { await this.ready; body.say = String((await fn(ev.args || {}, null)) || ""); } catch (e) { body = { key: ev.key, ok: false, error: e.message || String(e) }; }
    await api("POST", "/api/commands/ack", body).catch(() => {});
    this.after?.();
    this.after = null;
  },
};
function commandArgs(el) {
  let args = {};
  try { args = el.dataset.args ? JSON.parse(el.dataset.args) : {}; } catch { /* 写错了就不带参数 */ }
  if (el.matches("input, select, textarea")) args.value = el.type === "checkbox" ? el.checked : el.type === "number" ? Number(el.value) : el.value;
  return args;
}
// 做完在按钮上发 cw:command（{id, say, data}，冒泡）：聊天卡片这类自己管小状态的跟着改（撤销过、重下的那一行）
// 连点：同一个命令、同样的参数还没做完，再点不重复做（所有按钮都从这里走，不用各自防）
function runFrom(el) {
  const id = el.dataset.command, args = commandArgs(el);
  const go = () => singleFlight(`${id} ${JSON.stringify(args)}`, () => act(id, args, el));
  if (el.dataset.confirm) confirmClick(el, el.dataset.confirm, go);
  else go();
}
function act(id, args, el) {
  return Promise.resolve(Commands.handlers[id] ? Commands.run(id, args, el).then((say) => ({ say })) : Commands.call(id, args))
    .then((got) => {
      if (got?.say && el.dataset.toast !== undefined) toast(got.say);
      el.dispatchEvent(new CustomEvent("cw:command", { bubbles: true, detail: { id, ...got } }));
    })
    .catch((err) => toast(err.message || String(err), true));
}
document.addEventListener("click", (e) => {
  const b = e.target.closest?.("[data-command]");
  if (!b || b.disabled || b.getAttribute("aria-disabled") === "true" || b.matches("input, select, textarea")) return;  // 灰着的（留着悬停提示）不做
  runFrom(b);
});
document.addEventListener("change", (e) => {
  const b = e.target.closest?.("[data-command]");
  if (!b || b.disabled || !b.matches("input, select, textarea")) return;
  runFrom(b);
});
Commands.on("monitor.pause_all", async (args) => {
  toast(await Commands.server("monitor.pause_all", args), "info",
    args.paused ? { command: "monitor.pause_all", args: { paused: false }, label: "撤销" } : null);
  Watching.refresh();
  return "";
});
// 打开某个页面：先回执再跳（跳走以后回不了）
Commands.on("page.go", ({ url }) => {
  if (!/^\/(?!\/)/.test(url)) throw new Error("只能打开工作室里的页面");
  if (location.pathname + location.search !== url) Commands.after = () => { location.href = url; };
  return "";
});
// 链接带 ?settings=llm：直接打开设置的那一栏（桌面应用用）
addEventListener("load", () => {
  const q = new URLSearchParams(location.search);
  if (!q.has("settings") || typeof Settings === "undefined") return;
  Settings.open(q.get("settings"));
  q.delete("settings");
  history.replaceState(null, "", location.pathname + (q.size ? `?${q}` : ""));
});
Commands.on("page.open", ({ page, section, feature }) => {
  if (page === "settings") {
    if (typeof Settings === "undefined") throw new Error("这一页打不开设置");
    Settings.open(section, feature);
    return "打开了设置";
  }
  const path = `/${page}`;
  if (location.pathname !== path) Commands.after = () => { location.href = path; };
  return "";
});
if (location.pathname !== "/scene" && location.pathname !== "/m") connectEvents((ev) => { if (ev.type === "command") Commands.remote(ev); });  // 录像用的场景页、手机上的小窗不代电脑做页面命令
addEventListener("load", () => Commands.resume());

// 一句回话里 [表情包] 那个位置放图（cls 是图的样式）；没配上图就去掉这个位置，空行并成一行
const STICKER_SLOT = "[表情包]";  // 和 engine/humanize.STICKER_MARK 一样
function replyHtml(text, stk, cls) {
  const img = stk?.src ? `<img class="${cls}" alt="${escapeHtml(stk.alt || "表情包")}" src="${escapeHtml(stk.src)}" onerror="this.remove()">` : "";  // 换好字的图只在内存里：重启以后取不到就不显示
  const parts = String(text || "").split(STICKER_SLOT).map((x) => escapeHtml(x.replace(/\s+/g, " ").trim()));
  return parts.reduce((html, x, i) => html + (i ? img : "") + x, "") + (img && !String(text || "").includes(STICKER_SLOT) ? img : "");
}
// 给人看的文件大小，全站一个写法（Python 那边是 engine/units.file_size，规则一样）：
// 单位跟着大小走，满 1 GB 写 GB、满 1 MB 写 MB……（1024 进位）；不到 10 留一位小数（3.2 GB），10 以上取整（386 MB）
function fileSize(n) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = Math.max(0, Number(n) || 0), u = 0;
  while (Math.round(v) >= 1024 && u < units.length - 1) { v /= 1024; u++; }
  if (!u) return `${Math.round(v)} B`;
  return `${v < 10 ? Math.round(v * 10) / 10 : Math.round(v)} ${units[u]}`;
}

// 等多久再发：0.3 → 「约 20 秒后」，3 → 「3 分钟后」
const waitText = (min) => (min < 1 ? `约 ${Math.max(10, Math.round(min * 6) * 10)} 秒后` : `${min} 分钟后`);

// 给人看的大数：12345 → 1.2 万，不用千分位逗号
function shortCount(n) {
  for (const [size, unit] of [[1e8, " 亿"], [1e4, " 万"]]) if (n >= size) return `${(n / size).toFixed(1).replace(/\.0$/, "")}${unit}`;
  return String(n);
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

// 两次点击确认（不用 confirm() 弹窗）
function confirmClick(btn, text, action) {
  if (btn.dataset.armed) {
    delete btn.dataset.armed;
    btn.classList.remove("armed");
    btn.innerHTML = btn.dataset.label;
    action();
    return;
  }
  btn.dataset.armed = "1";
  btn.dataset.label = btn.innerHTML;
  btn.classList.add("armed");
  btn.innerHTML = escapeHtml(text);
  const disarm = () => {
    document.removeEventListener("pointerdown", away, true);
    if (!btn.dataset.armed) return;
    delete btn.dataset.armed;
    btn.classList.remove("armed");
    btn.innerHTML = btn.dataset.label;
  };
  const away = (e) => { if (!btn.contains(e.target)) disarm(); };  // 点别处 = 取消
  document.addEventListener("pointerdown", away, true);
  setTimeout(disarm, 4000);
}

// 快捷键显示：Windows 写 Ctrl+Alt+R，macOS 用 ⌃⌥⇧⌘ 符号
const IS_MAC = /Mac/i.test(navigator.platform || navigator.userAgent);
// 浏览器的 KeyboardEvent.code → 按键名（和 pynput / 配置里的写法一样）。录全局快捷键（settings.js）和录按键步骤（editor.js）共用，
// 各自再补自己才认的几个键：快捷键多认 Insert、Pause 这些，按键步骤多认 Esc（录快捷键时 Esc 是取消）和括号
const KEY_CODE_NAMES = {
  Space: "space", Enter: "enter", Tab: "tab", Backspace: "backspace", Delete: "delete",
  Home: "home", End: "end", PageUp: "page_up", PageDown: "page_down",
  ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right",
  Period: ".", Comma: ",", Minus: "-", Equal: "=", Slash: "/", Semicolon: ";", Backquote: "`",
};

// 同一个应用总是同一个颜色（工作流选择框、应用页的小方块）
function hueOf(text) {
  let h = 0;
  for (const ch of text || "") h = (h * 31 + ch.codePointAt(0)) % 360;
  return h;
}

// 颜色按应用目录名（不会变）；字取显示的名字的头一个字（钉钉 → 钉，不是目录名 dingtalk 的 D）
function avatar(platform, cls = "", label = platform) {
  return `<span class="mp-avatar ${cls}" style="--h:${hueOf(platform)}">${escapeHtml(([...(label || "?")][0] || "?").toUpperCase())}<img class="app-icon" src="/api/app-icon/${encodeURIComponent(platform)}" alt="" draggable="false"></span>`;
}
// 没有图标（404）就去掉图片，露出下面的文字头像。error 不冒泡，要在捕获阶段听
document.addEventListener("error", (e) => { if (e.target.classList?.contains("app-icon")) e.target.remove(); }, true);

// 把 .cwpack 拖进页面就导入（应用页、工作流设计页；步骤列表里拖动排序不是文件，不受影响）
function dropPacks(importPack) {
  const layer = $("#drop-overlay");
  const hasFile = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  let depth = 0;  // 进出子元素会各报一次：数着，回到 0 才是真离开
  const over = (n) => { depth = Math.max(0, n); layer.hidden = !depth; };
  document.addEventListener("dragenter", (e) => { if (hasFile(e)) over(depth + 1); });
  document.addEventListener("dragleave", (e) => { if (hasFile(e)) over(depth - 1); });
  document.addEventListener("dragover", (e) => { if (hasFile(e)) e.preventDefault(); });
  document.addEventListener("drop", (e) => {
    if (!hasFile(e)) return;
    e.preventDefault();
    over(0);
    const file = e.dataTransfer.files[0];
    if (!file) return;
    if (/\.(cwpack|zip)$/i.test(file.name)) importPack(file);
    else toast("这里只收应用包（.cwpack）。想给助手看，拖进助手窗里", "info");  // 照片没对准助手窗，松在了页面上
  });
}

// 导出一个应用的全部工作流（.cwpack）：工作流设计页、应用页共用
async function exportPack(platform) {
  const res = await fetch(`/api/packs/${encodeURIComponent(platform)}`);
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await res.blob());
  a.download = `${platform}.cwpack`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  toast(`已导出「${decodeURIComponent(res.headers.get("X-Pack-Title") || platform)}」的应用包 ${platform}.cwpack`);
  if (res.headers.get("X-Pack-Screenshots") === "1") {
    toast("包里含有录制时的窗口截图（可能有聊天内容），分享前请确认；不想带可以在设置 › 录制与执行里关掉", "info");
  }
}

// 命令 app.export：应用包在浏览器里下载（哪一页都能做）
Commands.on("app.export", async ({ app }) => {
  const one = (await api("GET", "/api/apps")).find((a) => a.platform === app || a.title === app);
  if (!one) throw new Error(`没有叫「${app}」的应用`);
  await exportPack(one.platform);
  return `导出了「${one.title}」的应用包`;
});

function prettyKey(combo) {
  if (!combo) return "";
  const mac = { ctrl: "⌃", alt: "⌥", shift: "⇧", cmd: "⌘" };
  const win = { ctrl: "Ctrl", alt: "Alt", shift: "Shift", cmd: "Win" };
  const parts = combo.toLowerCase().split("+").map((k) =>
    (IS_MAC ? mac : win)[k] || (k.length === 1 ? k.toUpperCase() : k[0].toUpperCase() + k.slice(1)));
  return parts.join(IS_MAC ? "" : "+");
}

// 第几步：延迟不算「步」（它不操作窗口），动作按顺序 1、2、3…；延迟返回 null。
// 和步骤编号一致：动作 s01、s02…，延迟 d01、d02…（服务端 Workflow.renumber）
function actionNo(steps, i) {
  if (!steps[i] || steps[i].action === "wait") return null;
  let n = 0;
  for (let k = 0; k <= i; k++) if (steps[k].action !== "wait") n++;
  return n;
}

// 输入、按键没有位置，打进当前有焦点的地方：就是它前面最近的那次点击（同一个窗口）点中的地方。
// 返回那次点击的下标，找不到返回 -1。只用于显示，执行照旧是打进当前焦点
function focusClick(steps, i) {
  const win = steps[i]?.win || null;
  for (let k = i - 1; k >= 0; k--) {
    const s = steps[k];
    if ((s.win || null) === win && s.action === "click" && s.x != null) return k;
  }
  return -1;
}

const STATUS_TEXT = {
  ok: "成功", aborted: "中止", failed: "失败", skipped: "空跑跳过", cancelled: "急停",
  dry_run_stopped: "空跑完成",
};

// ---------------- 运行结果说人话（审计页用；编辑器的运行面板只用 human 那一句） ----------------

const stepNo = (e) => { const m = /^s(\d+)$/.exec(e.step_id); return m ? +m[1] : null; };
// 执行时你动了鼠标或键盘、程序让给你（runner 记成「中止」）：和急停一样是人为打断，工作流没毛病，不算失败
const userStop = (e) => e.status === "aborted" && /检测到你在用电脑/.test(e.detail || "");

// 程序写的原因 → 一句人话。细节（得分、等了几秒）放在审计页右边的「详细」里。
// 审计里存的是当时的原文，旧写法也要认得
function human(detail) {
  const t = (detail || "")
    .replace(/^[A-Za-z_][\w.]*(Error|Exception|Interrupted|Cancelled)?:\s*/, "")
    .replace(/^窗口校准失败：/, "");
  let m;
  if ((m = /^窗口尺寸校准失败：期望 (\d+)x(\d+)，实际 (\d+)x(\d+)/.exec(t))
    || (m = /^窗口大小调不到录制时的 (\d+)×(\d+)（现在是 (\d+)×(\d+)/.exec(t))) return `窗口尺寸不对（要 ${m[1]}×${m[2]}，实际 ${m[3]}×${m[4]}）`;
  if ((m = /找不到 \S+（标题含「(.+?)」）\s*的窗口/.exec(t))) return `找不到「${m[1]}」窗口`;
  if ((m = /找不到 (\S+?)\s*的窗口/.exec(t))) return `找不到 ${m[1]} 的窗口`;
  if (/没有控制窗口的权限/.test(t)) return "没有控制窗口的权限";
  if ((m = /没能把 (\S+?) 的窗口切到最前面/.exec(t))) return `没能把 ${m[1]} 的窗口切到最前面`;
  if (/没找到要点的目标/.test(t)) return "没找到要点的东西（按钮、头像…）";
  if ((m = /没找到文字「(.+?)」/.exec(t))) return `没找到写着「${m[1]}」的地方`;
  if (/文字识别没装好|没有配置文字识别/.test(t)) return "文字识别用不了";
  if ((m = /^页面不符：期望 (.+?)，/.exec(t))) return `页面对不上：不在「${m[1]}」`;
  if (/没有声明 expected_page|没有 pages\.yaml/.test(t)) return "还没设「在哪个画面执行」";
  if ((m = /^缺少变量：(.+?)(，|$)/.exec(t))) return `缺少变量：${m[1].split(/,\s*|、/).join("、")}`;
  if (/检测到你在用电脑/.test(t)) return "你在用电脑，已停下";
  if (/中文输入法/.test(t)) return "录到的是输入法按键，要改成实际文字";
  if (/窗口已经关了或最小化了/.test(t)) return "窗口已经关了或最小化了";
  if (/^空跑：跳过发送/.test(t)) return "空跑：到「发送」前停下";
  return t;
}

// 出了问题的那一步怎么修：{ text, edit }。edit = 要改工作流（审计页显示「去修改」）；
// 不用改工作流的（你动了鼠标或键盘、窗口没开）只给一句说明。认不出的原因返回 null
function advise(e) {
  const t = e.detail || "";
  const no = stepNo(e) ? `第 ${stepNo(e)} 步` : "这一步";
  if (/用了判断、重复这些控制步骤/.test(t)) return { edit: false, text: "工作流本身没问题，等控制步骤做好就能跑。" };
  if (/没有声明 expected_page|没有 pages\.yaml/.test(t)) {
    return { edit: true, text: `${no}还没设「在哪个画面执行」。打字、发送之前，程序要先认出窗口里一块不会变的区域（锚点，`
      + `比如聊天窗口顶部的名字），确认画面对了才动手，所以停下了。点「去修改」打开${no}，点「自动选一个」，`
      + "或者点「我自己框」在画面上框一块。" };
  }
  if (/^页面不符/.test(t)) {
    return { edit: true, text: "窗口里没认出该有的画面：可能窗口没打开、被别的窗口挡住，或者界面变了。"
      + "先看下面的截图；如果界面确实变了，点「去修改」，点「截图」截一张当前画面，重新框一下这个页面的锚点。" };
  }
  if (/没找到要点的目标/.test(t)) {
    return { edit: true, text: "要点的按钮 / 头像在窗口里没找到：可能换了位置、换了样式，或者还没出现。"
      + `点「去修改」，点「截图」截一张当前画面，给${no}点「重新框选」框住要点的东西；如果它只是出现得慢，把「最多等」调长一点。` };
  }
  if (/没找到文字「/.test(t)) {
    const seen = /画面里最像的是「(.+?)」/.exec(t);
    return { edit: true, text: "要点的那段字在窗口里没找到：可能名字改了、显示不全，或者还没出现（列表没滚到、窗口没切过去）。"
      + (seen ? `画面里最像的是「${seen[1]}」，如果就是它，` : "")
      + `点「去修改」，打开${no}，改「要找的字」，或者点「换一段字」在画面上点它；名字太长显示不全时，打开「更多」勾上「包含就算」；`
      + "如果它只是出现得慢，把「最多等」调长一点。" };
  }
  if (/文字识别没装好|没有配置文字识别/.test(t)) {
    return { edit: false, text: "文字识别没装好：在项目目录运行 uv sync，再重启 studio。" };
  }
  if (/中文输入法/.test(t)) {
    return { edit: true, text: `录制时开着中文输入法，${no}只录到了按键。点「去修改」，把这一步的文字改成实际要输入的内容。` };
  }
  if (/^缺少变量/.test(t)) {
    return { edit: true, text: "执行前要填的变量没填。点「去修改」，在右边「运行」里把变量填上再执行。" };
  }
  if (/窗口尺寸|窗口大小/.test(t)) {
    return { edit: false, text: "窗口大小和录制时不一样，又没能自动调整。把窗口从全屏 / 最大化还原成普通窗口再执行。" };
  }
  if (/没有控制窗口的权限/.test(t)) {
    return { edit: false, text: "程序没有控制窗口的权限：到赛博打工人窗口的「权限」里打开「键鼠控制」，再执行。" };
  }
  if (/找不到 .*窗口|窗口已经关了或最小化了|窗口校准失败|切到最前面/.test(t)) {
    return { edit: false, text: "要操作的窗口没找到，或者没能切到最前面：先把这个程序打开，窗口别最小化，再执行。" };
  }
  if (/检测到你在用电脑/.test(t)) {
    return { edit: false, text: "不用修：执行时你动了鼠标或键盘，程序为了不和你抢，先停下了。执行时别碰鼠标和键盘就行。" };
  }
  return null;
}

// 顶部的小眼睛：正有工作流在自动盯着才显示，点一下全部暂停（提示里能撤销）；没有在盯的、已经暂停的不占地方，
// 要继续去应用页。暂停写进 config.toml，重启也记得。paused / watching 变了发 watch-change，应用页、编辑器跟着重画
const Watching = {
  el: null,
  paused: false,
  count: 0,
  async refresh() {
    let s;
    try { s = await api("GET", "/api/monitors/status"); } catch { return; }
    const changed = s.paused !== this.paused || s.watching !== this.count;
    this.paused = s.paused;
    this.count = s.watching;
    if (!this.el) {
      this.el = document.createElement("button");
      this.el.type = "button";
      this.el.className = "icon-btn watch-now";
      this.el.innerHTML = icon("eye");
      this.el.dataset.command = "monitor.pause_all";
      this.el.dataset.args = JSON.stringify({ paused: true });
      const anchor = document.querySelector("#status, #btn-settings");
      anchor?.parentNode.insertBefore(this.el, anchor);
    }
    this.el.hidden = s.paused || !s.watching;
    this.el.title = `正在自动盯 ${s.watching} 个，点一下全部暂停`;
    this.el.setAttribute("aria-label", this.el.title);
    if (changed) document.dispatchEvent(new Event("watch-change"));
  },
};

// ---------------- 示意小图 ----------------
// 新手引导里一句话配一张小图：一看就知道要做什么（都用设计变量画，深浅色都对）
const Pics = (() => {
  const mini = (body) => `<span class="mini" aria-hidden="true">${body}</span>`;
  const mwin = (body, bodyCls = "") => `<span class="mini-win"><i class="mini-title"></i><span class="mini-body ${bodyCls}">${body}</span></span>`;
  const mline = (w, cls = "") => `<i class="mini-line ${cls}" style="width:${w}%"></i>`;
  const mrow = (cls = "", extra = "") => `<i class="mini-row ${cls}"><i class="mini-av"></i>${mline(55)}${extra}</i>`;
  const fig = (body, cap = "", cls = "") => `<figure class="${cls}">${body}${cap ? `<figcaption>${cap}</figcaption>` : ""}</figure>`;
  const chat = mline(55) + mline(40) + mline(48, "me") + mline(35) + `<i class="mini-input"></i>`;
  const frame = (top, bottom) => `<i class="mini-frame" style="left:12px;right:12px;top:${top}px;bottom:${bottom}px"></i>`;
  return {
    area: () => fig(mini(mwin(chat) + frame(22, 24)), "✓ 框住整片", "good") + fig(mini(mwin(chat) + frame(52, 24)), "✗ 只框一小条", "bad"),
    when: () => fig(mini(mwin(mrow() + mrow("me ring", `<i class="mini-badge"></i>`) + mrow() + mrow()))),
  };
})();

document.addEventListener("DOMContentLoaded", () => {
  hydrateIcons();
  Theme.init();
  if (document.querySelector(".topbar")) {
    Watching.refresh();
    setInterval(() => document.visibilityState === "visible" && Watching.refresh(), 30000);
  }
});

// ---------- 直播推流：直播窗（开播按钮）和设置共用 ----------
// 平台标识：图标库里的官方图标（/api/brand-icon）；没有的（自定义）用通用链接图标
function brandIcon(p, cls) {
  if (!p.icon) return `<span class="${cls} plain" aria-hidden="true">${icon("link")}</span>`;
  return `<span class="${cls}" aria-hidden="true"><img src="/api/brand-icon/${encodeURIComponent(p.icon)}?v=2" alt="" loading="lazy"></span>`;
}
const platLogo = (p) => brandIcon(p, "plat-logo");

// 下拉列表放进可见区域：下面放不下、上面更宽就往上展开（.up），高度不超过那一边能放下的空间
function fitDropdown(pop, box = null) {  // box 不给 = 整个窗口
  if (!pop || pop.hidden) return;
  pop.classList.remove("up");
  pop.style.maxHeight = "";
  const b = box ? box.getBoundingClientRect() : { top: 0, bottom: innerHeight }, t = pop.parentElement.getBoundingClientRect();
  const tall = pop.offsetHeight;  // 不用 getBoundingClientRect：展开动画还没走完，量出来偏小
  const below = b.bottom - t.bottom - 14, above = t.top - b.top - 12;
  if (tall <= below) return;
  if (above > below) pop.classList.add("up");
  if (pop.getAttribute("role") === "dialog") return;  // 日历、选时间：只换方向，收短了会缺一块
  pop.style.maxHeight = `${Math.max(120, Math.min(tall, above > below ? above : below))}px`;
}

// 直播平台下拉的选项（顺序按后台给的：国内在前、国外在后、组内按热度），attr 是选项上的 data 属性名
function platMenu(list, current, attr, command = "") {  // command：点了就照它存（设置里）；不写 = 先在表单里选着
  return list.map((x) => `<button type="button" class="ctx-item dd-item ${x.id === current ? "on" : ""}"
    role="option" ${command ? `data-command="${command}" data-args='{"platform":"${x.id}"}'` : `data-ui="pick"`} ${attr}="${x.id}">${platLogo(x)}<span>${escapeHtml(x.name)}</span>${x.id === current ? icon("check") : ""}</button>`).join("");
}

// 网页里找到好几个视频时让你挑（视频页下载弹窗、助手聊天里同一个样子）：一个视频一行，勾选框、缩略图（右下角时长）、
// 第几个、清晰度 · 时长 · 大小；底下「全选」和「下载选中的 N 个」。sel：勾上的序号（Set）；done：挑过了（只看不能改）
// 清晰度几 p：按短边（竖屏也一样），太扁的宽屏按长边的 16:9 折算，取最近的标准档位（和 library.res_label 一样）
const RES_TIERS = [144, 240, 360, 480, 720, 1080, 1440, 2160, 4320];
function resLabel(w = 0, h = 0) {
  w = w || 0; h = h || 0;
  const line = Math.max(Math.min(w || h, h || w), Math.max(w, h) * 9 / 16);
  if (!line) return "";
  return `${RES_TIERS.reduce((best, t) => (Math.abs(t - line) < Math.abs(best - line) ? t : best))}p`;
}

const PickList = {
  label(c) {
    const size = c.bytes ? fileSize(c.bytes) : "";
    return [resLabel(c.width, c.height), clockText(c.seconds || 0), size].filter(Boolean).join(" · ");
  },
  html(c, sel, done = false) {
    const items = c.items || [];
    const rows = items.map((v, k) => `<button type="button" class="pk-row ${sel.has(k) ? "on" : ""}" data-ui="pick" data-pk="${k}" ${done ? "disabled" : ""}>
        <span class="pk-box">${sel.has(k) ? icon("check") : ""}</span>
        <span class="pk-thumb">${v.thumb ? `<img src="/api/videos/sniff/${encodeURIComponent(v.thumb)}" alt="" loading="lazy">` : ""}<em>${clockText(v.seconds || 0)}</em></span>
        <span class="pk-n"><b>视频 ${k + 1}</b><small>${escapeHtml(PickList.label(v))}</small></span></button>`).join("");
    const host = (() => { try { return new URL(c.page).hostname; } catch { return ""; } })();
    const foot = done ? "" : `<div class="pk-foot"><button type="button" class="pk-all ${sel.size === items.length ? "on" : sel.size ? "some" : ""}" data-ui="pick" data-pk-all role="checkbox"
            aria-checked="${sel.size === items.length ? "true" : sel.size ? "mixed" : "false"}"><span class="pk-box">${sel.size === items.length ? icon("check") : ""}</span>全选</button><span class="grow"></span>
          <button type="button" class="btn primary" data-ui="pick" data-pk-go ${sel.size ? "" : "disabled"}>${icon("download")}下载选中的 ${sel.size} 个</button></div>`;
    return `<div class="pk"><div class="pk-h"><span>${c.title ? `在「${escapeHtml(c.title)}」里` : "在这个网页里"}找到 ${items.length} 个视频</span><small>${escapeHtml(host)}</small></div>${rows}${foot}</div>`;
  },
  // 点了列表里的什么：返回新的勾选（Set），或者 "go"（要下载），或者 null（没点到）
  click(e, c, sel) {
    const row = e.target.closest("[data-pk]");
    if (row) { const k = Number(row.dataset.pk), next = new Set(sel); next.has(k) ? next.delete(k) : next.add(k); return next; }
    if (e.target.closest("[data-pk-all]")) return sel.size === (c.items || []).length ? new Set() : new Set((c.items || []).map((_, k) => k));
    if (e.target.closest("[data-pk-go]")) return "go";
    return null;
  },
  all: (c) => new Set((c.items || []).map((_, k) => k)),  // 默认全选：网页里挑出来的一般都要
  // 挑好以后聊天里留下的一问一答
  asked: (c) => `${c.title ? `在「${c.title}」里` : "在这个网页里"}找到 ${(c.items || []).length} 个视频，要下哪几个？`,
  answer: (c, sel) => sel.size === (c.items || []).length ? `${sel.size > 1 ? "全部" : ""}下载`
    : `下载${[...sel].sort((a, b) => a - b).map((k) => `视频 ${k + 1}`).join("、")}`,
  send: (id, c, sel) => api("POST", "/api/videos/pick", { id, urls: [...sel].sort((a, b) => a - b).map((k) => c.items[k].url) }),
};

// 一段时间照实写：「N 小时 N 分 N 秒」，是 0 的那一截不写；没有秒时分写成「分钟」（6 分钟、1 小时 2 分钟、6 分 25 秒）
// 接模型连上了那一行：引导和设置写得一样
function linkedText(ms) { return `已连上 · 用时${ms < 100 ? "不到 0.1" : ` ${(ms / 1000).toFixed(1)}`} 秒`; }
function spanText(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  const parts = [[Math.floor(sec / 3600), "小时"], [Math.floor(sec / 60) % 60, "分"], [sec % 60, "秒"]].filter(([n]) => n);
  if (!parts.length) return "0 秒";
  if (parts.at(-1)[1] === "分") parts.at(-1)[1] = "分钟";
  return parts.map(([n, u]) => `${n} ${u}`).join(" ");
}

// 时长 / 播放位置（同视频平台）：不到一小时 m:ss，一小时以上 h:mm:ss
function clockText(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor(sec / 60) % 60, s = String(sec % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}
