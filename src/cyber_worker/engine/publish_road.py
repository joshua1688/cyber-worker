"""一条内容从哪发（publishing channel）：接着的手机 / 平板上装了这个平台的应用就用它（app first），没装的走电脑上的网页；
只能在应用里发的（朋友圈）没接设备就用电脑版。用户点名「用手机发」「用电脑发」的照他说的。

这里只定走哪条路、写给助手的做法；接着哪台设备由外面传进来（device = 它的叫法，没接是空的）。
"""
from __future__ import annotations

import re
from collections.abc import Collection

from cyber_worker.engine import device_apps
from cyber_worker.engine.voice.platforms import Platform, kind_of

PHONE, COMPUTER = "phone", "computer"  # 审核条目 meta.via：用户点名从哪发
HOST = {"视频号": "微信"}  # 平台在哪个应用里面
_PHONE_WORDS = re.compile(r"手机|平板|\bpad\b|\bphone\b", re.I)
_COMPUTER_WORDS = re.compile(r"电脑|网页|浏览器|\bpc\b|\bweb\b", re.I)
PLUG = "用数据线接上手机（打开 USB 调试并允许这台电脑）"


def asked(said: str, via: str) -> str:
    """用户点名从哪发：模型说是，原话里也提到了才算；没点名是空的。"""
    words = {PHONE: _PHONE_WORDS, COMPUTER: _COMPUTER_WORDS}.get(via)
    return via if words is not None and words.search(said) else ""


def on_phone(p: Platform, via: str, device: str, installed: Collection[str] | None = None) -> bool:
    """installed：那台设备上装了哪些包（None = 不知道，按没装算）。"""
    if not device or via == COMPUTER:
        return False
    return via == PHONE or bool(p.app and not p.url) or device_apps.has(p.name, installed)


def video_max(p: Platform, via: str, device: str) -> float:
    """走这条路，视频最长几秒（0 = 不限）。"""
    return p.video_max if on_phone(p, via, device) or not p.pc_video_max else p.pc_video_max


def blocked(p: Platform, seconds: float, via: str, device: str) -> str:
    """现在这条路走不通的原因（给用户看），能走是空的。"""
    if via == PHONE and not device:
        return f"电脑上没接手机：{PLUG}再发"
    if not device and p.pc_video_max and p.pc_video_max < seconds <= p.video_max:
        return (f"电脑版{p.app or p.name}最长只能发 {p.pc_video_max:.0f} 秒的视频，这段更长："
                f"{PLUG}，就能从手机发")
    return ""


def login_first(name: str) -> str:
    """没登录时怎么办：问用户怎么登录，登录好接着发。"""
    return (f"页面要登录才能发，就先问我怎么登录：看得到二维码的先切到扫码那一栏，用 ask_user 带 qr: true、"
            f"secrets: [\"账号\", \"密码\"]、takeover: true，options 里加一项「先不发」，"
            f"question 写「发之前要先登录{name}，怎么登录？」；"
            "登录好了回到刚才那一页接着发，我选「先不发」就 fail 说还没登录")


def how(p: Platform, moments: bool, via: str, device: str, files: list[str],
        installed: Collection[str] | None = None) -> str:
    """去哪、怎么走到发布页，写在交给助手的话最前面。"""
    if on_phone(p, via, device, installed):
        name = p.app or HOST.get(p.name) or p.name
        paths = "、".join(files)
        album = (f"先用 to_tablet 把 {paths} 按顺序一个个放进它的相册（device 写「{device}」），再" if files else "")
        pick = "，从相册选刚放进去的（最新的那几个）" if files else ""
        return (f"用「{device}」上的{name}来发：{album}"
                f"用 open 带 borrow: true 把「{device}」借过来，"
                f"device 工具的 open_app 打开{name}，"
                f"进到{'发朋友圈' if moments else f'{p.name}发作品' if p.name in HOST else '发作品'}的地方{pick}，字用 type 打。"
                f"{name}没登录就用 ask_user 带 takeover: true 请我登录。这次要")
    if p.url and not moments:
        swap = (f"网页上发不了（要去手机应用里弄、没有这个功能）别自己换地方，用 ask_user 问我要不要改用「{device}」发；"
                if device else "网页上发不了就 fail 说清楚卡在哪，提一句接上手机可以从手机发；")
        return (f"打开 {p.url} （{p.name}发内容的那一页，直接去，不用从首页找）。{login_first(p.name)}。{swap}"
                "按过发布又看不出成没成的，先去作品列表看一眼，不要再发一遍。这次要")
    return ""


def cover_how(covers: list[str], phone: bool) -> str:
    """平台能自己设封面的，换成配好的那两张（横版、竖版）。"""
    if len(covers) != 2:
        return ""
    pick = ("视频选好、到了能改封面的那一步，再用 to_tablet 把要用的那张放进它的相册，从相册里选" if phone
            else "点「上传封面」「本地上传」这类入口，弹出选文件的窗口用 choose_file 选")
    return (f"能设封面的，视频传好以后把封面换成我配好的图：横的位置（4:3、16:9）用 {covers[0]}，"
            f"竖的位置（3:4、9:16）用 {covers[1]}；{pick}，裁剪框保持最大，标题的字别裁掉。"
            "横的竖的都要就两张都传；没有设封面的地方就跳过，不用问")


_ENTRY = {"video": "这次发的是视频：发布页分视频、图文、文章几栏的，先切到传视频的那一栏",
          "image": "这次发的是图片：发布页分视频、图文、文章几栏的，先切到传图片（图文）的那一栏",
          "text": "这次只有文字：发布页分几栏的，选能只发文字的那一栏；非要配图或视频才能发就先问我"}


def fit_page(kinds: list[str], titled: bool, moments: bool = False) -> str:
    """按发布页实际有什么来填：各平台的页面和限制常变，以页面上写的为准。"""
    title = ("页面上没有标题框就把标题放在正文第一行" if titled
             else "没给标题：有标题框也空着，非填不可就先问我")
    entry = "" if moments else f"{_ENTRY[kind_of(kinds)]}。{title}。"  # 朋友圈不分栏、没有标题
    return (f"{entry}"
            "字数、张数、时长以页面上写的为准，放不下就先问我怎么改，不要自己删改")
