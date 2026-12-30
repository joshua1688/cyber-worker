"""聊天软件里遇到要登录：问题里的「我来操作」「告诉你账号密码」换成聊天软件里做得到的办法。

- 我来操作 → 「回电脑前再弄」：先放着，问题在助手窗口里一直等着（等得比平常久），回到电脑前再接管或填；
- 告诉你账号密码 → 「在手机上输密码」：局域网链接（只开一个小网页，要连家里 Wi-Fi）；
  设置里打开「出门时可以在聊天里回密码」时再加「在这里回账号密码」：一样一样问，收到就删掉那条消息；
- 扫码登录：二维码图片放在问题前面，说怎么从相册扫。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

HOLD_TITLE = "回电脑前再弄"
HOLD_DETAIL = "先放着，等你回到电脑前在助手窗口里登录"
HOLD_REPLY = "好，先放着。回到电脑前，在助手窗口里点「我来操作」或者填账号密码就行。"
PHONE_TITLE = "在手机上输密码"
PHONE_DETAIL = "要连着家里的 Wi-Fi 才打得开，链接 10 分钟内有效"
CHAT_TITLE = "在这里回账号密码"
CHAT_DETAIL = "一样一样回给我，收到就删掉那条消息，只用这一次"
QR_HOW = "用这个网站的 App 扫一扫 → 相册 → 选上面这张图，扫完在手机上点「确认登录」。过期了我再发一张。"
QR_NEW = "二维码换了一张新的，用这张扫："
QR_SCANNED = "✓ 扫好了，在手机上点「确认登录」"
NO_DELETE = "这个聊天软件删不了你发的消息，为了安全不在这里收密码。回到电脑前在助手窗口里填就行。"
ASK_ONE = "回我{kind}（收到马上删掉这条消息）"
GOT_ALL = "收到了，这就填进去。"
CANCEL_WORDS = ("算了", "不用了", "取消", "不填了")
CANCELLED = "好，不填了。"
FLOW_TTL = 600.0  # 一样一样回账号密码：多久没回就作废


@dataclass
class LoginAsk:
    """最近一次要登录的提问（聊天软件里按序号 / 按钮回答时对上）。"""
    run_id: str
    worker: str
    kinds: list[str]
    site: str
    options: list[dict]  # 换过的选项：带 hold / phone / chat 标记
    ask: str = ""  # 这一问的编号（open_asks）


@dataclass
class SecretFlow:
    """在聊天里一样一样回账号密码。"""
    ask: LoginAsk
    left: list[str]
    got: dict[str, str] = field(default_factory=dict)
    until: float = field(default_factory=lambda: time.monotonic() + FLOW_TTL)


def for_chat(options: list[dict], link: str | None, in_chat: bool) -> list[dict]:
    """问题的选项换成聊天软件里的办法（没有要登录的选项就原样回）。"""
    out: list[dict] = []
    for o in options:
        if o.get("takeover"):
            out.append({"title": HOLD_TITLE, "detail": HOLD_DETAIL, "hold": True})
        elif o.get("secrets"):
            if link:
                out.append({"title": PHONE_TITLE, "detail": PHONE_DETAIL, "url": link, "phone": True})
            if in_chat:
                out.append({"title": CHAT_TITLE, "detail": CHAT_DETAIL, "chat": True})
            if not link and not in_chat:
                out.append({"title": HOLD_TITLE, "detail": "回到电脑前在助手窗口里填账号密码", "hold": True})
        else:
            out.append(o)
    kept: list[dict] = []  # 两个「回电脑前再弄」只留一个
    for o in out:
        if all(k["title"] != o["title"] for k in kept):
            kept.append(o)
    return kept


def is_login(options: list[dict]) -> bool:
    return any(o.get("takeover") or o.get("secrets") for o in options)


def kinds_of(options: list[dict]) -> list[str]:
    return next((list(o["secrets"]) for o in options if o.get("secrets")), [])


def cancelled(text: str) -> bool:
    return text.strip() in CANCEL_WORDS
