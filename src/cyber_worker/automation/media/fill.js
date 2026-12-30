// 解析网页自动填表：在后台网页里把要解析的链接填进输入框、点「解析」（form autofill + submit），只在最外层网页做一次。
// 要填的链接在 window.__cwFill。和 sniff.js 一起放进去：点了以后接口回答、播放器、结果链接里的视频地址由 sniff.js 报。
// 报 report({filled, button})：填好、点了（button 是点的按钮上的字，没有按钮就是回车提交）；
//    report({fill_failed})：等到最后也没找到能填的输入框；
//    report({check})：点完以后页面上出现了人机验证（验证码框、滑块、「请完成安全验证」这类字），后台过不去；
//    report({check_lib})：网页带着人机验证的脚本 / 框（不一定弹出来，点了没反应时多半是它挡的）；
//    report({said})：点完以后网页新弹出来的一句提示（「每日免费次数已用完」「链接格式不对」这类），没出结果时就是原因。
// 点完以后结果区里出现的「下载」链接（地址没有扩展名的也算）报成 {url, how: "link"}，是不是视频由程序下载前再看。
(() => {
  const LINK = window.__cwFill;
  if (!LINK || window.top !== window || window.__cwFilled) return;
  window.__cwFilled = true;
  const report = (row) => {
    try { if (window.webkit) return window.webkit.messageHandlers.cw.postMessage(row); } catch (e) {}
    try { if (window.chrome && chrome.webview) return chrome.webview.postMessage(row); } catch (e) {}
  };
  const shown = (el) => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 4 && r.height > 4 && s.visibility !== "hidden" && s.display !== "none" && Number(s.opacity) > 0.05;
  };
  const words = (el) => [el.placeholder, el.name, el.id, el.title, el.getAttribute("aria-label"), el.className]
    .filter(Boolean).join(" ");
  const HINT = /链接|网址|地址|粘贴|复制|分享|url|link|http|paste/i;
  const GO = /解析|提取|下载|获取|去水印|开始|转换|parse|download|extract|fetch|submit|go\b|start/i;
  const SETTLE = 1500;  // 网页开起来至少这么久（毫秒）再填：前端框架接管页面（hydration）以后
  const LOAD_MAX = 8000;  // 有的网页一直「没加载完」（统计脚本挂着）：开了这么久也当加载完
  const NOT = /清空|清除|重置|登录|注册|广告|客户端|app|clear|reset|login|sign/i;

  function input() {  // 贴链接的那个框：写着「粘贴链接」这类字的；没有就挑最宽的那个
    const all = [...document.querySelectorAll("input:not([type]),input[type=text],input[type=url],input[type=search],textarea")]
      .filter((e) => shown(e) && !e.disabled && !e.readOnly);
    if (!all.length) return null;
    const hinted = all.filter((e) => HINT.test(words(e)));
    const pool = hinted.length ? hinted : all;
    return pool.reduce((a, b) => (b.getBoundingClientRect().width > a.getBoundingClientRect().width ? b : a));
  }
  function setValue(el, value) {  // 走原生的 value 写法，再发 input / change：React、Vue 这类页面才认
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }
  const label = (b) => (b.innerText || b.value || b.title || b.getAttribute("aria-label") || "").trim();
  function button(box) {  // 点哪个：同一个表单里、离输入框最近的「解析 / 下载」类按钮
    const all = [...document.querySelectorAll("button,input[type=submit],input[type=button],[role=button],a")]
      .filter((b) => shown(b) && !b.disabled && GO.test(label(b)) && !NOT.test(label(b)) && label(b).length <= 12);
    if (!all.length) return null;
    const near = box.getBoundingClientRect();
    const gap = (b) => {
      const r = b.getBoundingClientRect();
      return Math.hypot(r.left + r.width / 2 - (near.left + near.width / 2), r.top + r.height / 2 - (near.top + near.height / 2));
    };
    const same = all.filter((b) => box.form && b.form === box.form);
    return (same.length ? same : all).reduce((a, b) => (gap(b) < gap(a) ? b : a));
  }
  function submit(box) {
    const b = button(box);
    if (b) { b.click(); return label(b); }
    if (box.form) { box.form.requestSubmit ? box.form.requestSubmit() : box.form.submit(); return ""; }
    for (const type of ["keydown", "keypress", "keyup"])
      box.dispatchEvent(new KeyboardEvent(type, { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));
    return "";
  }
  const seen = new Set();  // 点之前页面上就有的链接（导航、文章）不算结果
  const before = () => { for (const a of document.querySelectorAll("a[href]")) seen.add(a.href); };
  function results() {  // 结果区的下载链接（视频地址常常没有扩展名）
    for (const a of document.querySelectorAll("a[href]")) {
      const href = a.href;
      if (!/^https?:/.test(href) || seen.has(href) || href.split("#")[0] === location.href.split("#")[0]) continue;
      if (!(a.hasAttribute("download") || /下载|无水印|视频|保存|download|video|mp4/i.test(label(a)))) continue;
      seen.add(href);
      report({ url: href, how: "link", page: location.href });
    }
  }
  // 人机验证（human verification / CAPTCHA）：只认出来、报上去，不去做它
  const CHECK_SRC = /captcha|recaptcha|hcaptcha|turnstile|challenges\.cloudflare|geetest|arkoselabs|verify/i;
  const CHECK_NAME = /captcha|geetest|nc_wrapper|slide-?verify|slider-?verify|verify-?(box|wrap|modal)|tcaptcha/i;
  const CHECK_TEXT = /人机验证|安全验证|拖动.{0,6}滑块|向右滑动|请完成.{0,6}验证|请按.{0,4}顺序点击|verify you are human|i'?m not a robot/i;
  let told = false, toldLib = false;
  // 弹框、toast、提示条（点完以后显示出来的）：挑出说原因的那一句
  const POPUP = "[role=dialog],[role=alert],[aria-live],[class*=modal],[class*=dialog],[class*=toast],[class*=notify],"
    + "[class*=message],[class*=alert],[class*=tip],[class*=error]";
  function popups() {
    for (const e of document.querySelectorAll(POPUP)) {
      if (!shown(e)) continue;
      const one = (e.innerText || "").split(/[。！!？?\n]/).map((x) => x.trim()).find((x) => x.length >= 4 && SAID.test(x));
      if (one && !said.has(one)) { said.add(one); tell(one); }
    }
  }
  function checks() {
    popups();
    if (!toldLib) {
      const lib = [...document.querySelectorAll("script[src],iframe[src]")].map((e) => e.src).find((u) => CHECK_SRC.test(u));
      if (lib) { toldLib = true; report({ check_lib: lib }); }
    }
    if (told) return;
    const box = [...document.querySelectorAll("iframe[src],[id],[class]")].find((e) => shown(e)
      && (e.tagName === "IFRAME" ? CHECK_SRC.test(e.src) && e.getBoundingClientRect().height > 40 : CHECK_NAME.test(`${e.id} ${e.className}`)));
    const text = CHECK_TEXT.exec(document.body ? document.body.innerText : "");
    if (box || text) { told = true; report({ check: box ? (box.src || `${box.id} ${box.className}`).slice(0, 120) : text[0] }); }
  }
  // 点完以后新出现的短提示（弹框、toast、红字）：记下来，没出结果时报上去
  const SAID = /失败|错误|用完|上限|不支持|无效|不正确|不对|频繁|登录|会员|error|fail|invalid|limit|not supported|try again/i;
  const BUSY = /正在|解析中|处理中|加载中|请稍[后候]|loading|processing|please wait/i;  // 进度提示，不是结果
  const tell = (t) => { t = String(t || "").trim().replace(/\s+/g, " ").slice(0, 120); if (t && !BUSY.test(t)) report({ said: t }); };
  const said = new Set();
  function listen() {
    new MutationObserver((list) => {
      for (const m of list) for (const n of m.addedNodes) {
        const el = n.nodeType === 1 ? n : n.parentElement;
        const t = (el && shown(el) ? el.innerText || "" : "").trim().replace(/\s+/g, " ");
        if (t.length >= 4 && t.length <= 80 && SAID.test(t) && !said.has(t)) { said.add(t); tell(t); }
      }
    }).observe(document.body, { childList: true, subtree: true, characterData: true });
    // 网页自带的弹框（alert / confirm）：后台网页里没人点，记下内容、当作点了确定
    window.alert = (m) => tell(m);
    window.confirm = (m) => { tell(m); return true; };
  }
  let tries = 0;
  // 网页加载完再填（React / Vue 这类页面加载完会把输入框重新画一遍，早填的会被清掉）；点之前再看一眼还在不在
  const loaded = () => (document.readyState === "complete" && performance.now() > SETTLE) || performance.now() > LOAD_MAX;
  const timer = setInterval(() => {  // 输入框可能后画出来：每半秒找一次，最多等 15 秒
    const box = loaded() ? input() : null;
    if (!box) { if (++tries > 30) { clearInterval(timer); report({ fill_failed: "没找到能填链接的输入框" }); } return; }
    clearInterval(timer);
    box.focus();
    setValue(box, LINK);
    setTimeout(() => {
      const now = input() || box;
      if (now.value !== LINK) setValue(now, LINK);
      before();
      listen();
      report({ filled: true, button: submit(now) });
      setInterval(() => { results(); checks(); }, 700);
    }, 600);
  }, 500);
})();
