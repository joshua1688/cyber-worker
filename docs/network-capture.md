# 抓包（网络抓取与分析）设计

目标：把视频下载里的「找视频地址」嗅探扩成一个通用的抓包系统（类似 Fiddler / 浏览器开发者工具的「网络」页）：
助手浏览器里的**所有 HTTP / HTTPS 请求和响应**都记下来、分类、能看能存能导出；
读评论、读动态时和画面读取（`automation/feed`）合在一起，拿到完整正文、名字、头像、时间、点赞、楼中楼。

## 1. 范围

只抓**我们自己的网页窗口**：助手浏览器（`studio/cover/browser.swift`）和隐藏嗅探壳（`headless.swift`），
Windows 上是我们自己的 WebView2。助手看网页、读评论从 Safari 改到助手浏览器（2026-12-13 定）。

不做：改系统代理、往系统里装证书、抓别的程序（Safari、微信、QQ…）、绕过证书锁定、破登录权限
（只记录助手浏览器里本来就看得到的东西）。

### 能拿来做什么：数据来源（2026-12-26）

抓包不只给视频用，是助手取数据的一条通用来路。分类照浏览器开发者工具「网络」页的叫法，导出照 HAR 1.2。

| 要什么 | 看哪一类（`kinds` / `contents`） | 拿到以后 |
|---|---|---|
| 视频、音频真实地址 | `media` | `download_file` / 下载视频 |
| 安装包、文档、压缩包的下载地址 | `file` | `download_file` / `install_app` |
| 图片原图 | `image` | `download_file` |
| 评论、帖子、商品、用户、消息 | `contents`，`items` 一条条 | `read_all` 自动补全、`net_more` 要后面几页 |
| 直播弹幕、推送 | `ws` | 直播读取 |
| 任意接口的请求头、请求正文、响应正文 | `net_get` 的 `part` | 直接看；`net_save` 存成文件 |
| 做一次操作（领取、提交） | `click_capture` 找到那条 | `net_replay` 重放 |

取数据的先后：①`web_search` / `web_fetch` 直接读得到的，不动抓包；②读不到、读不全、按钮后面才有的，看抓包；
③抓包也没有（不发请求、App 不认证书）才照画面读。
认成文件下载（`classify.is_file`）：`Content-Disposition: attachment`、安装包 / 文档 / 压缩包的 `Content-Type`，
或者没写清类型（octet-stream）而扩展名是文件。文件和视频的网址写完整（签名去掉就下不了），正文不存；别的网址照旧遮掉凭证。

## 2. 两层抓取

| 层 | 做法 | 抓得到 | 抓不到 |
| --- | --- | --- | --- |
| ① 页面钩子 | 注入脚本，包住 `fetch` / `XMLHttpRequest` / `WebSocket`，响应回来时复制一份（现在的 `automation/media/sniff.js` 扩出来） | 页面脚本发的接口请求、WebSocket 消息 | 网页本身、图片、样式、Service Worker / Worker 发的请求、浏览器自己的预加载 |
| ② 本机中间人代理 | 只给我们的网页窗口设代理，代理现签证书、解开 TLS、转发并记录 | 全部 HTTP / HTTPS / WebSocket，含响应内容 | 程序里写死不走代理的连接（实验里没见到） |

两层都开：②是主力、拿全量；①做兜底，并且给请求标上是哪段页面脚本发起的。

### 免装证书（关键）

- **只给自己设代理**：macOS 14+ `WKWebsiteDataStore.proxyConfigurations = [ProxyConfiguration(httpCONNECTProxy:)]`，
  系统代理不动，别的程序不受影响。Windows：WebView2 启动参数 `--proxy-server`（自己的进程，不违反「不改目标程序」）。
- **只信自己的根证书，不进钥匙串**：网页窗口遇到证书检查时（`WKNavigationDelegate didReceive challenge`，
  `NSURLAuthenticationMethodServerTrust`）先 `SecTrustSetAnchorCertificates(trust, [我们的根证书])` +
  `SecTrustSetAnchorCertificatesOnly(trust, false)`（系统根证书照样认），`SecTrustEvaluateWithError` 通过才放行。
  Windows：`ServerCertificateErrorDetected` 里只放行我们签的证书（或 `--ignore-certificate-errors-spki-list=<根证书公钥哈希>`）。
