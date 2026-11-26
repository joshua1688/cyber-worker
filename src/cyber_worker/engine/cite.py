"""回答带出处（citations / grounding）：上网查到的网页编号成来源，回答里每个说法后面写 [n]；
程序把编号收掉、列出用到的来源，并核对说法里的数是不是真在标的那个来源里。"""
from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field

MARK = re.compile(r"\s*[\[【［](\d{1,2})[\]】］]")  # 回答里的出处编号：[1] 【2】 ［3］
_LEAD = re.compile(r"(?:\s*[\[【［]\d{1,2}[\]】］])+")  # 一段开头的编号
_SENT = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]*")  # 一句：到句末标点或换行为止
_NUM = re.compile(r"\d+(?:[.:：,]\d+)*")
NOT_FOUND = re.compile(r"没查到|查不到|没找到|找不到|没有.{0,6}(?:信息|资料|结果)")


@dataclass
class Source:
    n: int
    title: str
    url: str
    text: str = ""  # 读到的内容（搜索结果是标题 + 摘要，读过的网页是正文）

    @property
    def site(self) -> str:
        return re.sub(r"^www\.", "", urllib.parse.urlparse(self.url).hostname or "")


@dataclass
class Sources:
    """这件事里查到的来源，按先后编号；同一个网址只编一个号（读了全文就换成全文）。"""
    items: list[Source] = field(default_factory=list)

    def add(self, title: str, url: str, text: str) -> int:
        for s in self.items:
            if s.url == url:
                if len(text) > len(s.text):
                    s.text, s.title = text, title or s.title
                return s.n
        self.items.append(Source(len(self.items) + 1, title, url, text))
        return len(self.items)

    def get(self, n: int) -> Source | None:
        return self.items[n - 1] if 1 <= n <= len(self.items) else None


def strip(answer: str) -> str:
    """去掉出处编号（页面上收进「N 个来源」里）。"""
    return MARK.sub("", answer)


def claims(answer: str) -> list[tuple[str, tuple[int, ...]]]:
    """回答拆成一句句：（去掉编号的句子, 这句标的编号）。编号写在句号后面的也算这一句的。"""
    out: list[tuple[str, tuple[int, ...]]] = []
    for m in _SENT.finditer(answer):
        seg = m.group(0)
        lead = _LEAD.match(seg)
        if lead and out:  # 「……。[2]下一句」：句号后面紧跟的编号是前一句的
            prev, had = out[-1]
            out[-1] = (prev, tuple(dict.fromkeys((*had, *(int(x) for x in MARK.findall(lead.group(0)))))))
            seg = seg[lead.end():]
        nums = tuple(int(x) for x in MARK.findall(seg))
        if text := strip(seg).strip():
            out.append((text, nums))
    return out


def problem(answer: str, sources: Sources) -> str:
    """交差前核对出处，有问题返回要模型改的话，没问题返回空。"""
    if not sources.items:
        return ""
    got = claims(answer)
    if not any(nums for _, nums in got):
        if NOT_FOUND.search(answer) or not any(_NUM.search(t) or len(t) > 12 for t, _ in got):
            return ""  # 说没查到、或者只是一两句客气话：不用标
        return ("这件事查过网：回答里每个从网上查到的说法，后面写上出处编号（工具结果里的 [1] [2]），"
                "只标真在那个来源里看到的；查不到出处的说法删掉或者照实说没查到")
    bad = sorted({n for _, nums in got for n in nums if sources.get(n) is None})
    if bad:
        return f"回答里标的 {'、'.join(f'[{n}]' for n in bad)} 没有这个来源：只用工具结果里给的编号"
    for text, nums in got:
        if not nums:
            continue
        seen = "\n".join(sources.get(n).text for n in nums).replace(",", "")
        missing = [x for x in dict.fromkeys(_NUM.findall(text)) if len(x) >= 2  # 整个数对得上才算（7:00 不算 17:00 里的）
                   and not re.search(rf"(?<![\d.:]){re.escape(x.replace(',', ''))}(?![\d]|[.:]\d)", seen)]
        if missing:
            return (f"「{text[:40]}」里的 {'、'.join(missing)} 在标的来源 {'、'.join(f'[{n}]' for n in nums)} 里找不到："
                    "照来源原文改，或者换成真写着它的来源；都没有就删掉这句或照实说没查到")
    return ""


def cites(answer: str, sources: Sources) -> list[dict]:
    """给页面的出处：回答里标到的来源 {n, title, url, site}，按编号排（点了打开那个网站）。"""
    used = sorted({n for _, nums in claims(answer) for n in nums if sources.get(n) is not None})
    return [{"n": n, "title": s.title, "url": s.url, "site": s.site} for n in used if (s := sources.get(n))]
