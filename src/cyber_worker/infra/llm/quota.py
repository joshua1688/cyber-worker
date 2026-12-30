"""云端模型说「额度不够」（HTTP 429 / 402）时，读懂是哪一种，说清原因和办法。

谷歌把细节放在 error.details 里：QuotaFailure.violations（超的是哪一项、上限多少）和 RetryInfo（多久以后再来）；
上限没写 = 这个模型不给免费用。别家大多只有一句话，读得出「余额不足」就照说，读不出就当一时太快，等一会儿再问。
"""

from __future__ import annotations

import json
import re

from cyber_worker.engine.ports.llm import LLMQuota

WAIT_MAX = 70.0      # 自动等下一分钟最多等这么久；说要等更久的直接告诉用户
WAIT_DEFAULT = 20.0  # 没说等多久时
_BALANCE = re.compile(r"insufficient[ _](?:quota|balance)|billing|余额|欠费|arrear", re.I)
SWITCH = "到 ⚙ 设置 › 模型服务 换一个模型"


def _details(body: str) -> tuple[str, list[dict]]:
    try:
        got = json.loads(body)
    except ValueError:
        return body, []
    got = got[0] if isinstance(got, list) and got else got
    error = got.get("error") if isinstance(got, dict) else None
    if not isinstance(error, dict):
        return body, []
    details = error.get("details")
    return str(error.get("message") or ""), [d for d in details if isinstance(d, dict)] if isinstance(details, list) else []


def _seconds(text: object) -> float | None:
    m = re.fullmatch(r"([\d.]+)s", str(text or ""))
    return float(m[1]) if m else None


def _wan(n: int) -> str:
    return f"{n / 10000:.1f}".rstrip("0").rstrip(".") + " 万" if n >= 10000 else str(n)


def explain(body: str, model: str, tokens: int, *, retry_after: str | None = None, suggest: str = "",
            status: int = 429) -> LLMQuota:
    """body：服务回的原文；tokens：这一问大约多少词元；suggest：这一家免费额度够用的模型。"""
    name = model.removeprefix("models/")
    message, details = _details(body)
    change = f"{SWITCH}，比如 {suggest}" if suggest and suggest != name else SWITCH
    limits: dict[str, int | None] = {}
    wait = _seconds(f"{retry_after}s") if retry_after else None
    for d in details:
        for v in d.get("violations") or []:
            value = str(v.get("quotaValue") or "")
            limits[str(v.get("quotaId") or "")] = int(value) if value.isdigit() else None
        wait = _seconds(d.get("retryDelay")) or wait
    if limits and not any(limits.values()):
        return LLMQuota(f"「{name}」不能用免费额度，要开通付费才行", f"{change}；或者去谷歌 AI Studio 开通付费。", status=status)
    small = [n for k, n in limits.items() if n and "Token" in k and n < tokens]
    if small:
        return LLMQuota(f"「{name}」的免费额度太小：一次最多 {_wan(min(small))} Token，助手一步要 {_wan(tokens)}左右",
                        f"{change}。", status=status)
    if any("PerDay" in k for k in limits):
        return LLMQuota(f"「{name}」今天的免费额度用完了", f"{change}；或者明天再用。", status=status)
    if not limits and (status == 402 or _BALANCE.search(message)):
        return LLMQuota("这个账号的额度用完了，或者没有余额",
                        "去模型服务商的网站看看余额；也可以到 ⚙ 设置 › 模型服务 换一家。", status=status)
    wait = WAIT_DEFAULT if wait is None else wait + 1
    return LLMQuota(f"「{name}」用得太快，超过了每分钟的额度", f"等一两分钟再试；常这样的话，{change}。",
                    wait=wait if wait <= WAIT_MAX else None, status=status)