- 根证书和私钥放 `user_data/netcap/ca/`（0600），本机生成，不随项目分发。

### 实验结果（2026-12-13，`~/cyber-worker-data/netcap`）

WKWebView（不持久的数据存储）+ 只给它设的代理 + 只信自己的根证书，打开一个 B站视频页 25 秒：

- 对照（不信任）：页面打不开（-1202），证明流量确实经过代理。
- 信任后：15 个网站各收到一次证书检查，全部通过；代理记到 288 个 HTTP 请求 + 2 条 WebSocket（154 条消息）；
  页面自己记的 277 个资源**全部**在代理里，一个没漏；全走 HTTP/2 over TLS（HTTP/3 自动退回）。
- 1 个视频 CDN 的连接在握手时断开：不在页面资源里，也没来证书检查，判断是播放器测速后自己丢掉的。
- 评论接口 `api.bilibili.com/x/v2/reply/wbi/main` 的 JSON 完整：名字、头像地址、时间戳、赞、回复数、全文、楼中楼。
- 没测：持久数据存储（助手浏览器用的 `default()`）、Service Worker、Windows。正式版先补这三项。

## 3. 结构（已写，2026-12-13）

```
automation/netcap/            纯逻辑，不碰平台
  model.py              Exchange（一次请求 + 响应）、Captured（整理后的）、Row（列表一行）、ExchangeStore 接口
  certs.py              根证书 user_data/netcap/ca（RSA 2048，十年）/ 每个网站现签一张（SAN、397 天），按 SNI 换
  proxy.py              中间人代理（asyncio，自己一个线程）：CONNECT → 解 TLS → 字节原样转发 + 边转边复制（tee）
                        拦截器链 Interceptor（on_request 可直接回、on_response 记录）；放行名单 / 握手失败的网站只转加密字节
  http1.py              HTTP/1.1 头、分块 / 定长 / 读到关的正文接力
  wsframes.py           WebSocket 帧：去掩码、拼分片、permessage-deflate 解压
  decode.py             gzip / deflate / br（装了 brotli 才有）；请求里网页说能收、我们解不开的压缩去掉
  classify.py           资源类型 document / api / image / media / script / style / font / ws / other
  sites.py              可注册域名、网站类型（视频 / 社交 / 问答社区 / 资讯 / 购物 / 搜索 / 音乐 / 地图出行 / 工具办公 / 开发 / 其他）
  records.py            从 JSON（含 JSONP、网页里内嵌的初始数据）认出一条条，内容类型见 §5
  query.py              查询条件：关键字（搜哪些部分、大小写、正则）+ 方法、状态码、耗时、协议、资源类型、内容类型、网站、时间
  redact.py             交出去之前遮登录凭证（头、网址参数）
  har.py                导出 HAR 1.2
  merge.py              接口认出的一条条对回屏上读到的（§6）
  service.py            CaptureService：起代理、写 proxy.json、后台线程整理入库、按 keep_days 清理
infra/sqlite/netcap_store.py   单独一个库 user_data/netcap/netcap.db；正文放文件：
                               bodies/<网站类型>/<网站>/<日期>/<编号>.body（请求正文 .req），按日期整夹清理
studio/cover/browser.swift / headless.swift   读 user_data/netcap/proxy.json：端口通就设代理 + 额外信这张根证书，
                               不通直连；助手浏览器每 5 秒看一次（工作室重启、关了跟着换）
automation/agent/tools/network.py    助手工具 net_list / net_get / net_save + read_all 补全（_with_api）
engine/planner/tools/network.py   工具的硬规则
studio/routes/network.py       /api/network：列表、分类数、详情、正文、导出 HAR（「网络」页还没画，要先出设计板）
config [netcap]                enabled、keep_days 3、body_max_mb 8、passthrough
```

