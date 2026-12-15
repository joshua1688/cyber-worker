"""扫码登录拿不准时问看图模型（Set-of-Mark）：窗口截图上已经标好 1…n 号二维码，问哪个是登录码、
现在是什么状态（正常 / 过期 / 已扫）、要换新码该点哪儿。程序平时自己判断，只在读不出、认不准时问这一次。"""
from __future__ import annotations

from dataclasses import dataclass

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMTooLong, LLMUnavailable, Message

WAIT = 60
STATES = ("正常", "过期", "已扫")

ASK = ("这是一个窗口的截图，上面用彩色框和号码标出了 {n} 个二维码。用户要用手机扫码登录这个网站或程序。\n"
       "1. 哪个号码是登录用的码？（「下载 App」「关注公众号」「联系客服」这类码不是）都不是就写 null。\n"
       "2. 登录码现在的状态：\n"
       "   - 正常：能扫\n"
       "   - 过期：已失效、超时、变灰、盖着刷新图标之类，要换一张才能扫\n"
       "   - 已扫：已经扫过，等用户在手机上确认（码变淡或被盖住、上面的字叫人到手机上确认，就算已扫）\n"
       "   看不出写 null。\n"
       "3. 状态是过期时，要换新码该点的地方（刷新按钮、写着刷新的字，或者码本身），"
       "按图片宽高的千分比（0–1000）框出来，左上角是 0,0；不是过期写 null。\n"
       "只回一个 JSON 对象：{{\"login\": 号码或 null, \"state\": \"正常\" / \"过期\" / \"已扫\" / null, "
       "\"refresh\": [左, 上, 右, 下] 或 null}}")


@dataclass(frozen=True)
class Verdict:
    login: int | None                  # 第几个是登录码（1 开始）；都不是 None
    state: str | None                  # STATES 之一；看不出 None
    refresh: tuple[float, float, float, float] | None  # 要换码该点的框（0–1 比例）


def judge(llm: LLM, png: bytes, n: int) -> Verdict | None:
    """问一次；问不到、回的不像样回 None。"""
    try:
        raw = ask_json(llm, [Message("user", ASK.format(n=n), images=(png,))],
                       temperature=0.1, think=False, max_seconds=WAIT)
    except (LLMTooLong, LLMUnavailable):
        return None
    if not isinstance(raw, dict):
        return None
    login = raw.get("login")
    login = int(login) if isinstance(login, int | float) and 1 <= int(login) <= n else None
    state = raw.get("state") if raw.get("state") in STATES else None
    return Verdict(login, state, _box(raw.get("refresh")) if state == "过期" else None)


def _box(box) -> tuple[float, float, float, float] | None:
    if not (isinstance(box, list) and len(box) == 4 and all(isinstance(v, int | float) for v in box)):
        return None
    x0, y0, x1, y1 = (min(1000.0, max(0.0, float(v))) / 1000 for v in box)
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None
