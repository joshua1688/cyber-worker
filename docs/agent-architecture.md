# 助手智能体的代码结构（拆分设计，2026-11-26 草案）

> 状态：**2026-11-26 第一轮做完**：后端（automation/agent、engine/planner、automation/io/mac、studio/wiring）、前端（css、editor、persona、assistant 改成 ES 模块）、测试、游戏包都拆到 1000 行以内，守门名单清空。
> 2026-11-27 第二步：控制类工具（交差、放弃、提问、送审、工作流、打开、看卡片）进了注册表（`automation/agent/context.TaskState` / `Turn`）；交差前核对是 `guards/finish.before_finish`；其余守卫收成 `guards/chain.Guards`（after_look / before_act / advice 三个钩子）；`planner/checks.py` 的 check 按工具组拆进 `engine/planner/tools/<组>.py`（参数写法登记进 `FORM`，各组规矩登记进 `RULES`）。工具改用 ToolContext、不碰 LiveRunner 内部：不专门做（工具组仍是 LiveRunner 的 mixin），以后改到哪个工具顺手改哪个。
> 不改的：`engine` / `automation` / `adapters` / `infra` / `studio` 五层和依赖方向，`bootstrap.py` 是唯一接线点。

## 为什么要拆

项目分层本来就定好了，问题出在助手这一块没按它走，全写进了 `automation/live.py`（7115 行）：

- 一个类 `LiveRunner` 占了约 4800 行，管的事有：每一步的主循环、几十个工具的做法、后台任务、
  各种防跑偏检查、录工作流、给页面推状态。
- **同一个工具散在三个地方**：参数说明和检查在 `engine/planner.py`，做法在 `live.py`，用法在 `prompts/planner.md`。
  加一个工具要改三处，主循环里再加一个分支：文件只会越来越长。
- 后台任务（视频下载 / 分析 / 剪辑、游戏、抓网页）各写一遍排队、进度、通知、停止。
- 守卫（卡住、打转、旧说明、交差前核对……）散在主循环里，一个一个 `if`，互相看不清先后。

同样的问题小一些的：`automation/io/mac_live.py` 3246 行、`engine/planner.py` 1533 行、`studio/server.py` 1073 行，
前端 `style.css` 3778、`assistant.js` 3293、`editor.js` 2985、`persona.js` 1616。

## 标准

- 一个文件只管一类事；**尽量 500 行以内，1000 行硬上限**（Pylint `max-module-lines` 默认 1000）。
- 守门测试 `tests/test_file_size.py`：源文件超过 1000 行就不通过。现在超的列进临时名单，拆完一个删一个，以后不会再长回去。
- 新功能写进新模块，不往调度里堆。

## 目标结构

```
src/cyber_worker/
├── engine/planner/              # 决定做什么（原 engine/planner.py）：纯逻辑，不碰屏幕
│   ├── __init__.py              #   对外不变：plan / check / Situation / Decision …
│   ├── situation.py             #   Situation、Decision、Rejected
│   ├── prompt.py                #   提示词按层拼装、describe（这一步的消息）
│   ├── checks.py                #   通用硬规则：发送前核对、不重复、付款、选项……
│   └── tools/                   #   每组工具一个文件：参数说明（JSON Schema）+ 这组的检查
│       ├── screen.py            #     click / type / press_key / scroll / drag / hover / stroke / steps
│       ├── look.py              #     zoom / click_look / drag_look
│       ├── read.py              #     read / find / read_all / extract / wait_for
│       ├── media.py             #     video_download / video_brief / video_find / video_edit
│       ├── web.py               #     web_search / web_fetch / web_list / download_file
│       ├── app.py               #     app_query / app_do
│       └── workflows.py             #     reuse_workflow / create_workflow / save_workflow / open
│
└── automation/agent/                  # 怎么做（原 automation/live.py）
    ├── __init__.py              #   对外不变：LiveRunner、Run、Step、LiveError …（旧 import 路径保留转发）
    ├── runner.py                #   LiveRunner：收话、开帮手、总管路由、停止；不写任何工具的做法
    ├── loop.py                  #   每一步的主循环：问模型 → 守卫 → 交给注册表 → 收结果 → 守卫
    ├── context.py               #   ToolContext：这一步要用的东西打包成一个对象
    ├── registry.py              #   工具注册表：名字 → 执行函数
    ├── state.py                 #   Run / Step / Job 数据、snapshot、通知页面（version、锁）
    ├── jobs.py                  #   后台任务管理：排队、进度、完成通知、停止、子进程
    ├── recording.py             #   边做边录成工作流（_Recording、fixed、unreplayable）
    ├── guards/                  #   守卫：动手前后、交差前依次过一遍
    │   ├── progress.py          #     卡住（_Stuck）、第几次尝试（_Attempts）、打转（CycleGuard 接线）
    │   ├── screen.py            #     旧说明（_StaleNotes）、画面重复（_Revisits）、题目变了（_Reread）
    │   └── finish.py            #     交差前：画面上还写着没做完、什么都没给、数字没读过、动手全没成
    └── tools/                   #   每组工具的做法，和 engine/planner/tools/ 同名对应
        ├── screen.py            #     点、打字、按键、滚动、拖、悬停、连着做
        ├── stroke.py            #     描线（几何在 automation/stroke.py）
        ├── look.py              #     放大看、按看到的点 / 拖（用 automation/verify、vision）
        ├── read.py              #     读全部、按范围读、截长图、按意思摘
        ├── media.py             #     视频下载 / 分析 / 找片段 / 剪辑（任务交给 jobs）
        ├── game.py              #     玩游戏（任务交给 jobs）
        ├── web.py               #     搜索、抓网页、网页清单、下载文件
        ├── app.py               #     改软件自己的设置（studio/actions 注册表）
        ├── workflows.py             #     复用 / 新建 / 保存工作流、后台回放
        └── show.py              #     show 卡片、视频卡片、标注
```