代理要点：
- 网页一侧只谈 HTTP/1.1（ALPN）；转发是字节原样，只改两处：去掉代理专用头、去掉解不开的压缩。存的是解压后的。
- 记录和转发分开：太大的（超过 body_max）只记大小；图片、视频、字体只记大小不存正文（`classify.KEEP_BODY`）。
- WebSocket：握手照常转发，之后双向消息逐条记（每条最多 64 KB，一个连接最多 5000 条）。
- 拦截器：记录、屏蔽、改写、映射本地都是往链上加一个拦截器（按 priority），不改代理主体。
- 放行：名单里的网站（如网银）和握手失败过两次的网站只转加密字节，页面照常能用，只记「连过」。
- 登录凭证本机存完整的；给模型、导出、页面显示时遮掉（`redact`）。
- 会话：工作室每启动一次是一段（`session`），按天保留，`keep_days` 过了在启动时删。
- 后台整理排队，排满（5000）就丢、记 `dropped`，不拖慢网页。

实测（2026-12-13，真后台网页外壳经过 CaptureService 开 B 站视频页 25 秒）：293 条、出错 0、丢 0；
api 169 / script 47 / image 45 / media 19 / style 8 / document 3 / ws 2；评论接口认出 10 条（名字、头像、时间、赞、回复数、楼中楼上级）。

## 4. 分类

- 资源类型（`classify.kind_of`）：先看 `Sec-Fetch-Dest`，再 `Content-Type`，再扩展名；WebSocket 单独一类。
- 网站：可注册域名（处理 com.cn / co.uk 这类后缀）；网站类型按已知表最长匹配，不认识的「其他」。
  接口、图片按发起它的网页（Referer / Origin）归到那个网站下（`page_site`），网页本身归自己。
- 内容类型（`records`）：评论 / 帖子 / 视频 / 商品 / 用户 / 消息 / 文章。
- 存储按「网站类型 / 网站 / 日期」分文件夹；列表、搜索、导出都能按这几层筛（`summary` 给每层的数）。
- 视频嗅探先不迁：原来的 `sniff.py` 照旧，抓包库是额外的，下载不受影响；以后再让 `collect` 从这里取。

## 5. 从接口数据认出一条条（接口记录抽取）

和 `automation/feed` 认网页记录同一个思路，对象从网页结构换成 JSON：

1. 在 JSON 里找「同一种对象排成的列表」：元素大多是字典、六成以上有意义（有正文或名字）。
2. 按字段名和值的样子认字段：名字（常在 `user` / `member` / `author` 下）、头像（图片地址）、
   时间（10 / 13 位时间戳或日期字符串）、正文（最长的文本）、赞 / 回复数、上级 id、嵌套的子列表（楼中楼）。
3. 网页本身（document）也看：`__INITIAL_STATE__`、`__NEXT_DATA__`、`application/json` 脚本里的初始数据。
4. 每条：kind、path、id、parent、who、avatar、text、title、at、likes、replies、price、duration、url、image(s)。
5. 数据直接写在 HTML 里（没有接口的网站：Hacker News；接口回的是网页片段：Reddit 的评论）：`html_tree` 把 HTML
   转成同样的对象树再走一遍（属性当字段，同标签同 class 的兄弟成列表；作者链接、带时间的 title / datetime、
   写着正文的 class / slot、赞数往外带）。HTML 里认出的必须有作者或时间，导航、菜单不算。
6. 没有字段名的二进制数据（protobuf、gRPC / gRPC-Web，2026-12-14）：`protobuf` 不要格式定义按线上编码拆成
   「字段号 → 值」的树（文字 / 子消息 / gzip 压缩的子消息按顺序试；gRPC 帧先剥掉），`shapes` 按形状认：
   同一个位置、同一套字段（连下一层）的结构是一组同类记录，按每列值的样子定名字（和头像网址在同一个子结构里的短字）、
   正文（最长的人话）、时间（2005 年以后的时间戳）、编号（每行不同的大数）；同一条记录在好几层都成组时挑认得最全的那层。
   实测：B站弹幕接口 16 万字节，0.02 秒认出 478 条，带时间和编号。
