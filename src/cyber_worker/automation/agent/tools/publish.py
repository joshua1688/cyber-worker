"""发布前等用户点头（human-in-the-loop gate）：页面上点「去小红书发布」交过来的，助手把视频、文案都填好，
停在平台的发布按钮前，问一句，用户点了才按下去。

不靠模型自觉：内容填进去以后，模型要按发布（或者没按就想交差），程序先拦下来问用户。
Run.publish：hold 还没问 / ok 点了发布 / no 先不发 / late 没等到回答；空 = 不用等（用户直接下令发的、别的事）。
"""

from __future__ import annotations

import re
from dataclasses import replace

from cyber_worker.engine import choice
from cyber_worker.engine.planner.situation import Decision

HOLD, OK, NO, LATE = "hold", "ok", "no", "late"
QUESTION = "填好了，发布吗？"
INCOMPLETE = "正文没能完整填进去，我先没发。怎么办？"
WAIT = 30 * 60  # 填好了等用户点，最多等多久（秒）
_WORD = re.compile(r"发布|发表|投稿|发送|发帖|分享|publish|post|tweet|share", re.I)
_OTHER = re.compile(r"定时|设置|说明|规则|规范|须知|成功|取消|草稿|预览|复制")  # 带着「发布」但不是发出去的那一下
LABEL_MAX = 24  # 按钮上的字没这么长：更长的是一段说明
_SEND_KEYS = re.compile(r"(?:cmd|ctrl|command|control|meta)\+(?:enter|return)", re.I)
_ASKING = re.compile(r"发布|发表|投稿|发吗|发出去|提交")
_NEXT = re.compile(r"下一步|完成|确定|next\b|done\b", re.I)  # 选好照片、视频以后按的
_LAST = re.compile(r"发表|发布(笔记|作品|视频|动态)|发作品")
_SWAP = re.compile(r"换|改用|改成|改在|改从")  # 问的是换个地方发，不是发不发
CONTENT_MIN = 6  # 打进去的字和这条内容对上这么多个字，算在填内容了


def names_publish(label: str) -> bool:
    text = str(label or "").strip()
    return 0 < len(text) <= LABEL_MAX and bool(_WORD.search(text)) and not _OTHER.search(text)


def presses(tool: str, args: dict, seen: dict[str, str]) -> bool:
    if tool in ("click_look", "gesture") and _WORD.search(str(args.get("look") or args.get("target") or "")):
        return True  # 按样子说的（「存草稿旁边那个红色的发布按钮」）：提到发布就先问，宁可多问一次
    target = str(args.get("target") or "")
    if tool in ("click", "click_capture", "press_key", "hold_key") and names_publish(seen.get(target, target)):
        return True
    return tool == "press_key" and any(_SEND_KEYS.fullmatch(str(v).replace(" ", "")) for v in args.values())


def _fills(tool: str, args: dict, post: dict) -> bool:
    if tool == "choose_file":
        return True
    typed = re.sub(r"\s", "", str(args.get("text") or "")) if tool == "type" else ""
    own = re.sub(r"\s", "", f"{post.get('title', '')}{post.get('text', '')}")
    return bool(typed) and (typed[:CONTENT_MIN] in own)


def _label(tool: str, args: dict, seen: dict[str, str]) -> str:
    if tool not in ("click", "click_capture", "click_look", "gesture"):
        return ""
    target = str(args.get("target") or "")
    return str(args.get("look") or seen.get(target, target)).strip()


def _picked(tool: str, args: dict, seen: dict[str, str]) -> bool:
    """手机上从相册选好了、往下走：接下来就是发布页。"""
    return bool(_NEXT.match(_label(tool, args, seen)))


def _final(tool: str, args: dict, seen: dict[str, str]) -> bool:
    """手机应用里只在发布页才有的按钮（底部导航上的「发布」不算，那是入口）。"""
    label = _label(tool, args, seen)
    return bool(_LAST.search(label)) and len(label) <= LABEL_MAX and not _OTHER.search(label)


def ask(post: dict) -> Decision:
    return Decision("", "ask_user", {"question": QUESTION, "options": [{"title": "发布", "publish": post}, {"title": "先不发"}]})


