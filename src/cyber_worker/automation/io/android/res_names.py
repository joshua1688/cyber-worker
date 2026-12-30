"""没写名字的图标、光秃秃的数字叫什么：从控件的资源名（viewIdResourceName）认。

很多应用的「点赞、评论、收藏」没写无障碍名字，画面上只剩几个数字，分不清哪个是哪个，点错就替用户点了赞、收了藏。
资源名是开发者起的（comment_text、btn_share），按词对一张通用的表；混淆过的（a1b）、表里没有的不猜。"""
from __future__ import annotations

import re

_NAMES = {
    "点赞": "like likes praise thumbup upvote digg", "不喜欢": "dislike downvote",
    "评论": "comment comments", "回复": "reply replies", "收藏": "favorite favorites favourite fav collect bookmark",
    "投币": "coin coins", "分享": "share", "转发": "repost retweet", "关注": "follow subscribe",
    "弹幕": "danmaku danmu", "返回": "back", "关闭": "close dismiss", "搜索": "search", "更多": "more overflow",
    "播放": "play", "暂停": "pause", "静音": "mute", "全屏": "fullscreen", "下载": "download", "设置": "setting settings",
    "删除": "delete remove", "编辑": "edit", "发送": "send", "拍照": "camera", "扫一扫": "scan", "消息": "message notification",
    "菜单": "menu drawer", "刷新": "refresh", "清除": "clear", "购物车": "cart",
}
_WORDS = {w: name for name, words in _NAMES.items() for w in words.split()}
_SPLIT = re.compile(r"[^A-Za-z]+|(?<=[a-z])(?=[A-Z])")
COUNT = re.compile(r"[\d.,]+\s*[万亿kKwWmM]?\+?")


def purpose(res_id: str) -> str:
    """资源名 → 中文叫法；认不出是空的。几个词都认得时取最后一个（comment_like_count 是评论的点赞数）。"""
    words = [w.lower() for w in _SPLIT.split(res_id.rsplit("/", 1)[-1]) if w]
    return next((_WORDS[w] for w in reversed(words) if w in _WORDS), "")


def named(label: str, name: str) -> str:
    """只给没有字的图标、只有一个数的按钮补名字；本来写了字的不动。"""
    if not name:
        return label
    if not label:
        return f"{name}（图标）"
    return f"{name} {label}" if COUNT.fullmatch(label) else label
