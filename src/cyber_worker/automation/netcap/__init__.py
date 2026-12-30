"""抓包（network capture）：助手自己的网页窗口经过本机中间人代理（MITM proxy），全部 HTTP / HTTPS / WebSocket 请求和响应
记下来、按网站类型 / 网站 / 资源类型 / 内容类型分好类，给助手、「网络」页和读评论用。设计见 docs/network-capture.md。

这里是纯逻辑，不碰平台、不碰存储实现：存储接口在 model.ExchangeStore，SQLite 实现在 infra/sqlite/netcap_store。"""
