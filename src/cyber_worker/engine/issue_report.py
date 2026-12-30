"""出错报告（issue report）：一件没做成的事整理成固定的标题和几项内容，抹掉隐私，拼成填好的 GitHub 新建页面地址。

格式固定，由程序填：不让模型发挥，收到的每一条才能放在一起比。发不发、提交的那一下由用户自己点。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import quote, urlencode, urlsplit

from cyber_worker.engine import privacy
from cyber_worker.engine.links import find_links
from cyber_worker.engine.ports.llm import LLM
from cyber_worker.engine.privacy import Piece

FAILED, UNMET, STOPPED = "failed", "unmet", "stopped"
# 没登录的人先被带去登录，登录后回到填好的这一页；地址再长（实测 6000 个字符）GitHub 就不带回来了
URL_MAX = 4300
TITLE_MAX = 60
STEPS_MAX = 12  # 出错前最近几步
STUCK, CRASHED, UNREACHED, NOT_DONE, NOT_MET = "想不出下一步", "程序出错", "连不上", "操作没做成", "做完但没办成"
_CLASSES = ((CRASHED, re.compile(r"出了点意外|程序出错|Traceback|Error\b")),
            (UNREACHED, re.compile(r"连不上|没连上|超时|网络|模型服务")),
            (STUCK, re.compile(r"没想出|想不出|太难了|想了很久")))
WORDS, DETAIL = "你说的原话", "细节"
VERB = 2  # 没查过的一步只留开头的动作（打开、输入）
FIELDS = (("goal", "想做什么"), ("expected", "预期结果"), ("result", "实际结果"), ("steps", "做到哪一步"),
          ("times", "出现几次"), ("at", "发生时间"), ("log", "出错记录"), ("version", "环境"), ("note", "补充"))
EXPECTED = "正常做完，不出错"  # 这件事没有定过目标时
FAILED_MARK = "（没成）"  # 没成的那一步后面带的
PICTURE = "### 截图"  # 正文最后留给截图的地方
WAITING = "⏳ 正在上传截图，请稍等几秒再提交"  # 截图传好之前的占位（placeholder），传好后换成图
ARROW = " → "  # 预览里步骤之间；提交时换成一步一行
CHAT_MAX = 80  # 发到群里的每一行最多几个字
HEAD_MIN, HEAD_MAX = 6, 24  # 从原话里取标题：太短就接上下一小句，太长就截断
_ASIDE = re.compile(r"（[^（）]*）|\([^()]*\)")
_TRIM = ("log", "steps", "goal", "expected", "result", "note")  # 太长时先缩哪几项


@dataclass(frozen=True)
class Failure:
    text: str  # 用户交代的那句
    status: str
    reason: str
    steps: tuple[tuple[str, bool], ...] = ()  # （做了什么, 成没成）
    times: int = 1  # 这一天同样的错出现几次
    log: str = ""  # 程序记下的原文
    version: str = ""  # 软件、系统、设备、模型
    expected: str = ""  # 这件事定下的目标
    at: str = ""  # 2026-12-28 15:10


@dataclass
class Report:
    title: list[Piece]
    fields: dict[str, list[Piece]] = field(default_factory=dict)
    checked: bool = True  # 人名、聊天内容那一道查成了没有

    def as_dict(self) -> dict:
        rows = [{"id": k, "label": name, "pieces": [p.as_dict() for p in self.fields[k]]}
                for k, name in FIELDS if k in self.fields]
        return {"title": [p.as_dict() for p in self.title], "fields": rows, "checked": self.checked}


def kind_of(status: str, reason: str) -> str:
    if status == UNMET:
        return NOT_MET
    return next((name for name, pat in _CLASSES if pat.search(reason)), NOT_DONE)


def crash_point(log: str) -> tuple[str, str]:
    """出错记录 → （错误类型, 最里面那处代码「文件.函数」）；不带行号，改过几行还认得出是同一个错。"""
    lines = [x.strip() for x in log.splitlines() if x.strip()]
    kind = re.split(r"[:：]", lines[0], maxsplit=1)[0].strip() if lines else ""
    spot = re.fullmatch(r"(?:.*/)?([\w-]+)\.py:\d+ (\S+)", lines[-1]) if len(lines) > 1 else None
    return kind, f"{spot[1]}.{spot[2]}" if spot else ""


def first_sentence(text: str) -> str:
    return re.split(r"[。！？\n]", text.strip(), maxsplit=1)[0].strip()


def heading(text: str) -> str:
    """没有短标题的事（以前的记录、直接回答的）：原话的头一小句，网址写成网站名，括号里的不要。"""
    out, at = [], 0
    for start, end, url in find_links(text):
        host = urlsplit(url if "://" in url else f"https://{url}").hostname or url
        out += [text[at:start], f" {host.removeprefix('www.')} "]
        at = end
    line = " ".join(_ASIDE.sub("", "".join([*out, text[at:]])).split())
    got = ""
    for part in re.split(r"(?<=[，。！？；：,;!?])", line):
        got += part
        if len(got.strip("，。！？；：,;!? ")) >= HEAD_MIN:
            break
    got = got.strip("，。；：,; ") or " ".join(text.split())
    return got if len(got) <= HEAD_MAX else got[:HEAD_MAX - 1] + "…"


def _short(pieces: list[Piece], cut: Callable[[str], str]) -> list[Piece]:
    """先抹后截：把抹掉的一处当成一个字去截。先截的话，证件号、卡号被切成半截就认不出来了。"""
    marks = {chr(0xE000 + i): p for i, p in enumerate(pieces) if p.kind}
    line = cut("".join(p.text if not p.kind else chr(0xE000 + i) for i, p in enumerate(pieces)))
    return [marks.get(s) or Piece(s) for s in re.split("([\ue000-\uf8ff])", line) if s]


def build(f: Failure, llm: LLM | None) -> Report:
    """llm：本机的模型；没有（或者没查成）就把用户的原话整段抹掉。"""
    steps = f.steps[-STEPS_MAX:]
    lines = [f.text, f.expected, f.reason, f.log, *(s for s, _ in steps)]
    found = privacy.find_private(llm, lines) if llm is not None else None
    names = found or {}

    def clean(text: str, unchecked: str = DETAIL, keep: int = 0) -> list[Piece]:
        if found is not None or not text[keep:].strip():
            return privacy.redact(text, names, quoted=False, shown=privacy.SHOWN)
        return [p for p in (Piece(text[:keep]), Piece(text[keep:], unchecked)) if p.text]

    path: list[Piece] = []
    for i, (did, ok) in enumerate(steps):
        path += [*([Piece(ARROW)] if i else []), *clean(did, keep=VERB), *([] if ok else [Piece(FAILED_MARK)])]
    goal = clean(f.text, WORDS)
    about = [*_short(goal, heading), Piece("：")] if found is not None else []  # 没查过的原话不进标题
    kind, where = crash_point(f.log)  # 出错记录只有类型和代码位置，不带用户的内容：没查过也不整段抹
    if kind:
        why = [Piece(f"{kind}（{where}）" if where else kind)]
    else:
        why = _short(clean(f.reason), lambda s: first_sentence(s)[:TITLE_MAX]) or [Piece("没说原因")]
    title = [Piece(f"[{CRASHED if kind else kind_of(f.status, f.reason)}] "), *about, *why]
    fields = {"goal": goal, "expected": clean(f.expected) or [Piece(EXPECTED)],
              "result": clean(f.reason), "steps": path, "times": [Piece(f"这一天 {f.times} 次")],
              "at": [Piece(f.at)], "log": privacy.redact(f.log, names, quoted=False, shown=privacy.SHOWN),
              "version": [Piece(f.version)]}
    return Report(title, {k: v for k, v in fields.items() if any(p.text for p in v)}, found is not None)


def _listed(fields: dict[str, str]) -> dict[str, str]:
    """步骤写成一步一行的编号列表，出错记录放进代码块。"""
    steps = [s.strip() for s in fields.get("steps", "").split(ARROW) if s.strip()]
    log = fields.get("log", "")
    return {**fields, **({"steps": "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))} if steps else {}),
            **({"log": f"```\n{log}\n```"} if log else {})}


def _body(fields: dict[str, str]) -> str:
    return "\n\n".join(f"### {name}\n{fields[k]}" for k, name in FIELDS if fields.get(k))


def _url(repo: str, title: str, fields: dict[str, str], template: str, picture: bool = False, waiting: bool = False) -> str:
    fields, hold = _listed(fields), WAITING if picture and waiting else ""
    body = _body(fields) + (f"\n\n{PICTURE}\n" + (f"\n{hold}" if hold else "") if picture else "")
    if hold and template:  # 反馈表里最后一栏是补充，图贴在那里
        fields = {**fields, "note": f"{fields.get('note', '')}\n\n{hold}".strip()}
    q = {"template": template, "title": title, **fields} if template else {"title": title, "body": body}
    return f"https://github.com/{repo}/issues/new?{urlencode(q, quote_via=quote)}"


def link(repo: str, title: str, fields: dict[str, str], template: str = "", picture: bool = False,
         waiting: bool = False) -> str:
    """填好的新建页面地址。template：仓库里有反馈表时按表填（分类标签由表加），没有就写进正文。
    picture：带截图，正文最后留出贴它的地方（网址带不了图片）。太长就从出错记录开始缩短。"""
    title = privacy.seal(" ".join(title.split()))[:TITLE_MAX * 2]
    fields = {k: privacy.seal(str(fields.get(k) or "").strip()) for k, _ in FIELDS}
    fields = {k: v for k, v in fields.items() if v}
    for k in _TRIM:
        while len(url := _url(repo, title, fields, template, picture, waiting)) > URL_MAX and len(fields.get(k, "")) > 40:
            v = fields[k]
            keep = max(39, int(len(v) * 0.8))
            fields[k] = "…" + v[-keep:].lstrip("…") if k == "steps" else v[:keep].rstrip("…") + "…"  # 步骤留最后几步
        if len(url) <= URL_MAX:
            break
    return _url(repo, title, fields, template, picture, waiting)


def as_message(fields: dict[str, str]) -> str:
    """「复制反馈内容」：发到交流群的几行话。群里要一眼看完：不带小标题、完整步骤和出错记录，这些在 GitHub 那份里。"""
    got = {k: " ".join(str(fields.get(k) or "").split()) for k, _ in FIELDS}

    def brief(text: str) -> str:
        text = text.rstrip("。.，, ")
        return text if len(text) <= CHAT_MAX else text[:CHAT_MAX - 1] + "…"

    steps = [s for s in got["steps"].split(ARROW) if s]
    failed = [s.removesuffix(FAILED_MARK) for s in steps if s.endswith(FAILED_MARK)]
    # 最后一步常常是「停下来说了原因」：有别的没成的步骤就说那一步
    stuck = next((s for s in reversed(failed) if not s.startswith("没做成")), "")
    times = re.search(r"\d+", got["times"])
    again = f"同一天出现了 {times[0]} 次" if times and int(times[0]) > 1 else ""
    lines = [f"遇到个问题：{brief(got['result'])}" if got["result"] else "遇到个问题",
             f"我想让它：{heading(got['goal'])}" if got["goal"] else "",
             "，".join(x for x in (f"卡在「{brief(stuck)}」这一步" if stuck else "", again) if x),
             got["note"], got["version"]]
    return privacy.seal("\n".join(x for x in lines if x))
