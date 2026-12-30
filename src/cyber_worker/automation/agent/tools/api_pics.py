"""接口给的配图：下载原图存进图片库，编号写进 feed 那一条的 pics（卡片上 read 积木照样显示图）。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cyber_worker.automation.agent.tools.feed_pics import PICS_MAX
from cyber_worker.automation.media import captures, web_image

PARALLEL = 6       # 同时下几张
PER_ITEM = 9       # 一条最多几张（九宫格）


def urls_of(item: dict) -> list[str]:
    """一条里的配图地址（多张的 images，或单张的 image；头像不算）。"""
    many = [u for u in item.get("images") or [] if isinstance(u, str) and u.startswith(("http://", "https://"))]
    one = item.get("image")
    urls = many or ([one] if isinstance(one, str) and one.startswith(("http://", "https://")) else [])
    return urls[:PER_ITEM]


def attach(feed: list[dict], items: list[dict], root: Path, page_url: str, fetch=web_image.fetch) -> int:
    """feed 和 items 一一对应。下载每条的配图（一共最多 PICS_MAX 张），存好的编号放进 feed[i]["pics"]。回存了几张。"""
    jobs = [(i, u) for i, it in enumerate(items[:len(feed)]) for u in urls_of(it)][:PICS_MAX]
    if not jobs:
        return 0

    def one(job: tuple[int, str]) -> tuple[int, str] | None:
        i, url = job
        got = fetch(url, page_url)
        if got is None:
            return None
        data, ext, _size = got
        return i, captures.save(root, data, ext, "web", where=page_url)

    with ThreadPoolExecutor(PARALLEL) as pool:
        done = [r for r in pool.map(one, jobs) if r is not None]
    for i, rel in done:
        feed[i]["pics"].append(rel)
    return len(done)
