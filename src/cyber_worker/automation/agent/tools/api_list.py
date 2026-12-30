"""读列表时接口优先（API-first list extraction）：边滚边看抓包，认出「画面上这张列表就是某个接口返回的」
（屏上读到的几条按正文开头对得上），就不再一屏屏滚，整张列表从接口拿；接口说后面还有就照它翻页接着要。
网站不认（签名校验、要登录）、对不上任何接口、没开抓包：返回 None，read_all 照旧滚着读。

接口的一条条变成 read_all 的 run.feed（who / text / time / parent 序号 / likes / replies / avatar），
卡片、show 的 read 积木、「看过的内容」都照用；画面上读到的那几条用来核对。"""

from __future__ import annotations

import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime

from cyber_worker.automation.netcap import merge, paging, replay, sites
from cyber_worker.automation.netcap.model import Row, header

MATCH_MIN = 3        # 屏上至少这么多条对上接口，才认定是它（屏上不到这么多就要全对上，且至少 2 条）
CHECK_GAP = 1.0      # 秒：两次对照之间至少隔这么久（每屏都对太费）
PAGES_MAX = 20       # 接着要最多这么多页
ALL_LIMIT = 1000     # 没说要几条（读全部）时最多拿这么多
CONTENT = {"comment", "post", "message", "article", "video", "product"}  # 用户列表、设置项这些不算一张内容列表


@dataclass
class ApiFeed:
    rows: list[Row]                 # 这个接口在这件事里抓到的各页（先后顺序）
    items: list[dict]               # 接口认出的一条条（去重，接口给的顺序）
    matched: int                    # 屏上几条对上了
    screen: int                     # 屏上读到几条
    fetched: int = 0                # 接着要了几页
    stop: str = ""                  # 接着要停下的原因
    total: int | None = None        # 接口说的总数
    more: bool = False              # 接口还有没拿的
    feed: list[dict] = field(default_factory=list)
    bounded: bool = False  # 按时间读的：留下的是那段时间里的全部


def _api_key(row: Row) -> tuple[str, str, str]:
    parts = urllib.parse.urlsplit(row.url)
    return row.method.upper(), parts.netloc.lower(), parts.path


def _item_key(it: dict) -> str:
    key = str(it.get("id") or "")
    return key if key and not key.startswith("$") else f"{it.get('who')}|{str(it.get('text'))[:40]}"


