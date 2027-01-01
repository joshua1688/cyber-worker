<div align="center">

<img src="assets/logo.svg" width="96" alt="">

# 赛博打工人 · 开发文档

### 架构、技术栈、每个页面的功能、代码结构

**[跑起来](#-跑起来)** · [架构](#-架构) · [技术栈](#-技术栈) · [页面功能](#-每个页面的功能) · [工具](#-助手的工具) · [代码结构](#-代码结构) · [数据和配置](#-数据和配置) · [加功能](#-加功能) · [规矩](#-写代码的规矩) · [测试](#-测试和打包)

<sub>想看它能做什么、怎么安装，回<a href="../README.md">首页</a></sub>

</div>

## 🚀 跑起来

**先装好 [uv](https://docs.astral.sh/uv/)，再敲四行。** Python 3.11 和依赖它会自己装。

```bash
git clone https://github.com/joshua1688/cyber-worker.git
cd cyber-worker
uv sync                        # 装依赖
uv run cyber-worker studio     # 打开工作室，地址 http://localhost:9999
```

第一次打开，到 ⚙ 设置 › 模型服务接一个模型，就能用了。

<table>
<tr><th width="24%">系统</th><th>能做什么</th></tr>
<tr><td>🍎 <b>macOS</b></td><td>全部功能。安装包要苹果芯片、系统 14.2 以上</td></tr>
<tr><td>🪟 <b>Windows</b></td><td>录制和回放工作流，没有助手</td></tr>
<tr><td>🤖 <b>安卓</b></td><td>8.0 以上。装 App 当遥控器，或用数据线接上电脑让助手操作</td></tr>
</table>

### 常用命令

| 命令 | 做什么 |
| :--- | :--- |
| `uv run cyber-worker studio` | 打开工作室 |
| `uv run cyber-worker desktop` | 装好并打开桌面应用（macOS） |
| `uv run cyber-worker record 输出.yaml --app WeChat --size 1200x900` | 录一个工作流 |
| `uv run cyber-worker run 工作流.yaml --dry-run` | 空跑一遍，跳过发送 |
| `uv run cyber-worker ocr 图片` | 看看能认出哪些字 |
| `uv run cyber-worker llm "你好"` | 试试模型通不通 |
| `uv run cyber-worker skills` | 列出全部技能，顺便查有没有写错 |
| `uv run cyber-worker plan-eval` | 给「下一步做什么」的提示词打分 |
| `uv run cyber-worker reply-eval` | 给「怎么回复」的提示词打分 |

## 🏗️ 架构

**代码分五层，各管一件事。**

```mermaid
flowchart TD
    ST["studio<br/>你看到的界面"] --> B["bootstrap.py<br/>把各层装到一起"]
    B --> E["engine<br/>做什么"]
    B --> A["automation<br/>怎么做"]
    B --> D["adapters<br/>在哪做"]
    B --> I["infra<br/>接外面的东西"]
    A --> E
    D -->|"实现接口"| P["engine/ports<br/>接口"]
    I -->|"实现接口"| P
    E --> P
    A --> X["电脑、网页、安卓手机"]
    I --> Y["模型、语音、推送、数据库"]
```

`engine` 只认接口，换模型、换系统都不用动它。依赖方向由 `tests/test_layers.py` 守着，写反了测试就不过。

下面三张图，点开看：

<details><summary><b>🔄 一句话，从开口到办完</b></summary>

```mermaid
sequenceDiagram
    participant U as 你
    participant A as 助手
    participant S as 它自己的屏幕
    U->>A: 把这周的发票列成一张表
    A->>S: 打开软件，看画面
    loop 一步一步做
        S-->>A: 现在的画面
        A->>S: 点、打字、滚动
    end
    A-->>U: 拿不准？给你几个选项
    U->>A: 选第一个
    A->>A: 对着你的要求自查
    A-->>U: 表格做好了
    A->>A: 记下经验，下次更快
```

</details>

<details><summary><b>🪜 每一步，它在做什么</b></summary>

```mermaid
flowchart TD
    A["你说一句话"] --> B{"要动手吗？"}
    B -->|"不用，聊天"| C["马上回你"]
    B -->|"要"| D["派一个帮手"]
    D --> E{"有存好的工作流？"}
    E -->|"有"| F["直接重放"]
    E -->|"没有"| G["看画面<br/>先读控件，读不到再认图"]
    G --> H["问模型：下一步做什么"]
    H --> I{"程序把关<br/>付钱、发错人、原地打转"}
    I -->|"不行"| H
    I -->|"可以"| J["动手，再看结果"]
    J --> K{"办完了？"}
    K -->|"没有"| G
    K -->|"办完了"| L["自查，漏了就补"]
    F --> L
    L --> M["交给你，记下经验"]
```

模型只决定下一步做什么。付钱、发错人这类事由代码拦，不靠模型自觉。

</details>

<details><summary><b>✉️ 替你说的话，怎么发出去</b></summary>

```mermaid
flowchart TD
    A["盯到新消息，或到点要发"] --> B["看懂对方说了什么"]
    B --> C{"值得回吗？"}
    C -->|"不值得"| Z["不打扰你"]
    C -->|"值得"| D["按你的语气写一条"]
    D --> E["进「审核」，等你点头"]
    E -->|"不发"| F["记住原因"]
    E -->|"改几个字"| G["学你的改法"]
    E -->|"就这样发"| H["排队去发"]
    G --> H
    H --> I{"打开的是这个人吗？"}
    I -->|"不是"| J["停下，告诉你"]
    I -->|"是"| K["发出去，记下结果"]
```

给某个人打开「自动发」以后，跳过等你点头这一步，其余照旧。

</details>

## 🔧 技术栈

| 部分 | 用什么 | 用来做什么 |
| :--- | :--- | :--- |
| **语言** | Python 3.11、uv | 全部后端 |
| **网页服务** | FastAPI、Uvicorn、WebSocket | 接口，实时推送进度 |
| **页面** | 原生 HTML、JS、CSS | 不用前端框架，不用打包 |
| **数据格式** | Pydantic、YAML、TOML | 工作流、配置 |
| **存储** | SQLite | 全在本机 |
| **桌面外壳** | Swift、WKWebView | Mac 应用、助手的浏览器 |
| **安卓 App** | Kotlin | 薄外壳，页面在电脑那边 |
| **截图** | ScreenCaptureKit、Win32 | 看画面 |
| **鼠标键盘** | pynput、CGEvent、SendInput | 录制和操作 |
| **安卓设备** | adb、scrcpy | 投屏和触摸 |
| **认字** | RapidOCR | 按文字找位置、读内容 |
| **认图** | OpenCV、ONNX Runtime | 找图、找控件、看画面变没变 |
| **视频** | PyAV（FFmpeg） | 分析、剪辑、录像、推流 |
| **语音** | sherpa-onnx、PyTorch | 听懂、念出来 |
| **接工具** | MCP | 外部服务 |
| **派活** | ACP | Claude Code、Codex 等 |

## 🪟 每个页面的功能

顶栏有人格、应用、审核、定时、视频、审计，右边是 ⚙ 设置。助手窗在每个页面的右下角。点开看每一页。

<details><summary><b>💬 助手窗</b></summary>

| 功能 | 细节 |
| :--- | :--- |
| **输入** | 打字、按住说话、语音对话，附图片、视频、文档 |
| **进度** | 每一步一行：做了什么、用了多久；做完收成「做了 N 步」 |
| **直播窗** | 看它的屏幕；几个帮手同时干活时可以切换；能全屏、录像、开播 |
| **我来操作** | 把它正用的窗口交给你，弄完再交还 |
| **⋯ 菜单** | 连手机、导出聊天长图、清空聊天记录（能撤销）等 |

代码：`studio/static/assistant/`、`automation/live.py`。细节：[助手窗口](reference/assistant-window.md)

</details>

<details><summary><b>🧰 应用</b></summary>

| 功能 | 细节 |
| :--- | :--- |
| **应用列表** | 搜索，按最近用过或名字排；看今天跑了几次、失败几次 |
| **工作流卡片** | 说明、最近一次结果；会把东西发出去的标着「会发送」 |
| **管理** | 改名、改说明、换图标、删除（能撤销） |
| **应用包** | 导出成 `.cwpack`；导入时把文件拖进页面 |
| **自动运行** | 一键全部暂停或继续 |

代码：`studio/static/apps.js`、`studio/commands/workflow.py`

</details>

<details><summary><b>🎛️ 工作流设计</b></summary>

从「应用」里点开一个工作流就到这。

| 功能 | 细节 |
| :--- | :--- |
| **录制** | 点一下目标窗口就开始，鼠标、键盘和停顿都录下来 |
| **步骤** | 点击、悬停、拖动、滚动、输入文本、按键、延迟、监控、判断、结束 |
| **怎么找位置** | 按坐标、按图、按文字，每一步能单独换 |
| **锚点** | 框一块不会变的地方，打字和发送前先核对是不是这一页 |
| **空跑、执行** | 空跑走完整流程，但跳过发送 |
| **监控** | 框一块区域，画面一变、每隔一阵或实时去读 |

代码：`studio/static/editor/`、`automation/recorder.py`、`automation/runner.py`。细节：[工作流](reference/workflows.md)、[监控](reference/monitor.md)

</details>

<details><summary><b>🎭 人格</b></summary>

| 功能 | 细节 |
| :--- | :--- |
| **角色卡** | 名字、形象、境界、招式；能生成分享图 |
| **设定** | 个性、口头禅、兴趣、作息、边界；可以重做人格测试 |
| **记忆 › 关于你** | 你说过的事，能加、改、删 |
| **记忆 › 学会的本事** | 每个应用的经验、游戏规则、画面上认识的东西，都能改 |

代码：`studio/static/persona/`、`engine/memory.py`、`engine/lessons.py`。细节：[人格和记忆](reference/persona-memory.md)

</details>

<details><summary><b>✅ 审核</b></summary>

| 功能 | 细节 |
| :--- | :--- |
| **待处理** | 评论、回复、朋友圈、帖子，一条条看，直接改字 |
| **发送** | 确认后交给助手去发；没到点的能撤回，没发成的能再发 |
| **不发** | 选原因：不该回、不像我、跳过。前两种会影响以后怎么写 |
| **代聊** | 聊到哪一步、对方的信号、下一步；每个人单独开关自动发 |

代码：`studio/static/review.js`、`engine/review.py`、`engine/wingman.py`。细节：[审核和发布](reference/review-share.md)、[代聊](reference/wingman.md)

</details>

<details><summary><b>⏰ 定时</b></summary>

| 功能 | 细节 |
| :--- | :--- |
| **时间** | 只一次、每天、每周哪几天、每月几号、每隔几分钟 |
| **内容** | 一句话，到点原样交给助手 |
| **管理** | 暂停、修改、删除（能撤销）；看上次结果和下次时间 |

代码：`studio/static/schedule.js`、`engine/schedule.py`

</details>

<details><summary><b>🎬 视频</b></summary>

| 功能 | 细节 |
| :--- | :--- |
| **三栏** | 下载的视频、助手的录像、剪好的视频 |
| **下载** | 贴链接就下，同时 3 个，其余排队；能停、能续 |
| **播放** | 倍速、音量、全屏、下一集，记住看到哪 |
| **分析和剪辑** | 看分镜和文字稿；剪好的能逐处核对剪了哪里 |
| **分享** | 选平台、写文案，交给助手去发 |
| **管理** | 批量删，进回收站；磁盘不够时提醒 |

代码：`studio/static/videos.js`、`automation/media/`。细节：[视频](reference/video.md)

</details>

<details><summary><b>📋 审计</b></summary>

| 功能 | 细节 |
| :--- | :--- |
| **一件事一行** | 按天翻、搜索，按失败、没办成、停止筛选 |
| **过程** | 每一步做了什么、当时的画面、最后的回答 |
| **没做成时** | 先写原因和怎么办；能再做一次、让助手分析、反馈问题 |

代码：`studio/static/audit.js`、`studio/activity.py`、`automation/audit/`

</details>

<details><summary><b>⚙️ 设置</b></summary>

| 栏目 | 管什么 |
| :--- | :--- |
| **通用** | 外观、声音、夜间免打扰、启动、记录保留天数、调试模式 |
| **快捷键** | 录制、空跑、急停，能改键 |
| **录制与执行** | 录停顿、操作效果、等你停手多久 |
| **录像与直播** | 自动录像、最多占多大；直播平台和推流码 |
| **语音播报** | 声音、语速、在哪台设备念 |
| **解析服务** | 视频解析地址 |
| **模型服务** | 订阅、本地、云端，看用量 |
| **功能组件** | 下载或删除本机模型和工具 |
| **推送** | 接聊天软件，选推哪些事 |
| **智能体** | 装、登录、选模型，动手前问不问你 |
| **MCP** | 接外部工具，单个工具能开关 |
| **关于** | 版本、检查更新、数据目录 |

代码：`studio/static/settings.js`、`studio/commands/setting.py`

</details>

<details><summary><b>📱 手机 App</b></summary>

聊天、语音对话、直播窗、看视频，和电脑同一份数据，走同一个 Wi-Fi。编辑器和完整设置只在电脑上。

代码：`android/`、`studio/static/assistant/phone/`、`studio/phone_access.py`。细节：[安卓 App](reference/phone-app.md)

</details>

## 🤖 助手的工具

模型每一步从这些工具里挑一个，参数和硬规矩在 `engine/planner/tools/`，做法在 `automation/agent/tools/`。

| 类别 | 主要工具 | 用来做什么 |
| :--- | :--- | :--- |
| 🖐️ **动手** | `open` `click_look` `drag_look` `hover_look` `steps` | 开程序，看着画面点、拖、悬停，几步连着做 |
| 👀 **看** | `zoom` `glance` `see_image` `screenshot` `count_look` | 放大看、看一眼你的窗口、看图、截图、数个数 |
| 📖 **读** | `find` `extract` `scroll_to_item` `read_clipboard` `listen` | 找内容、摘内容、滚到某一条、读剪贴板、听语音 |
| 🌐 **上网** | `web_search` `net_list` `net_get` `net_replay` | 搜索，查和重发网页请求 |
| 📄 **文件** | `list_files` `read_file` `save_file` `move_files` `convert_files` | 看、读、写、搬、转格式 |
| 🎬 **媒体和游戏** | `video_brief` `subtitle_stack` `play_game` `play_cards` | 分析视频、叠字幕、玩游戏、打牌 |
| 🔁 **工作流** | `reuse_workflow` `create_workflow` `save_workflow` | 重放、新建、保存 |
| 🔌 **外接** | `run_agent` `mcp_call` | 派给别的智能体，调外部工具 |
| 💬 **和你打交道** | `ask_user` `to_review` `show` `finish` `fail` | 提问、送审、展示、交差、说做不了 |

## 📁 代码结构

**每个文件夹只管一件事。**

```text
cyber-worker/
├── src/cyber_worker/
│   ├── bootstrap.py     把各层装到一起，唯一的装配入口
│   ├── engine/          做什么：规划、说话、记忆、审核
│   ├── automation/      怎么做：看画面、动鼠标键盘、助手的主循环
│   ├── adapters/        在哪做：每个应用的用法，不写代码
│   ├── infra/           接外面：模型、语音、推送、数据库
│   ├── game/            玩实时小游戏
│   └── studio/          你看到的界面
├── android/             安卓 App
├── packaging/           打安装包
├── docs/                文档
└── tests/               测试
```

<details><summary><b>📂 完整目录</b></summary>

```text
cyber-worker/
├── src/cyber_worker/
│   ├── bootstrap.py          唯一的装配入口，命令行和工作室都从这里拿组装好的对象
│   ├── cli.py                命令行
│   ├── config.py             读 config.toml
│   │
│   ├── engine/               做什么：不碰屏幕、不碰网络
│   │   ├── ports/            对外的接口，由 adapters 和 infra 实现
│   │   ├── planner/          规划：问模型下一步，检查它的回答能不能执行
│   │   ├── prompts/          提示词
│   │   ├── voice/            说话的语气：聊天、代聊、评论、发帖共用
│   │   ├── tone/             看要不要回，拟回复草稿
│   │   ├── workflow/         从读到新消息到写好回复，串成一条线
│   │   ├── cards/            打牌的规则和算牌
│   │   ├── turnbased/        回合制游戏共用的搜索
│   │   └── *.py              闲聊、总管、记忆、经验、修为、审核、定时、监控……
│   │
│   ├── automation/           怎么做：动手的都在这
│   │   ├── executor.py       动你鼠标键盘的唯一出口，任务在这排队
│   │   ├── runner.py         回放工作流
│   │   ├── recorder.py       把你的操作录成工作流
│   │   ├── workers.py        几个帮手同时干活
│   │   ├── agent/            助手：主循环、工具（tools/）、守卫（guards/）
│   │   ├── io/               Mac（mac/）、Windows、安卓（android/）的屏幕和键鼠
│   │   ├── act/              点击、打字、滚动这些动作
│   │   ├── locator/          决定点哪里
│   │   ├── vision/           认字、认图、找控件
│   │   ├── feed/             读评论区、聊天记录、动态
│   │   ├── pagemodel/        把网页数据和画面对成一份
│   │   ├── media/            视频下载、分析、自动剪辑（auto_edit/）
│   │   ├── broadcast/        录像和直播推流
│   │   ├── talk/             语音对话
│   │   ├── netcap/           抓包
│   │   ├── cards/            看牌桌、出牌
│   │   ├── screenshot/       截图
│   │   └── audit/            审计记录
│   │
│   ├── adapters/             在哪做：每个应用一份说明，不写代码
│   │   ├── skills/           各类应用的用法：通用 → 大类 → 具体应用
│   │   ├── workers/          三种帮手：电脑、视频、游戏
│   │   └── github/           自带的工作流（给本项目点个赞）
│   │
│   ├── infra/                接外面的东西
│   │   ├── llm/              模型服务
│   │   ├── agents/           Claude Code、Codex 等写代码的智能体（ACP）
│   │   ├── mcp/              外部工具（MCP）
│   │   ├── notify/           飞书、钉钉、QQ 等推送
│   │   ├── speech/           语音识别和播报
│   │   ├── vision/           图像模型
│   │   ├── web/              搜索和读网页
│   │   ├── text/             文字处理
│   │   └── sqlite/           本机数据库
│   │
│   ├── game/                 玩实时小游戏，单独一个进程
│   │
│   └── studio/               你看到的界面
│       ├── server.py         网页服务
│       ├── commands/         每个操作登记一次，按钮和助手用同一条
│       ├── routes/           接口
│       ├── wiring/           把各部分接到助手上
│       ├── cover/            Mac 桌面应用的外壳
│       ├── app_icons/        应用图标
│       └── static/           页面：原生 HTML、JS、CSS
│
├── android/                  安卓 App
├── packaging/                打安装包
├── docs/                     文档
└── tests/                    测试
```

</details>

### 每个文件夹里的关键文件

点开看。没列出来的，打开文件第一行就写着它管什么。

<details><summary><b>🧠 engine：做什么</b></summary>

| 文件 | 管什么 |
| :--- | :--- |
| `engine/chat.py` | 闲聊直接回答，要动手的交出去 |
| `engine/coordinator.py` | 总管：手上有活时，新来的话交给谁 |
| `engine/planner/prompt.py` | 拼提示词和这一步的情况 |
| `engine/planner/checks.py` | 硬规矩：模型的每个决定先过这里 |
| `engine/planner/compact.py` | 活干久了，压缩前面的内容 |
| `engine/planner/blocks.py` | 展示卡片的积木 |
| `engine/form.py` | 输入积木：要用户填的开关、文字、数字、日期、选项，模型自己搭 |
| `engine/memory.py` | 记住你亲口说的事 |
| `engine/lessons.py` | 把走过的弯路记成经验 |
| `engine/growth.py` | 做完一件事涨多少修为 |
| `engine/final_check.py` | 交差前对着你的要求核一遍 |
| `engine/cite.py` | 回答带出处 |
| `engine/review.py` | 审核：等你点头，点完交给助手去发 |
| `engine/monitor.py` | 盯消息，只交出新的 |
| `engine/schedule.py` | 定时，到点开工 |
| `engine/wingman.py` | 代聊：聊到哪一步、下一句说什么 |
| `engine/publish_road.py` | 一条内容从手机发还是电脑发 |
| `engine/turn_taking.py` | 语音对话里谁该说话 |
| `engine/daily.py` | 每日任务，每天挑三个 |
| `engine/agent_policy.py` | 写代码的智能体请示时，哪些要问你 |

</details>

<details><summary><b>🗣️ engine/voice 和 engine/tone：怎么说话</b></summary>

| 文件 | 管什么 |
| :--- | :--- |
| `engine/voice/occasions.py` | 私聊、群聊、评论、发帖各有各的写法 |
| `engine/voice/acts.py` | 怎么接话：反问、逗你、不同意 |
| `engine/voice/humanize.py` | 拆成几条、标点随意一点 |
| `engine/voice/tells.py` | 找出一眼像 AI 写的句子 |
| `engine/voice/rewrite.py` | 只改有毛病的那几处 |
| `engine/voice/memes.py` | 梗库 |
| `engine/voice/emoji.py` | 表情换着用 |
| `engine/voice/platforms.py` | 每个发布平台的字数、标题、话题规矩 |
| `engine/voice/compose.py` | 写评论、帖子、朋友圈 |
| `engine/tone/generator.py` | 看要不要回，按你的语气写一句 |

</details>

<details><summary><b>🖐️ automation：怎么做</b></summary>

| 文件 | 管什么 |
| :--- | :--- |
| `automation/executor.py` | 动你的鼠标键盘都从这里排队 |
| `automation/live.py` | 助手的入口：收话、派帮手、停下 |
| `automation/workers.py` | 每个帮手自己的状态 |
| `automation/schema.py` | 工作流和步骤长什么样 |
| `automation/recorder.py` | 把你的操作录成工作流 |
| `automation/runner.py` | 一步步重放，每步截图 |
| `automation/anchors.py` | 记住页面上的记号，认出是不是这一页 |
| `automation/verify.py` | 动手以后，核对结果对不对 |
| `automation/cycle_guard.py` | 发现自己在原地打转 |
| `automation/glide.py` | 光标怎么游过去 |
| `automation/documents.py` | 读写 Word、Excel、PDF |
| `automation/file_convert.py` | 图片、PDF 互转 |
| `automation/table_query.py` | 表格筛选、分组、合计 |
| `automation/run_trace.py` | 一件事的过程记录 |

</details>

<details><summary><b>🤖 automation/agent：助手本体</b></summary>

| 文件 | 管什么 |
| :--- | :--- |
| `automation/agent/loop.py` | 主循环：问模型、把关、动手、交差 |
| `automation/agent/registry.py` | 工具登记表 |
| `automation/agent/context.py` | 一件事做到哪了 |
| `automation/agent/checkpoint.py` | 重启后接着做 |
| `automation/agent/jobs.py` | 后台的活：下载、分析、剪辑 |
| `automation/agent/recording.py` | 边做边录成工作流 |
| `automation/agent/secrets.py` | 密码只在打字那一下用 |
| `automation/agent/rethink.py` | 卡住了换个思路 |
| `automation/agent/guards/chain.py` | 动手前后的检查 |
| `automation/agent/guards/finish.py` | 交差前的检查 |
| `automation/agent/tools/screen.py` | 点、打字、滚动、拖 |
| `automation/agent/tools/look.py` | 看着画面点、描线 |
| `automation/agent/tools/read.py` | 读内容 |
| `automation/agent/tools/web.py` | 上网查 |
| `automation/agent/tools/local_files.py` | 你电脑上的文件 |
| `automation/agent/tools/media.py` | 视频 |
| `automation/agent/tools/post.py` | 评论、发帖、朋友圈 |
| `automation/agent/tools/run_agent.py` | 派活给 Claude Code、Codex |
| `automation/agent/tools/app.py` | 改赛博打工人自己的设置 |

</details>

<details><summary><b>👀 看、点、听：automation 的其他文件夹</b></summary>

| 文件 | 管什么 |
| :--- | :--- |
| `automation/io/mac_live.py` | Mac 上它自己的那块屏幕 |
| `automation/io/macos.py` | Mac 的截图、窗口、键鼠 |
| `automation/io/windows.py` | Windows 的截图、窗口、键鼠 |
| `automation/io/android/adb.py` | 数据线连着的安卓设备 |
| `automation/act/human.py` | 像人一样的快慢和落点 |
| `automation/act/gestures.py` | 点、长按、划、拖 |
| `automation/locator/text.py` | 按文字找位置 |
| `automation/locator/icon.py` | 按图找位置 |
| `automation/vision/ocr.py` | 认字 |
| `automation/vision/controls.py` | 在截图上找能点的东西 |
| `automation/vision/fingerprint.py` | 认出是哪个页面 |
| `automation/vision/longshot.py` | 拼长截图 |
| `automation/feed/records.py` | 把页面拆成一条条 |
| `automation/netcap/proxy.py` | 记下助手自己打开的网页收发了什么 |
| `automation/media/video_fetch.py` | 下载视频 |
| `automation/media/video_brief.py` | 分析视频 |
| `automation/media/auto_edit/` | 自动剪辑，单独一个进程 |
| `automation/broadcast/stream.py` | 直播推流 |
| `automation/talk/session.py` | 一次语音对话 |
| `automation/audit/logger.py` | 每一步都记下来 |

</details>

<details><summary><b>🔌 adapters 和 infra：接上外面</b></summary>

| 文件 | 管什么 |
| :--- | :--- |
| `adapters/loader.py` | 加载应用 |
| `adapters/pack.py` | 打包分享，`.cwpack` |
| `adapters/skill_store.py` | 每类软件的用法，一层继承一层 |
| `adapters/worker_store.py` | 有哪几种帮手 |
| `infra/llm/providers.py` | 能接的模型服务 |
| `infra/agents/hub.py` | 装、登录、连接写代码的智能体 |
| `infra/agents/catalog.py` | 能接哪几个智能体 |
| `infra/mcp/catalog.py` | 常用外部工具清单 |
| `infra/notify/platforms.py` | 能推送到哪些聊天软件 |
| `infra/web/lookup.py` | 搜索、读网页 |
| `infra/speech/sense_voice.py` | 听懂你说的话 |
| `infra/speech/tts_worker.py` | 把字念出来 |
| `infra/models.py` | 功能组件的下载 |
| `infra/sqlite/db.py` | 本机数据库 |

</details>

<details><summary><b>🖼️ studio、game、android：界面、游戏、手机</b></summary>

| 文件 | 管什么 |
| :--- | :--- |
| `studio/server.py` | 网页服务 |
| `studio/actions.py` | 所有操作的登记处 |
| `studio/guard.py` | 只接受自己页面发来的请求 |
| `studio/phone_access.py` | 手机扫码连上来 |
| `studio/updates.py` | 检查新版本 |
| `studio/feedback.py` | 反馈问题，先抹掉隐私 |
| `studio/cover/desktop.swift` | Mac 桌面应用 |
| `studio/static/assistant.js` | 助手窗口 |
| `studio/static/editor/` | 工作流编辑器 |
| `studio/static/persona/` | 人格页 |
| `studio/static/css/` | 样式 |
| `game/play.py` | 游戏进程的入口 |
| `game/agent.py` | 看画面、按键、一局局玩 |
| `android/app/` | 安卓 App |

</details>

## 💾 数据和配置

从源码运行时都在 `user_data/`，不进仓库。

```text
user_data/
├── state.db          聊天、记忆、经验、审核、定时、审计
├── platforms/        你录的、导入的工作流
├── screenshots/      每一步的截图，留 30 天
├── recordings/       干活的录像，最多占 10 GB，超了先删最旧的
├── videos/           下载的视频和分析结果
├── edits/            剪好的视频
├── captures/         截下来的图和你发的图
├── phone_files/      手机传来的文件
├── game/             玩游戏学到的东西
├── netcap/           助手所开网页的收发记录，可能含登录信息，留 3 天
├── agents/           写代码的智能体
├── models/           功能组件
├── stickers/         表情包
└── logs/             运行日志
```

### 配置写在哪

| 文件 | 放什么 |
| :--- | :--- |
| `config.toml` | 运行设置。界面上改了会写回这里，模板是 `config.example.toml` |
| `.env` | 密钥。模板是 `.env.example` |
| `user_data/` | 运行时产生的所有东西 |

这三样都不进仓库。

## 🧩 加功能

**先找对地方，再动手。** 动手前看一眼 `docs/reference/` 里对应的那份，改完把它也更新。

| 想加什么 | 改哪里 |
| :--- | :--- |
| 🛠️ **助手的新工具** | 做法写在 `automation/agent/tools/`，用 `@tool` 登记；参数写在 `engine/planner/tools/__init__.py`；硬规矩写在同一文件夹对应的那组；再到 `traits.py` 加一行 |
| 📱 **教它用一个软件** | 在 `adapters/skills/` 建个文件夹，写一份 `SKILL.md`，用 `extends` 接到上一层。不用写代码 |
| 🔘 **界面上的新操作** | 在 `studio/commands/` 用 `@command` 登记，按钮写上 `data-command`。助手也就会用了 |
| 🧠 **新的模型服务** | 在 `infra/llm/providers.py` 加一行 |
| 📣 **新的推送渠道** | 在 `infra/notify/` 写收发，在 `platforms.py` 登记 |
| 🚀 **新的发布平台** | 在 `engine/voice/platforms.py` 写清字数、标题、话题的规矩 |
| 🔌 **换掉一种实现** | 照 `engine/ports/` 里的接口再写一个，到 `bootstrap.py` 或 `studio/wiring/` 接上 |

## 📏 写代码的规矩

**这些有测试守着，违反了过不了：**

- 🧱 `engine` 只能引用 `engine`，别的层也不能倒着引用（`test_layers.py`）。
- 📄 一个文件最多 1000 行，尽量 500 行以内（`test_file_size.py`）。
- 🔘 每个能点的控件都要登记成命令，或写明为什么不用（`test_command_contract.py`）。

**这些靠自觉：**

- 🛡️ 不付钱、不发错人这类底线，写进代码，不能只写在提示词里。
- 🌍 修通用的问题，不给某个软件、某句话开后门。
- ↩️ 能撤销的直接做，给个「撤销」；不能撤销的才点两下确认。
- 💬 界面只写中文大白话，不露编号、路径、工具名。出了问题，要告诉用户怎么办。

## 🧪 测试和打包

**提交之前，三样都要通过：**

```bash
uv run pytest                    # 测试
uv run ruff check src tests      # 代码风格
uv run mypy                      # 类型
```

测试全用假的屏幕和模型，不会动你的鼠标，也不会读你的 `config.toml`。

| 打什么包 | 怎么打 |
| :--- | :--- |
| 🍎 **Mac 安装包** | `uv run python packaging/macos/build.py` |
| 🤖 **安卓 App** | 在 `android/` 里跑 `gradle assembleDebug`，要 JDK 17 和 Android SDK 35 |

## 📖 每个功能的细节

<table>
<tr><th width="26%">想了解</th><th>看这里</th></tr>
<tr><td>💬 <b>助手</b></td><td><a href="agent-architecture.md">整体结构</a> · <a href="reference/assistant-rules.md">行为规矩</a> · <a href="reference/planner.md">怎么规划</a> · <a href="reference/chat-voice.md">怎么说话</a> · <a href="reference/persona-memory.md">人格和记忆</a> · <a href="reference/workers.md">几个帮手</a></td></tr>
<tr><td>🖥️ <b>动手</b></td><td><a href="reference/screen-control.md">操作电脑</a> · <a href="reference/devices.md">操作手机</a> · <a href="reference/reading.md">读长内容</a> · <a href="reference/workflows.md">工作流</a> · <a href="reference/games.md">玩游戏</a></td></tr>
<tr><td>🎬 <b>视频</b></td><td><a href="reference/video.md">下载、分析、剪辑</a> · <a href="reference/recording-streaming.md">录像和直播</a></td></tr>
<tr><td>📨 <b>替你说话</b></td><td><a href="reference/review-share.md">审核和发布</a> · <a href="reference/wingman.md">代聊</a> · <a href="reference/monitor.md">盯消息</a> · <a href="reference/notify.md">推送</a></td></tr>
<tr><td>🔌 <b>接外面的</b></td><td><a href="reference/llm.md">模型</a> · <a href="reference/agents.md">写代码的智能体</a> · <a href="reference/network.md">上网和抓包</a> · <a href="reference/phone-app.md">安卓 App</a></td></tr>
<tr><td>🧩 <b>界面</b></td><td><a href="reference/studio-ui.md">各个页面</a> · <a href="commands.md">命令系统</a> · <a href="desktop.md">桌面应用</a></td></tr>
</table>

## 🤝 一起来做

欢迎提 Issue 和 PR。

## ⚠️ 用之前请看

- 请遵守当地法律和各平台的规则。
- 自动操作可能让账号被限流或封禁，风险由使用者自己承担。
- 用云端模型时，做事需要的内容会发给模型服务商；介意就用本地模型。

## 📄 开源协议

本项目基于 [MIT 许可证](../LICENSE) 开源。

Copyright © 2026 Joshua1688
