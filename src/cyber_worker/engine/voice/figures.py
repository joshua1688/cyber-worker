"""数字交给程序算（program-aided calculation）：模型口算时间差、合计常常出错，错一个数整篇跟着错。

- spans：用户话里前后两个钟点、两个日期隔多久，问之前就算好写给模型。
- wrong_sums：模型列在 sums 里的算式，程序重算一遍，对不上的告诉它正确的数。
- strays：另起的一件事里，出现了只在前面对话里有的数字，多半是把上一件事的东西带了进来。
"""
from __future__ import annotations

import ast
import operator
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from itertools import pairwise

_DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"两": 2, "〇": 0}
_NUM = r"(?:\d{1,2}|[一二两三四五六七八九]?十[一二三四五六七八九]?|[零〇一二两三四五六七八九])"
_HALF = r"(?P<half>凌晨|早上|早晨|清晨|上午|中午|下午|傍晚|晚上|夜里|半夜|今晚|昨晚|明晚|今早|明早)?"
_CLOCK = re.compile(_HALF + r"\s*(?:(?P<h24>[01]?\d|2[0-3])[:：](?P<m24>[0-5]\d)(?!\d)|"
                    rf"(?<![第这那几有零〇一二两三四五六七八九十\d.])(?P<h>{_NUM})点(?!\d*\s*[%％])"
                    rf"(?:(?P<halfpast>半)|(?P<quarter>[一三])刻|(?P<m>\d{{2}}(?![\d个])|{_NUM}(?=分)|[二三四五]十[一二三四五六七八九]?(?!个))分?|(?P<sharp>钟|整|多))?"
                    r"(?!建议|意见|原因|理由|要求|注意|区别|好处|心得|东西|儿))")
_DATE = re.compile(r"(?:(?P<y>20\d\d)\s*[年/.-]\s*)?(?P<m>1[0-2]|0?[1-9])\s*月\s*(?P<d>3[01]|[12]\d|0?[1-9])\s*[日号]")
_LATE = ("中午", "下午", "傍晚", "晚上", "今晚", "昨晚", "明晚")
_HEADING = re.compile(r"^#{1,6}\s|^\*\*.*\*\*[:：]?$|[:：]$")  # 小标题：井号、整行加粗、冒号结尾
_NOT_GUESSED = re.compile(r"[不没未别]\S{0,2}估|低估|高估|评估")
SPANS_MAX = 3
HALF_DAY = 12 * 60
_PLANNED = re.compile(r"说好|约好|约的|约了|原定|本来|原本|应该|规定|计划|通知")  # 后面跟着的是原本定的那个时间
_RANGE = re.compile(r"[点分半钟刻\d]\s*(?:到|至|[-–—~～])\s*(?:第二天|次日)?[早晚上下中凌明\d一二两三四五六七八九十]|"
                    r"上班|下班|放学|开门|关门|打烊|营业|睡|起床?")  # 说的是一段时间，隔得再远也是从前往后
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_ANY_NUMBER = re.compile(r"\d+(?:\.\d+)?|[一二两三四五六七八九十百千万半]+(?=[点块元个天月年岁人周小分斤字条份次])")
SUMS_ASK = ("answer 里你自己算出来的数（合计、差多少、几天、平均），先列在 answer 前面的 `sums` 里："
            "[{\"calc\": \"120+80*2\", \"is\": 280}]，只写数字和加减乘除。answer 里的数和它一致；本来不用算的别为这个去算。")
# 一定是指回前面的；「改了」「换过」是在说做过的事，「排前面」「放上面」说的是顺序，都不算
_BACK = re.compile(r"^（引用|刚才|刚刚|之前|上次|(?<![排放写])(?:上面|前面)|接着|继续|照旧|"
                   r"[改换](?![了过])|第[一二三四五六七八九十\d]+[条个份]")
# 多半是指回前面的：一长段话的后半截里常常只是「再说说…」「它…」这种顺着往下讲
_MAYBE = re.compile(r"还是|再|另外|那[一二两三四五六七八九十几\d]*[个份条家天篇张集部段]|^那|它")
_THIS = re.compile(r"这[一二两三四五六七八九十几\d]*[个份条家篇张集部段]")
_GIVEN = re.compile(r"[：:]\s*(?!//)\S.{2,}$", re.S)  # 「看看这个项目多少钱：种一颗牙」：这个指的就在这句里
_OPENING = 24  # 长的话里，含糊的指代只看开头这么多字
_LONG = 60
ALONE_FROM = 24  # 一句话至少这么长、又没有指回前面的字眼，才算自己说得完整的新一件事


