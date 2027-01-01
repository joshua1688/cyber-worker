// 「一个助手管四处」那一段的四块屏：浏览器、智能体、手机、平板。画在 #wall 里，screens[i](u) 画出它开工 u 秒时的样子
{
const clamp = (x) => Math.min(1, Math.max(0, x)), part = (t, a, b) => clamp((t - a) / (b - a)), ease = (x) => 1 - (1 - clamp(x)) ** 3, soft = (x) => { x = clamp(x); return x * x * (3 - 2 * x); };
const typed = (s, t, a, b) => s.slice(0, Math.round(s.length * part(t, a, b)));
const canvas = (w, h, kind, css = "") => `<canvas data-k="${kind}" width="${w * 1.5}" height="${h * 1.5}" style="width:${w}px;height:${h}px;${css}"></canvas>`;

// 设备外壳：边框、金属边、圆角、侧键的比例和投屏时套的外壳一样（automation/io/mac/device_shell.py、android/frame.py）
function shell(kind, w, h, inside) {
  const phone = kind === "phone", short = Math.min(w, h), edge = short * ((phone ? .027 : .035) + .006), rim = Math.max(1.5, short * .006), round = short * (phone ? .075 : .035), out = short * (phone ? .012 : .0083), W = w + 2 * edge, H = h + 2 * edge;
  const keys = (phone ? [[.253, .315], [.366, .492]] : [[.74, .82], [.85, .9]]).map(([a, b]) => `<i class="a" style="background:#4a4d54;border-radius:2px;${phone ? `right:${-out}px;width:${out + 4}px;top:${H * a}px;height:${H * (b - a)}px` : `top:${-out}px;height:${out + 4}px;left:${W * a}px;width:${W * (b - a)}px`}"></i>`).join("");
  return `<div style="position:relative;width:${W}px;height:${H}px;filter:drop-shadow(0 14px 26px #000a)">${keys}<div class="full" style="background:#60636a;border-radius:${round + edge}px"></div><div class="a" style="inset:${rim}px;background:#0a0a0c;border-radius:${round + edge - rim}px"></div><div class="a" style="left:${edge}px;top:${edge}px;width:${w}px;height:${h}px;border-radius:${round}px;overflow:hidden;background:#101513">${inside}</div></div>`;
}
window.shell = shell;
const frame = (body, title, tag) => `<div class="win a" style="width:820px;height:584px">${title ? `<div class="bar"><i></i><i></i><i></i><span>${title}</span></div>` : ""}<span class="pill a" style="right:14px;top:${title ? 5 : 14}px;padding:4px 14px;font-weight:600;z-index:3">${tag}</span>${body}</div>`;

const FLIGHTS = [["08:10", "2 小时 55 分", 690], ["11:35", "3 小时 05 分", 480], ["14:20", "2 小时 50 分", 820], ["17:05", "3 小时 00 分", 560], ["21:40", "2 小时 55 分", 730]], CHEAP = FLIGHTS.map((f) => [...FLIGHTS].sort((a, b) => a[2] - b[2]).indexOf(f));   // 每一班按价格排第几
const SHOWS = [["雪线之上", "walk"], ["深海来客", "harbor"], ["日出之前", "dawn"], ["星空营地", "camp"], ["云海", "sun"], ["夜市人间", "market"]], FEED = [["walk", "一个人走进雪山", "3.2 万"], ["camp", "海拔 4000 米搭帐篷", "8600"], ["harbor", "渔港的傍晚", "1.7 万"], ["sun", "零下 15 度等日出", "12.8 万"]];

const HTML = [
  frame(`<div class="pane" style="padding:22px 26px"><div style="border:1.5px solid var(--line);border-radius:99px;padding:9px 22px;font-size:21px" data-n="q"></div><div style="display:flex;gap:10px;margin:18px 0 0"><span class="pill" data-n="sort" style="font-size:19px">价格从低到高</span><span class="pill" style="background:var(--up);color:var(--dim)">起飞时间</span><span class="pill" style="background:var(--up);color:var(--dim)">直飞</span></div><div data-n="rows">${FLIGHTS.map(([a, b, p]) => `<div class="a" style="left:26px;right:26px;height:64px;border-radius:15px;background:var(--up);display:flex;align-items:center;padding:0 22px;gap:26px;font-size:24px"><b class="num">${a}</b><span style="color:var(--dim);font-size:20px">${b}</span><span class="pill" style="margin-left:auto;font-weight:600;background:var(--on);color:#04261a">最低</span><b class="num" style="font-size:28px">¥${p}</b></div>`).join("")}</div></div>`, "浏览器", "电脑 · 浏览器"),
  frame(WISH.HTML, WISH.TITLE, "电脑 · Codex"),
  frame(`<div class="a" style="left:96px;top:28px">${shell("phone", 236, 512, `${FEED.map(([k, n, like]) => `<div data-n="clip" class="full">${canvas(236, 512, k, "display:block")}<div class="full" style="background:linear-gradient(#0000 60%,#000a)"></div><div class="a mid" style="right:10px;bottom:96px;gap:3px;font-size:13px"><span style="font-size:27px;line-height:1">♥</span>${like}<span style="font-size:25px;line-height:1;margin-top:12px">★</span>收藏</div><b class="a" style="left:14px;right:56px;bottom:30px;font-size:17px;line-height:1.35;text-shadow:0 1px 5px #000">${n}</b></div>`).join("")}<div class="a" style="left:0;right:0;top:16px;display:flex;justify-content:center;gap:18px;font-size:16px;text-shadow:0 1px 4px #000"><span style="opacity:.7">关注</span><b style="border-bottom:2.5px solid #fff">推荐</b></div><span data-n="keep" class="pill a" style="left:50%;top:62px;background:var(--on);color:#04261a;font-weight:700;font-size:19px">好看，留着 ✓</span><i data-n="finger" class="a" style="width:44px;height:44px;margin:-22px;left:128px;border-radius:50%;background:#2fcd9066;border:2.5px solid #8dffd0"></i>`)}</div><div class="a" style="left:430px;top:170px"><b style="font-size:46px;line-height:1.3">刷抖音</b><div data-n="says" style="margin-top:20px;display:grid;gap:14px;font-size:26px"><span>自己往下刷</span><span>没意思的划走</span><span>好看的给你留着</span></div></div>`, "", "手机 · 抖音"),
  frame(`<div class="a" style="left:48px;top:76px">${shell("tablet", 688, 430, `<div data-n="grid" class="a" style="left:0;right:0;top:0;padding:20px 24px"><b style="font-size:24px">今晚看什么</b><div style="display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-top:14px">${SHOWS.map(([n, k]) => `<div><div data-n="poster" style="border-radius:12px;overflow:hidden">${canvas(204, 124, k, "display:block")}</div><p style="font-size:18px;margin-top:6px">${n}</p></div>`).join("")}</div></div><div data-n="play" class="a" style="overflow:hidden;background:#000">${canvas(688, 430, "camp", "display:block")}<div class="a track" style="left:22px;right:22px;bottom:18px;height:6px;background:#fff4"><i data-n="bar"></i></div></div>`)}</div><b class="a" style="left:28px;top:14px;font-size:24px">看电影</b>`, "", "平板 · 电影"),
];
const wall = document.getElementById("wall"); wall.innerHTML = HTML.map((x) => `<div class="a" style="transform-origin:0 0;width:820px;height:584px">${x}</div>`).join("");
const boxes = [...wall.children], all = (i, n) => [...boxes[i].querySelectorAll(`[data-n="${n}"]`)], one = (i, n) => all(i, n)[0], draw = (e, t) => paint(e, e.dataset.k, t);

window.SCREENS = boxes;
window.screens = [
  (u) => {   // 按价格排好，挑出最便宜的一班；之后一行行接着看
    one(0, "q").textContent = "🔍 " + typed("上海 → 成都　周五　机票", u, 0, .5); const k = soft(part(u, 1, 1.35)), on = u >= .95, sort = one(0, "sort");
    sort.style.background = on ? "var(--on)" : "var(--up)"; sort.style.color = on ? "#04261a" : "var(--text)"; const look = u > 2.3 ? Math.floor((u - 2.3) / .4) % 5 : -1;
    [...one(0, "rows").children].forEach((e, i) => { const at = CHEAP[i], best = at === 0 && u > 1.4; e.style.top = 158 + 74 * (i * (1 - k) + at * k) + "px"; e.style.opacity = ease((u - .3 - i * .06) / .25); e.style.boxShadow = best ? "0 0 0 2.5px var(--on),0 0 24px #2fcd9066" : at === look ? "0 0 0 1.5px #5aa9ff" : "none"; e.children[2].style.visibility = best ? "inherit" : "hidden"; });
  },
  (_, r) => WISH.draw(boxes[1], r),
  (u) => {   // 一条条往上划，碰到好看的停下来留着；之后接着刷
    const late = Math.max(0, Math.floor((u - 2.5) / .9) + 1), from = late ? 2.5 + (late - 1) * .9 : [0, .35, .8, 1.25].findLast((a) => u >= a), n = late ? 3 + late : [0, .35, .8, 1.25].indexOf(from), k = n ? soft((u - from) / .3) : 1, move = Math.max(0, n - 1 + k), finger = one(2, "finger");
    all(2, "clip").forEach((e, i) => { const at = ((i - move + 1) % 4 + 4) % 4 - 1; e.style.visibility = Math.abs(at) < 1 ? "inherit" : "hidden"; e.style.transform = `translateY(${512 * at}px)`; if (Math.abs(at) < 1) draw(e.firstChild, 2 + u); });
    finger.style.opacity = n ? 1 - part(u, from + .25, from + .4) : 0; finger.style.top = 400 - 230 * k + "px"; const keep = n === 3 ? ease((u - 1.62) / .25) : 0; one(2, "keep").style.opacity = keep; one(2, "keep").style.transform = `translateX(-50%) scale(${1.4 - .4 * keep})`;
    [...one(2, "says").children].forEach((e, i) => { const k = ease((u - [.1, .8, 1.62][i]) / .25); e.style.opacity = k; e.style.color = i === 2 ? "var(--on)" : "var(--dim)"; e.style.transform = `translateX(${16 * (1 - k)}px)`; });
  },
  (u) => {   // 划一屏，点开「星空营地」，铺满播放
    const k = soft(part(u, 1.3, 1.65)), up = 60 * soft(part(u, .3, .7)), play = one(3, "play"); one(3, "grid").style.transform = `translateY(${-up}px)`;
    if (k < 1) all(3, "poster").forEach((e, i) => { draw(e.firstChild, 2 + u); e.style.boxShadow = i === 3 && u > 1.05 ? "0 0 0 3px var(--on)" : "none"; });
    play.style.visibility = k > 0 ? "inherit" : "hidden"; play.style.cssText += `;left:${24 * (1 - k)}px;top:${176 * (1 - k)}px;width:${204 + 484 * k}px;height:${124 + 306 * k}px;border-radius:${12 * (1 - k)}px`; if (k > 0) draw(play.firstChild, 2 + u);
    one(3, "bar").style.width = 4 + 2 * Math.max(0, u - 1.6) + "%";
  },
];
}
