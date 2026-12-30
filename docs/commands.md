# 命令系统（command registry）：助手能控制应用里的一切

整个应用为助手服务：界面上每个按钮、开关、设置，都要能用一句话让助手去做。做法是业界常用的命令模式
（command pattern + 命令注册表，和代码编辑器的命令面板、快捷键系统同一个思路）：**一个操作只写一次，
界面和助手都调它**。

## 为什么要改

现在一个操作写两份：按钮点了走页面自己的代码，助手走 `studio/actions.py` 里另写的一套（30 条）。
两份各改各的，迟早对不上；界面上新加的按钮也常常忘了给助手（直播窗的我来操作、开播、全屏就没有）。

## 设计

### 1. 命令是唯一入口

每个操作登记成一条命令（`Command`）：

| 字段 | 说明 |
|---|---|
| `id` | `领域.动作`，如 `live.take`、`video.rename`、`page.open` |
| `title` | 一句话说明，给模型看，也是命令面板 / 提示里的字 |
| `params` | JSON Schema：参数名、类型、枚举、必填；模型的工具说明和参数检查都从它来 |
| `risk` | `change` 能撤销的改动 / `delete` 删了找不回 / `send` 往外发 / `public` 公开出去（开播） |
| `scope` | `server` 后台执行 / `page` 在打开着的页面里执行（全屏、收起、打开某页） |
| `when` | 什么时候能用（context key，如 `live.open`、`task.busy`）；不能用时说为什么 |
| `undo` | 怎么撤销（有就带「撤销」按钮） |

### 2. 按钮只是命令的一个入口

按钮写 `data-command="live.take"`（参数 `data-args`），点击由 `Commands.run(id, args)` 统一处理；
按钮自己不再写逻辑。助手的 `app_do` 调的是同一条命令。命令面板、快捷键以后也只是多一个入口。

### 3. 分层，互不牵连

- **登记（registration）**：每个功能在自己的模块里用 `@command(...)` 登记（`studio/commands/<领域>.py`），
  注册表不 import 任何功能，和助手工具的 `@tool` 一样。
- **规矩（policy middleware）**：执行前统一过一层：风险档要不要先问用户（delete / public 先问，send 按
  「谁确认发送」的老规矩）、`when` 是否满足、参数是否符合 schema；执行后统一记一笔（谁、何时、什么命令）。
  每条命令不各写一遍。
- **执行（handler）**：`server` 命令在后台直接执行；`page` 命令经已有的 WebSocket（hub）发给打开着的
  页面，页面执行完回执（ack）。
- **查询（state providers）**：`app_query` 的「现在是什么样」也按领域登记，和命令同一个模块。

### 4. 稳（high availability）

- 页面命令等回执：没有打开的页面、或 `ACK_WAIT` 内没回，如实说「页面没开着」，不假装做了。
- 每次执行带一个编号（idempotency key）：同一个编号重复到达（断线重连重发）只执行一次。
- 助手正在干活时你说「我自己来」「全屏」这类话：总管（coordinator）直接执行命令，不打断手上的活。
- 一条命令出错只影响它自己：handler 抛的错变成一句人话回给模型和页面。

### 5. 不会漏（contract test）

- 测试扫 `static/`：每个可点的控件要么带 `data-command`，要么在豁免清单里写明为什么不需要（纯显示、
  只是展开收起）。新加按钮忘了接命令，测试就挂。
- 每条命令必须有 `title`、完整的 `params` schema；`id` 不能重复。

### 6. 怎么换过去（strangler fig，已做完）

1. 注册表核心 + 规矩层；现有 30 条 `actions.py` 原样搬进 `studio/commands/` 各领域模块，行为不变，测试不变。
2. 第一批新命令：直播窗（`live.take` / `live.give_back` / `live.view` 并排、居中、全屏、收起 /
   `stream.start` / `stream.stop`）+ `page.open`（打开某个页面）；总管能直接执行这类命令。
3. 按页面把按钮改成 `data-command`：直播窗 → 视频页 → 应用页 → 审核 → 定时 → 审计 → 人格 → 设置 → 编辑器。
4. 契约测试的豁免清单只减不增。

## 现状（2026-12-03 做完，2026-12-16 补齐助手够不着的）