7. 一直不结束的连接（2026-12-14）：流式返回（`streams`：SSE `text/event-stream`、每行一个 JSON 的 NDJSON / JSON Lines，
   带 gzip / deflate 的先流式解压）开头先记一条，每收到一个事件当一条消息记下；WebSocket 消息和这些事件都交给
   `stream_items`：有字段名的 JSON 一条消息可以就是一条记录，没有字段名的按每个连接最近 `WINDOW` 条一起按形状认
   （一条看不出哪列是固定的类型名），只交出新的；`SqliteExchangeStore.add_items` 接在这个连接已有的条后面。
   实测：维基百科实时修改流 6 秒 154 个事件全部认出谁、写了什么、什么时候。
8. 还没做：按「网站 + 接口路径」记住认法、用户在界面上改。

## 6. 和画面读取结合（read_all，已接上）

- `read_all` 读完后（`ScrollReadTools` 里 `_with_api`）：取这个网站最近 30 分钟接口认出的一条条，
  和屏上读到的按正文开头对（屏上结尾的「…」「展开」先去掉；名字对得上或屏上没名字才算）：
  截断的正文用全文补、名字缺了补、时间 / 赞 / 回复数 / 头像网址补上、楼中楼按接口的上级挂。
- 接口里有、屏上没读到的不加进来，只告诉模型还有几条，要看用 net_list / net_get。
- 要登录才能看全（`login.refusal` + `NetworkTools._login_note`）：画面上有登录墙（continuation 的 WALL），或这个网站的
  接口被拒、说要登录（401 / 407，或提示里有登录字样且状态码 ≥ 400 / 业务码不是成功；只问「我是谁」的导航、账号接口不算），
  读取结果就让模型先 ask_user 问要不要登录（扫码 / 账号密码 / 不用了），登好后 `read_all more: true` 接着读。
  问过以后只看提醒之后的拒绝（`Run.login_noted`），还被挡就照实说。没问就交差会被退回一次（`guards/finish` 的 login）。
  登录状态由助手自己的浏览器记住，下次不用再问。
- 数据藏在按钮后面（2026-12-13）：`click_capture {target}` 先记下时间、照 click 的规矩点（发送、付款核对照旧）、
  等这一下引出的请求（新请求停 `QUIET` 1 秒算齐，最多 `wait` 秒），回认出的一条条和翻页情况。
- 翻页（`paging.of`）：游标（has_more / is_end / next / next_offset，参数值是一小段 JSON 时只换里面的游标）、页码（pn / page）、
  偏移（offset / start）；总数（total / all_count）。地址带签名参数（w_rid、wts、sign、a_bogus…）标 `signed`。
  翻页字段可以在地址里，也可以在 POST 请求正文里（2026-12-14）：`fields_of` 先看地址参数，再看 JSON 正文
  （任意层，含 GraphQL 的 `variables`）或表单正文；`Paging.where` / `path` 记下在哪，`next_request` 产出下一页的（地址, 正文），
  JSON 里原来是数字就写数字。
- 直接要后面几页（`net_more {id, pages, limit}` → `CaptureService.fetch_more` → `replay.send`）：只重放读数据的请求
  （`replay.refused`：GET；POST 只要路径 / GraphQL 操作名里没有写入动词 `WRITE_VERBS`、不是 mutation、
  正文里没有要发出去的字 `WRITE_FIELDS`；正文没存全也不重放），同一个网站同一个接口路径、
  带原来的请求头（登录状态）、去掉缓存头、Content-Length 按新正文重算，每页歇 `PAUSE`；
  带签名的（地址里 a_bogus / w_rid…，或请求头 `SIGNED_HEADERS` x-s、x-bogus…）先直接改参数要一页（很多网站带签名参数却不校验，
  实测掘金），第一页就被拒才交给后台网页让网页自己要；响应用同名字段给下一个游标（请求 cursor=3 → 响应 cursor="54"）也算翻页；
  被拒就说网站原话（`login.said_of`）并让模型改用点画面。
  实测 B站评论接口带签名，改参数回「访问权限不足」：B站只能点 / 滚。
- read_all 读完，接口还有下一页就提示用 net_more。

### 重放一条请求（request replay，2026-12-17）

