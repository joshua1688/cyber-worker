// 全片时间线。每一段的时间都从自己开头算起；聊天、光标、音效都从同一张表来，改时间只改这里。
{
const $ = (s) => document.getElementById(s), clamp = (x) => Math.min(1, Math.max(0, x)), part = (t, a, b) => clamp((t - a) / (b - a));
const ease = (x) => 1 - (1 - clamp(x)) ** 3, mix = (a, b, k) => a + (b - a) * k, soft = (x) => { x = clamp(x); return x * x * (3 - 2 * x); };
const show = (id, on, k = 1) => { const e = $(id); e.style.visibility = on ? "visible" : "hidden"; e.style.opacity = on ? k : 0; };
const typed = (s, t, a, b) => s.slice(0, Math.round(s.length * part(t, a, b)));
const seeded = (n) => { const s = Math.sin(n * 91.7) * 9301.3; return s - Math.floor(s); };

const PARTS = [["intro", 3], ["card", 1.9, "小模型，高智商", "千问3.8，只有 27B，本事一点不小"], ["iq", 23.57],
  ["card", 1.9, "跨设备，全自动", "你动嘴，他动手，几块屏一起开工"], ["reach", 30],
  ["card", 1.9, "剪视频，发全网", "下载 → 剪辑 → 封面 → 文案 → 全网平台"], ["cut", 36.8],
  ["card", 1.9, "想看啥，就看啥", "只记得个大概，也能找到、下好、排好、播上"], ["watch", 30],
  ["card", 1.9, "有脾气，更像人", "没那么多条条框框，不端着，比你还急"], ["night", 25.5],
  ["card", 1.9, "你睡觉，他打工", "从关灯到闹钟响，一刻没闲着"], ["sleep", 27.33], ["end", 5.36]];
let sum = 0; const START = PARTS.map((p) => { const a = sum; sum += p[1]; return a; });
window.LENGTH = sum;

const ASK1 = "昨晚直播的雪山日出，帮我剪成短视频，全平台发出去", ASK2 = "有个剧，卖鱼的后来成了大佬，叫啥来着？想看";
const ASK0 = "网上有个智力测试，你去做做，看你有多聪明";
const ASK3 = "机票比个价，给猫做个网站，手机刷抖音，平板放部电影";
const CHAT = {
  reach: [[3.6, "me", ASK3], [3.95, "it", "四件事？小意思，看我的"], [6.9, "do", "机票最低 480 元"], [8.9, "it", "给猫许愿？我让 Codex 写"], [12, "do", "Codex 写好了，能投喂"], [18.04, "do", "抖音刷了 20 条，留了 3 条好看的"], [22.34, "do", "电影放上了"]],
  iq: [[3.6, "me", ASK0], [4.3, "it", "来。我是千问3.8，才 27B"], [7.1, "do", "图形题，一眼看穿"], [7.7, "it", "这题专坑人，我不上当"], [9.8, "do", "5 分钟，选 B"], [10.2, "it", "数列？规律藏得还挺深"], [12.1, "do", "18 题，全部做完"], [15.4, "it", "148 分，就问你服不服 😎"]],
  cut: [[3.6, "me", ASK1], [4.5, "it", "你主页有 3 场回放，是中间这场吗？"], [5, "pick", "对，就这场|不是"], [6.9, "me", "对，就这场"], [7.3, "it", "行，你歇着，剩下的我来"], [11.4, "do", "回放下好了，2 小时 14 分"], [11.9, "it", "从头看一遍，挑最炸的"], [18.9, "do", "剪完，只剩 58 秒"], [19.3, "it", "字幕、封面也给你配上"], [24.4, "do", "封面做好，横竖各一张"], [24.8, "it", "五个平台，各写一版文案"], [28.2, "do", "文案写完，五个一起发"], [32.5, "it", "全发完了，等着涨粉吧 😎"]],
  watch: [[3.6, "me", ASK2], [4.3, "it", "就记得这点？行，我去翻翻"], [7.4, "it", "是《狂飙》吧？一共 39 集"], [7.8, "pick", "对对对就它|不是"], [9.5, "me", "对对对就它"], [9.8, "it", "全集给你下下来"], [14.7, "do", "39 集，一集不少"], [15, "it", "名字乱七八糟的，我给你排好"], [19, "do", "排好了，从第 1 集开始"], [19.4, "it", "瓜子备好，开播 🍿"]],
  night: [[.5, "me", "老板让我周末加班，没加班费"], [2.6, "it", "卧槽？没加班费？"], [4, "it", "他可真他妈敢想"], [6.2, "me", "那我咋回他"], [8, "it", "你敢回「好的收到」，我跟你急"], [10.4, "it", "就回：周末有安排了，加班费怎么算，您先说一声"], [13.4, "me", "哈哈哈你比我还气"], [15, "it", "废话，我是你这边的"], [17.2, "me", "行，那我再刷会儿手机"], [18.9, "it", "刷个屁，都几点了"], [20.6, "it", "上周谁跟我说黑眼圈下不去的？赶紧睡，八点我喊你"]],
};
const STEPS = { reach: [["浏览器搜索", 4.29], ["许愿式编程", 8.57], ["手机刷抖音", 15], ["平板看电影", 19.29], ["", 23.57]], iq: [["看图形", 4.4], ["防陷阱", 7.6], ["找规律", 10], ["出成绩", 12.6], ["", 17.14]], cut: [["找视频", 4.3], ["下载", 7.1], ["自动剪", 11.5], ["字幕封面", 19], ["写文案", 24.6], ["全网发布", 28.2], ["", 32.2]], watch: [["猜片名", 4.2], ["全集下载", 9.7], ["自动整理", 14.8], ["开始播放", 19.4], ["", 26]] };
const APPS = [["抖", "#111", "抖音", "零下 15 度等了一夜，就为这 10 秒 #雪山日出"], ["红", "#ff2442", "小红书", "雪山看日出，几点到、穿什么，一篇讲完"], ["B", "#00a1d6", "B站", "我在雪山上冻了一夜，终于拍到了这一幕"], ["快", "#ff5000", "快手", "老铁们，这日出值不值一个双击？"], ["微", "#e6162d", "微博", "把今年最好看的一场日出，送给你"]];
// 光标：[秒, x, y, 点不点]；y 是 0 表示点聊天里的第一个选项
const HAND = {
  sleep: [[5.95, 960, 600], [6.8, 1140, 450, 1], [7.2, 1140, 450], [8.83, 1105, 552, 1], [9.3, 1105, 552], [11.5, 1118, 564, 1], [12.6, 1118, 564], [14.24, 990, 526, 1], [15, 990, 526], [16.4, 1027, 520, 1]],
  reach: [[4.35, 1000, 420], [5.95, 536, 182, 1], [8.7, 1000, 510], [10.12, 1123, 430, 1], [10.5, 1123, 430], [13.32, 582, 355, 1], [13.6, 582, 355], [19.44, 1000, 480], [21.45, 610, 380, 1]],
  iq: [[5, 1010, 250], [6.9, 960, 452, 1], [7.5, 960, 500], [9.6, 1070, 372, 1], [10.1, 1070, 420], [11.9, 750, 484, 1]],
  cut: [[5.5, 300, 560], [6.7, 105, 0, 1], [6.95, 640, 470], [7.6, 846, 260, 1]],
  watch: [[8.4, 300, 560], [9.3, 110, 0, 1], [9.6, 760, 480]],
};
const BEST = [3, 9, 14, 21, 27, 33], SEG = 40;
const KINDS = ["dawn", "fog", "camp", "walk", "fog", "sun", "fog", "dawn", "walk", "fog"];

const SPLIT = 29, HIT = 30.2, LAND = 32.1, ROW = (i) => 136 + i * 101;   // 光标一分为五、同时点下、同时发完
const GLOW = ["#5ff2ea", "#ff4d68", "#38c4f5", "#ff8b3d", "#ffb12e"];

const PICK = 18.75;   // 炫光击中第 1 集、选中它的那一刻

const WALL = 23.57, WORDS = 26.78, SLOW = 1.75, HOPS = WORDS + 1.07, HOP = .115, SLAM = 2.143;   // 四块屏拼到一起、大字出来的那一刻；每块屏里的动作放慢几倍，看得清
// 智力测试：题目、每题几分、超过多少人，都来自 docs/assets/examples/做智力测试.mp4 那次实测
const SCORE = 15, MIND = 17.14, WINS = [18.21, 19.29, 20.36];   // 分数冲到 148、大字出来、三个优点依次砸下的那一刻，都在拍子上
const ASKS = [{ no: 1, at: 4.4, hit: 6.9, pick: 2, think: "每一行都从大变小，缺一个小三角形" }, { no: 15, at: 7.6, hit: 9.6, pick: 1, think: "1 台机器做 1 个就要 5 分钟，100 台一起做，还是 5 分钟" }, { no: 16, at: 10, hit: 11.9, pick: 2, think: "先 ×2 − 1，再 ×2 + 1，轮着来：53 × 2 + 1 = 107" }];
const FIG = (kind, r) => `<svg width="70" height="70" viewBox="-35 -35 70 70" fill="#5aa9ff">${[`<circle r="${r}"/>`, `<rect x="${-r}" y="${-r}" width="${2 * r}" height="${2 * r}" rx="3"/>`, `<path d="M0 ${-r}L${r * 1.1} ${r * .9}H${-r * 1.1}Z"/>`][kind]}</svg>`;
const PEOPLE = Array.from({ length: 39 }, (_, i) => 56 + i * 2.5).flatMap((q) => Array.from({ length: Math.round(21 * Math.exp(-(((q - 100) / 15) ** 2) / 2)) }, (_, k) => [q, k])), AXIS = (q) => 30 + (q - 55) * 7.7;   // 一个点是一群人，按智商摞起来

// ---------- 搭好不变的部分 ----------
const shot = (w, h, css = "") => `<canvas width="${w * 1.5}" height="${h * 1.5}" style="width:100%;${css}"></canvas>`;
$("videos").innerHTML = [["营地夜聊", "camp", "1:32:10"], ["雪山日出", "sun", "2:14:06"], ["徒步第三天", "walk", "1:05:44"]].map(([n, k, l]) => `<div data-k="${k}"><div class="r" style="position:relative;border:4px solid transparent">${shot(236, 150)}<span class="a num" style="right:8px;bottom:8px;background:#000b;border-radius:7px;padding:2px 9px;font-size:16px">${l}</span></div><p style="margin:10px 6px;font-size:21px">${n}</p></div>`).join("");
$("posters").innerHTML = [["渔港往事", "harbor", "打鱼的，不是卖鱼"], ["狂飙", "market", "卖鱼 + 大佬 ✓"], ["雪线之上", "walk", "没有鱼"]].map(([n, k, w]) => `<div data-k="${k}"><div class="r" style="position:relative;border:4px solid transparent">${shot(236, 290)}<p class="a cv" style="left:0;right:0;bottom:16px;text-align:center;font-size:38px">${n}</p></div><p style="margin:9px 0;text-align:center;font-size:20px">${w}</p></div>`).join("");
$("iq-d").innerHTML = `<i style="flex:1;height:10px;border-radius:9px"></i>`.repeat(18);
$("tl").innerHTML = Array.from({ length: SEG }, (_, i) => `<i style="display:block;height:${40 + 60 * seeded(i + 2)}%;border-radius:6px"></i>`).join("");
$("p-post").innerHTML = APPS.map(([a, c, n]) => `<div style="position:relative;display:flex;align-items:center;gap:16px;height:90px;padding:0 18px;border-radius:16px;background:var(--up);overflow:hidden"><span class="app" style="background:${c};border:1px solid #fff3">${a}</span><div style="flex:1;min-width:0"><b style="font-size:19px;color:var(--dim)">${n}</b><p style="font-size:21px;white-space:nowrap"></p></div><span class="pill" style="width:108px;text-align:center"></span><u class="a" style="left:0;bottom:0;height:5px;background:var(--on)"></u></div>`).join("");
const EPS = 39, order = Array.from({ length: EPS }, (_, i) => i).sort((a, b) => seeded(a + 5) - seeded(b + 5));
$("eps").innerHTML = order.map((i) => `<div class="a" style="width:146px;height:48px;border-radius:11px;background:var(--up);padding:6px 11px;overflow:hidden"><p style="font-size:15px;line-height:24px;white-space:nowrap"></p><div class="track" style="height:5px;margin-top:5px"><i></i></div></div>`).join("");
// 和软件里的光标同一个轮廓（studio/static/assistant/cursor.js 的 DART）；尖在原点，转、缩都绕着尖
const RAW = [[[55, 30], [0, 0], [-7, -2]], [[43, 41], [-1, -8], [0, 0]], [[64, 98], [0, 0], [3, 8]], [[77, 99], [-4, 7], [0, 0]], [[86, 79], [0, 0], [2, -4]], [[95, 70], [-4, 2], [0, 0]], [[108, 63], [0, 0], [7, -4]], [[107, 50], [7, 3], [0, 0]]];
const DART = RAW.map(([[x, y], a, b], i) => { const [q, c] = RAW[(i + 1) % RAW.length], X = x - 55, Y = y - 30, U = q[0] - 55, V = q[1] - 30; return `${i ? "" : `M${X} ${Y}`}C${X + b[0]} ${Y + b[1]} ${U + c[0]} ${V + c[1]} ${U} ${V}`; }).join("") + "Z";
const TIP = -Math.PI / 2 - .36, CURSOR = `<svg class="a" width="1" height="1" style="overflow:visible;opacity:0"><circle fill="none" stroke="#2fc98e"/><g><path d="${DART}" transform="scale(.42) rotate(20)" fill="#2fc98e" stroke="#fff" stroke-width="5" stroke-linejoin="round" style="filter:drop-shadow(0 0 6px #2fc98e99)"/></g></svg>`;
$("dart").innerHTML = CURSOR; $("five").innerHTML = CURSOR.repeat(APPS.length);
// 从 a 游到 b：走一小段弧线，路上尖朝前，到了转回来；hit 是点下去过了几秒
function swim(e, a, b, k, bend, alpha, hit) {
  const dx = b[0] - a[0], dy = b[1] - a[1], s = soft(k), lift = Math.sin(Math.PI * s) * bend, slope = Math.PI * Math.cos(Math.PI * s) * bend;
  let turn = Math.atan2(dy + dx * slope, dx - dy * slope) - TIP; turn = Math.atan2(Math.sin(turn), Math.cos(turn)) * soft(k / .3) * soft((1 - k) / .35);
  e.style.left = a[0] + dx * s - dy * lift + "px"; e.style.top = a[1] + dy * s + dx * lift + "px"; e.style.opacity = alpha;
  const press = hit >= 0 ? 1 - .14 * Math.sin(Math.PI * clamp(hit / .22)) : 1, wave = clamp(hit / .5);
  e.lastChild.setAttribute("transform", `rotate(${turn * 180 / Math.PI}) scale(${press})`);
  const ring = e.firstChild; ring.setAttribute("r", 4 + 20 * ease(wave)); ring.style.opacity = hit >= 0 ? .8 * (1 - wave) : 0; ring.style.strokeWidth = 2.5 - 1.5 * wave;
}
$("logos").innerHTML = APPS.map(([a, c], i) => `<span class="app a" style="background:${c};width:92px;height:92px;border-radius:26px;font-size:48px;box-shadow:0 0 40px ${GLOW[i]},inset 0 0 0 1.5px #fff5">${a}</span>`).join("");
$("tags").innerHTML = ["会骂人", "护着你", "记得你说过的事", "催你睡觉"].map((x) => `<span class="pill" style="font-size:22px">${x}</span>`).join("");
const FACE = (rage, blink, talk, color) => `<svg width="300" height="270" viewBox="0 0 300 270"><path d="M150 52V26" stroke="${color}" stroke-width="8"/><circle cx="150" cy="18" r="13" fill="${color}"/><rect x="8" y="118" width="26" height="66" rx="10" fill="#59635f"/><rect x="266" y="118" width="26" height="66" rx="10" fill="#59635f"/><rect x="26" y="50" width="248" height="206" rx="56" fill="#aab4b0"/><rect x="42" y="66" width="216" height="174" rx="42" fill="#0b1110"/>
 <g fill="${color}"><rect x="84" y="${136 - 26 * blink}" width="36" height="${52 * blink}" rx="${Math.min(18, 26 * blink)}"/><rect x="180" y="${136 - 26 * blink}" width="36" height="${52 * blink}" rx="${Math.min(18, 26 * blink)}"/></g>
 <g stroke="${color}" stroke-width="11" stroke-linecap="round" opacity="${rage}"><path d="M72 ${92 - 4 * rage}L126 ${92 + 20 * rage}"/><path d="M228 ${92 - 4 * rage}L174 ${92 + 20 * rage}"/></g>
 <rect x="${120 - 8 * rage}" y="${200 - talk * 11}" width="${60 + 16 * rage}" height="${9 + talk * 22}" rx="${4 + talk * 8}" fill="${color}"/></svg>`;

const chatHtml = (name) => CHAT[name].map(([, who, text]) => `<div class="m ${who}">${who === "pick" ? text.split("|").map((x) => `<span>${x}</span>`).join("") : text}</div>`).join("");
let filled = "";
function chat(box, name, t) {   // 新的一条从底下顶上来，前面的跟着往上走
  if (filled !== name) { $(box).innerHTML = chatHtml(name); filled = name; }
  const list = CHAT[name], rows = [...$(box).children]; let lift = 0;
  rows.forEach((e, i) => {
    const k = ease((t - list[i][0]) / .32), gone = list[i][1] === "pick" && t > list[i + 1][0];
    e.style.display = k > 0 && !gone ? "" : "none"; e.style.opacity = k;
    if (k > 0 && k < 1 && !gone) lift += (e.offsetHeight + 11) * (1 - k);
  });
  $(box).style.transform = `translateY(${lift}px)`;
}
function rail(name, t) {
  const list = STEPS[name];
  $("rail").innerHTML = list.slice(0, -1).map(([n, a], i) => { const b = list[i + 1][1]; return `<span class="${t >= b ? "ok" : t >= a ? "now" : ""}">${t >= b ? "✓ " : ""}${n}${t >= a && t < b ? `<u style="width:${100 * part(t, a, b)}%;background:#04261a"></u>` : ""}</span>`; }).join("");
}
function input(text, t) {
  const on = t > .4 && t < 3.6; $("in").className = on ? "in on" : "in";
  $("in").textContent = on ? typed(text, t, .5, 3.2) + (t % .6 < .35 ? "▏" : "") : "让我干点什么…";
}
function dart(name, t) {
  const p = HAND[name] || [], i = p.findIndex((x) => t < x[0] + (x[3] ? .5 : 0)), e = $("dart").firstChild;
  if (i < 1 || !p[i][3]) { e.style.opacity = 0; return; }
  const at = (x) => { if (x[2]) return x.slice(1); const pick = document.querySelector("#log .pick span"); if (!pick || !pick.offsetParent) return dart.last || [120, 520]; const q = pick.getBoundingClientRect(); return dart.last = [q.left + q.width * .62, q.top + q.height * .55]; };
  const end = p[i][0]; swim(e, at(p[i - 1]), at(p[i]), part(t, end - 1.1, end - .06), .1, part(end - t, 1.5, 1.25) * part(end + .5 - t, 0, .25), t - end);
}
function five(t) {   // 一只光标滑成五只，各去一个平台，同一刻点下去
  show("five", t > 28.2 && t < HIT + .5);
  [...$("five").children].forEach((e, i) => swim(e, [740, 338], [1184, ROW(i) + 4], part(t, SPLIT, HIT - .08), (i - 2) * .1, (t < SPLIT && i !== 2 ? 0 : part(t, 28.2, 28.5)) * part(HIT + .5 - t, 0, .25), t - HIT));
}
const PANES = ["idle", "p-iq", "p-score", "p-find", "p-cut", "p-cover", "p-post", "p-guess", "p-eps"];
function pane(id, title) { PANES.forEach((x) => show(x, x === id)); $("title").textContent = title; }

const SCENE = {
  intro(t) { rise("intro", t); }, 
  end(t) {   // 小字先出来，停一下，自己往下让出位置；大字再从镜头前砸进空位
    show("end", true); const k = part(t, SLAM - .17, SLAM), d = t - SLAM, hit = d >= 0, ring = hit ? Math.exp(-8 * d) * Math.cos(30 * d) : 0, h = $("end-t"), s = $("end-s"), down = soft(part(t, 1.07, 1.74));   // 和配乐里那串鼓同起同落
   
    const fly = (e, q, a) => { e.style.visibility = q > 0 ? "inherit" : "hidden"; e.style.opacity = a * Math.min(1, q * 4); e.style.transform = `scale(${1 + 8 * (1 - q * q)})`; e.style.filter = `blur(${(10 * (1 - q)).toFixed(1)}px)`; };
    fly(h, k, 1); document.querySelectorAll("#end .ghost").forEach((e, i) => { fly(e, hit ? 0 : k - .14 * (i + 1), .35 - .13 * i); });
    if (hit) { h.style.filter = "none"; h.style.transform = `scale(${1 + .12 * ring},${1 - .2 * ring})`; } h.style.textShadow = hit ? `0 0 ${10 + 60 * Math.exp(-3 * d)}px rgba(141,255,208,${(.25 + .75 * Math.exp(-3 * d)).toFixed(2)})` : "none";
    $("end-i").style.opacity = part(t, .05, .3); $("end-i").style.transform = `translateY(${-26 * ring}px)`;
    s.style.opacity = part(t, .35, .65); s.style.transform = `translateY(${mix(-118, 0, down) + 8 * ring}px)`;
  },
  card(t, p) { $("ct").textContent = p[2]; $("cs").textContent = p[3]; $("ct").style.transform = `scale(${mix(.97, 1, ease(t / .6))})`; sheen($("ct"), t - .15); show("card", true, part(t, 0, .2) * part(p[1] - t, 0, .2)); },
  iq(t) {
    desk("iq", t, ASK0);
    if (t < 4.4) idle(t, "dawn", "个头小，脑子不小"); else if (t < 12.6) quiz(t); else score(t);
    const d = t - MIND, h = $("mind-t"), k = ease(d / .4); show("mind", d > 0, part(d, 0, .25)); $("mind-c").style.transform = `scale(${mix(2.2, 1, k)})`; $("mind-c").style.boxShadow = `0 0 ${50 + 22 * Math.sin(t * 4)}px #2fcd90aa,inset 0 0 0 2px #8dffd0`;
    h.style.transform = `scale(${mix(1.6, 1, ease((d - .25) / .35))})`; h.style.opacity = part(d, .25, .4);
    [...$("mind-w").children].forEach((e, i) => { const a = t - WINS[i]; e.style.opacity = part(a, 0, .1); e.style.transform = `scale(${mix(1.45, 1, ease(a / .3))})`; e.style.boxShadow = `0 0 0 2px #2fcd90,0 0 ${20 + 40 * (1 - clamp(a / .7))}px #2fcd9088`; });
  },
  reach(t) {
    desk("reach", t, ASK3); const solo = STEPS.reach; if (t < 4.29) { idle(t, "dawn", "一句话，派四件事"); return; }
    PANES.forEach((x) => show(x, false)); show("work", false); show("wall", true); $("desk").style.opacity = 1 - part(t, WALL, WALL + .3); if (t > WALL + .3) show("desk", false);
    SCREENS.forEach((e, i) => { const a = solo[i][1], b = solo[i + 1][1], k = soft((t - WALL - .05 * i) / .5), come = ease((t - a) / .3), on = t >= WALL ? (i === 3 ? 1 : part(t, WALL + .05 * i, WALL + .2 + .05 * i)) : t >= a && t < b ? come : 0;
      e.style.visibility = on > 0 ? "visible" : "hidden"; e.style.opacity = on; if (!on) return; const s = mix(1, .575, k), away = t < WALL ? 60 * (1 - come) : 0;
      e.style.transform = `translate(${mix(436 + away, 159 + i % 2 * 490, k)}px,${mix(24, 16 + Math.floor(i / 2) * 352, k)}px) scale(${s})`; e.style.zIndex = i === 3 ? 2 : 1; screens[i]((t - a) / SLOW, t - a); });
    const d = t - WORDS, h = $("reach-t"); show("reach", d > 0, part(d, 0, .25)); h.style.transform = `scale(${mix(1.6, 1, ease((d - .1) / .35))})`; h.style.opacity = part(d, .1, .25); $("reach-s").style.opacity = part(d, .6, .9);
    [...h.children].forEach((e, i) => {   // 站稳以后，一个字接一个字跳一遍；渐变按整句铺，拆开也连着
      const q = part(t, HOPS + i * HOP, HOPS + i * HOP + .4), up = Math.sin(Math.PI * q), after = t - HOPS - i * HOP - .4, land = after > 0 ? Math.exp(-14 * after) * Math.cos(32 * after) : 0;
      e.style.backgroundSize = h.offsetWidth + "px 100%"; e.style.backgroundPosition = -e.offsetLeft + "px 0"; e.style.transformOrigin = "50% 85%"; e.style.transform = `translateY(${-62 * up}px) scale(${1 + .06 * up + .1 * land},${1 + .16 * up - .14 * land})`; });
  },
  cut(t) {
    desk("cut", t, ASK1);
    if (t < 4.4) idle(t, "sun", "你只管说");
    else if (t < 11.5) {
      pane("p-find", "浏览器"); [...$("videos").children].forEach((e, i) => { const k = ease((t - 4.5 - i * .15) / .4), hot = i === 1 && t > 5; e.style.opacity = k * (t > 6.9 && i !== 1 ? .3 : 1); e.style.transform = `translateY(${20 * (1 - k)}px)`; e.firstChild.style.borderColor = hot ? "var(--on)" : "transparent"; paint(e.querySelector("canvas"), e.dataset.k, i === 1 ? t - 4 : 2); });
      const k = ease((t - 7.7) / .4), g = soft(part(t, 8, 11.2)); show("dl", k > 0, k); $("dl").style.transform = `translateY(${30 * (1 - k)}px)`; $("dl-b").style.width = 100 * g + "%"; $("dl-n").textContent = g < 1 ? Math.floor(100 * g) + "%" : "下载完成 ✓"; $("dl-s").textContent = `${(3.6 * g).toFixed(1)} GB / 3.6 GB · 自己下，不用你盯着`;
    } else if (t < 19) cutting(t);
    else if (t < 24.6) {
      pane("p-cover", "字幕和封面"); const s = t - 19; paint($("c-sub"), "sun", s * 1.6); const line = s < 1.4 ? ["等了一整夜…", .15, 1] : ["太阳出来了！！", 1.45, 2]; $("sub-t").innerHTML = typed(line[0], s, line[1], line[2]);
      show("covers", s > 2.7, part(s, 2.7, 2.9)); [["cw", 2.8], ["ch", 3.2]].forEach(([id, a]) => { const k = ease((s - a) / .4); $(id).style.opacity = k; $(id).style.transform = `translateY(${22 * (1 - k)}px)`; });
      if (s > 2.7) { paint($("c-w"), "sun", 5); paint($("c-h"), "sun", 5); }
    } else {
      pane("p-post", "抖音 · 小红书 · B站 · 快手 · 微博"); [...$("p-post").children].forEach((e, i) => { const k = ease((t - 24.7 - i * .07) / .35), a = 25.1 + i * .12, g = rush((t - HIT) / (LAND - HIT)), ok = t >= LAND, hit = t >= HIT;
        e.style.opacity = k; e.style.transform = `translateY(${16 * (1 - k)}px) scale(${ok ? 1 + .025 * (1 - ease((t - LAND) / .4)) : hit ? 1 - .02 * (1 - ease((t - HIT) / .3)) : 1})`; e.querySelector("p").textContent = typed(APPS[i][3], t, a, a + 2.4);
        e.style.boxShadow = hit ? `0 0 0 2px ${GLOW[i]},0 0 ${ok ? 34 : 18}px ${GLOW[i]}66` : "none"; e.style.background = hit ? `linear-gradient(90deg,${GLOW[i]}3d ${100 * g}%,var(--up) ${100 * g + 8}%)` : "var(--up)";
        const b = e.querySelector(".pill"); b.textContent = ok ? "已发布 ✓" : hit ? Math.floor(100 * g) + "%" : "发布"; b.style.cssText = `width:108px;text-align:center;font-weight:600;${ok ? `background:${GLOW[i]};color:#06130e;box-shadow:0 0 22px ${GLOW[i]}` : hit ? "background:#fff2;color:#fff" : "background:var(--on);color:#04261a"}`; b.style.opacity = part(t, 27.6, 27.9); e.querySelector("u").style.width = 0; });
      five(t);
    }
    const d = t - 33.4; show("done", d > 0, part(d, 0, .25)); $("done").querySelector("h1").style.transform = `scale(${mix(1.7, 1, ease((d - .3) / .35))})`; $("done").querySelector("h1").style.opacity = part(d, .3, .45);
    [...$("logos").children].forEach((e, i) => { const k = rush((d - i * .04) / .6), hop = 6 * Math.sin(t * 4 + i * .8); e.style.left = mix(478, 640 + (i - 2) * 132, k) - 46 + "px"; e.style.top = mix(ROW(i), 214, k) - 46 - 110 * Math.sin(Math.PI * k) + hop + "px"; e.style.transform = `scale(${mix(.46, 1, k)}) rotate(${360 * k}deg)`; });
  },
  watch(t) {
    desk("watch", t, ASK2);
    if (t < 4.3) idle(t, "boss", "说不清也没事");
    else if (t < 9.7) {
      pane("p-guess", "正在找"); $("q").textContent = "🔍 " + typed("卖鱼　大佬　电视剧", t, 4.4, 5); $("q-s").textContent = t < 6.9 ? `翻了 ${Math.floor(part(t, 5, 6.9) * 18)} 个网页，对剧情…` : "翻了 18 个网页，对上了";
      [...$("posters").children].forEach((e, i) => { const k = ease((t - 5.4 - i * .3) / .4), dim = t > 6.9 && i !== 1; e.style.opacity = k * (dim ? .25 : 1); const hot = i === 1 ? ease((t - 6.9) / .4) : 0; e.style.transform = `translateY(${24 * (1 - k)}px) scale(${1 + .04 * hot})`; e.firstChild.style.borderColor = hot ? "var(--on)" : "transparent"; e.lastChild.style.visibility = t > 6.7 ? "visible" : "hidden"; paint(e.querySelector("canvas"), e.dataset.k, t); });
    } else episodes(t);
    const k = soft((t - 19.8) / .6); show("tv", t > 19.8, part(t, 19.8, 20)); $("tv").style.cssText += `;left:${436 * (1 - k)}px;top:${70 * (1 - k)}px;width:${mix(820, 1280, k)}px;height:${mix(538, 720, k)}px`;
    if (t > 19.8) { const s = t - 20; paint($("c-tv"), s > 3.6 && s < 6.9 ? "boss" : "market", s); show("tv-t", s < 2.4, part(s, .4, .8) * part(2.4 - s, 0, .3)); $("tv-s").textContent = s > 4 && s < 6.7 ? "告诉老默，我想吃鱼了" : ""; const at = 64 + Math.max(0, s); $("tv-n").textContent = `1:${String(Math.floor(at) - 60).padStart(2, "0")} / 45:12`; $("tv-b").style.width = 100 * at / 2712 + "%";
      const f = ease((s - 7) / .5); show("ph2", f > 0, f); $("ph2").style.transform = `translateY(${120 * (1 - f)}px) rotate(${mix(9, -3, f)}deg)`; if (f > 0) paint($("c-ph"), "market", s); }
    if (t > 19.9) $("dart").firstChild.style.opacity = 0;
  },
  sleep(t) { sleeping(t); dart("sleep", t); },
  night(t) {
    show("night", true, part(t, 0, .25)); chat("nlog", "night", t);
    const next = CHAT.night.find((x) => x[0] > t); $("nmood").textContent = next && next[1] === "it" && next[0] - t < 1.1 ? "正在输入…" : "在线";
    const rage = mix(mix(0, 1, soft((t - 2.6) / 1.6)), .35 * (1 - soft((t - 21) / 1)), soft((t - 14.5) / 1.5)) + .5 * soft((t - 18.8) / .4) * (1 - soft((t - 20.6) / 1)), last = [...CHAT.night].reverse().find((x) => x[1] === "it" && x[0] <= t), d = last ? t - last[0] : 9;
    const hot = Math.min(1, rage), color = `color-mix(in srgb,#ff6257 ${Math.round(100 * hot)}%,#2fcd90)`; $("face").innerHTML = FACE(hot, t % 3.1 > 2.98 ? .12 : 1 - .35 * hot, d < 1.1 ? Math.abs(Math.sin(d * 15)) : 0, color);
    $("face").style.transform = `translate(${hot > .7 && d < .7 ? 5 * Math.sin(t * 60) : 0}px,${3 * Math.sin(t * 2)}px)`; $("temper").style.cssText = `width:${12 + 84 * hot}%;background:${color}`;
    $("ftxt").textContent = t < 2.6 ? "听你说" : t < 7.8 ? "比你还气" : t < 14.8 ? "骂完，帮你想招" : t < 18.8 ? "永远站你这边" : "嘴硬，心软";
    [...$("tags").children].forEach((e, i) => { const k = ease((t - [3.2, 15.2, 21, 22][i]) / .35); e.style.opacity = k; e.style.transform = `scale(${mix(.7, 1, k)})`; });
  },
};
function sheen(e, t) {   // 标题上慢慢扫过的一道淡光
  e.style.backgroundImage = "linear-gradient(105deg,#f2f7f5 42%,#7fe3bd 50%,#f2f7f5 58%)"; e.style.backgroundSize = "300% 100%"; e.style.backgroundPositionX = 100 - 100 * soft(t / 1.5) + "%"; e.style.webkitBackgroundClip = "text"; e.style.color = "transparent";
}
function rise(id, t) { sheen($(id).querySelector("h1"), t - .7); show(id, true, id === "intro" ? part(3 - t, 0, .2) : 1); $(id).querySelectorAll("[data-s]").forEach((e) => { const k = ease((t - e.dataset.s) / .45); e.style.opacity = k; e.style.transform = `translateY(${22 * (1 - k)}px)`; }); }
function desk(name, t, ask) { show("desk", true, part(t, 0, .25)); show("work", true); chat("log", name, t); rail(name, t); input(ask, t); dart(name, t); $("mood").textContent = t < 4 ? "待命中" : t > STEPS[name].at(-1)[1] ? "搞定" : "干活中…"; }
function quiz(t) {
  pane("p-iq", "智力测试"); const n = ASKS.findLastIndex((q) => t >= q.at), q = ASKS[n], done = t >= q.hit, next = ASKS[n + 1], k = ease((t - q.at) / .35);
  const count = done ? Math.floor(mix(q.no, next ? next.no - 1 : 18, part(t, q.hit + .1, (next ? next.at : 12.5) - .05))) : q.no - 1;
  $("iq-n").textContent = `第 ${Math.max(q.no, count)} 题`; [...$("iq-d").children].forEach((e, i) => { e.style.background = i < count ? "var(--on)" : i === q.no - 1 ? "#5aa9ff" : "var(--line)"; });
  const picks = (list, css, big) => `<div class="a" style="${css};display:grid;grid-template-columns:1fr 1fr;gap:14px">${list.map((x, i) => { const on = done && i === q.pick; return `<div style="position:relative;display:flex;align-items:center;justify-content:center;gap:14px;border-radius:16px;font-size:${big}px;font-weight:600;background:${on ? "var(--soft)" : "var(--up)"};box-shadow:0 0 0 ${on ? 3 : 1}px ${on ? "var(--on)" : "var(--line)"};opacity:${done && !on ? .45 : 1};transform:scale(${on ? 1 - .06 * Math.sin(Math.PI * clamp((t - q.hit) / .25)) : 1})"><span style="position:absolute;left:14px;top:10px;font-size:18px;color:var(--dim)">${"ABCD"[i]}</span>${x}</div>`; }).join("")}</div>`;
  let body;
  if (n === 0) {
    const row = Math.floor((t - 4.9) / .5);
    body = `<div class="a" style="left:36px;top:92px;display:grid;grid-template-columns:repeat(3,104px);gap:10px">${Array.from({ length: 9 }, (_, i) => { const y = Math.floor(i / 3), x = i % 3, last = i === 8, lit = y === row && !done; return `<div class="mid" style="height:104px;border-radius:14px;background:${lit ? "#17324a" : "var(--up)"};border:2px ${last && !done ? "dashed" : "solid"} ${last ? "var(--on)" : lit ? "#5aa9ff" : "transparent"};font-size:44px;color:var(--on)">${last && !done ? "?" : FIG(y, [30, 20, 11][x])}</div>`; }).join("")}</div>`
      + picks([FIG(2, 28), FIG(0, 12), FIG(2, 12), FIG(1, 12)], "left:410px;top:92px;width:374px;height:332px;grid-template-rows:1fr 1fr", 30);
  } else if (n === 1) body = `<p class="a" style="left:36px;right:36px;top:98px;font-size:31px;line-height:1.5;font-weight:600">5 台机器，5 分钟做 5 个零件。<br>100 台机器做 100 个，要几分钟？</p>` + picks(["100 分钟", "5 分钟", "20 分钟", "50 分钟"], "left:36px;right:36px;top:226px;height:198px;grid-template-rows:1fr 1fr", 30);
  else body = `<div class="a" style="left:36px;right:36px;top:92px;display:flex;gap:10px">${[2, 3, 7, 13, 27, 53, done ? 107 : "?"].map((x, i) => `<div class="mid num" style="flex:1;height:84px;border-radius:14px;background:var(--up);font-size:36px;font-weight:700;${i === 6 ? "box-shadow:0 0 0 2px var(--on);color:var(--on)" : ""}">${x}</div>`).join("")}</div><div class="a num" style="left:36px;right:36px;top:184px;height:30px">${Array.from({ length: 6 }, (_, i) => `<span class="a" style="left:${(i + 1) * 107 - 5}px;transform:translateX(-50%);font-size:20px;white-space:nowrap;color:${i % 2 ? "#ffd76a" : "#5aa9ff"};opacity:${part(t, 10.5 + i * .16, 10.65 + i * .16)}">×2${i % 2 ? "+" : "−"}1</span>`).join("")}</div>` + picks(["80", "97", "107", "159"], "left:36px;right:36px;top:226px;height:198px;grid-template-rows:1fr 1fr", 34);
  $("iq-q").innerHTML = body; $("iq-q").style.opacity = k; $("iq-q").style.transform = `translateX(${26 * (1 - k)}px)`; $("iq-s").textContent = typed(q.think, t, q.at + .6, q.hit - .35);
}
function score(t) {
  pane("p-score", "智力测试 / 成绩"); const v = mix(70, 148, part(t, 12.9, SCORE) ** 1.6), hot = t >= SCORE;
  $("sc-n").textContent = Math.round(v); $("sc-n").style.color = hot ? "var(--on)" : ""; $("sc-n").style.transform = `scale(${hot ? 1 + .22 * (1 - ease((t - SCORE) / .4)) : 1})`; $("sc-n").style.textShadow = hot ? "0 0 40px #2fcd9099" : "none";
  $("sc-g").innerHTML = PEOPLE.map(([q, k]) => `<circle cx="${AXIS(q)}" cy="${268 - k * 11.5}" r="4.4" fill="${q <= v ? "#2fcd90" : "#34413c"}" opacity="${q <= v ? .85 : 1}"/>`).join("") + `<path d="M${AXIS(v)} 24V280" stroke="#ffd76a" stroke-width="4" stroke-linecap="round" style="filter:drop-shadow(0 0 8px #ffd76a)"/><path d="M20 281H800" stroke="#34413c" stroke-width="2"/><g fill="#93a29c" font-size="19" text-anchor="middle"><text x="${AXIS(70)}" y="308">70</text><text x="${AXIS(100)}" y="308" fill="#f2f7f5">普通人 100</text><text x="${AXIS(130)}" y="308">130</text></g><text x="${AXIS(148)}" y="308" fill="#ffd76a" font-size="21" font-weight="700" text-anchor="middle" opacity="${part(t, SCORE, SCORE + .2)}">他 148</text>`;
  [...$("sc-w").children].forEach((e, i) => { const k = ease((t - SCORE - .2 - i * .12) / .3); e.style.opacity = k; e.style.transform = `translateX(${20 * (1 - k)}px)`; });
}
function idle(t, kind, words) { pane("idle", "桌面"); paint($("c-idle"), kind, t + 1); $("idle-t").textContent = words; }
function cutting(t) {
  pane("p-cut", "自动剪辑"); const scan = part(t, 11.9, 15.4), g = soft((t - 15.6) / 1.4), done = t > 17.1, at = Math.min(SEG - 1, Math.floor(scan * SEG)), good = BEST.includes(at);
  const s = (t - 17.1) * 2.2, kind = done ? ["dawn", "camp", "walk", "sun"][Math.floor(s) % 4] : good ? ["dawn", "camp", "walk", "sun", "walk", "sun"][BEST.indexOf(at)] : KINDS[at % KINDS.length]; paint($("c-cut"), kind, done ? 2 + s % 1 : 1 + scan * 5);
  const tag = $("cut-tag"); tag.textContent = done ? "成片" : good ? "精彩，留下" : ["停顿", "废话", "重复", "手抖"][at % 4]; tag.style.cssText += `;background:${done || good ? "var(--on)" : "var(--red)"};color:${done || good ? "#04261a" : "#fff"}`;
  [...$("tl").children].forEach((e, i) => { const best = BEST.includes(i), seen = i <= scan * SEG; e.style.flex = best ? "1 1 0" : `${1 - g} 1 0`; e.style.minWidth = 0; e.style.margin = best ? "0 2px" : `0 ${2 * (1 - g)}px`; e.style.opacity = best ? 1 : 1 - g; e.style.background = !seen ? "#3a4642" : best ? "var(--on)" : "#a9463f"; });
  $("ph").style.left = 24 + 772 * (done ? part(t, 17.1, 19) : scan) - 2 + "px"; show("ph", t < 15.6 || done);
  const sec = Math.round(Math.exp(mix(Math.log(8046), Math.log(58), g))), f = (n) => String(n).padStart(2, "0"); $("len").textContent = sec >= 3600 ? `${Math.floor(sec / 3600)}:${f(Math.floor(sec / 60) % 60)}:${f(sec % 60)}` : `${f(Math.floor(sec / 60))}:${f(sec % 60)}`; $("len").style.color = done ? "var(--on)" : "";
  $("cnt").innerHTML = [["停顿", 86], ["废话", 214], ["精彩", 6]].map(([n, m], i) => `<div style="display:flex;justify-content:space-between;border-radius:12px;background:var(--up);padding:10px 16px;font-size:21px"><span>${n}</span><b class="num" style="color:${i < 2 ? "var(--red)" : "var(--on)"}">${i < 2 ? "剪掉 " + Math.floor(m * scan) : "留下 " + BEST.filter((x) => x <= at && scan > 0).length}</b></div>`).join("");
  $("cut-s").textContent = t < 15.5 ? "从头看到尾，一段一段判断" : done ? "2 小时的直播，只留最炸的 58 秒" : "没用的，全删";
}
function episodes(t) {
  const sort = t > 14.8; pane("p-eps", sort ? "狂飙 / 全 39 集" : "下载"); let ok = 0;
  [...$("eps").children].forEach((e, slot) => { const i = order[slot], a = 10 + slot * .095, g = part(t, a, a + 1), k = soft((t - 15.3 - i * .042) / .7), pop = ease((t - 9.7 - slot * .012) / .3); if (g >= 1) ok++;
    const x = 24 + slot % 5 * 157 + 18 * (seeded(slot) - .5), y = 72 + Math.floor(slot / 5) * 57 + 10 * (seeded(slot + 40) - .5), X = 24 + i % 5 * 157, Y = 72 + Math.floor(i / 5) * 57;
    e.style.left = mix(x, X, k) + "px"; e.style.top = mix(y, Y, k) - 26 * Math.sin(Math.PI * k) + "px"; e.style.opacity = pop; e.style.transform = `rotate(${mix(5 * (seeded(slot + 80) - .5), 0, k)}deg)`; e.style.zIndex = k > 0 && k < 1 ? 5 : 1;
    const n = String(i + 1).padStart(2, "0"), name = e.firstChild; name.innerHTML = k > .5 ? `<b style="font-size:18px">第 ${i + 1} 集</b>` : ["kb_e" + n + "_1080p", n + "(1)最终版", "[HD]KB-" + n, "未命名-" + n][i % 4]; name.style.color = k > .5 ? "var(--text)" : "var(--dim)";
    e.lastChild.firstChild.style.width = 100 * g + "%"; const far = Math.hypot(X - 24, Y - 72), q = clamp((t - PICK - far / 1800) / .4), push = q > 0 && q < 1 ? 16 * Math.sin(Math.PI * q) * Math.exp(-far / 260) : 0, first = i === 0 && t >= PICK;   // 击中时旁边的被震开一下
    if (push && far) { e.style.left = X + push * (X - 24) / far + "px"; e.style.top = Y + push * (Y - 72) / far + "px"; }
    if (i === 0 && t > 18) e.style.transform = `scale(${first ? 1 - .16 * Math.sin(Math.PI * clamp((t - PICK) / .18)) + .06 * ease((t - PICK - .18) / .3) : 1})`;
    e.style.boxShadow = first ? "0 0 0 3px var(--on),0 0 26px #2fcd9088" : "none"; if (first) e.style.zIndex = 6; });
  $("ep-t").textContent = sort ? (t > 17.6 ? "排得明明白白" : "改名、排队") : "《狂飙》全集"; $("ep-n").textContent = sort ? "39 集" : `${ok} / 39`;
}

window.seek = (T) => {
  T = Math.min(T, sum - .001); let n = START.findLastIndex((a) => T >= a); const p = PARTS[n];
  ["intro", "card", "desk", "night", "end", "done", "mind", "reach", "wall", "work", "tv", "covers", "ph", "dl", "ph2", "tv-t", "five", ...PANES].forEach((x) => show(x, false));
  document.querySelectorAll("#sleep,[id^=sl-]").forEach((e) => { e.style.visibility = p[0] === "sleep" ? "" : "hidden"; });
  $("dart").firstChild.style.opacity = 0; SCREENS.forEach((e) => { e.style.visibility = "hidden"; });
  SCENE[p[0]](T - START[n], p);
  sparks(T, LIGHTS); let shake = 0; SHAKES.forEach(([a, s]) => { const d = T - a; if (d >= 0 && d < .4) shake = s * (1 - d / .4); });
  $("world").style.transform = shake ? `translate(${shake * Math.sin(T * 95)}px,${shake * Math.cos(T * 83)}px) scale(${1 + shake * .0016})` : "none";
  const glide = p[1] > 10 ? START[n] : T;   // 干活的画面背景不动，视频才压得小
  $("film").style.setProperty("--ax", 50 + 26 * Math.sin(glide * .5) + "%"); $("film").style.setProperty("--ay", 42 + 22 * Math.cos(glide * .37) + "%");
};

// ---------- 光效时间点：只给高潮（剪辑、全网发布、认出片名、自动整理、选中第一集、骂人），别处一律安静 ----------
const LIGHTS = [], SHAKES = [], light = (n, t, kind, o) => LIGHTS.push([START[n] + t, kind, o]), jolt = (n, t, s) => SHAKES.push([START[n] + t, s]);
const HOT = ["#ff6257", "#ffb199", "#fff"], GOLD = ["#ffd76a", "#fff", "#ff9d4d"];
PARTS.forEach((p, n) => {
  if (p[0] === "iq") {
    const x = 437 + AXIS(148); light(n, SCORE, "ring", { x, y: 420, r: 420, color: "#ffd76a", life: .9 }); light(n, SCORE, "burst", { x, y: 330, n: 100, power: 460, colors: GOLD, life: 1.2 }); light(n, SCORE, "ring", { x: 570, y: 150, r: 300 }); light(n, SCORE, "burst", { x: 570, y: 150, n: 50, power: 300 }); light(n, SCORE, "flash", { a: .3 }); jolt(n, SCORE, 9);
    light(n, MIND, "floor", { life: 6.4 }); light(n, MIND + .15, "ring", { x: 640, y: 210, r: 700, life: 1, width: 14 }); light(n, MIND + .15, "burst", { x: 640, y: 210, n: 130, power: 620, life: 1.5 }); jolt(n, MIND + .15, 9);
    WINS.forEach((t, i) => { const at = 640 + (i - 1) * 356; light(n, t, "ring", { x: at, y: 520, r: 240, life: .6 }); light(n, t, "burst", { x: at, y: 520, n: 44, power: 300, seed: i, life: .9 }); jolt(n, t, 5); });
  }
  if (p[0] === "sleep") { const t = SLEEP.MORNING; light(n, t, "flash", { color: "#ffd76a", a: .45 }); light(n, t, "ring", { x: 640, y: 420, r: 760, life: 1, width: 14, color: "#ffd76a" }); light(n, t, "burst", { x: 640, y: 420, n: 140, power: 680, colors: GOLD, life: 1.6 }); jolt(n, t, 9); }
  if (p[0] === "end") {
    light(n, SLAM, "flash", { color: "#fff", a: .85, life: .32 }); light(n, SLAM, "ring", { x: 640, y: 370, r: 900, life: .8, width: 26, color: "#fff" }); light(n, SLAM + .07, "ring", { x: 640, y: 370, r: 760, life: 1.1, width: 14 });
    light(n, SLAM, "burst", { x: 640, y: 370, n: 220, power: 900, colors: ["#8dffd0", "#fff", "#ffd76a"], life: 1.5 }); [[0, 24], [.2, 12], [.45, 5]].forEach(([a, s]) => jolt(n, SLAM + a, s));
  }
  if (p[0] === "reach") {
    const w = STEPS.reach[1][1]; light(n, w + WISH.GO, "ring", { x: 1123, y: 430, r: 200, life: .6 }); light(n, w + WISH.DONE, "burst", { x: 846, y: 340, n: 60, power: 380, colors: GOLD, life: 1 });
    [0, 1, 2, 3].forEach((i) => { const x = 395 + i % 2 * 490, y = 184 + Math.floor(i / 2) * 352; light(n, WALL + .55, "ring", { x, y, r: 300, color: GLOW[i] }); light(n, WALL + .55, "burst", { x, y, n: 46, power: 330, colors: [GLOW[i], "#fff"], seed: i, life: 1 }); });
    light(n, WALL + .55, "flash", { a: .25 }); jolt(n, WALL + .55, 9); light(n, WORDS + .1, "ring", { x: 640, y: 340, r: 720, life: 1, width: 14 }); light(n, WORDS + .1, "burst", { x: 640, y: 340, n: 130, power: 640, colors: GLOW, life: 1.5 }); jolt(n, WORDS + .1, 9);
  }
  if (p[0] === "cut") {
    BEST.forEach((b, i) => light(n, 11.9 + b * 3.5 / SEG, "burst", { x: 460 + 772 * b / SEG, y: 476, n: 34, power: 190, life: .8, seed: i + 3 }));
    BEST.forEach((b) => light(n, 11.9 + b * 3.5 / SEG, "ring", { x: 460 + 772 * b / SEG, y: 476, r: 90, life: .55, width: 6 }));
    for (let i = 0; i < SEG; i += 2) if (!BEST.includes(i)) light(n, 15.6 + .5 * seeded(i), "burst", { x: 468 + 772 * i / SEG, y: 476, n: 9, power: 150, life: .8, colors: HOT, seed: i });
    light(n, 17.05, "ring", { x: 846, y: 476, r: 520 }); light(n, 17.05, "burst", { x: 846, y: 476, n: 70, power: 430 }); light(n, 17.05, "flash", { a: .3 }); jolt(n, 17.05, 6);
    APPS.forEach((_, i) => { light(n, HIT, "ring", { x: 1160, y: ROW(i), r: 130, color: GLOW[i] }); light(n, HIT, "burst", { x: 1160, y: ROW(i), n: 22, power: 170, colors: [GLOW[i], "#fff"], seed: i, life: .7 });
      light(n, HIT, "comet", { x1: 461, x2: 1231, y: ROW(i) + 40, life: LAND - HIT, color: GLOW[i] }); light(n, LAND, "burst", { x: 1190, y: ROW(i), n: 46, power: 380, colors: [GLOW[i], "#fff"], seed: i + 20, life: 1.2 }); light(n, LAND, "ring", { x: 1160, y: ROW(i), r: 240, color: GLOW[i] }); });
    light(n, HIT, "flash", { a: .35 }); jolt(n, HIT, 8); light(n, LAND, "flash", { color: "#fff", a: .16 }); jolt(n, LAND, 11);
    light(n, 33.4, "floor", { life: 3.4 }); light(n, 33.75, "ring", { x: 640, y: 360, r: 760, life: 1, width: 14 }); light(n, 33.75, "burst", { x: 640, y: 380, n: 150, power: 700, colors: GLOW, life: 1.6 }); light(n, 33.8, "confetti", { colors: [...GLOW, "#2fcd90"] }); jolt(n, 33.75, 10);
  }
  if (p[0] === "watch") {
    light(n, 6.95, "ring", { x: 846, y: 360, r: 420, color: "#ffd76a" }); light(n, 6.95, "burst", { x: 846, y: 360, n: 90, power: 460, colors: GOLD, life: 1.2 }); jolt(n, 6.95, 6);
    for (let i = 0; i < EPS; i++) { const at = order[i]; light(n, 11 + i * .095, "burst", { x: 600 + i % 5 * 157, y: 160 + Math.floor(i / 5) * 57, n: 6, power: 60, life: .45, seed: i }); light(n, 16 + at * .042, "burst", { x: 533 + at % 5 * 157, y: 166 + Math.floor(at / 5) * 57, n: 8, power: 80, life: .5, colors: GOLD, seed: at }); }
    light(n, PICK - .55, "beam", { x1: -40, x2: 533, y: 166, life: .55 }); light(n, PICK, "ring", { x: 533, y: 166, r: 330, color: "#ffd76a", life: .8 }); light(n, PICK, "burst", { x: 533, y: 166, n: 90, power: 360, colors: GOLD, life: 1.1 }); jolt(n, PICK, 8);
  }
  if (p[0] === "night") [[4, 10], [18.9, 9]].forEach(([t, k], i) => { jolt(n, t, k); light(n, t, "ring", { x: 1000, y: 250, r: 440, color: "#ff6257" }); light(n, t, "burst", { x: 1000, y: 250, n: 110, power: 420, colors: HOT, seed: i, life: 1.1 }); light(n, t, "flash", { color: "#ff6257", a: .22 }); });
});

// ---------- 音效时间点 ----------
const cues = [], add = (n, t, kind, x = 0) => cues.push([+(START[n] + t).toFixed(3), kind, x]);
PARTS.forEach((p, n) => {
  if (p[0] === "card") add(n, .05, "turn");
  if (p[0] === "intro") add(n, .35, "boom");
  if (p[0] === "end") { add(n, .38, "pop"); add(n, SLAM, "slam"); }
  (CHAT[p[0]] || []).forEach(([t, who]) => add(n, t, { me: "send", it: "pop", do: "ding", pick: "pop" }[who], p[0] === "night" ? 1 : 0));
  (HAND[p[0]] || []).forEach((h) => h[3] && add(n, h[0], "click"));
  if (CHAT[p[0]] && p[0] !== "night") for (let i = 0; i < 24; i++) add(n, .5 + i * 2.7 / 24, "key", i);
  if (p[0] === "sleep") {
    const [a, b, c] = SLEEP.JOBS.map((x) => x[1]), t = SLEEP.MORNING; add(n, .4, "pop"); [a, b, c].forEach((x, i) => add(n, x, "coin", i)); add(n, a + 2.5, "ding"); add(n, b + GAME.HIT, "pop"); add(n, b + GAME.OPEN, "coin", 2); GAME.START.slice(1).forEach((x) => add(n, b + x, "pop")); add(n, b + GAME.OPEN + .5, "ding"); for (let i = 0; i < 5; i++) { add(n, b + GAME.DONE[i], "tick", .2 + i * .18); add(n, c + .3 + i * .28, "tick", i / 8); }
    [0, 1, 2].forEach((i) => add(n, c + .8 + i * .5, "pop")); add(n, t, "good"); add(n, t, "boom"); add(n, t + .2, "win"); [0, 1, 2, 3].forEach((i) => add(n, SLEEP.NOTE(i), "ding"));
  }
  if (p[0] === "reach") {
    STEPS.reach.slice(0, -1).forEach(([, a], i) => add(n, a, "coin", i)); for (let i = 0; i < 5; i++) add(n, 6.04 + i * .1, "tick", i / 5); const w = STEPS.reach[1][1]; for (let i = 0; i < 14; i++) add(n, w + .22 + i * .068, "key", i); WISH.BLOCKS.forEach((x, i) => add(n, w + x, "tick", i / 7)); add(n, w + WISH.GO + .05, "ding"); add(n, w + WISH.DONE, "win"); add(n, w + WISH.EAT, "coin", 4); [.35, .8, 1.25].forEach((t, i) => add(n, STEPS.reach[2][1] + t * SLOW, "tick", .3 + i * .2));
    [0, 1, 2, 3].forEach((i) => add(n, WALL + .1 + i * .07, "tick", .3 + i * .2)); add(n, WALL + .55, "good"); add(n, WALL + .55, "boom"); add(n, WORDS, "boom"); add(n, WORDS + .27, "win"); for (let i = 0; i < 9; i++) if (i !== 3) add(n, HOPS + i * HOP, "tick", i / 9);
  }
  if (p[0] === "iq") {
    [0, 1, 2].forEach((i) => add(n, 4.9 + i * .5, "tick", .2 + i * .2)); for (let i = 0; i < 6; i++) { add(n, 7.05 + i * .08, "tick", i / 8); add(n, 10.5 + i * .16, "tick", .3 + i / 10); }
    for (let i = 0; i < 16; i++) add(n, SCORE - 2.1 * (1 - (i / 16) ** .7), "tick", i / 16);
    add(n, SCORE, "good"); add(n, SCORE, "boom"); add(n, MIND, "boom"); add(n, MIND + .27, "win"); WINS.forEach((t, i) => { add(n, t, "boom"); add(n, t, "coin", 3 + i); });
  }
  if (p[0] === "cut") { for (let i = 0; i < 14; i++) add(n, 8 + i * .22, "tick", i / 14); for (let i = 0; i < SEG; i++) add(n, 11.9 + i * 3.5 / SEG, BEST.includes(i) ? "good" : "snip", i); add(n, 15.6, "fall"); add(n, 17.05, "good"); add(n, 17.05, "boom"); add(n, 21.8, "shutter"); add(n, 22.2, "shutter"); for (let i = 0; i < 27; i++) add(n, 25.1 + i * .105, "key", i); APPS.forEach((_, i) => add(n, SPLIT + .12 + i * .06, "tick", .3 + i * .15)); add(n, HIT, "click"); add(n, HIT, "boom"); for (let i = 0; i < 16; i++) add(n, HIT + .3 + i * .095, "tick", i / 16); add(n, LAND, "coin", 3); add(n, LAND, "boom"); add(n, 33.9, "win"); }
  if (p[0] === "watch") { [5.4, 5.7, 6].forEach((t) => add(n, t, "tick", .5)); add(n, 6.95, "good"); add(n, 6.95, "boom"); add(n, PICK, "good"); add(n, PICK, "boom"); for (let i = 0; i < EPS; i++) { add(n, 11 + i * .095, "tick", i / EPS); if (i % 2) add(n, 15.5 + i * .042, "snip", i); } add(n, 20.5, "cinema"); add(n, 27, "pop"); }
  if (p[0] === "night") { add(n, 4, "boom"); add(n, 18.9, "boom"); }
});
window.CUES = cues.sort((a, b) => a[0] - b[0]);
window.MARKS = PARTS.map((p, n) => [p[0], START[n]]);
if (!location.hash) { const t0 = performance.now() - 1000 * (+new URLSearchParams(location.search).get("t") || 0); (function f() { seek(((performance.now() - t0) / 1000) % sum); requestAnimationFrame(f); })(); }
}
