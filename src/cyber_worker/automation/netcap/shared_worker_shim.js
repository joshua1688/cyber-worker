// 子框架里的 SharedWorker → 普通 Worker 撑起来的同样接口。
// WebKit 不把子框架里共享后台脚本的证书判断交给外壳（顶层的、普通 Worker 的都交），抓包代理签的证书就被拒、连接断掉；
// 普通 Worker 的会交。外壳只在走抓包代理时注入。代价：同一个网页里几个子框架不再共用一个后台脚本，各起各的。
(function () {
  if (window.top === window || typeof window.SharedWorker !== "function" || typeof Worker !== "function") return;
  const Native = window.SharedWorker;
  const boot = (url, name) => `(function(){
    const base = ${JSON.stringify(url)};
    const fix = (u) => { try { return typeof u === "string" ? new URL(u, base).href : u; } catch (e) { return u; } };
    const imp = self.importScripts; self.importScripts = function (...a) { return imp.apply(self, a.map(fix)); };
    const f = self.fetch; if (f) self.fetch = function (r, o) { return f.call(self, fix(r), o); };
    if (self.XMLHttpRequest) { const op = XMLHttpRequest.prototype.open; XMLHttpRequest.prototype.open = function (m, u, ...r) { return op.call(this, m, fix(u), ...r); }; }
    const WS = self.WebSocket; if (WS) { const W2 = function (u, p) { return p === undefined ? new WS(fix(u)) : new WS(fix(u), p); }; W2.prototype = WS.prototype; Object.assign(W2, { CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3 }); self.WebSocket = W2; }
    const ch = new MessageChannel();
    self.addEventListener("message", (e) => ch.port2.postMessage(e.data, [...e.ports]));
    ch.port2.onmessage = (e) => self.postMessage(e.data, [...e.ports]);
    importScripts(base);
    const ev = new MessageEvent("connect", { data: "", ports: [ch.port1] });
    if (typeof self.onconnect === "function") self.onconnect(ev); else self.dispatchEvent(ev);
  })();`;
  window.SharedWorker = function (url, opts) {
    if (opts && typeof opts === "object" && opts.type === "module") return new Native(url, opts);
    const name = typeof opts === "string" ? opts : (opts && opts.name) || "";
    let w;
    try {
      const src = boot(new URL(String(url), location.href).href, name);
      w = new Worker(URL.createObjectURL(new Blob([src], { type: "text/javascript" })), { name });
    } catch (e) { return new Native(url, opts); }
    const on = (obj, prop) => Object.defineProperty(obj, prop, { get: () => w[prop], set: (f) => { w[prop] = f; } });
    const port = {
      postMessage: (d, t) => w.postMessage(d, t), start() {}, close() {},
      addEventListener: (...a) => w.addEventListener(...a), removeEventListener: (...a) => w.removeEventListener(...a),
      dispatchEvent: (e) => w.dispatchEvent(e),
    };
    on(port, "onmessage"); on(port, "onmessageerror");
    const shared = {
      port, addEventListener: (...a) => w.addEventListener(...a), removeEventListener: (...a) => w.removeEventListener(...a),
      dispatchEvent: (e) => w.dispatchEvent(e),
    };
    on(shared, "onerror");
    return shared;
  };
})();
