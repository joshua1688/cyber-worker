# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

It holds only what every session needs: rules, commands, architecture, and where to read more. Details of each feature live in `docs/reference/`. **Before changing a feature, read its file there** (or grep the folder for the class, constant or tool name); after changing it, update that file, not this one. Keep this file under 20 KB (`tests/test_docs.py`).

## Project

「赛博打工人」 (UI name; `cyber-worker` is only the repo, package and CLI name): a desktop assistant that operates the computer and plugged-in phones for the user, on macOS and Windows, with the user's local model. `README.md` (Chinese, what GitHub shows first) introduces the product to new users: keep it under 150 lines, core points only, never per-feature details. `docs/product.md` (Chinese) is the developer document: architecture diagrams, tech stack, what each page does, code structure, how to add things; no promotion, and only what the code really does today. **How each feature must behave is written in `docs/reference/`, the source of truth**; the assistant's own rules are in `assistant-rules.md`. `README.en.md` is its English translation, synced only once the whole project is finished. When a behaviour changes, update the matching `docs/reference/` file; update `docs/product.md` when a page's features, the tech stack, a key file or a folder changes; touch the README only when a core capability or a setup step changes. Its video and pictures come from `docs/promo/index.html` (`uv run --with playwright --with pillow python docs/promo/render.py`).

## Commands

