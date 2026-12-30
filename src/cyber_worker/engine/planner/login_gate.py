"""要登录才拿得到的，先问用户（authentication wall）：不管哪个网站、哪个 App，登录页挡着就不许退回去、换地方、交差。

- 整页就是登录页（除了登录框没多少别的字）：不分平台，都算挡住了；
- 大平台的登录框盖在内容上：也算（它们关了还会再弹）；别的网站弹出来的可以先关掉一次，关了又弹再问；
- 问过、用户说不登了：这件事里不再问，换别的办法。

后台读网页碰到登录页走不到「画面」这一步，由 page_note 在结果里写明，交差前（guards/finish）再看一次问过没有。
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from urllib.parse import urlparse

from cyber_worker.engine.planner.situation import Situation

ASKED = "问了用户"  # 做过的事里问过用户的开头
FORM = re.compile(r"(?:扫码|二维码|密码|短信|验证码|账号|账户|手机号|本机号码|一键|微信|QQ)[^，。\s]{0,3}(?:登录|登陆)"
                  r"|(?:登录|登陆)页面|sign in to continue|^(?:log|sign) ?in to", re.I)
FORM_MAX = 24        # 按钮、标题就这么长；更长的是正文里提到登录
SENTENCE = 12        # 这么长的一段算内容，不是按钮
SENTENCES_MAX = 8    # 登录页上除了登录框就几句说明；比这多的，登录框只是盖在内容上
_DECLINED = re.compile(r"不登|不用|算了|跳过|换个办法")
_LOGIN = re.compile(r"登录|登陆|扫码|怎么登")
_STAY = frozenset({"wait", "wait_for", "scroll", "reload", "find", "read", "read_all"})  # 先让它试一次：框可能自己没了
_LEAVE = frozenset({"web_search", "web_fetch", "web_list", "open", "go_back", "close_tab", "switch_tab",
                    "finish", "fail"})  # 绕开这一页：马上拦
_BACK = re.compile(r"^(?:按钮|链接)?[：:]?\s*(?:后退|返回|上一页)")
_CLOSE = re.compile(r"^(?:按钮|链接)?[：:]?\s*(?:关闭|[×✕xX]$)")
_ADDRESS = re.compile(r"地址和搜索|地址栏|address (?:and search )?bar", re.I)
_URL = re.compile(r"^\s*(?:https?://|www\.)", re.I)
WENT = re.compile(r"^(?:打开|输入 (?:https?://|www\.))")  # 换了一页：打开的，或在地址栏里输入网址去的
_TOUCHED = re.compile(r"^(?:打开|借|点|按|输入|后退|前进|刷新|滚|往[上下左右]划|换到)")  # 这件事动过画面
_CLOSED = re.compile(r"（(?:关闭|[×✕xX])）")
ASK = ("登录页挡着（画面上有「{shown}」），不登录拿不到，退回去、换地方都没用：现在就 ask_user。question 写明是哪个网站或软件、"
       "登录以后能查到什么；带 qr: true（二维码程序会点开、截给他扫）、secrets、takeover: true，选项加一项"
       "「不登了，换个办法查」；他说不登了再想别的办法，查不到的照实说")

_LOGIN_HOST = re.compile(r"^(?:login|passport|sso|signin|auth|accounts?)\.", re.I)
_LOGIN_TITLE = re.compile(r"^\W*(?:用户|账号|会员)?(?:登录|登陆|log ?in|sign ?in)|(?:登录|登陆)(?:页面?)?\W*$", re.I)
PAGE_MARK = "这一页是登录页"
PAGE_NOTE = (f"\n{PAGE_MARK}，要的内容登录以后才看得到：别处查得到就用别处的；非在这里看不可，"
             "就用 open 打开它，再 ask_user 问用户怎么登（带 qr: true），不要悄悄换掉或者只说没查到")
_SHORT = re.compile(r"没(?:有)?(?:查|搜|找|拿|看|读|显示|列)[^，。\n]{0,4}(?:到|出|全|价)|(?:查|搜|找|看)不(?:到|全)|没有?显示")


def on_page(screen: Sequence[tuple[str, str]]) -> tuple[str, bool]:
    """（画面上的登录字样，是不是整页都是登录页）；没有登录框是空的。"""
    texts = [t for _, t in screen]
    shown = next((t for t in texts if len(t) <= FORM_MAX and FORM.search(t)), "")
    return shown, bool(shown) and sum(len(t) >= SENTENCE for t in texts) <= SENTENCES_MAX


def _turns_away(tool: str, args: dict, s: Situation) -> bool:
    """登录页上点「后退」、在地址栏换个网址，或者弹窗关过一次又弹出来还要关：都是绕开登录。几步连着做的逐步看。"""
    if tool == "steps":
        return any(isinstance(x, dict) and (x.get("tool") in _LEAVE or _turns_away(str(x.get("tool")), x.get("args") or {}, s))
                   for x in args.get("list") or [])
    if tool == "type":
        return bool(_URL.match(str(args.get("text") or "")))
    if tool != "click":
        return False
    target = str(args.get("target") or "").strip()
    name = next((t for ref, t in s.screen if ref == target), target)
    if _BACK.match(name) or _ADDRESS.search(name):
        return True
    return bool(_CLOSE.match(name)) and any(x.startswith("点击") and _CLOSED.search(x[:40]) for x in s.done)


def declined(done: Sequence[str]) -> bool:
    """问过登录，用户说不登。"""
    return any(x.startswith(ASKED) and _LOGIN.search(q := x.partition("用户回答：")[0]) and q != x
               and _DECLINED.search(x.partition("用户回答：")[2][:30]) for x in done)


def blocked(tool: str, args: dict, s: Situation, platform: bool) -> str:
    """登录页挡着、还没为这一页问过，这一步却要绕开：写在画面上的登录字样；不是这种情况是空的。
    platform：现在开着的是不是大平台（登录框关了还会再弹）。"""
    if s.unattended or (tool not in _STAY | _LEAVE and not _turns_away(tool, args, s)):
        return ""
    shown, whole = on_page(s.screen)
    if not shown or not (whole or platform) or declined(s.done):
        return ""
    if not any(_TOUCHED.match(x) for x in s.done):  # 全在后台做的：画面上是上一件事留下的登录页
        return ""
    at = next((i for i in range(len(s.done) - 1, -1, -1) if WENT.match(s.done[i])), -1)
    after = s.done[at + 1:]
    if any(x.startswith(ASKED) and _LOGIN.search(x) for x in after) or (tool in _STAY and not after):
        return ""
    return shown


def page_note(url: str, title: str, text: str) -> str:
    """后台读到的是登录页（跳过去的）：写明白。不是是空的。"""
    host = urlparse(url).hostname or ""
    bare = len(text) < 1500
    return PAGE_NOTE if _LOGIN_HOST.match(host) or (bare and _LOGIN_TITLE.search(title.strip())) else ""


def refused(why: str) -> str:
    """后台读不了的原因明说是没登录（401、列表登录才显示）：补上该怎么办。403 多半是不让程序看，不算。"""
    return PAGE_NOTE if "（401）" in why or "要登录才显示" in why else ""


def gave_up(answer: str, done: Sequence[str]) -> bool:
    """后台碰到过登录页、回答里说没查到，却没问过用户要不要登录。"""
    return (any(PAGE_MARK in x for x in done) and bool(_SHORT.search(answer))
            and not any(x.startswith(ASKED) and _LOGIN.search(x) for x in done))