- 命令都在 `studio/commands/<领域>.py`：assistant、editor、workflow（含审计）、live、memory、lessons、monitor、nav、persona、
  recording、review、schedule、screen（黑屏 / 亮回来）、services（功能组件、解析服务、模型服务、直播设置、推送）、setting、video。
  `studio/actions.py` 只剩注册表外壳（`Registry`：查清单、执行、合并卡片、撤销）。
- `@command(id, title, risk=, params=, scope=, when=, instant=, page=, agent=)`；页面命令用
  `page_command(id, title, page=…)`，做法写在页面的 `Commands.on(id, …)` 里，后台经 `bridge.PageBridge` 发给页面、
  等回执（`ACK_WAIT`）；指定了哪一页的（`page=`）由用户正看着的标签页做：
  不在那一页就跳过去、加载完再做（`Commands.resume`），不交给藏在后面的标签页；`stay=` 的（管着正在放的视频）
  只由开着它的标签页做、不跳转，没有时回这一句；编辑器的命令要先开着那个工作流。
- `agent=False`：只给按钮用，不列进 `app_do`（助手有自己的工具做这件事，比如下载）。
- **给助手的清单按需加载**（`engine/planner/app_actions.py`，deferred loading）：每件事只带一份索引（每类一行，写操作名和
  短名；必填参数有 `enumNames` 的把能选的几样也写上），参数用法等用到那一类才加载：模型 `use_skill` 写 `app.类名`；没加载
  就写了要带参数的 `app_do`，这一次不执行，程序先给用法、让它重写。不用参数的、`DOCUMENTED`（参数在 `planner.md` 写全了）
  的在索引里标 `*`，直接做。最近两件事加载过的接着带。所以说明的第一段（冒号、句号、括号之前）要让人一看就知道管什么。
- **助手查得到才算能用**：命令要写编号、名字的，必须有一份 `@state` 能列出来（`recordings`、`edits`、`lessons`、`things`、
  `services`、`editor`……），说明里写「先查 …」；所有 `@state` 都要列进 `engine/planner/tools` 的 `APP_QUERIES`，
  `tests/studio/test_assistant_coverage.py` 会查。
- `action.undo` 不写编号 = 撤销最近一处（`Registry.latest`）；不出卡片的改动用 `Registry.remember` 登记。
- `chat.clear` 由助手叫时，等这件事交差、回答收进记录以后才清（`LiveRunner.at_end`），还有别的活在做就不清。
- 编辑器：`state("editor")` 列出开着的工作流每一步；`editor.set` 在后台按 `Workflow` 的格式核对过，再由页面改（能撤销）。
- 只能自己来的：在画面上框选（锚点、监控区域、目标图）、从表里按图拆一种外观、填密码和密钥、浏览器全屏
  （浏览器只认真人点击）。
- 执行结果 `Done(rows, say, undo, data)`：`data` 原样回给页面（导出的文件在哪、整份记忆）。
- 路由：`POST /api/commands/run`（按钮）、`GET /api/commands`（清单）、`POST /api/commands/ack`（页面回执）。

## 新加一个按钮怎么写

1. 在对应领域模块里登记：

   ```python
   @command("video.rename", "给下载的视频改名", params={"properties": {
       "name": {"type": "string"}, "to": {"type": "string"}}, "required": ["name", "to"]})
   def rename(ctx, a: dict) -> Done:
       ...
       return Done([{"label": "名字", "before": old, "after": new}], f"改成了「{new}」", undo)
   ```

2. 按钮写 `data-command="video.rename"`，参数 `data-args='{"name": "…"}'`；要两下确认加 `data-confirm`，
   做完弹一句加 `data-toast`。`createElement` 出来的用 `el.dataset.command`。
3. 点了要先在页面上做点什么（用草稿里的字、乐观地先翻开关）：`Commands.on(id, (args, el) => …)`，
   里面再 `Commands.server(id, args)`；没写就直接发后台。卡片想知道「做完了」：听按钮上冒泡的
   `cw:command` 事件（`{id, say, data}`）。
4. 只管界面、不改任何东西的（关掉、展开收起、跳页、表单里先选着、只是看、新手引导）写
   `data-ui="close | toggle | nav | pick | input | view | tour"`。
5. `tests/studio/test_command_contract.py` 扫所有页面：能点的控件要么有 `data-command`、要么有合法的 `data-ui`；
   用到的命令必须登记过；页面命令必须有页面上的 `Commands.on`。豁免名单 `LEGACY` 已经清空，只减不增。