`automation/io/mac_live.py` 照同样的办法拆成 `automation/io/mac/`：读控件树、发鼠标键盘、滚动、开关程序和窗口、浏览器。

## 几个公共部件

### 1. 工具注册表（tool registry）

业界 tool calling 的通用写法（OpenAI / MCP 的 function tools、项目里的 `studio/actions.Registry`）：
每个工具 = **名字 + 参数说明 + 检查 + 执行**，主循环只按名字分派。

- 名字、参数说明、检查是纯逻辑，放 `engine/planner/tools/`（`engine` 不依赖 `automation`，这条不破）。
- 执行放 `automation/agent/tools/`，文件名和 engine 那边一一对应，找一个工具只看这两个同名文件。
- `registry.py`：`@tool("stroke")` 登记执行函数；启动时核对两边的名字一一对得上，对不上测试就不通过。

```python
@tool("stroke", screen=True)            # screen=True：在画面上动手（算进尝试次数、守卫）
def stroke(ctx: ToolContext, args: dict) -> str:
    ...
    return "画圆（画上了，路线上 92% 有笔迹）"
```

### 2. 执行上下文（ToolContext）

现在每个工具要传 `run, d, driver, screen, variables, done, planned, rec` 七八个参数。打包成一个对象：

| 字段 | 是什么 |
|---|---|
| `run` | 这件事（Run） |
| `driver` / `screen` | 操作的程序、虚拟屏范围 |
| `seen` | 这一步看到的控件（编号 → 字） |
| `variables` / `rec` | 工作流变量、正在录的工作流（没在新建就是 None） |
| `steps` | `begin(name, think)` / `mark(rect)` / `progress(...)`：开始一步、标位置、报进度（state.py 提供） |
| `jobs` | 后台任务管理 |
| `services` | 看图、核对、认字、模型（server 接线时给） |

工具只用这个对象，不直接摸 `LiveRunner` 的内部字段。

### 3. 守卫（guardrails / middleware）

和 Web 框架的中间件一样，三个钩子，按登记顺序过：

- `before(ctx, decision)`：动手前，可以拦下（返回给模型的一句话）。例：题目变了还原样做、目标控件变了。
- `after(ctx, decision, result)`：做完后，可以补一句提醒。例：卡住、打转、和预想不一样、旧说明。
- `before_finish(ctx, answer)`：交差前，可以退回一次。例：画面上还写着没做完、说「在下面」却什么都没给、数字没读过、动手全没成。

每个守卫一个小类、各自单测；主循环里不再有这些 `if`。

### 4. 后台任务管理（jobs）

现在视频下载、分析、剪辑、游戏、抓网页各写一遍。统一成：

- `Job`：编号、进度（`progress()`）、结果、停止；
- `JobManager.start(kind, command | fn)`：子进程或线程，进度行 `@cw` JSON 统一解析；
- 完成通知进 inbox，主循环照旧在下一次问模型时带上；
- 同类排队（视频）是 `JobManager` 的一个选项，不是单独写。

### 5. 状态和通知（state）

`Run` / `Step` 的数据、`snapshot()`、`version` 和锁放 `state.py`。工具只说「开始一步 / 做完 / 失败 / 进度」，
页面怎么收到（轮询、WebSocket）和工具无关。

## 搬的顺序

每一步：**只搬位置，不改行为**；旧的 import 路径保留转发；全部测试通过；单独提交（`refactor(...)`）。

1. 加守门测试（超 1000 行的进临时名单）。
2. `state.py`：Run / Step / Job 数据搬出去。
3. `context.py` + `registry.py`：先搭好，主循环里加「注册表里有就交给它，没有走老分支」。
4. 一组一组搬工具（新老并存，搬完一组删一组老分支）：描线 → 屏幕动作 → 看图 → 读 → 网页 → 媒体 → 游戏 → 改设置 → 工作流。
5. `jobs.py`：媒体、游戏、抓网页改用它。
6. `guards/`：守卫一个个搬出去。
7. `recording.py`、`runner.py`、`loop.py` 收尾，`live.py` 只剩转发，最后删掉。
8. `engine/planner.py` → `engine/planner/`（工具说明和检查按同样的分组）。
9. `automation/io/mac_live.py` → `automation/io/mac/`。
10. `studio/server.py` 接线按功能拆。
11. 前端：`assistant.js`、`editor.js`、`persona.js`、`style.css` 按功能拆（没有自动测试：每步用无头浏览器对着真页面核对）。
12. 测试文件跟着拆（`tests/automation/test_live.py` 4700 多行 → 按工具组）。
13. 游戏包（`game/agent.py` 等）放最后。

## 以后写新功能

- 新工具：`engine/planner/tools/<组>.py` 加说明和检查，`automation/agent/tools/<组>.py` 加执行，`prompts/planner.md` 加一句用法。三处都是同一组的文件，不碰主循环。
- 新的防跑偏规则：写成一个守卫。
- 新的后台任务：交给 `JobManager`。