@dataclass(frozen=True)
class _Clock:
    said: str             # 原话
    minute: int           # 从零点起多少分钟
    sure: bool            # 说清了是上半天还是下半天
    at: tuple[int, int]   # 在话里的位置

    @property
    def shown(self) -> str:
        return f"{self.minute // 60 % 24}:{self.minute % 60:02d}"


def _number(s: str) -> int:
    if s.isdigit():
        return int(s)
    if "十" in s:
        tens, _, ones = s.partition("十")
        return _DIGITS.get(tens, 1) * 10 + _DIGITS.get(ones, 0)
    return _DIGITS[s]


def _clocks(text: str) -> list[_Clock]:
    out = []
    for m in _CLOCK.finditer(text):
        half = m["half"] or ""
        hour = _number(m["h24"] or m["h"])
        if hour > 24 or (m["h"] == "一" and not (half or m["halfpast"] or m["quarter"] or m["m"] or m["sharp"])):
            continue  # 「快一点」「早一点」不是钟点
        minute = (int(m["m24"]) if m["m24"] else 30 if m["halfpast"] else _number(m["quarter"]) * 15 if m["quarter"]
                  else _number(m["m"]) if m["m"] else 0)
        if half in _LATE and hour < 12 and not (half == "中午" and hour >= 10):
            hour += 12
        out.append(_Clock(m.group(0).strip(), hour * 60 + minute, bool(half) or hour > 12 or bool(m["m24"]), m.span()))
    return out


