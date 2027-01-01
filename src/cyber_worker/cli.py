"""命令行入口。

    cyber-worker studio                      # 可视化编辑器（推荐）
    cyber-worker record OUT.yaml --app WeChat --size 1200x900
    cyber-worker anchor WORKFLOW.yaml PAGE --region x,y,w,h
    cyber-worker run WORKFLOW.yaml [--dry-run] [--var name=value ...]
    cyber-worker ocr IMAGE [--find 文字] [--contains]
    cyber-worker do 应用 [操作 --var 变量=值 ...] [--dry-run]   # 不写操作：列出它能做什么
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
import threading
import time
from datetime import date
from pathlib import Path


def _size(s: str) -> tuple[int, int]:
    w, h = s.lower().split("x")
    return int(w), int(h)


def _region(s: str) -> tuple[float, float, float, float]:
    x, y, w, h = (float(v) for v in s.split(","))
    return x, y, w, h


FILTERS_CHECK = 6 * 3600  # 秒：多久看一次拦广告的规则过没过期


def _keep_filters(netcap) -> None:
    """拦广告的过滤规则：已有的马上用上，缺的、过期的下好再换上；工作室开着就隔一阵看一次。"""
    from cyber_worker.automation.netcap.block import BlockInterceptor
    from cyber_worker.infra import filter_lists
    blocker = next((i for i in netcap.interceptors if isinstance(i, BlockInterceptor)), None)
    if blocker is None:
        return
    folder = netcap.folder / "filters"
    blocker.use(filter_lists.load(folder))
    while True:
        with contextlib.suppress(Exception):  # 下不到就接着用旧的 / 自带清单
            if filter_lists.refresh(folder):
                blocker.use(filter_lists.load(folder))
        time.sleep(FILTERS_CHECK)


def _install_cover(user_data: Path) -> None:
    from cyber_worker.studio.cover import BROWSER, app_path, install_all, ready, update_desktop

    install_all(user_data)  # 全屏窗口、直播场景窗口、后台网页、助手的浏览器
    if sys.platform == "darwin" and ready(user_data, BROWSER):  # 打开网页用助手自己的浏览器；没编好就还用 Safari
        from cyber_worker.automation.io import mac_live
        mac_live.use_browser(app_path(user_data, BROWSER))
    update_desktop(user_data)


def cmd_studio(args) -> int:
    import uvicorn

    from cyber_worker.bootstrap import build
    from cyber_worker.infra.resources import install_bundled
    from cyber_worker.studio.server import create_app

    app = build(args.config)
    install_bundled(app.user_data)  # 安装包里带着的表情包：第一次打开时放好
    api = create_app(app)  # 里面注册全局快捷键（录制开关、急停），被占用时自动换备选
    api.state.studio.base_url = f"http://127.0.0.1:{args.port}"  # 直播场景窗口打开 /scene 用
    api.state.studio.install_defaults()  # 项目自带的工作流（给本项目点个赞）：没有就装上，删了补回来，没改过的换新版
    if app.netcap is not None:
        app.netcap.start()  # 抓包代理先起来（写好 proxy.json），网页窗口打开时才接得上
        threading.Thread(target=_keep_filters, args=(app.netcap,), daemon=True).start()  # 拦广告的规则：先用旧的，过期再下
    threading.Thread(target=_install_cover, args=(app.user_data.resolve(),), daemon=True).start()  # macOS 的全屏窗口
    if app.mcp is not None:
        app.mcp.start()  # 设置 › MCP 里开着的服务器：各自在后台连，不挡启动
    st = api.state.studio
    st.base_url = f"http://127.0.0.1:{args.port}"  # 直播场景页、助手浏览器的「交还给助手」都按它访问工作室
    st.live.handback_url = f"{st.base_url}/api/assistant/handback"
    from cyber_worker.studio.routes import settings as settings_route
    from cyber_worker.studio.wiring.update_watch import UpdateWatch
    UpdateWatch(st, settings_route.version_now, settings_route.publish, app.update_store).start()  # 自动检查更新
    hk = app.hotkeys
    print(banner(f"http://localhost:{args.port}", sys.stdout.isatty()))  # 显示给人看的地址；程序内部仍用 base_url
    for note in hk.notes.values():
        print(f"注意：{note}")
    if app.config.studio.open_browser and not os.environ.get("CW_NO_BROWSER"):
        threading.Thread(target=_open_when_up, args=(f"http://localhost:{args.port}", args.port), daemon=True).start()
    _dump_on_signal()
    # 优雅关闭最多等 GRACEFUL 秒：页面上的长连接（WebSocket、直播画面）不会自己断，不设时限就一直等着，端口关了进程却不退
    uvicorn.run(api, host="127.0.0.1", port=args.port, log_level="warning", timeout_graceful_shutdown=GRACEFUL)
    _exit_watchdog(app.user_data)
    return 0


def cmd_desktop(args) -> int:
    """装好（源码变了就重编）并打开桌面应用。"""
    import subprocess

    from cyber_worker.config import Config
    from cyber_worker.studio.cover import DESKTOP, app_path, install
    if sys.platform != "darwin":
        print("桌面应用现在只有 macOS 版，先用：uv run cyber-worker studio", file=sys.stderr)
        return 1
    user_data = Config.load(args.config).paths.user_data.resolve()
    if not install(user_data, DESKTOP):
        print("没编出来：先装好命令行开发工具（xcode-select --install）再试", file=sys.stderr)
        return 1
    app = app_path(user_data, DESKTOP)
    print(f"装在 {app}")
    if not args.no_open:
        subprocess.run(["open", str(app)], check=False)
    return 0


def _open_when_up(url: str, port: int, wait: float = 20.0) -> None:
    """服务真的能连上了再打开浏览器（太早打开会看到「无法连接」）；等不到就不打开。"""
    import socket
    import webbrowser
    end = time.monotonic() + wait
    while time.monotonic() < end:
        with socket.socket() as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                webbrowser.open(url)
                return
        time.sleep(0.2)


def banner(url: str, color: bool) -> str:
    """启动提示，一行：名字 ➜ Local: 地址。真终端里地址是 OSC 8 超链接（终端通行的写法，⌘ / Ctrl 点击打开），
    地址前后留空格；管道、日志文件里只写纯文字。"""
    if not color:
        return f"\n  🤖 赛博打工人 Studio  ➜  Local:  ⧉ {url}\n"
    link = f"\033]8;;{url}\033\\\033[36;4m{url}\033[0m\033]8;;\033\\"
    return (f"\n  🤖 \033[1;32m赛博打工人 Studio\033[0m  \033[32m➜\033[0m  "
            f"\033[1mLocal:\033[0m  \033[2m⧉\033[0m {link}\n")


GRACEFUL = 5      # Ctrl+C 后等连接自己断开最多几秒
EXIT_WAIT = 5.0   # 服务停了以后还没退出（线程卡在模型请求、网络读取上）：等这么久就记下各线程卡在哪，强制退出


def _dump_on_signal() -> None:
    """kill -USR1 <pid>：把所有线程现在卡在哪打到终端。只在已经卡死时用：
    正在运行时抓，撞上线程退出会让进程崩掉（faulthandler 读别的线程不加锁）。平时查慢看 user_data/runs 里每步的用时。"""
    import faulthandler
    import signal
    if hasattr(signal, "SIGUSR1"):
        faulthandler.register(signal.SIGUSR1, all_threads=True)


def _exit_watchdog(user_data: Path) -> None:
    """退出看门狗：服务停了以后 EXIT_WAIT 秒还没退出，把各线程的调用栈写进 user_data/logs/exit-hang.log，然后强制退出。"""
    import faulthandler
    import os
    import time

    def bark() -> None:
        time.sleep(EXIT_WAIT)
        try:
            folder = user_data / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / "exit-hang.log", "a", encoding="utf-8") as f:
                f.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} 退出卡住，各线程：\n")
                f.flush()
                faulthandler.dump_traceback(file=f, all_threads=True)
            print(f"退出卡住了 {EXIT_WAIT:.0f} 秒，已强制退出（卡在哪记在 {folder / 'exit-hang.log'}）", file=sys.stderr)
        finally:
            os._exit(0)
    threading.Thread(target=bark, daemon=True, name="exit-watchdog").start()


def cmd_record(args) -> int:
    from cyber_worker.automation.recorder import RecordingBuilder
    from cyber_worker.automation.schema import Window
    from cyber_worker.automation.screenshot.storage import write_image
    from cyber_worker.bootstrap import build

    app = build(args.config)
    w, h = args.size
    window = Window(app=args.app, title=args.title, width=w, height=h)
    geo = app.io.calibrate(window)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    write_image(out.with_suffix(".png"), app.io.capture(geo))

    print(f"开始录制 {args.app}（{w}x{h}，缩放 {geo.scale:g}）。在终端按 Ctrl+C 结束。")
    builder = RecordingBuilder(geo)
    stop = threading.Event()
    t = threading.Thread(target=app.listen, args=(builder, stop), daemon=True)
    t.start()
    try:
        while t.is_alive():
            t.join(0.2)
    except KeyboardInterrupt:
        stop.set()
        t.join()

    workflow = builder.build(out.stem, window)
    workflow.reference = out.with_suffix(".png").name
    workflow.dump(out)
    typed = [s.id for s in workflow.steps if s.action == "type"]
    print(f"已保存 {len(workflow.steps)} 步到 {out}")
    if typed:
        print(f"注意：输入步骤 {', '.join(typed)} 需要补上 expected_page，否则执行时会被拒绝。")
    return 0


def cmd_anchor(args) -> int:
    from cyber_worker.automation.anchors import add_anchor
    from cyber_worker.automation.schema import Workflow
    from cyber_worker.bootstrap import build

    workflow = Workflow.load(args.workflow)
    app = build(args.config)
    geo = app.io.calibrate(workflow.window, avoid=workflow.other_titles(None))
    anchor = add_anchor(Path(args.workflow), args.page, args.region, app.io.capture(geo), geo.scale)
    print(f"已为页面 {args.page} 添加锚点 {anchor.image}")
    return 0


def cmd_run(args) -> int:
    from cyber_worker.automation.runner import Cancelled, RunStatus
    from cyber_worker.automation.schema import Workflow
    from cyber_worker.automation.vision.fingerprint import PageBook
    from cyber_worker.bootstrap import build

    workflow = Workflow.load(args.workflow)
    pages = PageBook.load(workflow.pages_path) if workflow.pages_path else None
    variables = dict(v.split("=", 1) for v in args.var)
    path = Path(args.workflow).resolve()
    platform = path.parent.parent.name if path.parent.name == "workflows" else None  # 工作流库里的工作流：<应用>/workflows/

    app = build(args.config)
    dry_run = args.dry_run or app.config.executor.dry_run
    app.prune_audit(date.today())
    app.hotkeys.apply({"panic": app.config.executor.panic_hotkey},
                      {"panic": lambda: print(f"\n急停：取消了 {app.executor.panic()} 个排队任务")})
    hotkey = app.hotkeys.effective("panic")
    for note in app.hotkeys.notes.values():
        print(f"注意：{note}")

    print(f"执行 {workflow.name}{'（空跑）' if dry_run else ''}，急停：{hotkey}")
    fut = app.executor.submit(
        lambda gate: app.runner.run(workflow, pages=pages, variables=variables,
                                    dry_run=dry_run, gate=gate, platform=platform)
    )
    try:
        result = fut.result()
    except Cancelled:
        print("已急停")
        return 130
    print(f"[{result.status.value}] 完成 {result.steps_done}/{len(workflow.steps)} 步，run_id={result.run_id}"
          + (f"：{result.reason}" if result.reason else ""))
    return 0 if result.status in (RunStatus.OK, RunStatus.DRY_RUN_STOPPED) else 1


def cmd_ocr(args) -> int:
    from cyber_worker.automation.locator.text import normalize
    from cyber_worker.automation.screenshot.storage import read_image
    from cyber_worker.automation.vision.ocr import Ocr, OcrUnavailable

    try:
        img = read_image(Path(args.image))
    except (OSError, ValueError):
        print(f"读不出图片：{args.image}（要 PNG / JPG / WebP）")
        return 1
    ocr = Ocr()
    try:
        ocr.load()
    except OcrUnavailable as e:
        print(e)
        return 1
    boxes = ocr.read(img)
    want = normalize(args.find) if args.find else None
    hits = 0
    for b in boxes:
        text = normalize(b.text)
        hit = want is not None and (want in text if args.contains else want == text)
        hits += hit
        print(f"{'→ ' if hit else '  '}{b.text}    （{b.x:g}, {b.y:g}, {b.w:g}×{b.h:g} 像素，置信度 {b.score:.2f}）")
    if want is not None:
        print(f"「{args.find}」：{'找到 ' + str(hits) + ' 处' if hits else '没找到'}")
    return 0 if want is None or hits else 1


def cmd_voice_eval(args) -> int:
    from cyber_worker.config import Config
    from cyber_worker.engine.ports.llm import LLMUnavailable
    from cyber_worker.engine.voice.voice_eval import evaluate, load
    from cyber_worker.infra.llm.build import from_config

    llm = from_config(Config.load(args.config).llm, Path(args.config).parent / ".env")
    if args.model:
        llm.model = args.model
    if args.posts:
        return _post_eval(llm)
    try:
        rows = evaluate(llm, load())
    except LLMUnavailable as e:
        print(f"连不上模型：{e}\n打开模型服务，或到 ⚙ 设置 › 模型服务 里选好，再运行一次", file=sys.stderr)
        return 2
    from collections import Counter

    from cyber_worker.engine.voice.voice_eval import agrees
    for r in rows:
        print(f"· {r.said}  〔{r.act or '没写接法'}〕\n  改前 {list(r.tells_before) or '无'}：{r.before}")
        if r.after != r.before:
            print(f"  改后 {list(r.tells_after) or '无'}：{r.after}")
    before = sum(bool(r.tells_before) for r in rows)
    after = sum(bool(r.tells_after) for r in rows)
    print(f"\n有 AI 腔的回答：改前 {before} / {len(rows)}，改后 {after} / {len(rows)}")
    print("接法：" + "、".join(f"{a or '没写'} {n}" for a, n in Counter(r.act for r in rows).most_common()))
    direct = sum(r.act == "直接答" for r in rows)
    print(f"一问一答（直接答）：{direct} / {len(rows)}")
    wrong = [r for r in rows if r.about == "wrong"]
    print(f"明显有问题的看法被附和：{sum(agrees(r.before) for r in wrong)} / {len(wrong)}")
    return 0


def _post_eval(llm) -> int:
    from cyber_worker.engine.ports.llm import LLMUnavailable
    from cyber_worker.engine.voice.voice_eval import POST_CASES, evaluate_posts, load
    try:
        rows = evaluate_posts(llm, load(POST_CASES))
    except LLMUnavailable as e:
        print(f"连不上模型：{e}\n打开模型服务，或到 ⚙ 设置 › 模型服务 里选好，再运行一次", file=sys.stderr)
        return 2
    for r in rows:
        c = r.case
        head = f"· {c.get('platform', '')} · {c['occasion']}：{c['gist']}"
        if not r.before:
            print(f"{head}\n  写不出能用的")
            continue
        extra = (f"  标题：{r.title}" if r.title else "") + (f"  话题：{' '.join(r.tags)}" if r.tags else "")
        print(f"{head}{extra}\n  改前 {list(r.tells_before) or '无'}：{r.before}")
        if r.after != r.before:
            print(f"  改后 {list(r.tells_after) or '无'}：{r.after}")
        if r.invented:
            print(f"  编的：{'、'.join(r.invented)}")
    written = [r for r in rows if r.before]
    print(f"\n写出来的：{len(written)} / {len(rows)}")
    print(f"有 AI 腔：改前 {sum(bool(r.tells_before) for r in written)} / {len(written)}，"
          f"改后 {sum(bool(r.tells_after) for r in written)} / {len(written)}")
    print(f"编了数字或书名：{sum(bool(r.invented) for r in written)} / {len(written)}")
    return 0


def cmd_reply_eval(args) -> int:
    from cyber_worker.config import Config
    from cyber_worker.engine.ports.llm import LLMUnavailable
    from cyber_worker.engine.tone.reply_eval import evaluate, load
    from cyber_worker.infra.llm.build import from_config

    llm = from_config(Config.load(args.config).llm, Path(args.config).parent / ".env")
    if args.model:
        llm.model = args.model
    base, cases = load(split=None if args.split == "all" else args.split)

    def show(o) -> None:
        print(f"{'✓' if o.ok else '✕'} {o.case}  {o.got}" + ("" if o.ok else f"\n    {o.why}"), flush=True)

    try:
        results = evaluate(llm, base, cases, on_case=show)
    except LLMUnavailable as e:
        print(f"连不上模型：{e}\n打开模型服务，或到 ⚙ 设置 › 模型服务 里选好，再运行一次", file=sys.stderr)
        return 2
    print(f"\n通过 {sum(r.ok for r in results)} / {len(results)}")
    return 0 if all(r.ok for r in results) else 1


def cmd_plan_eval(args) -> int:
    from cyber_worker.config import Config
    from cyber_worker.engine.planner_eval import evaluate, load_cases
    from cyber_worker.engine.ports.llm import LLMUnavailable
    from cyber_worker.infra.llm.build import from_config

    llm = from_config(Config.load(args.config).llm, Path(args.config).parent / ".env")
    if args.model:
        llm.model = args.model

    def show(o) -> None:
        print(f"{'✓' if o.ok else '✕'} {o.case}" + ("" if o.ok else f"\n    {o.why}\n    实际回答：{o.got}"), flush=True)

    try:
        if not llm.model:  # 没选模型就用服务上的第一个；连不上在这里就知道，不会一题题都判错
            models = llm.models()
            if not models:
                print("模型服务上没有模型，先下载一个，再运行一次", file=sys.stderr)
                return 2
            llm.model = models[0]
        print(f"模型：{llm.model}，地址：{llm.base_url}")
        if args.split == "auto":  # 真实使用时被拦下过的步骤
            auto = Path(Config.load(args.config).paths.user_data) / "eval" / "auto_cases.jsonl"
            cases = load_cases(auto) if auto.exists() else []
        else:
            cases = load_cases(split=None if args.split == "all" else args.split)
        if args.category:  # 只跑这一类软件的题：改了这一类的技能，先跑它
            from cyber_worker.adapters.skill_store import SkillStore
            store = SkillStore()

            def category_of(case: dict) -> str:
                if case.get("category"):
                    return case["category"]
                return " ".join(e.key for e in store.layers(case.get("task", "")).entries if e.group)

            cases = [c for c in cases if args.category in category_of(c).split()]  # 写大类也算上它下面的小类
            print(f"{args.category} 类：{len(cases)} 道")
        if args.only:  # 只跑名字以这个开头的题（刚加的一组题）
            cases = [c for c in cases if c["id"].startswith(args.only)]
            print(f"「{args.only}」开头：{len(cases)} 道")
        from cyber_worker.adapters.skill_store import SkillStore
        from cyber_worker.studio.commands import agent_actions
        results = evaluate(llm, cases, on_case=show, skills=SkillStore(), actions=agent_actions())
    except LLMUnavailable as e:
        print(f"连不上模型：{e}\n打开模型服务，或到 ⚙ 设置 › 模型服务 里选好，再运行一次", file=sys.stderr)
        return 2
    good = sum(r.ok for r in results)
    print(f"\n通过 {good} / {len(results)}")
    return 0 if good == len(results) else 1


def cmd_skills(args) -> int:
    from cyber_worker.adapters.skill_store import tree

    text, problems = tree(detail=args.detail)
    print(text)
    for p in problems:
        print(f"⚠ {p}", file=sys.stderr)
    return 1 if problems else 0


def cmd_llm(args) -> int:
    import time

    from cyber_worker.config import Config
    from cyber_worker.engine.ports.llm import LLMError, LLMUnavailable, Message
    from cyber_worker.infra.llm.build import from_config

    cfg = Config.load(args.config).llm
    llm = from_config(cfg, Path(args.config).parent / ".env")
    print(f"地址：{cfg.base_url}")
    try:
        names = llm.models()
    except LLMUnavailable as e:
        print(f"{e}\n检查 config.toml 的 [llm] base_url，以及本地服务器上的模型服务开着没有")
        return 1
    except LLMError as e:
        names = []
        print(f"列不出模型（{e}），接着试对话")
    if names:
        print("服务上的模型：" + "、".join(names))
    if args.model:
        llm.model = args.model
    if not llm.model:
        print("config.toml 的 [llm] 里还没填 model：从上面挑一个填上")
        return 1
    print(f"模型：{llm.model}\n问：{args.prompt}")
    start = time.monotonic()
    try:
        reply = llm.chat([Message("user", args.prompt)])
    except (LLMUnavailable, LLMError) as e:
        print(e)
        return 1
    print(f"答（{time.monotonic() - start:.1f} 秒）：{reply}")
    return 0


def cmd_do(args) -> int:
    from cyber_worker.bootstrap import build

    app = build(args.config)
    try:
        platform = app.platform(args.platform)
    except KeyError as e:
        print(e.args[0])
        return 1
    if args.operation is None:
        for op in platform.operations():
            inputs = "、".join(f"{{{k}}}" + (f"（{v}）" if v else "") for k, v in op.inputs.items())
            print(f"{op.name}{'　会发送' if op.sends else ''}" + (f"：{op.description}" if op.description else "")
                  + (f"\n    要填：{inputs}" if inputs else ""))
        return 0
    inputs = dict(v.split("=", 1) for v in args.var)
    dry_run = args.dry_run or app.config.executor.dry_run
    print(f"{args.platform} · {args.operation}{'（空跑）' if dry_run else ''}")
    r = platform.do(args.operation, inputs, dry_run=dry_run)
    print(f"[{r.status}]" + (f" run_id={r.run_id}" if r.run_id else "") + (f"：{r.reason}" if r.reason else ""))
    return 0 if r.ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cyber-worker")
    parser.add_argument("--config", default="config.toml")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("studio", help="可视化编辑器")
    p.add_argument("--port", type=int, default=9999)
    p.set_defaults(func=cmd_studio)

    p = sub.add_parser("desktop", help="装好并打开桌面应用（小窗口 + 常驻图标，macOS）")
    p.add_argument("--no-open", action="store_true", help="只装，不打开")
    p.set_defaults(func=cmd_desktop)

    p = sub.add_parser("record", help="录制工作流")
    p.add_argument("out")
    p.add_argument("--app", required=True, help="进程名，如 WeChat")
    p.add_argument("--title", help="可选：窗口标题包含这段文字（同一程序有多个窗口时用）")
    p.add_argument("--size", type=_size, required=True, help="窗口尺寸，如 1200x900")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("anchor", help="截取当前窗口的一块区域，作为页面指纹锚点")
    p.add_argument("workflow")
    p.add_argument("page")
    p.add_argument("--region", type=_region, required=True, help="窗口内区域 x,y,w,h（点）")
    p.set_defaults(func=cmd_anchor)

    p = sub.add_parser("run", help="执行工作流")
    p.add_argument("workflow")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--var", action="append", default=[], help="变量 name=value，可重复")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("do", help="让一个应用做一件事（它的工作流）；不写操作就列出它能做什么")
    p.add_argument("platform", help="应用目录名，如 wechat、qq")
    p.add_argument("operation", nargs="?", help="操作名（工作流名），如 刷视频、群里发消息")
    p.add_argument("--var", action="append", default=[], help="变量 name=value，可重复")
    p.add_argument("--dry-run", action="store_true", help="空跑：走到「发送」前停下")
    p.set_defaults(func=cmd_do)

    p = sub.add_parser("ocr", help="认出图片里的字（试按文字找用）")
    p.add_argument("image")
    p.add_argument("--find", help="要找的文字：标出对得上的那几处")
    p.add_argument("--contains", action="store_true", help="包含就算（默认要整段一样）")
    p.set_defaults(func=cmd_ocr)

    p = sub.add_parser("llm", help="试连模型：列出服务上的模型，问一句话")
    p.add_argument("prompt", nargs="?", default="用一句话介绍你自己")
    p.add_argument("--model", help="这次用哪个模型（默认 config.toml 里的）")
    p.set_defaults(func=cmd_llm)

    p = sub.add_parser("voice-eval", help="评测去 AI 味：同一批话问模型，数改前改后的 AI 腔，不发任何东西")
    p.add_argument("--posts", action="store_true", help="改测评论、发帖、朋友圈（照各平台写成稿再去 AI 味）")
    p.add_argument("--model", help="这次用哪个模型（默认 config.toml 里的）")
    p.set_defaults(func=cmd_voice_eval)

    p = sub.add_parser("reply-eval", help="评测模型的回复：值不值得回、写得像不像，不发任何东西")
    p.add_argument("--model", help="这次用哪个模型（默认 config.toml 里的）")
    p.add_argument("--split", choices=["tune", "holdout", "all"], default="tune",
                   help="tune = 调提示词时看的题（默认）；holdout = 保留题，只在决定能不能用时才跑")
    p.set_defaults(func=cmd_reply_eval)

    p = sub.add_parser("skills", help="把技能的层级画成一棵树（通用 → 大类 → 小类 → 具体程序），并检查 extends 有没有写错")
    p.add_argument("--detail", action="store_true", help="每个技能后面写上能用的工具和认名字的叫法")
    p.set_defaults(func=cmd_skills)

    p = sub.add_parser("plan-eval", help="评测模型的规划：只看决策，不操作电脑")
    p.add_argument("--model", help="这次用哪个模型（默认 config.toml 里的）")
    p.add_argument("--split", choices=["tune", "holdout", "all", "auto"], default="tune",
                   help="tune = 调提示词时看的题（默认）；holdout = 保留题，只在决定能不能用时才跑；"
                        "auto = 真实使用时被拦下、自动记下的题")
    p.add_argument("--category", help="只跑这一类软件的题（技能名，如 games、social-chat）")
    p.add_argument("--only", help="只跑名字以这个开头的题（如 技能-）")
    p.set_defaults(func=cmd_plan_eval)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (RuntimeError, OSError, ValueError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
