// 抓网页上的列表（list extraction，各平台后台网页外壳共用）：只读，不填、不登录；往下滚几屏让懒加载的内容出来。
// 唯一会点的是翻页按钮（只在我们自己看不见的后台网页里）：没有「下一页」链接、翻页靠按钮的网站，点它接着收正文那组。
// 列表 = 同一个父元素下重复出现、长得一样（标签 + class 相同）、里面有本站链接的卡片；每组报 [{url, title, text}]。
// 一条占几行的（标题行 + 信息行）按长相分开成几组；卡片的主链接可以是外站的（聚合站的标题链到原文）。
// 再报翻页：rel=next / 「下一页」链接，以及页码链接里最大的数（一共几页）。
(() => {
  if (window.top !== window || window.__cwList) return; window.__cwList = true;
  const report = (row) => {  // 各平台外壳的消息通道
    try { if (window.webkit) return window.webkit.messageHandlers.cw.postMessage(row); } catch (e) {}
    try { if (window.chrome && chrome.webview) return chrome.webview.postMessage(row); } catch (e) {}
  };
  const STEADY = 3, TICK = 500, SCROLLS = 3, MIN_CARDS = 3, TEXT_MAX = 400, TITLE_MAX = 100, PARTS = 30, PART_MAX = 2000;
  const SHORT = 30, WORDY = 4;  // 主链接的字不到这么多、整条的字是它的这么多倍以上：链接不是这一条的名称
  const CLICKS = 9, CLICK_BUDGET = 50000, CLICK_WAIT = 12;  // 最多点几次翻页按钮（连第一页一共 10 页）、点按钮总共最多多久、点了等几下没变化就算到底
  const started = Date.now();
  const THIN = 150, LATE = 15000;  // 正文那组名称加起来不到这么多字：当成列表还没加载出来，最多再等这么久
  const SECOND = new Set(["com", "net", "org", "gov", "edu", "co", "ac"]);
  const site = (host) => {  // 注册域名（粗算）：a.b.example.com → example.com，x.example.com.cn → example.com.cn
    const p = host.toLowerCase().split(".");
    return p.slice(p.length > 2 && SECOND.has(p[p.length - 2]) ? -3 : -2).join(".");
  };
  const home = site(location.hostname);
  const squeeze = (s) => (s || "").replace(/\s+/g, " ").trim();
  const web = (a) => {  // 任何 http(s) 链接
    try { const u = new URL(a.href, location.href); return /^https?:$/.test(u.protocol) ? u : null; }
    catch (e) { return null; }
  };
  const BARE = /^[\d\s.,:;#№()\[\]|·•▲▼+\-–—]*$/;  // 只有数字、序号、符号：不是名称
  const local = (a) => {
    try { const u = new URL(a.href, location.href); return /^https?:$/.test(u.protocol) && site(u.hostname) === home ? u : null; }
    catch (e) { return null; }
  };
  const sig = (el) => el.tagName + "." + [...el.classList].filter((c) => !/\d/.test(c)).sort().join(".");
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };

  const cardOf = (a) => {  // 从链接往上找：第一个和兄弟长得一样（至少 MIN_CARDS 个）的祖先就是卡片
    for (let el = a; el && el.parentElement && el !== document.body; el = el.parentElement) {
      const s = sig(el);
      let same = 0;
      for (const sib of el.parentElement.children) {
        if (sig(sib) === s && (sib.matches("a[href]") || sib.querySelector("a[href]"))) same++;
      }
      if (same >= MIN_CARDS) return el;
    }
    return null;
  };
  const named = (xs) => xs.map(squeeze).filter((t) => t && !BARE.test(t)).sort((x, y) => y.length - x.length)[0] || "";
  // 没有自己的链接的一条：给「这一页、滚到这段字」的链接（text fragment）
  const spot = (text) => location.href.split("#")[0] + "#:~:text=" + encodeURIComponent([...text].slice(0, 24).join(""));
  // 卡片里一段段的字：直接写在这个元素里的那句，名字用它的 class（没有就用标签名）；存成表格时同名的放同一列
  const partsOf = (card) => {
    const out = [];
    for (const el of [card, ...card.querySelectorAll("*")]) {
      if (out.length >= PARTS || /^(SCRIPT|STYLE|SVG|NOSCRIPT)$/i.test(el.tagName) || !shown(el)) continue;
      const own = squeeze([...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(" "));
      if (!own || BARE.test(own) && !/\d/.test(own)) continue;
      const name = [...el.classList].find((c) => /^[a-z][a-z_-]{2,24}$/i.test(c)) || el.tagName.toLowerCase();
      out.push([name, own.slice(0, PART_MAX)]);
    }
    return out;
  };
  // 名称被网页截短了（A Light in the ...）、悬停提示里写着全的：用全的
  const full = (a) => {
    const t = squeeze(a.innerText || a.title || a.getAttribute("aria-label")), tip = squeeze(a.title);
    return /(\.{3}|…)$/.test(t) && tip.length > t.length - 3 ? tip : t;
  };
  const itemOf = (card) => {
    const links = [...(card.matches("a[href]") ? [card] : []), ...card.querySelectorAll("a[href]")]
      .map((a) => [a, web(a), full(a)]).filter(([, u]) => u);
    if (!links.length) return null;
    const count = {}, longest = {};
    for (const [, u, t] of links) {
      count[u.href] = (count[u.href] || 0) + 1;
      longest[u.href] = Math.max(longest[u.href] || 0, BARE.test(t) ? 0 : t.length);
    }
    // 主链接：标题和封面都链到它（出现最多）；一样多就挑字最长的那条（标题，不是箭头、序号、时间）
    const url = Object.keys(count).sort((x, y) => count[y] - count[x] || longest[y] - longest[x])[0];
    const heads = [...card.querySelectorAll("h1,h2,h3,h4,h5,h6,[class*=title]")].map((h) => {
      const a = h.querySelector("a[title]") || h.closest("a[title]");
      return a && squeeze(a.innerText) === squeeze(h.innerText) ? full(a) : h.innerText;
    });
    const img = card.querySelector("img[alt]");
    const title = named(heads) || named(links.filter(([, u]) => u.href === url).map(([, , t]) => t))
      || named([img && img.alt, card.title]);
    const text = squeeze(card.innerText);
    // 正文没有链接、链接只是标签和作者（名言、短评）：用正文开头当名称
    const bare = !named(heads) && title.length < SHORT && text.length > title.length * WORDY && text.indexOf(title) > Math.max(SHORT / 2, title.length);
    return { url: bare ? spot(text) : url, title: (bare ? text : title).slice(0, TITLE_MAX), text: text.slice(0, TEXT_MAX), parts: partsOf(card) };
  };
  const groups = () => {
    const by = new Map();
    for (const a of document.querySelectorAll("a[href]")) {
      if (!local(a) || !shown(a)) continue;
      const card = cardOf(a);
      if (!card) continue;
      // 同一个父元素下长相不同的分开：一条占两行的（标题行、信息行）各成一组，不混在一起
      const at = by.get(card.parentElement) || new Map();
      const box = at.get(sig(card)) || new Set();
      box.add(card); at.set(sig(card), box); by.set(card.parentElement, at);
    }
    const out = [], kept = new Set();
    for (const cards of [...by.values()].flatMap((at) => [...at.values()])) {
      const seen = new Set(), items = [];
      for (const c of cards) { const it = itemOf(c); if (it && !seen.has(it.url)) { seen.add(it.url); items.push(it); } }
      const key = [...seen].sort().join(" ");
      if (items.length >= MIN_CARDS && !kept.has(key)) { kept.add(key); out.push(items); }  // 同一个菜单（手机版、电脑版）只留一份
    }
    const weight = (g) => g.reduce((n, it) => n + it.title.length, 0);  // 正文那组：名称加起来最长（不是时间、评论数那组）
    return out.sort((x, y) => weight(y) - weight(x));
  };
  const NEXT = /^((下一页|下页|后一页|next( page)?)\s*[›»>→]*|[›»>→])$/i;  // 字后面常带个箭头
  const PAGE_IN = /(?:\/page\/|[?&](?:page|pn|p|pg|paged)=)(\d+)/i;
  const paging = () => {
    let next = document.querySelector("a[rel~=next][href], link[rel~=next][href]");
    let last = 0;
    for (const a of document.querySelectorAll("a[href]")) {
      const t = squeeze(a.innerText || a.getAttribute("aria-label") || a.title);
      if (!next && NEXT.test(t) && local(a)) next = a;
      const m = local(a) && a.href.match(PAGE_IN);
      if (m && /^\d+$/.test(t) && +t === +m[1]) last = Math.max(last, +t);
    }
    const here = location.href.match(PAGE_IN);
    return { next: next ? new URL(next.getAttribute("href"), location.href).href : "", last, page: here ? +here[1] : 1 };
  };

  // 翻页按钮：没有能跳的「下一页」链接时，找写着 下一页 / Next / › 的按钮（按钮、role=button、href 是 # 或 javascript: 的链接），
  // 灰掉的（disabled、aria-disabled、class 带 disabled）不算；几个都像就挑最里层的那个
  const off = (el) => el.disabled || el.getAttribute("aria-disabled") === "true" || /disabled/i.test(el.className || "")
    || !!el.closest("[disabled], [aria-disabled='true']");
  const nextButton = () => {
    const found = [];
    for (const el of document.querySelectorAll("button, [role=button], a, li, span")) {
      if (!shown(el)) continue;
      const t = squeeze(el.innerText || el.getAttribute("aria-label") || el.title);
      if (!NEXT.test(t) && !/^(下一页|next( page)?)$/i.test(squeeze(el.getAttribute("aria-label") || el.title))) continue;
      const a = el.closest("a[href]") || el.querySelector("a[href]");  // 链接里面的箭头、包着链接的那一格，点了都会跳走
      if (a && local(a) && !/^(#|javascript:)/i.test(a.getAttribute("href") || "")
          && new URL(a.href).href.split("#")[0] !== location.href.split("#")[0]) continue;  // 真链接：交给 paging().next
      if (!off(el)) found.push(el);
    }
    const inner = found.filter((el) => !found.some((o) => o !== el && el.contains(o)));
    // 写着字的（下一页 / Next）优先；只有箭头的挑页面最后面那个（翻页在列表下面，轮播图的箭头在上面）
    const worded = inner.filter((el) => /下一页|下页|后一页|next/i.test(squeeze(el.innerText || el.getAttribute("aria-label") || el.title)));
    return worded[0] || inner[inner.length - 1] || null;
  };
  // 页面上写着的总数（「共 323 个」「视频 323」「1,024 results」）：抓到的比它少，就照实说没抓全
  const COUNTS = [/(?:共|总共|全部|合计)\s*(\d[\d,]*)\s*(?:个|条|篇|部|集|项|件|页|首|张)/g,
    /(?:视频|投稿|作品|文章|帖子|商品|回答|评论|结果|笔记|动态|videos?|posts?|results?|items?|articles?|products?)\s*[:：(（]?\s*(\d[\d,]*)/gi,
    /(\d[\d,]*)\s*(?:个视频|条结果|个结果|件商品|篇文章|条评论|results|videos|items|posts|articles|products)/gi];
  const counts = () => {
    const text = squeeze(document.body.innerText).slice(0, 6000), out = [];
    for (const re of COUNTS) for (const m of text.matchAll(re)) if (out.length < 6 && !out.includes(m[0])) out.push(m[0]);
    return out;
  };

  // 网站拒绝了取列表的请求，页面上只剩一句话：等多久都不会有
  const REFUSED = /无法请求|请求被拦截|(访问|请求|操作)(过于|太)频繁|too many requests|rate limit(ed| exceeded)|access denied/i;
  const thin = (gs) => (gs[0] || []).reduce((n, it) => n + Math.max(it.title.length, it.text.length), 0) < THIN;
  const refused = (gs) => thin(gs) && REFUSED.test(squeeze(document.body.innerText).slice(0, 6000));

  let lastLen = -1, same = 0, scrolled = 0, sent = false, clicked = 0, waited = 0, first = null, atClick = "";
  const merged = new Map();  // 点按钮翻过的几页：正文那组按链接接着收
  const keep = (gs) => { if (gs[0]) for (const it of gs[0]) if (!merged.has(it.url)) merged.set(it.url, it); };
  const finish = (gs, more) => {
    sent = true;
    const all = clicked ? [[...merged.values()], ...(first || gs).slice(1)] : gs;
    report({ url: location.href, title: document.title || "", head: squeeze(document.body.innerText).slice(0, 300),
             groups: all, counts: counts(), clicked, more, refused: !clicked && refused(gs), ...paging() });
  };
  const tick = () => {
    if (sent) return;
    const text = document.body?.innerText || "", len = text.length;
    if (atClick) {  // 点了翻页：等页面真的换了内容再收（新的一页常常要一两秒才来），一直没变就算到底
      if (text === atClick) { if (++waited > CLICK_WAIT) finish(groups(), false); return; }
      atClick = ""; same = 0; lastLen = -1;
    }
    same = len === lastLen ? same + 1 : 0;
    lastLen = len;
    if (same < STEADY || !len) return;
    if (!clicked && scrolled < SCROLLS && !(scrolled === 0 && paging().next)) {  // 字不变了：往下滚一屏，让懒加载的卡片出来（有「下一页」的是分页列表，不用滚）
      scrolled++; same = 0;
      window.scrollBy(0, window.innerHeight * 0.9);
      return;
    }
    const gs = groups();
    // 只有菜单那种短字（正文那组的名称加起来很少）：列表多半还在加载，多等一会儿再收（最多 LATE 毫秒）
    if (refused(gs)) return finish(gs, clicked > 0);  // 翻到后面才拒绝的：前面收到的照给，后面还有
    if (!clicked && thin(gs) && Date.now() - started < LATE) { same = 0; return; }
    if (!clicked) first = gs;
    const before = merged.size;
    keep(gs);
    if (clicked && merged.size === before) return finish(gs, false);  // 翻过去没有新的：到底了
    const btn = !paging().next && nextButton();
    if (!btn) return finish(gs, false);
    if (clicked >= CLICKS || Date.now() - started > CLICK_BUDGET) return finish(gs, true);  // 还能翻，但这次到上限了
    clicked++; same = 0; waited = 0; atClick = text;
    btn.click();
  };
  setInterval(tick, TICK);
})();