def _distinct(items: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out = []
    for it in items:
        k = _item_key(it)
        if k not in seen:
            seen.add(k)
            out.append(it)
    return out


def _page_key(url: str) -> tuple:
    """哪个网页：主机、路径、查询参数（去掉跟踪用的）。"""
    from cyber_worker.automation.media.video_fetch import TRACKING
    u = urllib.parse.urlsplit(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(u.query) if not TRACKING.match(k)]
    return u.netloc.lower(), u.path.rstrip("/"), tuple(sorted(query))


def _asked_from(netcap, row: Row) -> tuple:
    """这次请求是哪个网页发的：网页本身就是它自己，接口看 Referer（有的网站只给到域名）。"""
    if row.kind == "document":
        return _page_key(row.url)
    d = netcap.store.detail(row.id)
    return _page_key(header(d["req_headers"], "referer") if d else "")


def _split(netcap, rows: list[Row]) -> list[list[Row]]:
    """同一个接口的各次请求 → 一张张列表：翻页位置又回到这张的起点，就是另起了一张（换了一个视频、换了排序、刷新了）；
    请求里看不出翻页字段的，发请求的网页换了才算另一张。不分开的话，下一个视频的评论前面会接着上一个视频的。"""
    if len(rows) < 2:
        return [rows]
    out: list[list[Row]] = []
    start: tuple = ()
    for r in rows:
        post = r.method.upper() != "GET"
        d = netcap.store.detail(r.id) if post else None
        at = paging.position(r.url, netcap.request_of(r.id) if post else None,
                             header(d["req_headers"], "content-type") if d else "")
        page = _asked_from(netcap, r)
        again = at == start[0] if out and (at or start[0]) else bool(out) and page != start[1]
        if not out or again:
            out.append([])
            start = (at, page)
        out[-1].append(r)
    return out


def _here(netcap, groups: list, page_url: str) -> list:
    """只留现在这个网页要来的列表；一张都认不出是它要的（Referer 只给到域名）就原样返回。"""
    now = _page_key(page_url)
    return [g for g in groups if any(_asked_from(netcap, r) == now for r in g[0])] or groups


def _groups(netcap, site: str, since: float, split: bool = True) -> list[tuple[list[Row], list[dict]]]:
    """这件事里这个网站的一张张内容列表（连网页本身）：(各页, 认出的一条条)。同一个方法 + 地址路径算一个接口；
    split=False 不再细分（找楼中楼接口的规律要看它的几次请求）。"""
    # 网页本身也算：论坛（V2EX、贴吧、豆瓣…）的回复直接写在 HTML 里，没有单独的接口
    rows = [r for r in netcap.since(since, site) if r.items and r.kind in ("api", "other", "document")
            and r.content in CONTENT and r.status < 400]
    by_key: dict[tuple, list[Row]] = {}
    for r in rows:
        by_key.setdefault(_api_key(r), []).append(r)
    out = []
    for group in (g for all_ in by_key.values() for g in (_split(netcap, all_) if split else [all_])):
        items = [it for r in group for it in netcap.store.items(exchange_id=r.id, limit=5000)]
        out.append((group, _distinct(items)))
    return out


def _matched(screen: list[dict], items: list[dict]) -> int:
    """屏上几条对得上接口里的（按正文开头，名字对得上或屏上没名字）。"""
    copy = [dict(f) for f in screen]
    merge.with_api(copy, items)
    return sum(1 for f in copy if f.get("api"))


def find(netcap, page_url: str, since: float, screen: list[dict]) -> ApiFeed | None:
    """屏上读到的这几条是哪个接口的：对上最多、又够数的那个；没有就 None。"""
    if netcap is None or not getattr(netcap, "running", False) or not page_url:
        return None
    texted = [f for f in screen if len(str(f.get("text") or "")) >= merge.HEAD_MIN]
    need = min(MATCH_MIN, max(2, len(texted)))
    if len(texted) < 2:
        return None
    netcap.flush(0.5)
    site = sites.site_of(sites.host_of(page_url))
    best: ApiFeed | None = None
    for rows, items in _groups(netcap, site, since):
        n = _matched(texted, items)
        if n >= need and (best is None or n >= best.matched):  # 一样多就要新的
            best = ApiFeed(rows=rows, items=items, matched=n, screen=len(texted))
    return best


def _template(netcap, rows: list[Row], items: list[dict]) -> tuple[Row, str, str, tuple] | None:
    """回复接口的模板：请求里哪个字段的值正好是这批回复的上级 id（comment_id=c1 → 回复都挂在 c1 下）。
    几页都对得上同一个字段才算；返回 (模板那一页, 在哪, 字段名, 路径)。"""
    by_row: dict[str, set[str]] = {}
    for it in items:
        if it.get("parent") and not str(it["parent"]).startswith("$"):
            by_row.setdefault(str(it.get("exchange")), set()).add(str(it["parent"]))
    found: tuple | None = None
    for r in rows:
        ups = by_row.get(r.id)
        if not ups or len(ups) != 1:
            continue
        up = next(iter(ups))
        d = netcap.store.detail(r.id)
        if d is None:
            return None
        body = netcap.request_of(r.id)
        hit = next(((w, k, path) for w, k, v, path in paging.fields_of(r.url, body, header(d["req_headers"],
                    "content-type")) if v == up), None)
        if hit is None or (found is not None and found[2] != hit[1]):
            return None
        found = found or (r, *hit)
    return found


def _thread(netcap, tpl: tuple[Row, str, str, tuple], parent: str, cap: int) -> list[dict] | None:
    """照模板要一楼的回复（换上这一楼的 id，后面还有就接着翻）。网站不认、会改东西：None。"""
    row, where, key, path = tpl
    d = netcap.store.detail(row.id)
    body = netcap.request_of(row.id)
    mime = header(d["req_headers"], "content-type") if d else ""
    if d is None or replay.refused(d["method"], d["url"], body, mime):
        return None
    swap = paging.Paging(more=True, total=None, got=0, param=key, next_value=parent, where=where, path=path)
    url, sent = paging.next_request(d["url"], body, swap)
    ex = replay.send(d["method"], url, d["req_headers"], sent)
    c = netcap.captured(ex)
    netcap.store.put(c)
    if ex.error or ex.status >= 400 or not c.items:
        return None
    got = [{**it, "parent": it.get("parent") or parent} for it in c.items]
    if len(got) < cap:
        more, _, _ = netcap.fetch_more(ex.id, 5, cap - len(got), pause=THREAD_PAUSE)
        got += [{**it, "parent": it.get("parent") or parent} for it in more]
    return got


def threads(netcap, api: ApiFeed, page_url: str, since: float, cap: int, stop=lambda: False) -> int:
    """楼里没给全的回复（接口说这楼有 N 条、拿到的不到 N）：照抓到的回复接口一楼楼要来，接在那一楼后面。
    只补回复不超过 cap 条的楼（和 read_all 的 replies 一样）。返回补了几楼。"""
    if cap <= 0:
        return 0
    mine = {r.id for r in api.rows}
    groups = _groups(netcap, sites.site_of(sites.host_of(page_url)), since, split=False)
    tpl = next((t for rows, items in groups if not mine & {r.id for r in rows}
                and (t := _template(netcap, rows, items)) is not None), None)
    if tpl is None:
        return 0
    have: dict[str, int] = {}
    for it in api.items:
        if it.get("parent"):
            have[str(it["parent"])] = have.get(str(it["parent"]), 0) + 1
    want = [it for it in api.items if not it.get("parent") and it.get("id")
            and (it.get("replies") or 0) > have.get(str(it["id"]), 0) and (it.get("replies") or 0) <= cap]
    filled = 0
    for top in want[:THREADS_MAX]:
        if stop():
            break
        got = _thread(netcap, tpl, str(top["id"]), cap)
        if got is None:
            break  # 网站不认：后面的楼也一样，不再试
        at = max(i for i, it in enumerate(api.items) if it is top or str(it.get("parent")) == str(top["id"]))
        api.items[at + 1:at + 1] = [it for it in got if _item_key(it) not in {_item_key(x) for x in api.items}]
        filled += 1
        time.sleep(THREAD_PAUSE)
    return filled


def stamp(at: str) -> float | None:
    """接口里的时间（ISO，带不带时区都有；不带的按本机时区）→ 时间戳。"""
    try:
        return datetime.fromisoformat(at).timestamp() if at else None
    except ValueError:
        return None


def older_than(items: list[dict], cutoff: float) -> bool:
    """已经翻到比 cutoff 早的了（看最外层的条；楼中楼可能比楼晚）。"""
    return any((t := stamp(str(it.get("at") or ""))) is not None and t < cutoff
               for it in items if not it.get("parent"))


def not_before(items: list[dict], cutoff: float) -> list[dict] | None:
    """不早于 cutoff 的那些楼（连同它们的回复）；最外层的条有一半没写时间就分不出：None（照旧滚着读）。"""
    tops = [it for it in items if not it.get("parent")]
    if not tops or sum(stamp(str(it.get("at") or "")) is None for it in tops) * 2 > len(tops):
        return None
    keep = {str(it.get("id")) for it in tops if (stamp(str(it.get("at") or "")) or 0) >= cutoff}
    return [it for it in items if (not it.get("parent") and str(it.get("id")) in keep and
                                   (stamp(str(it.get("at") or "")) or 0) >= cutoff)
            or (it.get("parent") and str(it["parent"]) in keep)]


def complete(netcap, api: ApiFeed, limit: int | None, stop=lambda: False, cutoff: float | None = None) -> bool:
    """接口还有就照它接着要，到够数、到头、或网站不认为止。返回拿全了没有：够了要的条数，或接口明说到头了；
    看不出翻页、网站不认就是没拿全（read_all 接着滚着读）。cutoff（按时间读，新的在前的列表）：翻到比它早的就够了，
    只留不早于它的；接口里的条没写时间就分不出，算没拿全。"""
    if cutoff is not None and not _complete_since(netcap, api, limit, stop, cutoff):
        return False
    if cutoff is not None:
        return True
    want = limit or ALL_LIMIT
    last = api.rows[-1]
    p = netcap.paging_of(last)
    api.total = p.total if p else None
    if len(api.items) >= want:
        api.more = bool(p and p.more)
        return True
    if p is None:  # 看不出翻页：不知道是不是全部
        api.more = True
        return False
    if not p.more:
        return True
    if not p.param:
        api.more = True
        return False
    per = max(p.got, 1)
    pages = min(PAGES_MAX, (want - len(api.items)) // per + 2)
    got, done, why = netcap.fetch_more(last.id, pages, want - len(api.items), stop=stop)
    api.items = _distinct(api.items + got)
    api.fetched, api.stop = done, why
    ended = "到头" in why
    api.more = not ended
    return len(api.items) >= want or ended


def _complete_since(netcap, api: ApiFeed, limit: int | None, stop, cutoff: float) -> bool:
    if not_before(api.items, cutoff) is None:
        return False
    p = netcap.paging_of(api.rows[-1])
    api.total = None  # 接口说的总数是整张列表的，不是这段时间的
    if not older_than(api.items, cutoff) and p is not None and p.more:
        if not p.param:
            return False
        got, done, why = netcap.fetch_more(api.rows[-1].id, PAGES_MAX, limit or ALL_LIMIT, stop=stop,
                                           enough=lambda got: older_than(got, cutoff))
        api.items = _distinct(api.items + got)
        api.fetched, api.stop = done, why
        if not (older_than(api.items, cutoff) or "到头" in why):
            return False
    elif not older_than(api.items, cutoff) and p is None:
        return False
    kept = not_before(api.items, cutoff)
    if kept is None:
        return False
    api.items, api.more, api.bounded = kept, False, True
    return True


def _time_of(at: str) -> str:
    try:
        t = datetime.fromisoformat(at)
    except ValueError:
        return ""
    return t.strftime("%Y-%m-%d %H:%M")


def to_feed(items: list[dict]) -> list[dict]:
    """接口的一条条 → read_all 的 feed：楼中楼的上级换成它在这串里的序号。"""
    index = {str(it["id"]): i for i, it in enumerate(items) if it.get("id")}
    feed = []
    for it in items:
        up = index.get(str(it.get("parent") or ""))
        feed.append({"who": it.get("who", ""), "text": it.get("text") or it.get("title") or "",
                     "time": _time_of(str(it.get("at") or "")), "at": it.get("at"), "likes": it.get("likes"),
                     "replies": it.get("replies"), "avatar": it.get("avatar"), "url": it.get("url"), "pics": [],
                     "api": True, **({"parent": up} if up is not None else {})})
    return feed


def wall_start(run) -> float:
    """这件事开始时的墙钟时间：只用这件事里抓到的接口，不拿以前读过的同一页。"""
    return float(getattr(run, "born", 0.0)) or time.time() - (time.monotonic() - run.began)


KIND_WORDS = (  # 用户要读的是哪种内容（按说法认，认不出就不猜）
    ("comment", ("评论", "回复", "留言", "楼中楼", "弹幕", "comment", "repl")),
    ("message", ("私信", "消息", "聊天记录", "message")),
    ("product", ("商品", "价格", "product")),
    ("video", ("视频列表", "video")),
    ("post", ("动态", "帖子", "微博", "笔记", "推文", "回答", "post", "tweet")),
)
KIND_NAMES = {"comment": "评论", "post": "动态 / 帖子", "message": "消息", "article": "文章 / 卡片",
              "video": "视频", "product": "商品"}
THREADS_MAX = 40     # 一次最多补这么多楼的回复
THREAD_PAUSE = 0.3   # 秒：补两楼之间歇一下
SUMMARY_WAIT = 3.0   # 秒：打开网页后最多等这么久，看接口里有了什么


def wanted_kind(*texts: str) -> str:
    words = " ".join(texts).casefold()
    return next((kind for kind, hints in KIND_WORDS if any(h in words for h in hints)), "")


def by_kind(netcap, page_url: str, since: float, kind: str) -> ApiFeed | None:
    """画面上还没看到列表（评论区在下面）：这个网站接口里这种内容只有一张列表，就是它；有几张分不清就 None。"""
    if not kind or netcap is None or not getattr(netcap, "running", False) or not page_url:
        return None
    netcap.flush(0.5)
    site = sites.site_of(sites.host_of(page_url))
    found = lists(netcap, [(rows, items) for rows, items in _here(netcap, _groups(netcap, site, since), page_url)
                           if sum(1 for it in items if it.get("kind") == kind) >= max(2, len(items) // 2)])
    if len(found) != 1:
        return None
    rows, items = found[0]
    return ApiFeed(rows=rows, items=items, matched=0, screen=0)


SAME_LIST = 0.5  # 两个接口的条有这么多重合（按少的那边算）：是同一张列表（网站新旧两版接口都要了一遍）


def _heads(items: list[dict]) -> set[str]:
    return {merge.head(str(it.get("text") or it.get("title") or "")) for it in items} - {""}


def lists(netcap, groups: list) -> list:
    """内容大半重合的几个接口算同一张列表，留能翻页、条数多的那个。"""
    def rank(g) -> tuple:
        p = netcap.paging_of(g[0][-1])
        return (bool(p and p.param), len(g[1]))
    out: list = []
    for g in sorted(groups, key=rank, reverse=True):
        mine = _heads(g[1])
        if not any(mine and len(mine & _heads(o[1])) >= SAME_LIST * min(len(mine), len(_heads(o[1])) or 1)
                   for o in out):
            out.append(g)
    return out


def _kind_of(items: list[dict]) -> str:
    kinds = [it.get("kind", "") for it in items]
    return max(set(kinds), key=kinds.count) if kinds else ""


def summary(netcap, page_url: str, since: float, wait: float = SUMMARY_WAIT, sleep=time.sleep,
            kind: str = "") -> str:
    """打开网页后：这个网站的接口里已经有哪些内容列表（几条、接口说一共几条）。没有就空。
    kind：用户要读的那种（评论…）；只说这种，别的列表（旁边的推荐）说了只会让模型读错地方。"""
    if netcap is None or not getattr(netcap, "running", False) or not page_url:
        return ""
    site = sites.site_of(sites.host_of(page_url))
    end = time.monotonic() + wait
    groups: list = []
    while True:
        netcap.flush(0.3)
        groups = lists(netcap, [g for g in _here(netcap, _groups(netcap, site, since), page_url)
                                if not kind or _kind_of(g[1]) == kind])
        if groups or time.monotonic() >= end:
            break
        sleep(0.3)
    parts = []
    for rows, items in sorted(groups, key=lambda g: -len(g[1]))[:3]:
        kind = _kind_of(items)
        p = netcap.paging_of(rows[-1])
        total = f"（接口说一共 {p.total} 条）" if p and p.total and p.total > len(items) else ""
        parts.append(f"{KIND_NAMES.get(kind, kind)} {len(items)} 条{total}")
    if not parts:
        return ""
    return ("；网页接口里已经有：" + "、".join(parts) +
            "。要读这些直接 read_all（target 写要读的是什么，如「评论」），程序从接口拿，不用先滚到那里、不用点「查看全部」")


def report(api: ApiFeed, limit: int | None) -> str:
    """read_all 走接口时回给模型的话。"""
    n = len(api.feed)
    total = f"，接口说一共 {api.total} 条" if api.total else ""
    pages = f"，又照接口翻了 {api.fetched} 页" if api.fetched else ""
    check = (f"画面上读到的 {api.screen} 条里 {api.matched} 条和接口对上了" if api.screen
             else "画面上还没滚到这张列表，是网页接口里唯一的这种列表")
    if limit is not None and n >= limit:
        end = f"拿够了 {limit} 条就停了" + ("，后面还有" if api.more else "")
    elif api.bounded:
        end = "翻到比要的时间早的就停了，这段时间的都在这"
    elif api.more:
        end = f"接口后面还有，没再要（{api.stop}）" if api.stop else "接口后面还有"
    else:
        end = "接口说已经到头了，这就是全部"
    where = "网页源码里" if api.rows and all(r.kind == "document" for r in api.rows) else "网站接口"
    if where == "网页源码里":
        check = check.replace("接口", "网页源码")
    return f"从{where}直接拿到 {n} 条（{check}{pages}{total}；{end}）"