- `net_replay {id | name, fields, body, url, method, headers, save_as, send}` → `CaptureService.resend`：用户要做的操作直接发请求，
  什么方法、什么接口都发，不看 `replay.refused`（那只管自动翻页）。只发一次、不自动重试。
- 发之前（`resend.py`，纯函数）：`refresh` 换新凭证（correlation）：同一个域名、同一个来源最近一次请求里的 Cookie、
  Authorization、CSRF 头；正文、地址里抄了旧值的一起换，二进制正文不动。`edit` 照要求改，`fields` 找不到就说，不硬加。
- 结果：HTTP 状态、接口自己说的话和业务码（`login.outcome_of`）、正文前 `BODY_SHOWN` 字交给模型判断；登录过期会说；
  没等到回复（`replay.NO_REPLY`）和没发出去分开说，前一种可能已经做成了。
- 存下来（`saved_requests.py`，`user_data/netcap/saved_requests.json`，0600）：抓包记录只留 `keep_days` 天，定时重放靠它；
  每次重放凭证换了新的就跟着更新，临时改的字段不留下。
- 选路（`planner.md`）：存过就重放；没存过在画面上做、用 `click_capture` 点，常做的认出请求存下来；重放被拒退回画面。
  定时任务只写要做的事，到点再选路，所以第一次点、以后重放。有把握就自己定，拿不准才问。
- 做不到：签名算不出来的、一次性验证的、正文没存全的、WebSocket；手机 App 要抓得到它的请求。
- 还没做：连发多次 / 间隔（高级重放）、「网络」页上的重放和编辑（先出设计板）。
- 网页窗口的 Info.plist 加了 `NSAllowsArbitraryLoadsInWebContent`（`studio/cover.ATS`，算进重编的哈希）：不加的话系统的 ATS
  照样拒本机证书，代理握手全失败；握手失败现在记一条（「网页没接受本机证书」）；proxy.json 的证书路径写完整路径；
  握手失败 `HANDSHAKE_FAILS` 4 次且一次没成过的网站才放行不解开。
- 还没做：头像下载进图片库、「前 30 条」直接从接口拿不用全滚进画面、卡片上显示头像（要设计板）。

## 7. 界面和助手工具

- 助手工具（browser 技能）：`net_list`（按网站 / 资源类型 / 内容类型 / 关键字 / 状态 / 最近几分钟列）、
  `net_get`（一条的头、正文、认出的一条条；正文按 `as_data` 围起来）、`net_save`（响应正文存成文件）。
- 「网络」页还没做（先出设计板）：左边按「网站类型 › 网站」分组的树，中间请求列表，右边详情（头、格式化正文、
  图片 / 视频预览、JSON 树、WebSocket 消息、认出的一条条）；顶上搜索（选范围、正则）和筛选；导出 HAR。
- 我们自己发给模型的请求也可以记进同一个库（调试模式下），补上现在只记规划这一步的缺口。

## 8. 做的顺序

1. ✅ 代理 + 证书 + 浏览器两边接上 + 存储 + HAR 导出 + 分类 + 认内容 + 接进 read_all + 助手工具（2026-12-13）。
   还要：工作室里真跑（助手浏览器的持久数据存储、Service Worker 没测）；视频嗅探迁过来。
2. 分类 + 接口记录抽取，拿 B站 / 知乎 / 微博 / 小红书评论区的响应做离线考题（放 `~/cyber-worker-data/netcap`）。
3. 接进 `read_all`，真网页上看名字、头像、楼中楼对不对。
4. 「网络」页设计板 → 用户挑 → 写界面。
5. Windows（WebView2）。

## 9. 数据 + 结构 + 显示：完整链路（2026-12-13 定）

分工：**抓包管数据**（数据以它为准），**视觉管结构**（看到什么、怎么分组、什么顺序、谁挂在谁下面以它为准），
**积木管显示**（同一份内容按要看的方式换模板）。三段之间只传一份「页面模型」。

