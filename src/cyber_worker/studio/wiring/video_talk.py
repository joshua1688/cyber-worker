"""一句话是不是在问视频：是就先把视频帮手的说明书带上。"""
from __future__ import annotations

import re

from cyber_worker.automation.media import library

_COMMON = {"那个", "这个", "一个", "什么", "多少", "怎么", "为什么", "一共", "视频", "里面", "的是", "是什", "么时", "时候"}
# 虚字：含有它们的几个连字（「为什么」「一个人」）哪儿都有，对上了不说明在说这个视频
_EMPTY = frozenset("的了到不么个是在有我你他她它会来去过这那就都也和跟把被给让吗呢吧啊多少几一")
_VIDEO_TALK = re.compile(r"视频|短剧|剧集|全集|第\s*\S{1,3}\s*[集段]|[一两几三这那]集|最新一集|片段|镜头|台词|剪辑|剪短|精剪"
                         r"|剪(?:一下|下来|成|掉|出|的|长|错)|字幕|分镜|录像|录屏|追更")
_POINTED = re.compile(r"那个|那段|那条|那集|那位|这段|博主|主播|up主", re.I)


def _runs(text: str, size: int) -> set[str]:
    """连着 size 个汉字、里面没有虚字的几个字。"""
    pieces = {text[i:i + size] for i in range(len(text) - size + 1)}
    return {x for x in pieces if all("\u4e00" <= c <= "\u9fff" and c not in _EMPTY for c in x)}


def about_videos(app, task: str) -> bool:
    """这句话多半在问视频：说了视频、剧集、剪辑这类词，说到某个分析过的视频的名字（连着三个字一样），
    或者指着「那个、那段」说、有两个词对得上它的名字和总结。先把视频帮手带上，省掉模型「先加载技能」那一问；
    那本说明书有几千 Token，对不上的不带。只是提示，模型自己判断的那条路照旧。"""
    if _VIDEO_TALK.search(task):
        return True
    names, words = _runs(task, 3), (_runs(task, 2) - _COMMON if _POINTED.search(task) else set())
    if not names and len(words) < 2:
        return False
    for brief in library.briefs(app.config.paths.user_data / "videos"):
        name = brief.parent.name
        if any(x in name for x in names):
            return True
        if len(words) >= 2 and sum(x in name + library.about(brief.parent, 300) for x in words) >= 2:
            return True
    return False