def _length(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    text = (f"{h} 小时" if h else "") + (" " if h and m else "") + (f"{m} 分钟" if m else "")
    return text + (f"（{minutes} 分钟）" if h else "")


def _gap(text: str, a: _Clock, b: _Clock) -> int:
    """前后两个钟点隔多少分钟；说不准先后的（隔得太远、话里又看不出是一段时间）是 0。
    没说上午下午的，按 12 小时里最近的那个算；后说的是「原本说好的」那个，就倒过来算。"""
    around = 24 * 60 if a.sure and b.sure else HALF_DAY
    if _PLANNED.search(text[a.at[1]:b.at[0]]):
        a, b = b, a
    gap = (b.minute - a.minute) % around
    return gap if gap <= HALF_DAY / 2 or _RANGE.search(text) else 0


def spans(text: str, today: date | None = None) -> list[str]:
    """用户话里挨着的两个钟点、两个日期隔多久，一条一句。"""
    out = []
    for a, b in pairwise(_clocks(text)):
        if gap := _gap(text, a, b):
            out.append(f"{a.said}（{a.shown}）和{b.said}（{b.shown}）隔 {_length(gap)}")
    days: list[tuple[str, date]] = []
    for m in _DATE.finditer(text):
        try:
            year = int(m["y"]) if m["y"] else days[-1][1].year if days else (today or date.today()).year
            day = date(year, int(m["m"]), int(m["d"]))
            if days and not m["y"] and day < days[-1][1]:
                day = day.replace(year=year + 1)
        except ValueError:
            continue
        days.append((m.group(0), day))
    out += [f"{a}到{b}相差 {(y - x).days} 天" for (a, x), (b, y) in pairwise(days) if y != x]
    return out[:SPANS_MAX]


def wants_sums(text: str) -> bool:
    """话里有数，才请模型把算式列出来。"""
    return bool(_ANY_NUMBER.search(text))


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _value(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _value(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_value(node.left), _value(node.right))
    raise ValueError("只算加减乘除")


def wrong_sums(sums: object) -> list[str]:
    """算错的式子，附上正确的数。看不懂的式子跳过。"""
    out = []
    for one in sums if isinstance(sums, list) else ():
        if not isinstance(one, dict):
            continue
        calc = str(one.get("calc") or "").replace("×", "*").replace("÷", "/").replace("，", "").strip()
        said = _NUMBER.search(str(one.get("is") if one.get("is") is not None else ""))
        if not said or len(calc) > 200:
            continue
        try:
            right = _value(ast.parse(calc, mode="eval"))
        except (ValueError, SyntaxError, ZeroDivisionError, RecursionError):
            continue
        if abs(abs(right) - float(said.group(0).replace(",", ""))) > max(0.5, abs(right) * 0.01):  # 四舍五入不算错
            out.append(f"{calc} 应该是 {right:.10g}，不是 {said.group(0)}")
    return out


def stands_alone(text: str) -> bool:
    """这句自己就说完整了，没有指回前面：多半是另起的一件事。"""
    if len(text) < ALONE_FROM or _BACK.search(text):
        return False
    head = text[:_OPENING] if len(text) >= _LONG else text
    return not _MAYBE.search(head) and (not _THIS.search(head) or bool(_GIVEN.search(text)))


def strays(text: str, answer: str, before: Iterable[str]) -> list[str]:
    """answer 里只在前面对话出现过的数字（两位以上）；这句在接着前面说的不查。"""
    if not stands_alone(text):
        return []
    old = {n for b in before for n in _NUMBER.findall(b)}
    said = set(_NUMBER.findall(text))
    return list(dict.fromkeys(n for n in _NUMBER.findall(answer) if len(n) >= 3 and n in old and n not in said))


def misread_clocks(text: str, answer: str) -> str:
    """用户给的钟点在 answer 里抄错了：给的有一个没写，却冒出一个用户没说过的。没有是空的。"""
    given = {c.minute % HALF_DAY: c for c in _clocks(text)}
    wrote = {c.minute % HALF_DAY: c for c in _clocks(answer)}
    lost, new = [c for m, c in given.items() if m not in wrote], [c for m, c in wrote.items() if m not in given]
    if len(given) < 2 or not lost or not new or len(lost) == len(given):
        return ""
    return f"用户说的是{lost[0].said}（{lost[0].shown}），你写成了{new[0].said}"


_ITEM = re.compile(r"^\s*(?:\d+[.、)]|[-•*])\s*(.+)$", re.M)
_AMOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*(分钟|小时|元|块|天)(?:\s*[×xX*]\s*(\d+))?")
_TOTAL = re.compile(r"(?:合计|总计|总共|一共|共计|加起来)[^\d\n]{0,6}(\d+(?:\.\d+)?)\s*(分钟|小时|元|块|天)")


def wrong_total(answer: str) -> str:
    """清单里每条一个数、最后写了合计，加起来却不是那个数。没有是空的。"""
    said = _TOTAL.search(answer)
    items = [m for line in _ITEM.findall(answer) if not _TOTAL.search(line) and (m := _AMOUNT.search(line))]
    if not said or len(items) < 3 or any(m[2] != said[2] for m in items):
        return ""
    total = sum(float(m[1]) * int(m[3] or 1) for m in items)
    return "" if abs(total - float(said[1])) < 0.5 else f"各条加起来是 {total:.10g} {said[2]}，合计写的却是 {said[1]}"


def same_clock(shown: str, sentence: str, source: str) -> bool:
    """句子里的钟点 shown（「7:30」）在来源里换了写法（「19:30」「晚上七点半」）：是同一个时刻就算有出处。
    句子没说上午下午的，要来源里原样是这个时刻。"""
    mine = [c for c in _clocks(sentence) if shown.replace("：", ":") in c.said.replace("：", ":")]
    if not mine:
        return False
    there = {c.minute for c in _clocks(source)}
    late = any(w in sentence for w in _LATE)
    return any(c.minute in there or (late and c.minute < HALF_DAY and c.minute + HALF_DAY in there) for c in mine)


_ROW = re.compile(r"^\s*(?:\||[-•*]\s|\d+[.、)]\s).*$", re.M)
_SUM_ROW = re.compile(r"合计|总计|总共|一共|共计|总花费|加起来")
_SPREAD = re.compile(r"(\d+(?:\.\d+)?)(?:\s*(?:[-–—~～]|到|至)\s*(\d+(?:\.\d+)?))?")
SUM_NEAR = 0.1  # 「大概 260」这样取了整的合计，差这么多以内算对得上


def estimated(answer: str) -> str:
    """回答里照直说了是估的那些行（行里写着「估」，或者归在写着「估」的小标题底下，到空行为止）：里面的数没有出处是应该的。"""
    out, under = [], False
    for line in answer.split("\n"):
        text = line.strip()
        if not text:
            under = False
            continue
        said = "估" in text and not _NOT_GUESSED.search(text)
        if said and _HEADING.search(text):
            under = True
        if said or under:
            out.append(text)
    return "\n".join(out)


def added_up(answer: str) -> set[str]:
    """表格、清单里合计那一行的数，是上面各行（取每行最后一个数，或「80–100」这样的一段）加出来的：
    这些数不用在读到的内容里找得到。合计对不上的不算。"""
    lows, highs, rows = 0.0, 0.0, 0
    for line in _ROW.findall(answer):
        found = _SPREAD.findall(re.sub(r"^\s*\d+[.、)]\s", "", line))
        if not found:
            continue
        low, high = float(found[-1][0]), float(found[-1][1] or found[-1][0])
        if _SUM_ROW.search(line):
            fits = all(abs(a - b) <= b * SUM_NEAR for a, b in ((low, lows), (high, highs)))
            return {n for n in found[-1] if n} if rows >= 2 and fits else set()
        lows, highs, rows = lows + low, highs + high, rows + 1
    return set()
