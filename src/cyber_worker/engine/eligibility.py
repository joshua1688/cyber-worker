"""几种做法比能拿多少时，逐个核对够不够最低条件（eligibility check）：年限、金额、分数、天数，能比大小的都算。

门槛可能逐年变：同一份回答里，有的做法办得早、有的办得晚，要各按各的那一年比。
模型只把条件和每种做法有多少摘出来，哪一年办、要多少、够不够都由程序算。
"""
from __future__ import annotations

import datetime
import math
import re
from dataclasses import dataclass
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMError, LLMTooLong, LLMUnavailable, Message
from cyber_worker.engine.voice import entitlement

SECONDS = 45.0  # 做法多的要写七八百字：太短会写到一半掐断，等于没核对
ANSWER_MAX = 9000
SHOWN = 4
ASK = Path(__file__).parent / "prompts" / "eligibility.md"
_BORN = re.compile(r"(19\d\d|20\d\d)\s*年\s*(?:\d{1,2}\s*月\s*)?(?:\d{1,2}\s*[日号]\s*)?(?:出?生|的?人)")
_CAP = re.compile(r"预算|以内|不超过|最多|最高|封顶|上限|不到")   # 说的是不能超过，不是最少要
_SAID_NO = re.compile(r"领不了|拿不到|不够|不能领|没资格|不符合")


@dataclass(frozen=True)
class Gate:
    base: float
    unit: str = ""
    since: int = 0
    step: float = 0.0
    most: float = math.inf
    now: float | None = None
    at: int = 0  # 抄的就是这一年要多少（「2035 年要 18 年」）：更早办的不拿它比

    def need(self, year: int) -> float:
        """那一年办，最少要多少。"""
        if not self.since or not self.step or year < self.since:
            return self.base
        return min(self.most, self.base + self.step * (year - self.since + 1))


def _flat(text: str) -> str:
    return re.sub(r"[\s*|「」]+", "", text)


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def _written(value: float, answer: str) -> bool:
    """这个数在回答里写着：「2 万」也算写了 20000。"""
    plain = answer.replace(",", "")
    return any(re.search(rf"(?<![\d.]){re.escape(s)}(?![\d.]*\d)", plain)
               for s in (f"{value:.10g}", f"{value / 1e4:.10g}") if s != "0")


def _rises_by(step: float, unit: str, answer: str) -> bool:
    """「每年加多少」真这么写着：半年也会写成 6 个月。"""
    said = [rf"{step:g}\s*{re.escape(unit)}"] + ([rf"{step * 12:g}\s*个月"] if unit == "年" else [])
    return bool(re.search(rf"每(?:过)?一?年[^，。；\n\d]{{0,8}}(?:{'|'.join(said)})", answer.replace("*", "")))


def _is_ceiling(base: float, answer: str) -> bool:
    """回答里说的是「一年年涨到这个数」。"""
    number = re.escape(f"{base:g}")
    return bool(re.search(rf"(?:涨|加|升|提高|增加|延长|上调)[到至]\s*{number}(?![\d.])", answer.replace("*", "")))


def _gate(raw: object, answer: str) -> Gate | None:
    """模型摘的规则：引的字真在回答里、那个数也写在回答里才算。"""
    if not isinstance(raw, dict) or not (base := _number(raw.get("base"))):
        return None
    quote = _flat(str(raw.get("quote") or ""))
    if _CAP.search(quote) or len(quote) < 4 or quote not in _flat(answer) or not _written(base, answer):
        return None
    unit = str(raw.get("unit") or "").strip()[:4]
    since, step, most, now = (_number(raw.get(k)) for k in ("since", "step", "max", "now"))
    years = {int(y) for y in re.findall(r"(20\d\d)年", quote)}
    if since and len(years) == 1 and (at := max(years)) > since:
        return Gate(base, unit, now=now, at=at)
    if (since and most and base >= most) or _is_ceiling(base, answer):  # 哪年涨到头不知道：拿它比会冤枉办得早的
        return None
    if since and str(int(since)) in answer:
        capped = most if most and most > base and _written(most, answer) else 0.0
        if not step or not capped or not _rises_by(step, unit, answer):  # 每年加多少、加到多少没写清：只知道那年起比原来高
            return Gate(base, unit, int(since), now=now)
        return Gate(base, unit, int(since), step, capped, now)
    return Gate(base, unit, now=now)


