"""用订阅当模型：Claude（Claude Code）和 ChatGPT（Codex），都通过各自的官方程序，用本机已登录的账号。

这里放两家共用的：对话怎么摊成一段字（官方程序一次只收一段输入）、账号状态、登录 / 退出、在线程里跑异步和子进程时的限时与叫停。
各家的适配器在 claude_sub.py / codex_sub.py，建哪一个由 infra/llm/build.py 决定。
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cyber_worker.engine.ports.llm import LLMCancelled, LLMTooLong, Message, cancel_event
from cyber_worker.infra.agents.outside import program_of

CLAUDE, CHATGPT = "claude_sub", "chatgpt_sub"
SUBSCRIPTIONS = (CLAUDE, CHATGPT)
PROGRAMS_ENV = "CW_AGENTS"  # 设置 › 智能体 装的官方程序在哪（bootstrap 给，子进程也接着用）
INSTALL_FIRST = {CLAUDE: "先安装 Claude 的官方程序，再登录", CHATGPT: "先安装 ChatGPT 的官方程序，再登录"}
STATUS_TIMEOUT = 15  # 查一次登录状态最多等多久
LINGER = 0.5  # 回答齐了以后，等用量那一行最多多久
DRAIN = 5.0  # 叫停后给官方程序收尾（关掉子进程）的时间
PLANS = {"free": "免费版", "plus": "Plus", "pro": "Pro", "max": "Max", "team": "Team", "business": "Business",
         "enterprise": "Enterprise", "edu": "Edu"}


def is_subscription(provider: str) -> bool:
    return provider in SUBSCRIPTIONS


# ---------------- 对话摊平 ----------------

def flatten(messages: list[Message]) -> tuple[str, list[str | bytes]]:
    """（系统提示, 依次的段落）：段落是字或图片字节。只往后加：前面问过的部分每次一样，官方程序那边的缓存接得上。"""
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    rest = [m for m in messages if m.role != "system"]
    parts: list[str | bytes] = []
    if len(rest) == 1 and rest[0].role == "user" and not rest[0].tool_call:
        return system, [rest[0].content, *rest[0].images]
    for m in rest:
        if m.role == "assistant" and m.tool_call:
            name, args = m.tool_call
            parts.append(f'<tool_call name="{name}">{json.dumps(args, ensure_ascii=False)}</tool_call>')
        elif m.role == "assistant":
            parts.append(f"<assistant>\n{m.content}\n</assistant>")
        elif m.role == "tool":
            parts.append(f"<tool_result>\n{m.content}\n</tool_result>")
        else:
            parts.append(f"<user>\n{m.content}\n</user>")
        parts.extend(m.images)
    return system, parts


def mime_of(img: bytes) -> str:
    return "image/png" if img[:4] == b"\x89PNG" else "image/jpeg"


def openai_messages(body: dict) -> list[Message]:
    """OpenAI 格式的消息（游戏子进程按这个格式写的）换成我们的 Message。"""
    out: list[Message] = []
    for m in body.get("messages") or []:
        content = m.get("content")
        if isinstance(content, str):
            out.append(Message(m.get("role", "user"), content))
            continue
        texts, images = [], []
        for p in content or []:
            if p.get("type") == "text":
                texts.append(p.get("text", ""))
            elif p.get("type") == "image_url":
                url = (p.get("image_url") or {}).get("url", "")
                if url.startswith("data:") and "," in url:
                    images.append(base64.b64decode(url.split(",", 1)[1]))
        out.append(Message(m.get("role", "user"), "\n".join(texts), tuple(images)))
    return out


def complete_openai(llm, body: dict) -> dict:
    """按 OpenAI 回答的样子交回（游戏子进程读 choices[0].message.content）。"""
    text = llm.chat(openai_messages(body), think=False)
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


# ---------------- 限时与叫停 ----------------

def run_async(make, limit: float | None):
    """在自己的事件循环线程里跑 make() 这个协程：这条线程的停下信号一到、或超过 limit 秒就取消（官方程序随之关掉）。"""
    loop = asyncio.new_event_loop()
    runner = threading.Thread(target=loop.run_forever, daemon=True, name="subscription-loop")
    runner.start()
    fut = asyncio.run_coroutine_threadsafe(make(), loop)
    stop, began = cancel_event(), time.monotonic()
    try:
        while True:
            try:
                return fut.result(timeout=0.2)
            except concurrent.futures.TimeoutError:
                pass
            if stop is not None and stop.is_set():
                raise LLMCancelled("叫停了")
            if limit and time.monotonic() - began > limit:
                raise LLMTooLong(f"模型 {limit:.0f} 秒还没答完")
    finally:
        if not fut.done():
            fut.cancel()

        async def drain() -> None:  # 等被取消的那一问把官方程序关干净
            tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            await asyncio.wait(tasks, timeout=DRAIN) if tasks else None

        try:
            asyncio.run_coroutine_threadsafe(drain(), loop).result(DRAIN + 1)
        except Exception:  # noqa: BLE001, S110 —— 收尾不成也要把线程停掉
            pass
        loop.call_soon_threadsafe(loop.stop)
        runner.join(2)


def run_process(cmd: list[str], stdin: str, limit: float | None, on_line, *, keep_open: bool = False,
                env: dict | None = None, linger: Callable[[], bool] | None = None) -> int:
    """跑官方程序：一行行交给 on_line，它返回 True 就不等了；停下信号或超时就整组结束。返回退出码。
    linger：不等了以后，再多等一下（最多 LINGER 秒）直到它为真，收紧跟在后面的那几行（用量）。"""
    enough = threading.Event()

    def read() -> None:
        for line in proc.stdout or ():
            if on_line(line):
                enough.set()

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, encoding="utf-8", start_new_session=True, env=env)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        assert proc.stdin is not None
        proc.stdin.write(stdin)
        proc.stdin.flush()
        if not keep_open:  # 一问一答的服务：输入一关它就退出，来不及回
            proc.stdin.close()
    except OSError:
        pass
    stop, began = cancel_event(), time.monotonic()
    try:
        while proc.poll() is None:
            if stop is not None and stop.is_set():
                raise LLMCancelled("叫停了")
            if limit and time.monotonic() - began > limit:
                raise LLMTooLong(f"模型 {limit:.0f} 秒还没答完")
            if enough.wait(0.1):
                until = time.monotonic() + LINGER
                while linger is not None and not linger() and time.monotonic() < until:
                    time.sleep(0.02)
                return 0
        reader.join(5)
        return proc.returncode
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(5)


# ---------------- 账号 ----------------

_found: dict[str, str] = {}  # 找过的：文件还在就不再翻一遍文件夹


def _installed(key: str) -> str | None:
    """设置 › 智能体 里装的那份。"""
    root = os.environ.get(PROGRAMS_ENV)
    if not root:
        return None
    if not (path := _found.get(key)) or not Path(path).is_file():
        path = _found[key] = program_of(key, Path(root) / key)
    return path or None


def claude_cli() -> str | None:
    """Claude 的官方程序：装了的用装的，没装用 SDK 自带的，再没有用智能体那边装的。"""
    found = shutil.which("claude")
    if found:
        return found
    try:
        import claude_agent_sdk
    except ImportError:
        return _installed("claude")
    bundled = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    return str(bundled) if bundled.exists() else _installed("claude")


def codex_cli() -> str | None:
    return shutil.which("codex") or _installed("codex")


def _plan(name: str) -> str:
    return PLANS.get((name or "").lower(), name or "")


def codex_plan() -> str:
    """ChatGPT 套餐：只读登录凭据里的套餐字段，别的不看、不存。"""
    try:
        tokens = json.loads((Path.home() / ".codex" / "auth.json").read_text()).get("tokens") or {}
        payload = tokens.get("id_token", "").split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return _plan(claims.get("https://api.openai.com/auth", {}).get("chatgpt_plan_type", ""))
    except (OSError, ValueError, IndexError, AttributeError):
        return ""


def account(provider: str) -> dict:
    """{state: in / out / missing / api, plan, note}。api = 这台电脑上登的是按量付费的 API 账号，不是订阅。"""
    if provider == CLAUDE:
        cli = claude_cli()
        if cli is None:
            return {"state": "missing", "plan": "", "note": INSTALL_FIRST[CLAUDE]}
        try:
            out = subprocess.run([cli, "auth", "status"], capture_output=True, text=True, timeout=STATUS_TIMEOUT).stdout
            info = json.loads(out)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return {"state": "out", "plan": "", "note": ""}
        if not info.get("loggedIn"):
            return {"state": "out", "plan": "", "note": ""}
        if info.get("authMethod") != "claude.ai":
            return {"state": "api", "plan": "", "note": "这台电脑上 Claude 登的是 API 账号：退出后用 Claude 订阅账号登录"}
        return {"state": "in", "plan": _plan(info.get("subscriptionType") or info.get("planTier") or ""), "note": ""}
    cli = codex_cli()
    if cli is None:
        return {"state": "missing", "plan": "", "note": INSTALL_FIRST[CHATGPT]}
    try:
        done = subprocess.run([cli, "login", "status"], capture_output=True, text=True, timeout=STATUS_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return {"state": "out", "plan": "", "note": ""}
    said = (done.stdout + done.stderr).lower()
    if "chatgpt" in said and "logged in" in said:
        return {"state": "in", "plan": codex_plan(), "note": ""}
    if "api key" in said and "logged in" in said:
        return {"state": "api", "plan": "", "note": "这台电脑上 Codex 登的是 API 密钥：退出后用 ChatGPT 账号登录"}
    return {"state": "out", "plan": "", "note": ""}


_logins: dict[str, subprocess.Popen] = {}


def login(provider: str) -> None:
    """开始登录：两家的官方程序都会自己打开浏览器，登好自己写下凭据。已经在登录就不再开一个。"""
    running = _logins.get(provider)
    if running is not None and running.poll() is None:
        return
    cli = claude_cli() if provider == CLAUDE else codex_cli()
    if cli is None:
        raise RuntimeError(account(provider)["note"])
    cmd = [cli, "auth", "login", "--claudeai"] if provider == CLAUDE else [cli, "login"]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", start_new_session=True)
    _logins[provider] = proc

    def drain() -> None:  # 它打出来的提示没人看，但要读走，不然管道满了它会卡住
        for _ in proc.stdout or ():
            pass
    threading.Thread(target=drain, daemon=True, name=f"login-{provider}").start()


def logout(provider: str) -> None:
    running = _logins.pop(provider, None)
    if running is not None and running.poll() is None:
        running.kill()
    cli = claude_cli() if provider == CLAUDE else codex_cli()
    if cli is None:
        return
    cmd = [cli, "auth", "logout"] if provider == CLAUDE else [cli, "logout"]
    subprocess.run(cmd, capture_output=True, timeout=STATUS_TIMEOUT, check=False)
