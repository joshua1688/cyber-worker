"""学新梗：不认识的上网查出处（look_up），定期看最近流行什么（trending）。查到的由模型整理成梗库的格式。

只收流行的：至少 POPULAR 个网站都讲到，或者 B站有讲它的视频播放量到 HOT_PLAYS。
网上读到的只当资料。整理出来的台词、出处都要真的出现在读到的字里，否则不收：宁可不会，不记错的。
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Sequence

from cyber_worker.engine.fuzzy import normalize
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.planner.prompt import as_data
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.ports.web import SearchResult, WebLookup, WebUnavailable, url_key
from cyber_worker.engine.voice.memes import Meme, closeness, parse

LINE_MAX = 24  # 比这长的不拿去搜：多半不是一句梗，也免得把聊天内容发给搜索引擎
RESULTS = 6
PAGES = 2
PAGE_CHARS = 4000
POPULAR = 2  # 同一句至少这么多个不同的网站讲到才算流行
HOT_PLAYS = 100_000  # 或者 B站上标题带这句的视频，播放最多的那个到这个数
VIDEOS = "https://search.bilibili.com/all?keyword={q}"
TREND_MAX = 6  # 一次最多挑几句新的去查
_PLAYS = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([万亿]?)")
_PRIVATE = re.compile(r"\d{4,}|@|https?:|密码|验证码|身份证|银行卡")

SHAPE = ('{"memes": [{"lines": ["抛梗的那句", "别的写法"], "source": "出自哪里", "scene": "原场景里谁对谁说、什么意思", '
         '"next": "别人接的下一句；没有固定下句就写该以谁的身份怎么接"}]}')
RULES = ("只写资料里真的写到的，不用你自己记得的；资料没说清出处或者怎么接的不要。"
         "骂人很脏的、拿真人的不幸取乐的、色情的、政治的不要。只回一个 JSON 对象：\n"
         + SHAPE + "\n没有合适的就回 {\"memes\": []}。")
ONE = "用户说了一句话，可能是个网络梗或者台词。看下面搜到的资料，弄清它的出处、场景和怎么接，整理成一条。" + RULES
PICK = ("下面是视频网站上讲网络梗的视频标题。挑出别人会直接对你说、你能接上一句或演一下的那种梗（台词、对暗号、口令、固定句式），"
        "单个名词、人名、只有某个游戏或圈子才懂的不要，骂人很脏的、色情的、政治的不要。照标题里的字写那句梗本身，不改字。"
        '只回一个 JSON 对象：{"lines": ["……"]}，没有就回空的列表。')


class NotCovered(WebUnavailable):
    """搜回来的没有一条提到这句：多半是搜索引擎在限流、给了不相干的结果，不算查过，以后再查。"""


def searchable(said: str) -> bool:
    return 2 <= len(normalize(said)) <= LINE_MAX and not _PRIVATE.search(said)


def popular(meme: Meme, sites: dict[str, str], videos: Sequence[tuple[str, int]] = ()) -> bool:
    lines = [normalize(x) for x in meme.lines]
    if any(n >= HOT_PLAYS and any(x in normalize(title) for x in lines) for title, n in videos):
        return True
    return sum(any(x in normalize(text) for x in lines) for text in sites.values()) >= POPULAR


def grounded(raw: object, sites: dict[str, str], said: str = "", videos: Sequence[tuple[str, int]] = ()) -> list[Meme]:
    """有依据、够流行的才留：台词、出处的名字都要在资料里；查的是某一句时，还得就是那一句。"""
    flat = normalize(as_text(sites))
    out = []
    for row in raw.get("memes") or [] if isinstance(raw, dict) else []:
        meme = parse(row) if isinstance(row, dict) and isinstance(row.get("lines"), list) else None
        if meme is None or not any(normalize(x) in flat for x in meme.lines) or not popular(meme, sites, videos):
            continue
        names = re.findall(r"《([^》]+)》", meme.source) or re.split(r"[，。、；（）()\s]+", meme.source)
        if not any(len(normalize(n)) >= 2 and normalize(n) in flat for n in names):
            continue
        if said and not any(closeness(said, x) for x in meme.lines):
            continue
        out.append(meme)
    return out


def as_text(sites: dict[str, str]) -> str:
    return "\n\n".join(sites.values())


def _read(web: WebLookup, results: list[SearchResult]) -> dict[str, str]:
    """网站 → 读到的字（搜索摘要，前 PAGES 个再打开读正文）。"""
    sites: dict[str, str] = {}
    for i, r in enumerate(results):
        text = f"{r.title}\n{r.snippet}"
        if i < PAGES:
            try:
                text += "\n" + web.fetch(r.url, max_chars=PAGE_CHARS).text
            except WebUnavailable:
                pass  # 打不开的只用摘要
        site = url_key(r.url).split("/", 1)[0]
        sites[site] = f"{sites.get(site, '')}\n{text}".strip()
    return sites


def plays_of(text: str) -> int:
    """视频卡片开头的播放量：「9.7万 334 10:08 …」→ 97000。"""
    m = _PLAYS.match(text)
    return int(float(m.group(1)) * {"万": 10_000, "亿": 100_000_000}.get(m.group(2), 1)) if m else 0


def videos_of(web: WebLookup, query: str) -> list[tuple[str, int]]:
    """视频网站上搜到的（标题, 播放量）；打不开是空的。"""
    try:
        got = web.list_page(VIDEOS.format(q=urllib.parse.quote(query)))
    except WebUnavailable:
        return []
    return [(it.title, plays_of(it.text)) for g in got.groups for it in g if "/video/" in it.url]


def look_up(llm: LLM, web: WebLookup, said: str) -> list[Meme]:
    """查一句不认识的梗。说不清、不流行返回空；一条都没搜到抛 NotCovered。"""
    if not searchable(said):
        return []
    sites = _read(web, web.search(f"{said} 什么梗 出处", RESULTS))
    if not any(closeness(said, x) or normalize(said) in normalize(t) for t in sites.values() for x in t.split("\n")):
        raise NotCovered(f"没搜到讲「{said}」的网页")
    raw = ask_json(llm, [Message("system", ONE), Message("user", f"用户说的：{said}\n\n{as_data(as_text(sites))}")],
                   temperature=0, think=False)
    if not isinstance(raw, dict) or not raw.get("memes"):
        return []
    return grounded(raw, sites, said, videos_of(web, f"{said} 是什么梗"))[:1]


def trending(llm: LLM, web: WebLookup, when: str) -> list[str]:
    """最近视频网站上在讲的梗，挑能接的几句（还没查出处）。when：「2026年12月」。"""
    titles = [t for t, _ in videos_of(web, f"梗指南 {when}")]
    if not titles:
        raise WebUnavailable("视频网站没打开")
    raw = ask_json(llm, [Message("system", PICK), Message("user", as_data("\n".join(titles[:40])))],
                   temperature=0, think=False)
    lines = raw.get("lines") if isinstance(raw, dict) else None
    flat = normalize("".join(titles))
    return [x for x in lines if isinstance(x, str) and searchable(x) and normalize(x) in flat] if isinstance(lines, list) else []