```
抓包 ──► ① 数据层：记录（schema.org 类型 + 字段 + 来源 JSON Path）
                                   │
截图 / 控件树 ──► ② 结构层：区块树（位置框、阅读顺序、角色）
                                   ▼
                    ③ 对齐层：区块 ↔ 数据路径的绑定（包装器，按网站 + 接口路径学一次、存下来）
                                   ▼
                    ④ 页面模型：结构树 + 每个节点绑好的数据 + 每项数据的来源
                                   ▼
                    ⑤ 显示层：按内容类型和用户要的看法选模板 → show blocks 积木 → 助手窗口 / 聊天软件 / 导出
```

① 数据层（automation/netcap，已有）
- 记录种类和字段名对齐 schema.org：Comment / Article / SocialMediaPosting / Person / Product / VideoObject；
  字段 author.name、author.image、text、articleBody、headline、dateCreated、interactionStatistic（赞、回复数）、
  parentItem（上级）、url、image。内部字段名照旧，出页面模型时映射。
- 每项数据带来源路径（`$.data.replies[3].content.message`），对齐和以后套用都靠它。
- 网页直接写在 HTML 里的（HN、部分新闻站）：数据层只有一大段字，没有一条条，交给结构层切。

② 结构层（视觉，automation/feed 扩展）
- 页面分割（VIPS 思路：按视觉分隔切块）+ 版面角色：导航 / 标题 / 正文 / 列表 / 列表项 / 字段（名字、时间、正文、
  计数、头像）/ 侧栏 / 广告 / 折叠按钮。来源：控件树（有就用，最准）> 截图（OCR + 头像列 + 分隔线 + 缩进）。
- 输出区块树：每块 bbox、阅读顺序、角色、缩进层级、块里看到的字。

③ 对齐层（新，automation/pagemodel/align）
- 列表项区块 ↔ 记录：比正文开头（去符号）、名字、条数和先后顺序（序列对齐，同 `engine/monitor.align` 的思路）。
- 字段区块 ↔ 字段路径：同一列表里多数项同一个位置对上同一个路径，就定为绑定（多数票）。
- 学到的绑定是包装器（wrapper），按「网站 + 接口路径模板」存（records 表，像 lessons）；下次先套，套不上再学。
- 冲突规则：数据取数据层；顺序、可见、分组、层级取结构层；数据有画面没有 → 标「未显示」（没滚到 / 折叠）；
  画面有数据没有 → 用视觉的字，标来源「画面」（防复制字体、图片里的字、写死在 HTML 里没解析出的）。

④ 页面模型（新，automation/pagemodel/model）
- `PageModel{url, site, kind, title, nodes}`，`Node{role, box, order, depth, children, data{field: Value}}`，
  `Value{v, source: data | screen | both, path?, seen: bool}`。可存、可比、可导出（JSON）。
- 业界类比：MVVM 的视图模型 / 服务端驱动界面的数据模型；结构和数据分开存，绑定是第三样东西。

⑤ 显示层（积木）
- 模板按内容类型选默认看法：评论 → 楼中楼缩进的 message 列表；文章 → heading + text + images；商品 → 表格 / 卡片；
  视频列表 → grid；数据多 → table。用户说了看法（只看高赞、按时间、做成表、导出）就换模板，数据和结构不重做。
- 模板只产出现有的 show blocks（blocks.py 的 BLOCK schema），助手窗口、聊天软件（notice_cards 截图）、导出都现成；
  缺的积木（楼中楼缩进、赞数 / 回复数小标、头像）先出设计板，用户挑了再加。
- 模型只挑模板和参数（看法、排序、筛选），不再逐条抄内容（read 积木那条路已证明逐条抄又慢又会漏）。

做的顺序
1. 离线考题：热门站点实验（`~/cyber-worker-data/netcap/sites`，抓包 + 截图 + 网页文字三份）挑 8 个页面标准答案
   （每条：谁、正文、时间、上级、画面上有没有）。
2. 页面模型 + 对齐层，在考题上打分（绑定对不对、楼中楼、来源标得对不对）。
3. 包装器存下来、第二次直接套（同站另一页考）。
4. 显示层模板接 show blocks；缺的积木出设计板。
5. 接进 read_all / 助手：读评论、读文章直接出页面模型。

