// 手机自带的网页内核可能很旧（Chrome 111 以前不认 color-mix）：把样式里的混色先算成普通颜色再用。新内核什么都不做。
// 变量按 body 上的值算，换了主题再算一遍。只在一小块里改过的变量（--x）照 body 的算，差别看不出来。
(() => {
  if (CSS.supports("color", "color-mix(in srgb, red, blue)")) return;
  const box = document.createElement("i");
  const ready = new Map();
  const rgba = (text) => {  // 一种颜色 → [r, g, b, a]；认不出是 null
    if (ready.has(text)) return ready.get(text);
    box.style.color = "";
    box.style.color = text;
    const m = box.style.color && getComputedStyle(box).color.match(/[\d.]+/g);
    const got = m ? [+m[0], +m[1], +m[2], m[3] == null ? 1 : +m[3]] : null;
    ready.set(text, got);
    return got;
  };
  const split = (s) => {  // 最外层的逗号分开
    const out = [""];
    let deep = 0;
    for (const c of s) {
      if (c === "(") deep++; else if (c === ")") deep--;
      if (c === "," && !deep) out.push(""); else out[out.length - 1] += c;
    }
    return out.map((x) => x.trim());
  };
  const mix = (inner) => {
    const [, a, b] = split(inner);
    const part = (s = "") => { const m = /\s*([\d.]+)%\s*/.exec(s.replace(/\([^)]*\)/g, (x) => "x".repeat(x.length))); return m ? [(s.slice(0, m.index) + s.slice(m.index + m[0].length)).trim(), +m[1] / 100] : [s, null]; };
    let [ca, pa] = part(a), [cb, pb] = part(b);
    if (pa == null && pb == null) pa = pb = .5; else if (pa == null) pa = 1 - pb; else if (pb == null) pb = 1 - pa;
    const x = rgba(ca), y = rgba(cb);
    if (!x || !y || !(pa + pb)) return null;
    const keep = Math.min(1, pa + pb), k = pa / (pa + pb), alpha = x[3] * k + y[3] * (1 - k);
    const at = (i) => (alpha ? (x[i] * x[3] * k + y[i] * y[3] * (1 - k)) / alpha : 0).toFixed(1);
    return `rgba(${at(0)}, ${at(1)}, ${at(2)}, ${(alpha * keep).toFixed(3)})`;
  };
  const convert = (text) => {  // 从最后一个开始换：套在里面的先算
    for (let at = text.lastIndexOf("color-mix("); at >= 0; at = text.lastIndexOf("color-mix(", at - 1)) {
      let i = at + 10, deep = 1;
      for (; i < text.length && deep; i++) { if (text[i] === "(") deep++; else if (text[i] === ")") deep--; }
      const got = mix(text.slice(at + 10, i - 1));
      if (got) text = text.slice(0, at) + got + text.slice(i);
      if (at === 0) break;
    }
    return text;
  };
  const load = async (url) => {
    const text = await fetch(url).then((r) => r.text());
    const parts = [...text.matchAll(/^@import url\("([^"]+)"\);/gm)].map((m) => load(new URL(m[1], url)));
    const own = text.replace(/^@import[^\n]*$/gm, "").replace(/url\("?(?!data:|\/|https?:|#)([^")]+)"?\)/g, (_, u) => `url("${new URL(u, url).pathname}")`);
    return [...await Promise.all(parts), own].join("\n");
  };
  const sheets = [];  // [换进去的 <style>, 没换算过的原文]
  const paint = () => {
    ready.clear();
    document.body.append(box);
    for (const [style, text] of sheets) style.textContent = convert(text);
    box.remove();
  };
  const run = async () => {
    box.hidden = true;
    for (const link of document.querySelectorAll('link[rel="stylesheet"]')) {
      try {
        const text = await load(new URL(link.href));
        const style = document.createElement("style");
        sheets.push([style, text]);
        paint();
        link.replaceWith(style);
      } catch { /* 拿不到：照旧用原来的，只是少几处底色 */ }
    }
    document.addEventListener("themechange", paint);
    paint();
  };
  if (document.body) run(); else addEventListener("DOMContentLoaded", run);
})();
