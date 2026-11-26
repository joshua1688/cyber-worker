"""交差前核对：画面上还写着没做完、说「在下面」却什么都没给、数字没读过。"""

from __future__ import annotations

import re

_NUMBER = re.compile(r"\d[\d,.]*\d|\d{2,}")


# 列表的序号（行首「14.」「14、」「14）」、「第 14 条」）是回答自己编的号，不是从页面上读来的数
_ORDINAL = re.compile(r"(?m)^[ \t>*\-]*\d+\s*[.、)）:：](?!\d)|第\s*\d+\s*[条项点个]")


# 回答指着别处：「都在下面」「如下」「往上翻」「👇」
_POINTS = re.compile(r"(?:在|见|列在|放在|写在|附在|往)(?:下面|下方|下边|上面|上方|上边|上翻)|如下[:：]?\s*$|👇|⬇️")


_CLICK_HINT = re.compile(r"点(?:一下|开)?(?:标题|链接|网址|卡片|这里|上面|下面)"
                         r"(?:就|即可|就能|就可以)?(?:能|可以)?(?:打开|看到?|跳过去)")


_CLAUSE = re.compile(r"[^，,。！？!?；;\n]+[，,。！？!?；;]?|\n")


def drop_pointers(answer: str) -> str:
    """回答后面跟着卡片时，去掉指位置的小句（「列在上面了」「点标题就能打开」）：卡片放在哪、怎么点是页面的事，
    模型常说错（卡片其实在回答下面，标题也不能点）。去完什么都不剩就原样返回。"""
    kept = [c for c in _CLAUSE.findall(answer) if c == "\n" or not (_POINTS.search(c) or _CLICK_HINT.search(c))]
    out = "".join(kept).strip()
    if not out:
        return answer
    return re.sub(r"[，,；;]$", "。", out)


def gives_nothing(answer: str) -> bool:
    """回答说内容在上面 / 下面，自己又只有一两行：东西没给出来。"""
    lines = [x for x in answer.splitlines() if x.strip()]
    return bool(_POINTS.search(answer)) and len(lines) < 3


def unseen_numbers(answer: str, read: list[str]) -> list[str]:
    """回答里的数（两位以上）在读到的内容里有没有。算出来的结果要显示在屏幕上才算。列表序号不算。"""
    material = "".join(read).replace(",", "").replace(" ", "")
    return [n for n in dict.fromkeys(_NUMBER.findall(_ORDINAL.sub(" ", answer))) if n.replace(",", "") not in material]


# 说做完了：画面上却还写着「还空着 10 格」「剩余 3 个」—— 没做完就交差，比做不成还糟
_DONE_CLAIM = re.compile(r"(?:都|全|已经?|已)(?:部|都)?(?:完成|做完|填完|填好|拼好|走完|处理完|搞定)"
                         r"|全部正确|全对|通关|完成了|做完了|填完了|拼好了")


_LEFT = re.compile(r"(?:还|仍|尚)(?:有|剩|空着|差|没\S{0,2}|未\S{0,2})?\s*(\d+)\s*(?:格|个|步|处|项|题|条|张|关|块|次)"
                   r"|(?:剩余|剩下|未完成|待完成)[：:\s]*(\d+)")


_FINISHED = re.compile(r"你赢了|完成[！!了]|已完成|通关|全部正确|胜利|大功告成")


def left_on_screen(answer: str, screen: list[str]) -> str:
    """要交差了，画面上却还写着没做完的数（大于 0）：返回那段字，好告诉模型。
    说了「做完了」的一定要核对；没说也核对（回答只有几个字、像「占位」这样的也算交差）。"""
    del answer  # 只要是交差（finish）就核对；照实说没做完的该用 fail
    if any(_FINISHED.search(text) for text in screen):  # 画面上已经写着做成了（「你赢了！」）：「还剩 5 张」是对手的，不是没做完
        return ""
    for text in screen:
        for m in _LEFT.finditer(text):
            if int(m.group(1) or m.group(2)) > 0:
                return m.group(0).strip()
    return ""