- 2026-12-14 真机（掘金文章评论）：接口字段 `comment_info.comment_content` 原来认不出（正文字段改成按 snake_case 最后一个词认，`records._texty`）；
  `$.data` 下的列表按接口路径归类（`records._url_kind`：comment / reply / review → 评论）；改东西的请求（积分上报 `add_point_report`）
  回「must login」不再算「要登录」（`service.refusals` 跳过 `replay.refused` 的请求）。POST 翻页实测 10 页 7 秒。

- 读列表时接口优先（2026-12-14，`automation/agent/tools/api_list.py`）：read_all 每滚一屏（隔 `CHECK_GAP`）把屏上读到的几条按正文开头
  对这件事里（`wall_start`，任务开始以后）这个网站的接口（同方法 + 地址路径一组，`_groups`，只算内容类 `CONTENT`）；
  对上 ≥ `MATCH_MIN` 条的那组就是它（`find`），`complete` 照接口接着要（`fetch_more`，最多 `PAGES_MAX` 页，没说条数拿到 `ALL_LIMIT`）；
  够了要的条数或接口明说到头 → 不再滚，run.feed / 卡片 / 「看过的内容」都用接口的（`to_feed`，楼中楼按 id 挂上级，`_api_read`）；
  看不出翻页、网站不认 → 照旧滚，读完再补（`_with_api`）。只在从上往下读、不按范围、不是接着读时开。
  续页把每页条数调到 `paging.PAGE_SIZE`（`bigger_pages`，只游标 / 偏移翻页；网站不认就照原样再试）。
  记录认法加了：自己的 id 和正文同前缀（reply_content → reply_id）、里层的 id 比不过最外层的、每条都一样的值是外层的（`_own_ids`）；
  同一响应同 id 的两份合成一条（`_merge_same`）；`reply_user`、`to_user` 这类也算人的资料（`_userish`）。
  后续（同一天）：
  - 打开网页时（`open`，任务说要读评论这类，`wanted_kind`）等最多 `SUMMARY_WAIT` 秒，告诉模型接口里已经有这种列表几条、一共几条（`summary`，只说要的那种，旁边的推荐不说）。
  - 列表还没滚到画面上：按要的种类认网页接口里唯一的那张（`by_kind`）；新旧两版接口内容大半重合（`SAME_LIST`）算同一张（`lists`）。
  - 只写了 `since` 的按时间读也走接口（`complete(cutoff=)`：新的在前，翻到比要的时间早的那页就停 `fetch_more(enough=)`，只留这段时间的楼和它们的回复 `not_before`；接口的条没写时间就照旧滚）。
  - 没展开的楼中楼：从这件事里抓到的回复接口认出「哪个请求字段是楼的 id」（`_template`），照它一楼楼要（`threads`，回复不超过 `replies` 的楼，最多 `THREADS_MAX` 楼，网站不认就停）。
  - 接口里的配图下载进图片库挂到各条（`api_pics.attach`，并发 `PARALLEL`，一条 `PER_ITEM`、共 `PICS_MAX`）。
  - 交差检查：说「要登录才能看」却没有任何说登录的依据 → 退回一次（`guards/finish.unfounded_login`）；接口自己说的总数不算编的（`_API_TOTAL`）。
  - 真机（掘金一篇文章读 80 条评论）：8.5 分钟 → 1 分 18 秒，4 步（打开、read_all、卡片、回答）。

## 拦广告和统计上报（2026-12-14，content blocking）

代理里的第一个拦截器 `automation/netcap/block.BlockInterceptor`（`priority` -10）：广告、统计、监控上报的请求不发给网站，
脚本回空脚本（200，网页等它加载不报错），其余回 204；网页本身和嵌入的网页（Sec-Fetch-Dest document / iframe / frame）从不拦；
拦下的 `reason` = `BLOCKED`，记录线程不存（`CaptureService._got`），`counts` 按发起的网站计数。