def _too_soon(gate: Gate, have: float, year: float, today: datetime.date) -> str:
    """按年、按月攒的条件：到那年为止，从现在起一天不断也攒不到这么多。"""
    per_year = {"年": 1, "个月": 12, "月": 12}.get(gate.unit)
    if per_year is None or gate.now is None or year < today.year:
        return ""
    most = gate.now + (year - today.year + 1) * per_year  # 当年也算满一年：宽一点，不冤枉
    return (f"现在才 {gate.now:g} {gate.unit}，到 {int(year)} 年最多 {most:g} {gate.unit}，凑不够 {have:g} {gate.unit}"
            if have > most else "")


def unfit(request: str, answer: str, raw: dict, today: datetime.date | None = None) -> list[str]:
    """条件不够却写了能拿多少的做法，每种一句。"""
    listed, rows = raw.get("gates"), raw.get("options")
    gates = [_gate(g, answer) for g in listed] if isinstance(listed, list) else []
    if not any(gates) or not isinstance(rows, list):
        return []
    born = _BORN.search(request)
    flat, out = _flat(answer), []
    for x in rows:
        if not isinstance(x, dict) or not isinstance(n := x.get("gate"), int) or not 1 <= n <= len(gates) \
                or (gate := gates[n - 1]) is None:
            continue
        name, have, age, year = str(x.get("name") or "").strip(), *(_number(x.get(k)) for k in ("have", "age", "year"))
        if not _flat(name) or _flat(name) not in flat or have is None:
            continue
        line = next((ln for ln in answer.splitlines() if _flat(name) in _flat(ln)), "")
        if _SAID_NO.search(line):
            continue
        if born and age:
            year = int(born[1]) + math.floor(age)
        if not year:
            if gate.since or gate.at:  # 门槛在变，又不知道哪年办：比不了
                continue
            year = 0
        if year < gate.at:
            continue
        if late := _too_soon(gate, have, year, today or datetime.date.today()):
            out.append(f"「{name.strip('* ')}」{late}")
        elif gate.since and not gate.step and year >= gate.since and have <= gate.base:
            out.append(f"「{name.strip('* ')}」{int(year)} 年办，{gate.since} 年起门槛已经比 {gate.base:g} {gate.unit}高："
                       "查清那年要多少")
        elif have < (need := gate.need(int(year))):
            when = f"{int(year)} 年办，那年" if year else ""
            out.append(f"「{name.strip('* ')}」{when}最少要 {need:g} {gate.unit}，这种做法只有 {have:g} {gate.unit}")
    return out


def flaw(llm: LLM | None, request: str, answer: str, today: datetime.date | None = None) -> tuple[str, str] | None:
    """（要模型改的话，没改成时告诉用户的话）；不是问能拿多少、都够、问不到模型是 None。"""
    if llm is None or not entitlement.compares(request, answer):
        return None
    ask = ASK.read_text(encoding="utf-8").format(today=today or datetime.date.today(), request=request,
                                                 answer=answer[:ANSWER_MAX])
    try:
        raw = ask_json(llm, [Message("user", ask)], retries=0, temperature=0, think=False, max_seconds=SECONDS)
    except (LLMTooLong, LLMUnavailable, LLMError):
        return None
    if not (short := unfit(request, answer, raw or {}, today)[:SHOWN]):
        return None
    return (f"有的做法条件不够，拿不到：{'；'.join(short)}。这几种写明「拿不到，差多少」，能拿多少的数去掉；"
            "提到它们的比较、差多少、结论一起改，用户要比几种，就换成够条件的，还给他几种来比",
            f"{'；'.join(short)}，写的数拿不到")
