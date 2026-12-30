# 智能体（ACP）：把写代码的活派给 Claude Code、Codex 这类命令行智能体

助手是中间人：把用户要的交代给智能体，它干活，助手把结果、方案、要用户点头的事带回来。走 [ACP](https://agentclientprotocol.com)（Agent Client Protocol，标准输入输出上的 JSON-RPC 2.0），不开终端。清单里没有的智能体照旧走终端操控（`adapters/skills/cli-agent`、`screen-control.md`）。

## 代码在哪

| 文件 | 做什么 |
|---|---|
| `engine/ports/agents.py` | 接口：`AgentHost`、`AgentTurn`、`PermissionAsk`、`FileChange` |
| `engine/agent_policy.py` | `why_ask`：这次请示替用户同意还是去问他 |
| `engine/agent_brief.py` | 派活时附的约定（先列方案、不顺手改别的、最后写「改动说明」），`split` 从回答里取出每个文件的一句话 |
| `engine/command_words.py`、`engine/agent_steps.py` | 一条命令、一步写成一句大白话，任务卡和终端上用（跑测试、看 cart.py） |
| `infra/agents/client.py` | 子进程 + JSON-RPC；不认识的通知、字段一律略过 |
| `infra/agents/session.py` | 一次会话：开会话、改设置、发一件活、收更新和请示 |
| `infra/agents/terminal.py` | 它干活的过程（直播窗里的「终端」）：说的话、命令和输出、改的行，照发来的原样按先后排 |
| `infra/agents/hub.py` | 装、登录、设置（`user_data/agents/agents.json`）、会话复用（闲 15 分钟关掉，24 小时内按编号接上） |
| `infra/agents/catalog.py` | 能接的几个，从 ACP Registry 装：有校验值的程序包优先，否则 npm 包（用 `infra/mcp/node.py` 自带的 Node.js） |
| `infra/agents/edits.py` | 一步要改哪几行：把它发来的片段放回真文件里找位置，算行号和前后原文 |
| `infra/agents/changes.py` | 动手前后各记一份文件夹，比出改了什么；`ChangeStore` 留最近 50 次，退回用 |
| `automation/agent/tools/run_agent.py` | `run_agent` 工具：任务卡、问用户、等它干完、停下 |
| `studio/commands/agents.py`、`routes/agents.py` | `agent.install / login / remove / set / revert`，`GET /api/agents`、`/api/agents/changes/{编号}` |
| `static/settings-agents.js`、`static/assistant/agent-card.js`、`agent-term.js`、`css/agents.css` | 设置 › 智能体、聊天里的任务卡、直播窗里的终端 |

## 规矩

- **先切到会请示的模式。** 各家默认都是自动模式，删文件也不请示。`catalog.Entry.careful` 写着会请示的那个模式（Claude Code `default`、Codex `read-only`），每次派活前切过去；它有模式却没有这一个，就不派给它（`hub.start`）。平时的请示由程序替用户同意。
- **问不问**（设置里每个智能体一份，默认「都不问」）：删东西、动文件夹以外的一直问；「只问命令」另外问每条命令；「每次问我」连改文件也问。用户不在（定时任务）时，要问的一律不同意。
- 它自己的账号：子进程里去掉本软件的 Anthropic 密钥和 `CLAUDECODE`。登录由用户自己来：`authenticate`（开网页），或规范里的 terminal auth（开一个终端窗口）；要填密钥的登录方式不自动选。
- 用户中途说话：工具先回来（`LEFT`），活在后台接着干；不写 `task` 再调一次就是接着等，`stop` 让它停。这件事收尾时没干完的会停掉（`leave`）。
- **不同意时带话**：用户没点选项、自己说了一句（`decide` 里 `picked is None`），就用 `turn.redirect`：这一步不做、停下手上的，把原话当下一句发给它，还是同一件活、同一张卡。权限请示的回答里没有放理由的地方，所以不靠各家自己的插话接口。
- **接着上次聊**：每次派活把会话编号存进 `agents.json` 的 `sessions`（每个智能体最近 10 个文件夹）。闲置关掉、软件重启后，24 小时内（`hub.RESUME`）同一个文件夹用 `session/resume` 接上；接不上、或者接上后看不到能切的模式，就开新的。`fresh` 从头开始。
- **给它看图**：`run_agent` 的 `images`（截图编号或本机路径，最多 5 张），缩到合适大小随任务发过去；它看不了图就回失败，让模型把内容写进 task。
- 改文件前的请示（`change`、`outside`）把要改的几行放在问题下面（`options[0].diff`，`choices.js` 的 `askDiff`）。Codex 常用命令改文件，那种请示只看得到命令。
- 文件夹：不收整个用户文件夹和磁盘根目录；最近用过的 5 个写进提示词，用户只说名字时能认出来。
- 退回改动能整次退，也能只退点开的那一个文件（改了不止一个时才有这个按钮）；每个文件各记退没退。只动「现在的内容还是它改完时那样」的文件；用户后来改过的不动，提示里说是哪几个。
- 依赖文件夹（`node_modules`、`.venv` 等，见 `changes.SKIP`）不算改动；2 MB 以上的文件只看有没有变，退不回去。

## 直播窗里的「终端」

- 派活没有屏幕画面，直播窗自己弹出来放它的过程（设计图 https://claude.ai/artifact/AgcAdgkTtAZk7wQ6nRNpLo ，A）。内容只来自它发的 ACP 消息，不经过模型、不补编；没发来的不显示。读文件、找东西只写读了哪个，内容不放。只能看，插话在聊天里说；要点头的问题在终端下面也能点。
- 同步到什么程度（12-30 实测）：Codex 的命令输出一行行到（`_meta.terminal_output_delta`，0.01 秒左右；会漏掉最开头、混进空行，跑完给的整份不比它少就换成整份）；Claude Code 要等命令跑完才给（`rawOutput`），之前写「正在跑 · N 秒」。改的行等真改成了才放，它在请示时先放出来；样子和任务卡一样（`diffHtml`），找不到位置的不写行号。
- 页面每 0.35 秒取一次变过的几块：`GET /api/agents/terminal/{编号}?since=`，编号是任务卡的 `term`。只在内存里留最近 20 件，工作室重启就没了。手机上没有。
- 做完了留着（`S.term`，`live-view.js` 的 `hideLive` 不收），往上翻能看全过程；助手窗开着时摆在它左边，不被盖住（`layout.js` `beside`）。

## 在终端里打开

任务卡底部的按钮（`agent.open_terminal`，12-30）：干完活以后，开一个真的终端窗口，用原版程序接着那次会话（`claude --resume 编号`、`codex resume 编号`），用户自己跟它说。`infra/agents/outside.py`：优先用用户自己装的程序，没有就用派活时带的那份；`RESUME` 里没写的几家不给按钮。打开前先关掉我们这边的会话（两边同时写会乱），会话编号和文件夹从 `agents.json` 的 `sessions` 里找。终端里的规矩是原版的，删东西问不问由它自己的设置定。手机上不显示。

## 任务卡

- 还在跑的一步总排在最后、不收进「前面做了 N 步」（几条命令同时跑时，后面的先完，看着像都做完了）；没有在跑的就写「正在想下一步」。
- 跑测试顺带生成的新文件（项目 .gitignore 里写着的）不列出来，只写「另有 N 个顺带生成的」，退回时一起清掉；改了本来就有的文件照样列。

- 点开一个文件看改动（`static/assistant/diff-view.js` 的 `diffHtml(path, lines)`）：每处前后带 3 行原文（`changes.CONTEXT`），和卡片同底；改动行从行号到内容一整条底色，折下来的每行前面都有 + / -；删的和加的一对一比，真正改的几个字更亮（改掉一半以上不标）；按扩展名语法配色；隔开的地方一行 …；最多列 60 行改动，剩的写「还有 N 行没列」。每行存 `[+ / - / 空格 / @, 内容, 行号]`。

## 测试

`tests/test_agents.py`，假智能体是 `tests/fake_acp_agent.py`（真的子进程、真的协议）。
