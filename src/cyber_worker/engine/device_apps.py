"""常用应用在设备上的包名：按包名认装没装，换了系统语言、改了显示名字也对得上。每日小任务、发布从哪发都看这张表。"""
from __future__ import annotations

from collections.abc import Collection

PACKAGES: dict[str, tuple[str, ...]] = {  # 应用名 → 包名（同一家的极速版也算）
    "微信": ("com.tencent.mm",),
    "支付宝": ("com.eg.android.AlipayGphone",),
    "抖音": ("com.ss.android.ugc.aweme", "com.ss.android.ugc.aweme.lite"),
    "淘宝": ("com.taobao.taobao",),
    "京东": ("com.jingdong.app.mall",),
    "拼多多": ("com.xunmeng.pinduoduo",),
    "美团": ("com.sankuai.meituan", "com.sankuai.meituan.takeoutnew"),
    "饿了么": ("me.ele",),
    "闲鱼": ("com.taobao.idlefish",),
    "铁路 12306": ("com.MobileTicket",),
    "个人所得税": ("cn.gov.tax.its",),
    "豆包": ("com.larus.nova",),
    "小红书": ("com.xingin.xhs",),
    "视频号": ("com.tencent.mm",),
    "快手": ("com.smile.gifmaker", "com.kuaishou.nebula"),
    "哔哩哔哩": ("tv.danmaku.bili",),
    "微博": ("com.sina.weibo",),
    "知乎": ("com.zhihu.android",),
    "YouTube": ("com.google.android.youtube",),
    "X": ("com.twitter.android",),
    "Instagram": ("com.instagram.android",),
    "Facebook": ("com.facebook.katana",),
}
# 任务 → 能用的应用，装了其中一个就能做。没写的：用什么由用户说，或者各地的应用不一样，认不全
NEEDS: dict[str, tuple[str, ...]] = {
    "spend": ("微信",), "feed": ("微信",), "ancient": ("豆包",), "bargain": ("闲鱼",), "train": ("铁路 12306",),
    "scroll": ("抖音",), "algorithm": ("抖音",), "tax": ("个人所得税",),
    "parcels": ("淘宝", "京东", "拼多多"), "groupbuy": ("抖音", "美团"),
    "takeout": ("美团", "饿了么", "淘宝", "京东"),
}
COMMON = frozenset(p for names in NEEDS.values() for n in names for p in PACKAGES[n])  # 出厂预装了也当用户装的


def has(name: str, installed: Collection[str] | None) -> bool:
    """装了这个应用没有；不认得的、不知道装了什么的都算没有。"""
    return any(p in (installed or ()) for p in PACKAGES.get(name, ()))


def missing(task_id: str, installed: Collection[str] | None) -> tuple[str, ...]:
    """还差哪些应用（装其中一个就行）；够了、不挑应用、不知道装了什么（installed 是 None）都是空的。"""
    names = NEEDS.get(task_id, ())
    if installed is None or any(has(n, installed) for n in names):
        return ()
    return names


def install_hint(names: tuple[str, ...]) -> str:
    return f"先在{{设备}}上装{'或'.join(names)}"
