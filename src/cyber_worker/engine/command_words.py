"""一条命令写成一句大白话（任务卡上的一步）：跑测试、看 cart.py、装依赖……不把整串代码给人看。"""

from __future__ import annotations

import re

from cyber_worker.engine import shell_risk

READERS = {"cat", "head", "tail", "ls", "rg", "grep", "find", "fd", "wc", "nl", "pwd", "tree", "less", "stat", "file", "diff",
           "sed", "awk", "sort", "uniq", "cut", "which", "type", "test", "[", "du"}
QUIET = {"cd", "echo", "printf", "true", "set", "export", "source", ".", "sleep", "for", "done", "do", "if", "fi", "then",
         "else"}
SCRIPTS = {"python", "python3", "node", "ruby", "perl", "deno", "bun", "php"}
GIT_READS = {"status", "diff", "log", "show", "branch", "blame", "ls-files", "rev-parse"}
INSTALLS = re.compile(r"\b(?:pip3?|uv|npm|pnpm|yarn|bun|brew|cargo|go|gem|poetry|bundle)\s+(?:\w+\s+)?"
                      r"(?:install|add|sync|ci|get)\b")
TESTS = re.compile(r"\b(?:pytest|unittest|jest|vitest|mocha|rspec|phpunit|tox|ctest)\b"
                   r"|\b(?:npm|pnpm|yarn|bun|cargo|go|make|dotnet|mvn|swift)\s+(?:run\s+)?test")
_FILE = re.compile(r"[\w\u4e00-\u9fff.-]+\.[A-Za-z]\w{0,7}")
WORDS_MAX = 40
CHECKS = re.compile(r"\b(?:ruff|flake8|pylint|mypy|pyright|eslint|biome|prettier|tsc|clippy|golangci-lint|rubocop|shellcheck)\b")
_WRAPPED = re.compile(r"^\S*/?(?:zsh|bash|sh)\s+-\w*c\s+(['\"])(.*)\1$", re.DOTALL)
_RUNNER = re.compile(r"(?:^|(?<=[;&|(]))\s*"
                     r"(?:uv run|poetry run|pipenv run|pdm run|npx|bunx|pnpm exec|yarn exec|bundle exec)\s+(?:-\S+\s+)*")


def bare(command: str) -> str:
    """去掉外面包的那层 `zsh -lc '…'`。"""
    m = _WRAPPED.match(command.strip())
    return m.group(2) if m else command


def plain(command: str) -> str:
    """整条命令在干什么，一句话。"""
    if TESTS.search(command):
        return "跑测试"
    if shell_risk.removes(command):
        return "删文件"
    if INSTALLS.search(command):
        return "装依赖"
    if CHECKS.search(command):
        return "检查代码"
    command = _RUNNER.sub(" ", command).strip()  # uv run、npx 只是开程序的壳：说里面跑的是什么
    seen: list[str] = []
    for words in shell_risk.segments(command):
        texts = [w for w, _ in words]
        name = texts[0].rsplit("/", 1)[-1]
        if name in QUIET or "=" in name:
            continue
        reads = (name in READERS and not (name == "sed" and any(x.startswith("-i") for x in texts))) \
            or (name == "git" and len(texts) > 1 and texts[1] in GIT_READS)
        if reads:
            seen += [m.group() for x in texts[1:] if (m := _FILE.fullmatch(x.rsplit("/", 1)[-1]))]
            continue
        if name in SCRIPTS:
            script = next((x.rsplit("/", 1)[-1] for x in texts[1:] if not x.startswith("-")), "")
            return f"运行 {script}" if _FILE.fullmatch(script) else "运行一段脚本"
        if name == "sed":
            files = [x.rsplit("/", 1)[-1] for x in texts[1:] if _FILE.fullmatch(x.rsplit("/", 1)[-1])]
            return f"改 {files[-1]}" if files else "改文件"
        return f"运行 {' '.join([name, *(x for x in texts[1:2] if re.fullmatch(r'[a-z][a-z-]*', x))])}"[:WORDS_MAX]
    names = list(dict.fromkeys(seen))
    return f"看 {'、'.join(names[:2])}{f' 等 {len(names)} 个' if len(names) > 2 else ''}" if names else "看文件"