- 规则：uBlock Origin 默认开的 EasyList + EasyPrivacy，加国内网站用的 EasyList China。别人维护的公开列表（GPL / CC BY-SA），
  不进代码仓库：`infra/filter_lists.py` 运行时下到 `user_data/netcap/filters/`（官网，镜像 ublockorigin.github.io 兜底），
  `MAX_AGE` 4 天过期重下；`cli studio` 起一个线程（`_keep_filters`）先用已有的、再下缺的 / 过期的，之后每 `FILTERS_CHECK` 看一次。
- 解析：`automation/netcap/filters.py` 只认网络规则（Adblock Plus 语法）：`||主机^`、带路径 / 通配的地址模式、`|` 锚点、`@@` 例外，
  选项 类型（`script`、`image`、`xmlhttprequest`…，`~` 不含）、`third-party` / `1p` / `3p`、`domain=` / `from=`、`important`、
  `match-case`、`all`；别的选项（redirect、csp、removeparam、popup…）和正则写法、隐藏元素（`##`）整条不用。
  索引：只写主机的进主机表（按后缀查），其余按最长的、两头不挨着 `*` 的字词分桶（和 uBlock 一样），正则用到才编译。
  实测：三份 12.1 万条，加载 0.3 秒，判断一次不到 1 毫秒；B 站 / 掘金 / 知乎 / V2EX 的评论接口和图片放行，百度统计、谷歌统计、
  B 站上报、字节上报、谷歌广告拦下。
- 规则还没下好时：自带的小清单 `HOSTS` + 统计上报常用的子域名前缀 `PREFIX`（log. / stat. / mcs. / ads. …）；有规则后不再按前缀猜，
  自带清单照样拦。
- 设置：`[netcap] block`（默认开）、`block_allow`（这些网站整站不拦，逗号隔开：拦了以后网页不正常时加进来），只在 config.toml。

## 常用网站读取测试里修的（2026-12-14）

- 论坛的回复直接写在网页 HTML 里（V2EX、豆瓣、贴吧老页面）：接口优先也看网页本身（`api_list._groups` 收 document，状态 < 400），
  回给模型说「从网页源码里直接拿到」。V2EX 一个帖子网页里认出 100 条回复，名字 / 正文 / 时间全对。
- 网站把数据标成 JS 返回（贴吧楼层 `POST /c/f/pb/page_pc` 回 `application/x-javascript`，实际是 gzip 的 JSON）：
  网页用 fetch / XHR 要的（Sec-Fetch-Dest empty）算数据（`classify.kind_of`），POST 和 fetch 要的正文照存（`proxy.keep_body(fetched=)`）。
- 富文本片段：正文拆成 `[{type, text}, …]`（贴吧，很多编辑器的输出）连成一段（`records._segments`；每段有自己作者 / 时间的是消息列表，不连；
  代号样的片段 `image_emoticon3` 写成「[表情]」）。
- 侧载的作者：每条只写 `author_id` / `user_id` / `uid`…，名字在同一份数据的人表里（贴吧 `user_list`、Twitter `includes.users`）：
  `_people` 收 {id: (名字, 头像)}（显示名优先 `name_show` / `display_name` / `screen_name` / `nickname`），`_side_loaded` 对上名字，
  用上了的人表不算内容，补完名字重新判断类型。赞数加 `agree_num` 等。
  对照全库 6012 个响应：变了 27 个，全是掘金楼中楼从「文章」改认成「评论」。

## 代理的边角情况（2026-12-15）

- 复用的连接刚好被网站关了：只读的请求（GET / HEAD / OPTIONS、没有正文）换新连接重发；会改东西的不重发，断开网页这边的连接。
- 请求传到一半断了（重置、正文没读完、响应头不规范）也记一条，写原因和已经收到的部分；流式返回哪边先断都算正常收尾。
- CONNECT 到 80 / 443 以外的端口：看第一个字节（0x16 = TLS 握手）决定解不解 TLS，`ws://网站:8080` 能直接读到。
- `Expect: 100-continue`：先等网站答复再要正文，`CONTINUE_WAIT` 没答就当可以；网站直接拒绝就把结果转回去。
- 解压统一走 `decode.Decompressor`（gzip / deflate / br，流式）：br 的流式返回每来一条就拆出来；截断的 br 正文能解出大部分
  （解压器最多扣着最后一个窗口）。
