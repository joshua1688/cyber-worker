"""用户说的「那个文件」长什么样：名字里的字、从哪来的（微信、QQ、小红书……）、哪一种、最近几天。

从聊天和社交软件存下来的图片、视频，名字多半是一串数字，用户只记得是哪来的、什么时候：
来源看文件夹（每个软件存东西的文件夹里有它自己的名字）。电脑、手机用同一套。
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

KINDS = {"图片": (".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp"),
         "视频": (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".flv", ".3gp"),
         "音频": (".mp3", ".m4a", ".wav", ".aac", ".flac", ".amr", ".ogg"),
         "文档": (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".ppt", ".pptx", ".txt", ".md", ".wps", ".et", ".epub",
                ".pages", ".numbers", ".key", ".rtf", ".srt", ".ass", ".vtt", ".lrc", ".eml", ".vcf", ".ics"),
         "压缩包": (".zip", ".rar", ".7z", ".tar", ".gz"), "安装包": (".apk", ".dmg", ".pkg", ".exe", ".msi")}
# 直接说的是格式：写在要找的字里时当种类，不当名字
FORMATS = {"ppt": (".ppt", ".pptx", ".key"), "幻灯片": (".ppt", ".pptx", ".key"), "word": (".doc", ".docx", ".wps"),
           "pdf": (".pdf",),
           "excel": (".xls", ".xlsx", ".xlsm", ".csv", ".et"), "表格": (".xls", ".xlsx", ".xlsm", ".csv", ".et", ".numbers"),
           "numbers": (".numbers",), "pages": (".pages",), "apk": (".apk",),
           "字幕": (".srt", ".ass", ".vtt", ".lrc")}
ANY = "常见文件"  # 上面几种都算：代码、数据、程序自己的文件不算
KINDS[ANY] = (*(x for ends in KINDS.values() for x in ends), ".log")
KINDS |= FORMATS
# 来源 → 它存东西的文件夹里会有的字（小写）
SOURCES = {"企业微信": ("wework", "wxwork"), "微信": ("weixin", "micromsg", "tencent.mm/", "wechat"),
           "qq": ("/qq", "mobileqq", "qqfile", "tencent.qq", "tencentfiles", "tencent files"),
           "钉钉": ("dingtalk", "rimet"), "飞书": ("lark", "feishu"),
           "telegram": ("telegram",), "电报": ("telegram",), "whatsapp": ("whatsapp",), "slack": ("slack",),
           "teams": ("microsoft.teams",), "discord": ("discord",),
           "line": ("naver.line",), "腾讯会议": ("tencent.meeting", "wemeet"),
           "抖音": ("douyin", "aweme"), "快手": ("kuaishou", "gifmaker", "kwai"), "微博": ("weibo",), "知乎": ("zhihu",),
           "小红书": ("xhs", "xingin", "xiaohongshu", "rednote"), "b站": ("bili",), "哔哩哔哩": ("bili",),
           "淘宝": ("taobao",), "闲鱼": ("idlefish", "fleamarket"), "百度网盘": ("baidunetdisk", "netdisk"),
           "下载": ("download",), "浏览器": ("download",), "桌面": ("/desktop/",), "相机": ("dcim/camera",),
           "截图": ("screenshot", "截屏", "截图"), "截屏": ("screenshot", "截屏", "截图")}

IN_NAME = ("screenshot", "截屏", "截图")  # 截图常写在文件名里；别的来源只看放在哪个文件夹

# 换个写法的来源、和没说出要找什么的字：不当名字
ALIASES = {"wechat": "微信", "weixin": "微信", "wecom": "企业微信", "dingtalk": "钉钉", "feishu": "飞书", "lark": "飞书",
           "tiktok": "抖音", "download": "下载", "downloads": "下载", "desktop": "桌面",
           "screenshot": "截图", "screenshots": "截图"}
VAGUE = re.compile(r"(?:最近|收到|接收|发来|存|下载)*的?(?:文件夹?|东西|files?|和|与|and)?")

ICON_MAX = 30 * 1024  # 软件自己文件夹里比这还小的图是图标、表情，不是谁发来的
# 软件存自己数据的文件夹
OWN_DATA = re.compile(r"/(?:app_data|config|applets?|db_storage|blob_storage|extensions?|plugins?|webview|dynamic_package|"
                      r"crash\w*)(?=/|$)")
MEDIA = ("图片", "视频", "音频")
# 软件自己生成的缩略图、缓存、头像、表情
SCRATCH = re.compile(r"/[^/]*(?:thumb|cache|tmp|temp(?!late)|emoji|sticker|avatar)[^/]*(?=/|$)")
_OWN = ("/android/data/", "/library/containers/", "/library/group containers/", "/library/application support/")


def received(path: str, size: int) -> bool:
    """在软件自己的文件夹里时，像不像收到、存下的文件：日志、配置、图标不算。别处的都算。"""
    low = path.casefold()
    if not any(x in low for x in _OWN):
        return True
    kind = next((k for k, ends in KINDS.items() if low.endswith(ends)), "")
    folder = low.rsplit("/", 1)[0]
    if OWN_DATA.search(folder) or (kind in MEDIA and SCRATCH.search(folder)):
        return False
    return bool(kind) and not (kind == "图片" and size < ICON_MAX) and "log" not in folder


@dataclass(frozen=True)
class Wanted:
    words: tuple[str, ...] = ()               # 名字里都要有的字（小写）
    places: tuple[tuple[str, ...], ...] = ()  # 每个来源一组：路径里有其中一个就算
    kind: str = ""                            # KINDS 里的一种
    days: int = 0                             # 最近几天；0 = 不限
    either: bool = False                      # 几个字里对上一个就行

    def __bool__(self) -> bool:
        return bool(self.words or self.places or self.kind or self.days)

    def fits(self, path: str) -> bool:
        """名字、来源、种类都对得上（时间由查的一方看）。path 用 / 分开。"""
        low = "/" + path.casefold().lstrip("/")
        folder, _, name = low.rpartition("/")
        folder += "/"
        named = any if self.either and self.words else all
        from_there = all(any(x in (low if x in IN_NAME else folder) for x in g) for g in self.places)
        return named(w in name for w in self.words) and from_there \
            and (not self.kind or name.endswith(KINDS[self.kind]))


_AT = {"手机": re.compile(r"(?<!到)(?:手机|平板)(?:上|里)"), "电脑": re.compile(r"(?<!到)电脑(?:上|里)")}


def side_said(said: str) -> str:
    """用户的话里点明了在哪边（「电脑上的」）：回那一边。两边都提了、没提回空的；「存到电脑上」说的是放哪，不算。"""
    sides = [k for k, at in _AT.items() if at.search(said)]
    other = {"手机": ("电脑",), "电脑": ("手机", "平板")}
    return sides[0] if len(sides) == 1 and not any(x in said for x in other[sides[0]]) else ""


def format_said(kind: str, said: str) -> bool:
    """这种格式是不是用户自己说的（「那个幻灯片」就是 ppt）。没有他的原话可对时当他说的。"""
    return kind in FORMATS and (not said or any(k in said.casefold() for k, v in FORMATS.items() if v == FORMATS[kind]))


def looser(want: Wanted, said: str = "") -> Iterator[tuple[str, Wanted]]:
    """一个都没找到时放宽了再找：时间、种类、从哪来的多半是猜的，最后几个字里对上一个也算。

    回 (去掉了哪几样, 要找的)。"""
    less = []
    if want.days:
        want = replace(want, days=0)
        less.append("时间")
        yield "、".join(less), want
    if want.kind and want.words and not format_said(want.kind, said):  # 他明说了是 PPT、Word 的不放宽
        want = replace(want, kind=ANY)
        less.append("种类")
        yield "、".join(less), want
    if want.places and want.words:
        less.append("从哪来的")
        want = replace(want, places=())
        yield "、".join(less), want
    if len(want.words) > 1:
        yield "、".join([*less, "每个字都对上"]), replace(want, either=True)


def wanted(find: str = "", kind: str = "", days: object = 0) -> Wanted:
    """模型写的几样 → 要找的。find 里是来源的词当来源（写了几个，符合一个就算），其余当名字里的字。"""
    words: list[str] = []
    places: list[str] = []
    for w in re.split(r"[\s、，,]+|(?<=微信)和|(?<=qq)和", str(find or "").casefold()):
        if w not in SOURCES and VAGUE.fullmatch(w):
            continue
        if source := SOURCES.get(ALIASES.get(w, w)):
            places += source
        elif w in FORMATS:
            kind = w
        else:
            words.append(w)
    try:
        n = max(0, int(float(str(days or 0))))
    except ValueError:
        n = 0
    kind = str(kind or "").casefold()
    return Wanted(tuple(words), (tuple(places),) if places else (), kind if kind in KINDS else "", n)