```bash
uv sync                                   # install dependencies (Python 3.11, pinned in .python-version)
uv run cyber-worker studio                # web editor + audit page on :9999 (macOS / Windows); prints one line `🤖 赛博打工人 Studio ➜ Local: ⧉ http://localhost:9999` (`cli.banner`, OSC 8 link) and opens the browser once the port answers (`[studio] open_browser`, skipped with env CW_NO_BROWSER=1, which the restart script sets)
uv run cyber-worker record OUT.yaml --app WeChat --size 1200x900
uv run cyber-worker anchor WORKFLOW.yaml PAGE --region x,y,w,h
uv run cyber-worker run WORKFLOW.yaml [--dry-run] [--var name=value]
uv run cyber-worker ocr IMAGE [--find 文字] [--contains]   # what OCR reads in a screenshot
uv run cyber-worker llm ["问题"] [--model NAME]           # try the LLM in [llm]: list models, ask once
uv run cyber-worker plan-eval [--split tune|holdout|all]  # score the planner prompt against the real model; only tune it on tune cases
uv run cyber-worker skills [--detail]     # print the skill hierarchy (general → category → sub-category → app) from `extends`; flags broken links and cycles
uv run cyber-worker reply-eval [--split tune|holdout|all] # same for the reply prompt (worth replying? draft in the user's style); sends nothing
packaging/slim/build-macos.sh            # slim OpenCV (core/imgproc/imgcodecs/video/highgui, no FFmpeg) + PyAV on a minimal FFmpeg (native codecs, dav1d, VideoToolbox; no x264/x265) → packaging/slim/dist/*.whl, for app packaging
uv run pytest                             # run tests
uv run pytest tests/automation/test_runner.py::test_name   # single test
uv run ruff check src tests                # lint (rules in pyproject.toml; run it with the tests after every change)
uv run mypy                               # type check (config in pyproject.toml; modules still listed under [[tool.mypy.overrides]] ignore_errors are exempt for now: the list only shrinks, tests/test_types.py)
```

## Architecture

Code lives under `src/cyber_worker/`. **Dependency direction:** `engine` depends only on `engine/ports/`; `adapters` and `infra` implement those ports; `automation` is platform-agnostic; `bootstrap.py` is the single wiring point, called by both `cli.py` and studio. Don't construct dependencies anywhere else. Child-process entry points (`python -m …`: `automation/media/video_brief.py`, `automation/media/auto_edit/__main__.py`) are their own process's composition root and may use `infra`. `tests/test_layers.py` enforces the direction (engine imports only engine; workflow not studio / adapters / infra / game; infra and adapters not studio); pass outer pieces in as arguments (e.g. `video_find.find(compose=grid_image.compose)`) instead of importing them. A leading underscore means module-private (PEP 8): a name another module imports is public and has no underscore (also checked in `tests/test_layers.py`).

- **engine/** decides *what* (planner, chat, voice, review, monitor, memory; ports in `engine/ports/`). **automation/** decides *how*: `executor.py` is the only path to the real mouse and keyboard; `automation/agent/` is the assistant's loop, tools and guards. **adapters/** decides *where*: a platform is a declarative pack, not code. **infra/** implements the ports. **studio/** is FastAPI + WebSocket with vanilla HTML / JS / CSS: web only, no frontend framework, no desktop UI framework.
- Reply / post workflow: a monitor hands new content to `engine/workflow/reply.py` (`ReplyDrafter`: worth replying? draft with minimum context) → `engine/review.py` queue → the user approves, edits or rejects (this can take hours) → `Review` hands it to the assistant, which checks the target and sends → the result is recorded. Posts and moments written for the user (`engine/voice/compose.py`) use the same queue. Statuses: `pending → approved → sending → sent / failed`, plus `rejected` and `held` (代聊 waiting to speak first). **Studio never sends anything itself.** An edit's diff feeds later drafts; a rejection is routed by its reason (「不该回」 → whether to reply, 「不像我」 → phrasing).

## Rules for code

- Files: one responsibility each, about 500 lines, hard limit 1000 (`tests/test_file_size.py`). New assistant tools never go into `live.py`.
- A new assistant tool = a handler in `automation/agent/tools/` registered with `@tool`, its schema in `engine/planner/tools/__init__`, its hard rules (`@form` / `@rule`) in the matching `engine/planner/tools/<group>.py`, and one line in `traits.py`.
- Rules that must hold whatever the model does (no paying, no sending when the target isn't on screen) go into code, never only into a prompt. Prompts carry no example sentences: the local model copies them. Fix the general problem, never one app or one sentence.
- Every app operation is one command in `studio/commands/`; each clickable control has `data-command` or `data-ui` with a reason (`tests/studio/test_command_contract.py`). Anything a button can do, the assistant can do too, and what a command needs to be told is listed by a `@state`.
- UI is Chinese only: no i18n. Every user-visible string says 工作流 / 应用, never macro / script / platform, and never shows internal ids, paths, tool names or model jargon. Every problem says what to do about it.
- `css/` uses design tokens only (dark and light). Inline edits save on Enter or click-away, Esc cancels. Things that can be undone are done at once with 撤销; only what can't be undone uses the two-click `confirmClick()`; never `confirm()`.
- Debounce, throttle and repeat clicks come only from `static/rate-limit.js` (`debounce`, `throttle`, `singleFlight`); a `data-command` button already ignores repeat clicks while its command is running, so never write per-button guards. Anything that can also be triggered outside the page is made idempotent in the backend too.
- Every number box is wrapped by `stepper.js`; there is one video control bar (`video-controls.js`) and one share dialog: reuse them.
- Comments say what and why only; names use industry terms.

## Rules for tests

- After every change: `pytest`, `ruff check`, `mypy`. Tests use `tests/fakes.py`, `tests/helpers.py`, `tests/live_fakes.py`; they are top-level modules, so no `__init__.py` under `tests/`. Tests never touch the repo's `config.toml` or the real screen.
- `TestClient(..., base_url="http://127.0.0.1:9999")`: the local-only guard (`studio/guard.LocalOnly`) rejects other hosts and origins.
- For manual UI checks, run a throwaway script that builds an `App` with `FakeIO` and calls `studio.server.create_app` on another port (keep it out of the repo).
- Python is pinned to 3.11 and OpenCV below 4.14 for reasons in `docs/reference/platform-io.md`: don't raise them.

## Constraints

- **Pending queue by default**: comments and posts are never sent without confirmation unless the user enables `*_auto_send` in `config.toml`.
- **Who confirms a send**: a direct instruction to the assistant with the words spelled out is the confirmation, so it sends directly. Words the model writes itself (「帮我回一下张三」) and anything automation sends on its own go to review. There is no separate send confirmation card. Before any send, check the target really is the one named; on a mismatch stop and say so, never guess. Posts and moments are the exception (2026-12-23): when the user tells the assistant in the chat to post something to a named platform (「把这个视频发到抖音」), that order is the confirmation, even though the model writes the words; comments, replies and scheduled jobs still ask or go to review.
- **Out of scope** (stated in the README): bulk registration, engagement farming, spam, opinion manipulation.
- **Secrets and data**: `.env` holds only the LLM API key, and no platform credentials or cookies are stored. `user_data/`, `.env`, `config.toml` and `persona.md` are gitignored; commit only the `*.example.*` templates.
- **Privacy**: send the LLM only the minimum context, and never extract content from people on the `never_comment` list. Reference screenshots and test fixtures must come from test accounts or be redacted (no real friends' avatars, names or content), and are stored via Git LFS.
- **Detection tests** (`tests/fixtures/anomaly/`, `detect/`) use real screenshots grouped TP/FP/TN/FN. False positives (an action that failed but was judged a success) are the most dangerous case, so don't regress them.

## Where to read more

Longer design documents: `docs/agent-architecture.md`, `commands.md`, `desktop.md`, `studio.md`, `workflow.md`, `network-capture.md`, `feed-reading.md`, `live-stream.md`, `notifications.md`, `game-agent.md`, `game-perception.md`.

| File | What it covers | Main code |
|---|---|---|
| `docs/reference/assistant-rules.md` | 助手的行为规矩：确认、核对、什么时候问、会哪些本事 | automation/agent/, engine/planner/, prompts/ |
| `docs/reference/assistant-window.md` | 助手小窗、直播窗、全屏、目标卡片、迎宾和动作、选项、多标签页同步 | static/assistant/, automation/live.py |
| `docs/reference/workers.md` | 几个帮手同时干活：总管派活、排队、切换、存聊天记录 | automation/workers.py, engine/coordinator.py |
| `docs/reference/planner.md` | 规划器：提示词分层、技能、工具规则、拒答、教训、续问建议、计时、交差检查 | engine/planner/, automation/agent/loop.py, guards/, prompts/ |
| `docs/reference/chat-voice.md` | 闲聊短路、像真人说话、人设口吻、梗、表情包、回答核对 | engine/chat.py, engine/voice/, stickers |
| `docs/reference/persona-memory.md` | 人格页、修为、记忆和「画面上的东西」、偏好、每日口味 | static/persona/, engine/memory.py, things.py, growth.py |
| `docs/reference/screen-control.md` | 操作电脑：读界面、点击、打字、滚动、找相似的、借窗口、选文件、听声音 | automation/io/mac/, automation/act/, tools/screen |
| `docs/reference/reading.md` | 读长内容、读聊天、信息流、标注 | automation/feed/, vision/longshot, read_all |
| `docs/reference/devices.md` | 手机 / 平板投屏、触摸、控件树、转屏 | automation/io/android/ |
| `docs/reference/phone-app.md` | 手机连电脑、安卓 App | android/, static/assistant/phone/, studio/phone_access.py |
| `docs/reference/video.md` | 视频：下载、分析、找片段、自动剪辑、叠字幕、视频页 | automation/media/, auto_edit/, static/videos*.js |
| `docs/reference/recording-streaming.md` | 录像、运行轨迹、直播画面、开播、完成音 | automation/broadcast/, automation/run_trace.py |
| `docs/reference/games.md` | 玩游戏的程序、规则书、打牌 | game/, engine/cards/, engine/rulebook.py |
| `docs/reference/notify.md` | 推送和聊天软件机器人 | engine/notify.py, infra/notify/ |
| `docs/reference/review-share.md` | 审核、评论 / 发帖 / 朋友圈、分享发布、整段输入 | engine/review.py, engine/publish_road.py, static/review.js, share.js |
| `docs/reference/wingman.md` | 代聊、语音消息、陪聊 | engine/wingman*.py, chat_along |
| `docs/reference/app-control.md` | 助手控制本软件：命令系统、定时、设置、MCP、更新、桌面外壳 | studio/commands/, studio/actions.py, infra/mcp/, engine/daily.py, studio/cover/desktop* |
| `docs/reference/agents.md` | 把写代码的活派给 Claude Code、Codex（ACP）：请示、任务卡、退回改动、装和登录 | infra/agents/, tools/run_agent.py, engine/agent_policy.py |
| `docs/reference/network.md` | 抓包、查网页、网站登录、本地文件 | automation/netcap/, infra/web/, login |
| `docs/reference/show.md` | 展示卡片和回答排版 | planner/blocks.py, static/assistant/{blocks,markdown}.js |
| `docs/reference/workflows.md` | 工作流和步骤：录制、回放、按图按字找、多窗口、手势、应用包、控制步骤 | automation/{schema,runner,executor,recorder}.py, adapters/ |
| `docs/reference/monitor.md` | 监控：框一块区域自动读、认聊天和头像 | engine/monitor.py, vision/read.py, avatars.py |
| `docs/reference/studio-ui.md` | 工作室页面：编辑器、应用页、设置、审计页、界面写法 | studio/, static/editor/, static/css/, audit |
| `docs/reference/platform-io.md` | Mac 和 Windows 差异、截图、快捷键、输入法、回放时的光标和声音 | automation/io/{macos,windows,effects,sounds,hotkeys}.py, automation/glide.py |
| `docs/reference/llm.md` | 模型接口、订阅、排队、上下文 | infra/llm/ |