def _incomplete(run, d: Decision, names: dict[str, str]) -> Decision:
    """正文没放完整就要按发布：拦下来问用户，不管这条用不用再问发不发。"""
    if d.tool == "steps":
        batch = [x for x in d.args.get("list") or [] if isinstance(x, dict)]
        for i, one in enumerate(batch):
            if presses(str(one.get("tool") or ""), one.get("args") or {}, names):
                return replace(d, args={**d.args, "list": batch[:i]}) if i else _ask_incomplete()
        return d
    return _ask_incomplete() if presses(d.tool, d.args, names) else d


def _ask_incomplete() -> Decision:
    return Decision("", "ask_user", {"question": INCOMPLETE, "takeover": True, "options": [
        {"title": "我来操作", "detail": "你先停下，我自己把正文弄好", "takeover": True}, {"title": "先不发"}]})


def gate(run, d: Decision, seen) -> Decision:
    """模型这一步要做的：碰到发布那一下，换成先问用户；一次好几步的，只做到发布之前。"""
    if run.unfilled:
        d = _incomplete(run, d, dict(seen))
    if run.publish != HOLD:
        return d
    names, a, post = dict(seen), d.args, run.post or {}
    if d.tool == "steps":
        batch = [x for x in a.get("list") or [] if isinstance(x, dict)]
        for i, one in enumerate(batch):
            tool, args = str(one.get("tool") or ""), one.get("args") or {}
            if (run.filled and presses(tool, args, names)) or (run.staged and _final(tool, args, names)):
                return replace(d, args={**a, "list": batch[:i]}) if i else ask(post)
            run.filled = run.filled or _fills(tool, args, post) or (run.staged and _picked(tool, args, names))
        return d
    if run.filled and (presses(d.tool, a, names) or d.tool == "finish" or _asks_to_publish(d)):
        return ask(post)
    if run.staged and not run.filled and _final(d.tool, a, names):
        return ask(post)
    run.filled = run.filled or _fills(d.tool, a, post) or (run.staged and _picked(d.tool, a, names))
    return d


def _asks_to_publish(d: Decision) -> bool:
    """模型自己来问发不发：换成同一张卡片。要登录、要扫码的提问不动。"""
    if d.tool != "ask_user" or d.args.get("qr"):
        return False
    options = [o for o in d.args.get("options") or [] if isinstance(o, dict)]
    if any(o.get("takeover") or o.get("secrets") for o in options):
        return False
    question = str(d.args.get("question") or "")
    return bool(_ASKING.search(question)) and not _SWAP.search(question)


def wanted(options: list) -> bool:
    return bool(options and isinstance(options[0], dict) and options[0].get("publish"))


def settle(rt, c) -> None:
    """问用户发不发，照回答往下走。说了别的（「标题改一下」）就照着改，改好再问一次。"""
    run, options = c.run, list(c.args["options"])
    reply = rt._wait_answer(run, QUESTION, options, wait=WAIT)
    if reply is None:
        run.publish = LATE
        c.end({"note": "填好了，没等到你点发布，先没发。这条放在审核里了，想发的时候在那里点。"})
        return
    picked = choice.confirmed(reply, options)
    with rt._lock:
        run.choices.append({"question": QUESTION, "options": options, "picked": picked})
        rt.version += 1
    if picked == 1:
        run.publish = NO
        c.end({"note": "好，先不发。这条留在审核里了，想发的时候在那里点。"})
        return
    c.task.steers.append(reply)
    if picked == 0:
        run.publish = OK
        c.task.done.append("用户点了「发布」：现在按平台上的发布按钮，按完看一眼是不是真的发出去了")
    else:
        run.revise = dict(run.post or {})
        c.task.done.append(f"问用户发不发，用户说：{reply}。照他说的改：标题、正文、话题、配图要改的，"
                           f"先用 {_edit(run)} 记到审核里，再改平台页面上的；改好了再按发布（程序会再问他一次）")


def _edit(run) -> str:
    return f'app_do review.edit {{"id": {(run.post or {}).get("id")}, …}}'


def unsaved(run) -> str:
    """用户说了要改，审核里那一条却没动：再问他之前提醒一次（改的是地点、封面这类没存的，提醒过就放行）。"""
    was, run.revise = run.revise, None
    if was is None or was != run.post:
        return ""
    return (f"还没问用户：他刚才说要改，审核里那一条还是原来的。改了标题、正文、话题、谁可以看（audience）、配图的，"
            f"用 {_edit(run)} 写上和平台页面上一样的内容；没改这几样就直接再按发布")
