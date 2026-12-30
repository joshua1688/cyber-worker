"""一条命令会不会删东西：命令行里删掉的不进回收站，执行前要先问用户。

只看「执行的是哪个程序」，不看参数里写了什么字：在文件里搜「rm」不算，`sudo rm`、`find … -delete`、
包在 `bash -c "…"` 里的算。拿不准的宁可多问一句。
"""

from __future__ import annotations

import re

REMOVERS = {"rm", "rmdir", "unlink", "shred", "srm", "trash", "rimraf", "remove-item", "mkfs"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
WRAPPERS = {"sudo", "doas", "env", "command", "builtin", "exec", "nohup", "time", "nice", "caffeinate", "xargs", "parallel",
            "then", "do", "else", "!", "eval"}  # 替别人执行的：真正的程序写在后面
TAKES_VALUE = {"-u", "-g", "-n", "-I", "-L", "-P", "-s", "-d", "-t"}  # 这些选项后面还跟着一个值
RUNS = {"-exec", "-execdir", "-ok", "-okdir", "-x", "-X", "--exec", "--exec-batch"}
DEPTH = 4  # 引号里套引号最多看几层

_TOKEN = re.compile(r"""\\\n|'[^']*'|"(?:\\.|[^"\\])*"|\\.|\$\(|[;&|(){}`\n]|[^\s;&|(){}`'"\\]+|\s+|.""", re.DOTALL)
_BREAK = {";", "&", "|", "(", ")", "`", "\n", "$("}
_SET = re.compile(r"\w+=.*", re.DOTALL)
_SCRIPT = re.compile(  # 脚本语言里删文件的函数
    r"\b(?:shutil\.rmtree|os\.(?:remove|unlink|rmdir|removedirs)|send2trash|(?:File|Dir|FileUtils)\.(?:delete|unlink|rm|remove)\w*"
    r"|fs\.(?:promises\.)?(?:rm|rmdir|unlink)(?:Sync)?)\s*\(|\.(?:unlink|rmdir)\(")
_PROMPT = re.compile(r"^[^%$#❯➜>]*[%$#❯➜>]\s+")


def segments(command: str) -> list[list[tuple[str, bool]]]:
    """拆成一条条要执行的：每条是一串词（字, 是不是整个引号里的）。"""
    out: list[list[tuple[str, bool]]] = [[]]
    word, quoted = "", False

    def push() -> None:
        nonlocal word, quoted
        if word or quoted:
            out[-1].append((word, quoted))
        word, quoted = "", False
    for m in _TOKEN.finditer(command):
        t = m.group()
        if t in _BREAK:
            push()
            out.append([])
        elif t.isspace() or t == "\\\n":
            push()
        elif t[0] in "'\"" and len(t) > 1:
            word, quoted = word + t[1:-1], True
        elif t[0] == "\\" and len(t) == 2:
            word += t[1]
        else:
            word += t
    push()
    return [s for s in out if s]


def _segment_removes(words: list[tuple[str, bool]], depth: int) -> bool:
    texts = [w for w, _ in words]
    i = 0
    while i < len(texts):  # 跳过变量赋值、替别人执行的程序和它自己的选项
        name = texts[i].rsplit("/", 1)[-1].lower()
        if _SET.fullmatch(texts[i]) or texts[i] in ("{", "}"):
            i += 1
        elif name in WRAPPERS:
            i += 1
            while i < len(texts) and texts[i].startswith("-"):
                i += 2 if texts[i] in TAKES_VALUE else 1
        else:
            break
    if i >= len(texts):
        return False
    name, rest = texts[i].rsplit("/", 1)[-1].lower(), texts[i + 1:]
    if name in REMOVERS or name.startswith("mkfs."):
        return True
    if name in SHELLS or name == "ssh" or (" " in texts[i] and words[i][1]):  # 引号里还是一条命令
        if " " in texts[i]:
            joined = texts[i]
        elif name == "ssh":
            joined = " ".join(rest[1:])
        else:
            joined = "\n".join(rest) if any("c" in a for a in rest if a[:1] == "-") else ""
        return depth > 0 and bool(joined) and _any(joined, depth - 1)
    for k, a in enumerate(rest):
        if a in RUNS and name in ("find", "fd") and _segment_removes(words[i + 2 + k:], depth):
            return True
    if name == "find":
        return "-delete" in rest
    if name == "rsync":
        return any(a.startswith(("--delete", "--remove-source-files")) for a in rest)
    if name == "diskutil":
        return any(a.lower().startswith(("erase", "partitiondisk", "delete")) for a in rest)
    if name == "mv":
        return bool(rest) and "/.Trash" in rest[-1]
    if name == "git":
        todo = next((a for a in rest if a in ("clean", "rm")), "") if rest[:1] and rest[0] in ("clean", "rm", "-C", "-c") else ""
        dry = any(a in ("--dry-run", "--cached") or re.fullmatch(r"-\w*n\w*", a) for a in rest)
        return bool(todo) and not dry
    return False


def _any(command: str, depth: int) -> bool:
    return any(_segment_removes(s, depth) for s in segments(command))


def removes(command: str) -> bool:
    """这条命令会删文件、文件夹或整个磁盘。"""
    return bool(_SCRIPT.search(command)) or _any(command, DEPTH)


def removing(command: str) -> str:
    """命令里删东西的那几句（问用户时只给他看这些，不把整段脚本搬出来）；认不出是哪句就是整条。"""
    found = _removing(command, DEPTH)
    for m in _SCRIPT.finditer(command):
        head = re.split(r"[;\n]|&&", command[:m.start()])[-1]
        found.append((head + command[m.start():].split(")", 1)[0] + ")").replace('\\"', '"').strip(" '\""))
    return "\n".join(dict.fromkeys(found)) or command


def _removing(command: str, depth: int) -> list[str]:
    out = []
    for words in segments(command):
        if not _segment_removes(words, depth):
            continue
        inner = next((w for w, quoted in words if quoted and " " in w and depth and _any(w, depth - 1)), "")
        out += _removing(inner, depth - 1) if inner else [" ".join(w for w, _ in words)]
    return out


def typed_part(line: str) -> str:
    """「名字@电脑 目录 % 命令」里的命令那段；没有提示符就是整行。"""
    return _PROMPT.sub("", line, count=1)
