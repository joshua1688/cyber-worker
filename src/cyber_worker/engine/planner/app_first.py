"""先用官方 App 或小程序，网站放最后：要去大平台的网站、还没问过用户，就先退回。

只管网页限制多的平台（要登录、要验证、给不全）。单读搜到的一篇文章不管；用户自己给了网址、点名用网页、
问过了、定时跑的都放行。设备上装了就叫它用 App；试过设备上的 App 还不成，也放行。
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from cyber_worker.engine.links import complete_links
from cyber_worker.engine.planner import login_gate
from cyber_worker.engine.planner.login_gate import ASKED
from cyber_worker.engine.planner.situation import Rejected, Situation

SITES: dict[str, tuple[str, ...]] = {  # 平台（和设备上的应用名一样）→ 它的网站
    "淘宝": ("taobao.com", "tmall.com"),
    "京东": ("jd.com",),
    "拼多多": ("pinduoduo.com", "yangkeduo.com"),
    "闲鱼": ("goofish.com",),
    "美团": ("meituan.com",),
    "大众点评": ("dianping.com",),
    "饿了么": ("ele.me",),
    "抖音": ("douyin.com",),
    "小红书": ("xiaohongshu.com", "xhslink.com"),
    "快手": ("kuaishou.com",),
    "微博": ("weibo.com", "weibo.cn"),
    "携程": ("ctrip.com",),
    "铁路 12306": ("12306.cn",),
}
SHOPS = ("淘宝", "京东", "拼多多", "闲鱼", "美团", "大众点评", "饿了么")  # 价格、库存只在平台里有：拿名字去搜网页也算
_SEARCHED_FOR = re.compile(r"价|多少钱|优惠|券|便宜|库存|有没有货|旗舰店")
_PICKED_WEB = re.compile(r"去网站查|网页版|用网页|用浏览器|在电脑上|电脑版|(?:上网|网上)(?:查|搜|看|找)")
WEB = "直接去网站查"  # 选项的固定说法：每次一样，连着选三次才认得出是习惯
HABIT = "要用的平台没有 App"  # 这种情况的固定名字（engine/choice.Habits）：不分平台，没装、没接手机算同一种
_BROWSER = re.compile(r"chrome|safari|firefox|edge|浏览器", re.I)


def picked_web(text: str) -> bool:
    """用户自己说了用网页、上网查。"""
    return bool(_PICKED_WEB.search(text))


def _site(url: str) -> str:
    try:
        host = (urlparse(complete_links(url)).hostname or "").lower()
    except ValueError:  # 写坏的网址
        return ""
    return next((name for name, hosts in SITES.items() if any(host == h or host.endswith("." + h) for h in hosts)), "")


def _short(name: str) -> str:
    return name.rsplit(" ", 1)[-1]


def platforms(tool: str, args: dict) -> tuple[str, ...]:
    """这一步是要去哪几个平台的网站。"""
    if tool in ("open", "web_list"):
        name = _site(str(args.get("url") or args.get("target") or ""))
        return (name,) if name else ()
    if tool == "web_search":
        many = args.get("queries")
        asked = " ".join(map(str, [args.get("query") or "", *(many if isinstance(many, list) else [])]))
        return tuple(n for n in SHOPS if n in asked) if _SEARCHED_FOR.search(asked) else ()
    return ()


def _let_go(s: Situation, wanted: tuple[str, ...]) -> bool:
    said = [s.task, *s.steers, *s.new_words, *(you for you, _ in s.history),
            *(m for m in (*s.memory, *s.memory_new) if m.startswith(HABIT))]  # 连着三次都选了网站：记成习惯，不再问
    return (s.unattended or any(x.startswith(ASKED) for x in s.done)
            or any(_PICKED_WEB.search(x) for x in said)
            or any(_site(url) in wanted for url in re.findall(r"[\w./:?=&%-]+", s.task) if "." in url)
            or any(_short(n) in x for n in wanted for x in s.done if x.startswith("打开「")))


def _leaving_app(tool: str, args: dict, s: Situation, wanted: tuple[str, ...]) -> str:
    """平台的 App 开着，却要去它的网站、开浏览器，又没问过登录、用户也没说用网页：那个 App 的名字。"""
    to_web = wanted or (tool == "device" and args.get("action") == "open_app" and _BROWSER.search(str(args.get("app") or "")))
    if not to_web or s.unattended or any(_PICKED_WEB.search(x) for x in (s.task, *s.steers, *s.new_words)):
        return ""
    if any(x.startswith(ASKED) and "没装" not in x and re.search(r"登录|扫码|网站|网页", x) for x in s.done):  # 装不装那一问不算
        return ""
    names = wanted or tuple(SITES)
    return next((_short(n) for n in names for x in s.done if x.startswith(f"打开「{_short(n)}」")), "")


def same_question(options: list[dict]) -> tuple[list[dict], str]:
    """问「App 还是网站」的选项 → （去网站那项换成固定说法、放到最后, 情况的固定名字）；问的是别的就原样还回、名字是空的。"""
    web = [i for i, o in enumerate(options) if re.search(r"网站|网页", str(o.get("title")))]
    app = any(re.search(r"手机|平板|App|小程序", str(o.get("title")), re.I) and i not in web for i, o in enumerate(options))
    if len(web) != 1 or not app or re.search(r"登录", str(options[web[0]].get("title"))):
        return options, ""
    rest = [{k: v for k, v in o.items() if k != "recommend"} for i, o in enumerate(options) if i != web[0]]
    return [*rest, {**{k: v for k, v in options[web[0]].items() if k != "recommend"}, "title": WEB}], HABIT


def _platform_open(s: Situation) -> bool:
    """最近打开的是不是大平台的网页。"""
    at = next((x for x in reversed(s.done) if login_gate.WENT.match(x)), "")
    return bool(_site(re.split(r"[\s（]", at.partition(" ")[2])[0]))


def on_device(target: str, s: Situation) -> bool:
    """要借的是接着的设备，而用户点名的应用就装在上面：点了名就是让用，不用再问能不能借。"""
    said = " ".join([s.task, *s.steers, *s.new_words]).casefold()
    want = target.strip().casefold()
    for line in s.devices:
        label, _, apps = line.partition("：")
        if (re.search(r"手机|平板|移动设备", want) or (want and want in label.casefold())) \
                and any(len(a) >= 2 and _short(a).casefold() in said for a in apps.split("、")):
            return True
    return False


def needless(args: dict, s: Situation) -> str:
    """问「App 还是网站」，可用户说的那个平台设备上装着、还没打开过：不用问，直接用。回那个 App 的名字。"""
    if args.get("about") != HABIT:
        return ""
    said = " ".join([s.task, *s.steers, *s.new_words])
    named = [n for n in SITES if _short(n) in said]
    ready = [n for n in named if _short(n) in " ".join(s.devices)
             and not any(x.startswith(f"打开「{_short(n)}」") for x in s.done)]
    return "、".join(ready) if ready and len(ready) == len(named) else ""


def check(tool: str, args: dict, s: Situation) -> None:
    """该先用 App、先问的：抛 Rejected，写明下一步怎么做。"""
    if shown := login_gate.blocked(tool, args, s, _platform_open(s)):
        raise Rejected(login_gate.ASK.format(shown=shown))
    wanted = platforms(tool, args)
    if tool == "web_search":  # 搜索词里的平台名是它自己加的：读的是搜到的文章，没有要去那个平台
        said = " ".join([s.task, *s.steers, *s.new_words, *(you for you, _ in s.history)])
        wanted = tuple(n for n in wanted if _short(n) in said)
    if name := _leaving_app(tool, args, s, wanted):
        raise Rejected(f"「{name}」的 App 已经打开了，不要自己换成网页。它要登录就 ask_user 问登录："
                       "先在登录页上找扫码（带 qr: true），没有再用短信验证码、账号密码；"
                       "是别的原因用不了，也先问用户要不要改用网站")
    if not wanted or _let_go(s, wanted):
        return
    on_device = " ".join(s.devices)
    have = [n for n in wanted if _short(n) in on_device]
    lack = "、".join(n for n in wanted if n not in have)
    if have:
        raise Rejected(f"设备上装了{'、'.join(have)}：用 App 看，不用网站（open 借那台设备，再用 device 的 open_app 打开）"
                       + (f"。{lack}没装，先用 ask_user 问要不要装" if lack else ""))
    if s.devices:
        mini = "「用小程序」" if re.search(r"微信|支付宝", on_device) else ""
        raise Rejected(f"设备上没装{lack}：先用 ask_user 问用户，question 说清楚没装、App 能看到更全的，"
                       f"options 写「在手机上装」{mini}「{WEB}」，他选了再做")
    raise Rejected(f"要看的是{lack}，网站常常要登录、看不全：先用 ask_user 问用户要不要接上手机用 App，"
                   f"options 写「接上手机，一步步教我」「{WEB}」，他选了再做")
