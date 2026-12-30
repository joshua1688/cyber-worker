// 招式的声音：跟着动作的卡点放，跟随设置里的「助手音效」。
// 前四招是合成的俏皮音效；金光瞬移是录音 move-teleport.wav；羽化登仙是合成的「咻」，落地叠录音 move-stone.mp3。
const MoveSound = (() => {
  const VOLUME = 0.6;
  const LOUDNESS = 0.55;  // 放招和飞入一样响：打开聊天窗是最常用的操作，声音要轻
  let ctx = null, out = null, allowed = true;
  // 正在响的按是谁开始的分开记（放招 / 飞进窗口 / 涨修为）：谁开始的谁来停，互不切断
  const live = { move: [], enter: [], gain: [] }, made = {}, files = {};
  let who = "move";

  const allow = (s) => { allowed = s?.assistant_sounds !== false && !s?.quiet_now; };
  document.addEventListener("settings", (e) => allow(e.detail));
  const refresh = () => api("GET", "/api/settings").then((s) => { allow(s); }).catch(() => {});

  function load(name, url) {
    fetch(url).then((r) => r.arrayBuffer()).then((a) => ctx.decodeAudioData(a)).then((b) => {
      const d = b.getChannelData(0);
      let peak = 0;
      for (const v of d) peak = Math.max(peak, Math.abs(v));
      let start = 0;
      while (start < d.length && Math.abs(d[start]) < peak * 0.05) start++;  // 跳过开头的静音，才卡得准
      files[name] = { buffer: b, at: start / b.sampleRate, gain: Math.min(1 / Math.max(peak, 0.05), 3) };
    }).catch(() => {});
  }
  function ready() {
    if (!ctx) {
      ctx = new AudioContext();
      out = ctx.createGain();
      out.gain.value = VOLUME;
      out.connect(ctx.destination);
      load("stone", "/static/sounds/move-stone.mp3");
      load("teleport", "/static/sounds/move-teleport.wav");
    }
    if (ctx.state !== "running") ctx.resume().catch(() => {});
    return ctx.state === "running";  // 浏览器还不让出声（页面没点过）就不放，免得之后突然一起响
  }
  // 按下鼠标时解锁声音，也顺便看一眼开关
  addEventListener("pointerdown", () => { ready(); refresh(); }, true);

  function tone(t, f0, f1, len, vol, type = "sine", attack = 0.006) {
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.type = type;
    o.frequency.setValueAtTime(f0, t);
    o.frequency.exponentialRampToValueAtTime(f1, t + len);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(vol, t + attack);
    g.gain.exponentialRampToValueAtTime(0.0001, t + len);
    o.connect(g).connect(out);
    o.start(t);
    o.stop(t + len + 0.02);
    live[who].push(o);
  }
  function sample(buffer, t, { rate = 1, vol = 1, at = 0, cut = buffer.duration } = {}) {
    const s = ctx.createBufferSource(), g = ctx.createGain();
    s.buffer = buffer;
    s.playbackRate.value = rate;
    g.gain.setValueAtTime(vol, t);
    g.gain.setValueAtTime(vol, t + cut * 0.7);
    g.gain.exponentialRampToValueAtTime(0.0001, t + cut);
    s.connect(g).connect(out);
    s.start(t, at);
    s.stop(t + cut + 0.02);
    live[who].push(s);
  }
  // 算一段声音，只算一次
  function make(name, seconds, fill) {
    if (made[name]) return made[name];
    const b = ctx.createBuffer(1, Math.floor(ctx.sampleRate * seconds), ctx.sampleRate);
    fill(b.getChannelData(0), ctx.sampleRate);
    made[name] = b;
    return b;
  }
  // 「咻」：音从高滑到低，开头一下爆破，风声多于音调，才不像鸟叫
  const zipOf = (name, { len, f0, f1, noise, tonal, burst }) => make(name, len, (d, sr) => {
    let ph = 0, last = 0;
    for (let i = 0; i < d.length; i++) {
      const u = i / d.length, t = i / sr, w = Math.random() * 2 - 1, hp = w - last;
      last = w;
      ph += 2 * Math.PI * f0 * Math.pow(f1 / f0, u) / sr;
      let v = (Math.sin(ph) * 0.55 * tonal + hp * noise * 0.35) * Math.pow(Math.sin(Math.PI * Math.pow(u, 0.45)), 2);
      if (t < 0.018) v += w * burst * (1 - t / 0.018);
      d[i] = Math.max(-1, Math.min(1, v));
    }
  });
  const zip = () => zipOf("zip", { len: 0.17, f0: 3200, f1: 500, noise: 0.9, tonal: 0.45, burst: 0.9 });
  // 落地的「沉」：低音从 150 Hz 掉到 34 Hz
  const deep = () => make("deep", 0.8, (d, sr) => {
    let ph = 0, last = 0, soft = 0;
    for (let i = 0; i < d.length; i++) {
      const t = i / sr, w = Math.random() * 2 - 1, hp = w - last;
      last = w;
      let v = t < 0.012 ? w * 0.7 * (1 - t / 0.012) : 0;
      ph += 2 * Math.PI * (34 + 116 * Math.exp(-t * 28)) / sr;
      v += Math.sin(ph) * 1.2 * Math.exp(-t * 5);
      soft += (hp - soft) * 0.5;
      v += soft * 0.3 * Math.exp(-t * 24);
      d[i] = Math.tanh(v * 1.25);
    }
  });

  // 俏皮：前四招用
  const jump = (t, v, r = 1) => tone(t, 300 * r, 720 * r, 0.13, 0.5 * v);
  const land = (t, v, r = 1) => tone(t, 430 * r, 170 * r, 0.09, 0.55 * v);
  const slam = (t, v) => {
    tone(t, 190, 48, 0.3, 0.9 * v);
    sample(make("thud", 0.14, (d) => { for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / d.length) ** 3; }), t, { vol: 0.4 * v });
  };
  const whoosh = (t, v, r = 1) => tone(t, 480 * r, 1150 * r, 0.2, 0.3 * v, "triangle");
  const merge = (t, v) => { tone(t, 660, 660, 0.14, 0.4 * v); tone(t + 0.08, 880, 880, 0.2, 0.4 * v); };
  // 金光瞬移、羽化登仙用
  // 录音本身比合成音响得多：压到和俏皮音效差不多响（量过 RMS，都在 0.1 上下）
  const teleport = (t, v, r = 1) => {
    const f = files.teleport;
    if (f) sample(f.buffer, t, { rate: r, vol: 0.28 * v, at: f.at, cut: Math.min(0.6, f.buffer.duration - f.at) });
  };
  const blink = (t, v, r = 1) => sample(zip(), t, { rate: r, vol: 0.75 * v, cut: 0.15 });
  const crash = (t, v) => {
    sample(deep(), t, { vol: v });
    const f = files.stone;
    if (f) sample(f.buffer, t, { vol: 0.42 * f.gain * v, at: f.at, cut: Math.min(0.55, f.buffer.duration - f.at) });
  };

  // 放招：时间和 style.css 里每招的落点一一对应
  const MOVE = [
    (t, v) => { jump(t + 0.2, 0.7 * v); land(t + 0.714, 0.7 * v); jump(t + 0.85, 0.5 * v); land(t + 1.35, 0.9 * v); land(t + 1.52, 0.3 * v, 1.2); land(t + 1.68, 0.18 * v, 1.35); },
    (t, v) => { jump(t + 0.2, v); land(t + 0.714, 0.6 * v); jump(t + 0.85, 0.9 * v); slam(t + 1.35, v); },
    (t, v) => { jump(t + 0.2, 0.6 * v); land(t + 0.41, 0.5 * v); jump(t + 0.46, 0.45 * v, 1.15); land(t + 0.714, 0.6 * v, 1.15); jump(t + 0.85, 0.9 * v, 0.85); land(t + 1.35, v); },
    (t, v) => { whoosh(t + 0.2, 0.8 * v); land(t + 0.714, 0.3 * v, 1.5); whoosh(t + 0.85, 0.7 * v, 0.85); merge(t + 1.35, v); },
    (t, v) => { teleport(t + 0.2, v); teleport(t + 0.58, 0.85 * v, 1.1); teleport(t + 1, v); teleport(t + 1.28, 0.85 * v, 1.1); },
    (t, v) => { for (let i = 0; i < 6; i++) blink(t + 0.528 + i * 0.158, v, 1 + i * 0.06); crash(t + 1.82, v); },
  ];
  // 飞进聊天窗：时间和 Greet.enter 的动作对应
  const ENTER = [
    (t, v) => { jump(t, 0.7 * v); land(t + 0.23, 0.7 * v); jump(t + 0.28, 0.5 * v); land(t + 0.58, 0.9 * v); land(t + 0.74, 0.3 * v, 1.2); },
    (t, v) => { jump(t, v); slam(t + 0.49, v); },
    (t, v) => { jump(t, 0.6 * v); land(t + 0.17, 0.5 * v); jump(t + 0.17, 0.45 * v, 1.15); land(t + 0.34, 0.6 * v, 1.15); jump(t + 0.34, 0.9 * v, 0.85); land(t + 0.69, v); },
    (t, v) => { whoosh(t + 0.29, 0.5 * v, 1.2); whoosh(t + 0.54, 0.8 * v, 0.85); merge(t + 0.6, v); },
    (t, v) => { teleport(t + 0.1, v); teleport(t + 0.44, 0.85 * v, 1.1); },
    (t, v) => { for (let i = 0; i < 6; i++) blink(t + 0.13 + i * 0.11, v, 1 + i * 0.06); crash(t + 0.86, v); },
  ];

  // 涨修为：经验珠打到头像「咚」一下 → 一口气吸进来 → 数字涨一格嗒一声、越来越高 → 涨完「叮叮」。时间表见 growth.js
  const bell = (t, f, len, v) => [[1, 1, len], [2.76, 0.38, len / 1.93], [5.4, 0.16, len / 3.78], [0.5, 0.22, len]].forEach(([m, w, l]) => tone(t, f * m, f * m, l, v * w, "sine", 0.005));
  const breath = (t, v) => {
    const s = ctx.createBufferSource(), f = ctx.createBiquadFilter(), g = ctx.createGain(), len = 0.5;
    s.buffer = make("breath", len, (d) => { for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1; });
    f.type = "bandpass";
    f.Q.value = 1.6;
    f.frequency.setValueAtTime(500, t);
    f.frequency.exponentialRampToValueAtTime(2200, t + len);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(v, t + len * 0.75);
    g.gain.exponentialRampToValueAtTime(0.0001, t + len);
    s.connect(f).connect(g).connect(out);
    s.start(t);
    live[who].push(s);
  };
  const SCALE = [0, 2, 4, 7, 9];  // 五声音阶
  function gain(points, { wait, ms }) {
    if (!allowed || mediaPlaying() || !ready()) return;
    begin("gain");
    const t = ctx.currentTime + 0.01, at = t + wait / 1000, len = ms / 1000, ticks = points > 50 ? 14 : 9;
    tone(t, 300, 110, 0.13, 0.3, "sine", 0.004);
    breath(Math.max(t, at - 0.5), 0.1);
    for (let i = 0; i < ticks; i++) {
      const k = Math.floor(i * 9 / ticks), f = 523.25 * 2 ** ((SCALE[k % 5] + 12 * Math.floor(k / 5)) / 12);
      tone(at + len * (1 - (1 - i / ticks) ** 1.6), f, f, 0.07, 0.2, "triangle", 0.002);
    }
    bell(at + len, 1567.98, 1.1, 0.28);
    bell(at + len + 0.095, 2093, 1.4, 0.26);
  }

  // 同一种的重新开始：先停掉上一段
  function begin(name) {
    stop(name);
    who = name;
  }
  function start(name, table, level, v) {
    if (!allowed || mediaPlaying() || !ready()) return;  // 在看视频：招式的声音不响
    begin(name);
    (table[level] || table[0])(ctx.currentTime + 0.01, v);
  }
  function stop(name) {
    live[name].splice(0).forEach((n) => { try { n.stop(); } catch { /* 已经停了 */ } });
  }
  const canSound = () => allowed && !mediaPlaying() && ready();  // 现在放得出声音：开关开着、没在看视频、浏览器放行
  refresh();
  ready();  // 进页面就把录音加载好：第一次放招时才加载，第一下就没声音
  return {
    move: (level) => start("move", MOVE, level, LOUDNESS),
    enter: (level) => start("enter", ENTER, level, LOUDNESS),
    gain,
    canSound,
    stop,
  };
})();
