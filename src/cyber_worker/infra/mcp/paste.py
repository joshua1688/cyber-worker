"""「自定义」里粘进来的东西认成标准配置：工具说明里常见的三种写法都认。

- JSON：{"mcpServers": {名字: {...}}}、{"servers": {...}}（另一种编辑器的写法）、{名字: {...}}、单个 {"command": …} / {"url": …}
- 命令：npx -y 包名 …、uvx 包名 …、docker run …，前面可以带 KEY=值 环境变量
- 网址：https://…（Streamable HTTP；以 /sse 结尾的当老式 SSE）
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from urllib.parse import urlsplit

from cyber_worker.infra.mcp.config import slug

ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
NAME_NOISE = re.compile(r"^(@[^/]+/)|^(mcp-server-|server-|mcp-)|(-mcp-server|-mcp|-server)$")
SCRIPT_RUNNERS = ("python", "node", "deno", "bun", "ruby")  # python3.11 之类也算
LAUNCHERS = {"uv", "npm", "pnpm", "yarn", "docker", "podman", "java", "dotnet", "go", "cargo"}  # 本身不是服务器，后面才是
FLAG_VALUE = {"-e", "--env", "-v", "--volume", "--with", "-p", "--name", "--from", "--network", "--directory"}
GENERIC_PARTS = {"index", "main", "server", "cli", "app", "build", "dist", "src", "lib", "bin", ".", "..", "/"}
SCRIPT_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".rb", ".jar"}
WRAPPERS = {"npx", "uvx", "bunx", "pnpx", "pipx", "dlx", "-y", "--yes", "run", "-i", "--rm", "exec", "x"}


def parse(text: str, taken: set[str] | dict) -> list[tuple[str, dict]]:
    """→ [(编号, 配置)]；认不出来 ValueError（一句话说怎么写）。"""
    text = text.strip().strip("`").strip()
    if not text:
        raise ValueError("先把配置、命令或网址粘进来")
    if text[0] in "{[" or re.match(r'"[^"]+"\s*:\s*\{', text):  # 也认只粘了 "名字": {...} 那一段
        return _json(text, set(taken))
    if re.match(r"https?://", text, re.I):
        return [_named(_url(text.split()[0]), _host_name(text), set(taken))]
    return [_named(_command(text), "", set(taken))]


def _json(text: str, taken: set[str]) -> list[tuple[str, dict]]:
    try:
        data = json.loads(text)
    except ValueError:
        try:  # 只粘了 "名字": {...} 这一段（少了外面的大括号）
            data = json.loads("{" + text.rstrip(",") + "}")
        except ValueError:
            raise ValueError("这段 JSON 不完整：从工具说明里整段复制，包括最外面的大括号") from None
    if not isinstance(data, dict):
        raise ValueError("认不出来：要的是 mcpServers 那一段配置")
    servers = data.get("mcpServers") or data.get("servers") or data.get("mcp", {}).get("servers")
    if not isinstance(servers, dict):
        servers = {"": data} if _is_server(data) else data
    out: list[tuple[str, dict]] = []
    for name, spec in servers.items():
        if not isinstance(spec, dict) or not _is_server(spec):
            raise ValueError(f"「{name}」里没有 command 或 url：不知道怎么启动它")
        spec = {k: v for k, v in spec.items() if k in ("command", "args", "env", "cwd", "url", "headers", "type")}
        if spec.get("type") in ("stdio", "http", "streamable-http", "streamableHttp"):
            spec.pop("type")
        key, spec = _named(spec, str(name), taken)
        taken.add(key)
        out.append((key, spec))
    if not out:
        raise ValueError("这段配置里没有服务器")
    return out


def _is_server(d: dict) -> bool:
    return isinstance(d.get("command"), str) or isinstance(d.get("url"), str)


def _url(url: str) -> dict:
    return {"url": url, **({"type": "sse"} if urlsplit(url).path.rstrip("/").endswith("/sse") else {})}


def _command(text: str) -> dict:
    try:
        words = shlex.split(text.replace("\\\n", " "))
    except ValueError:
        raise ValueError("命令的引号没配对：从说明里整行复制") from None
    env = {}
    while words and ENV_ASSIGN.match(words[0]):
        k, _, v = words.pop(0).partition("=")
        env[k] = v
    if not words:
        raise ValueError("只有环境变量，没有命令")
    spec: dict = {"command": words[0], "args": words[1:]}
    if env:
        spec["env"] = env
    return spec


def _host_name(url: str) -> str:
    """网址的主机名当名字：mcp.amap.com → amap；本机、IP 地址用整个地址（带端口）。"""
    u = urlsplit(url)
    host = u.hostname or ""
    if host == "localhost" or re.fullmatch(r"[\d.]+|[0-9a-f:]+", host):
        return f"{host}:{u.port}" if u.port else host
    parts = host.split(".")
    parts = [p for p in parts if p not in ("www", "mcp", "api", "com", "cn", "net", "org", "io", "dev", "app")]
    return parts[-1] if parts else ""


def _package_name(spec: dict) -> str:
    """命令里的包名或脚本名当名字：npx -y @scope/server-foo → foo，uv run python tools.py → tools。
    启动器（npx、uv run、docker run、python …）一层层跳过，剩下的第一个词就是它。"""
    if url := next((w for w in spec.get("args") or [] if re.match(r"https?://", w)), None):
        return _host_name(url)  # mcp-remote 之类的转接：真正的服务在网址那边
    words, skip = [], False
    for w in [spec["command"], *(spec.get("args") or [])]:
        if skip or w.startswith("-") or "=" in w:
            skip = w in FLAG_VALUE  # -e NAME、--with 包：后面那个词是参数的值
            continue
        words.append(w)
    while words and (Path(words[0]).name.lower() in WRAPPERS | LAUNCHERS
                     or (Path(words[0]).name.lower().startswith(SCRIPT_RUNNERS) and len(words) > 1)):
        words.pop(0)
    if not words:
        return Path(spec["command"]).name
    word = words[0]
    if Path(word).suffix.lower() in SCRIPT_EXT:  # build/index.js 这种通用名：往上找有意义的文件夹名
        parts = [p for p in Path(word).with_suffix("").parts if p.lower() not in GENERIC_PARTS]
        word = parts[-1] if parts else Path(word).stem
    else:
        word = word.split("@")[0] if not word.startswith("@") else "@" + word[1:].split("@")[0]
        word = word.rsplit("/", 1)[-1].split(":")[0]
    for _ in range(2):
        word = NAME_NOISE.sub("", word)
    return word


def _named(spec: dict, name: str, taken: set[str]) -> tuple[str, dict]:
    if not name:
        name = _host_name(spec["url"]) if spec.get("url") else _package_name(spec)
    key = slug(name, taken)
    return key, {**spec, "title": name or key}
