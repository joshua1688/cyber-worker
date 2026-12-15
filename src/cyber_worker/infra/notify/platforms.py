"""可添加的聊天软件（渠道类型）：界面上的名称、配置步骤、要填的字段，以及按字段构造渠道实例。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass

from cyber_worker.engine.ports.notify import NotifyError

from .discord import DiscordBot
from .im import DingTalkBot, FeishuBot
from .qq import QQBot
from .telegram import TelegramBot
from .webhook import CustomWebhook, WeComRobot


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    placeholder: str = ""
    secret: bool = False


@dataclass(frozen=True)
class Platform:
    id: str
    name: str
    two_way: bool
    steps: tuple[str, ...]
    fields: tuple[Field, ...]
    recommended: bool = False
    icon: str = ""   # 图标库里的应用名（官方图标）；空 = 通用图标
    region: str = ""  # cn 国内 / intl 国外 / 空 = 其他（自定义）
    links: tuple[tuple[str, str], ...] = ()  # 说明里哪几个字做成链接：（字, 地址），点了直接打开那个后台 / 说明页


# 国内四个在前、国外两个在后，组内按热度排；自定义 Webhook 放最后
PLATFORMS = (
    Platform("feishu", "飞书", True, (
        "打开飞书开放平台，创建一个「企业自建应用」，加上「机器人」能力",
        "事件与回调都选「长连接」（不用公网地址）：事件添加「接收消息」，回调添加「卡片回传交互」（点卡片上的按钮用）",
        "把下面两项填进来，然后在飞书里给机器人发一句话，就连好了",
    ), (Field("app_id", "App ID", "cli_a1b2c3…"), Field("app_secret", "App Secret", "", True)),
        recommended=True, icon="飞书", region="cn", links=(("飞书开放平台", "https://open.feishu.cn/app"),)),
    Platform("dingtalk", "钉钉", True, (
        "打开钉钉开发者后台，创建一个「企业内部应用」，加上「机器人」能力",
        "消息接收模式选「Stream 模式」（不用公网地址）",
        "把下面两项填进来，然后在钉钉里给机器人发一句话，就连好了",
    ), (Field("client_id", "Client ID", "ding…"), Field("client_secret", "Client Secret", "", True)), icon="钉钉", region="cn",
        links=(("钉钉开发者后台", "https://open-dev.dingtalk.com/"),)),
    Platform("qq", "QQ", True, (
        "打开 QQ 开放平台，创建一个机器人",
        "在「开发管理」里记下 AppID 和 AppSecret；在「沙箱配置」里把自己的 QQ 加进去（没上线前只有沙箱里的人能用）",
        "把下面两项填进来，然后在 QQ 里给机器人发一句话，就连好了",
    ), (Field("app_id", "AppID", "1020…"), Field("app_secret", "AppSecret", "", True)), icon="QQ", region="cn",
        links=(("QQ 开放平台", "https://q.qq.com/qqbot/"),)),
    Platform("wecom", "企业微信群", False, (
        "在企业微信群里点右上角「…」›「群机器人」›「添加」",
        "复制机器人的 Webhook 地址",
        "填进来，自动连上并发一条测试消息",
    ), (Field("url", "Webhook 地址", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…", True),),
        icon="企业微信", region="cn", links=(("群机器人", "https://developer.work.weixin.qq.com/document/path/91770"),)),
    Platform("telegram", "Telegram", True, (
        "在 Telegram 里找 @BotFather，发 /newbot 建一个机器人",
        "复制它给你的 Bot Token",
        "填进来，然后给机器人发一句话，就连好了",
    ), (Field("token", "Bot Token", "123456:ABC…", True),), icon="Telegram Messenger", region="intl",
        links=(("@BotFather", "https://t.me/BotFather"),)),
    Platform("discord", "Discord", True, (
        "在 Discord Developer Portal 建一个应用，加 Bot，打开「Message Content Intent」",
        "把 Bot 邀请进你的服务器；打开开发者模式，右键频道「复制频道 ID」",
        "把下面两项填进来，自动连上并发一条测试消息",
    ), (Field("token", "Bot Token", "", True), Field("channel", "频道 ID", "1234567890…")), icon="Discord", region="intl",
        links=(("Discord Developer Portal", "https://discord.com/developers/applications"),)),
    Platform("webhook", "自定义 Webhook", False, (
        "准备一个能接收 POST 请求的地址（自己的服务器、自动化平台都行）",
        "每条推送是一个 JSON：event、title、text、link",
        "填进来，自动连上并发一条测试消息",
    ), (Field("url", "Webhook 地址", "https://…", True),)),
)


def platform(pid: str) -> Platform:
    for p in PLATFORMS:
        if p.id == pid:
            return p
    raise NotifyError("没有这个平台")


def build(pid: str, values: dict[str, str], target: str = "", on_bind: Callable[[str], None] | None = None):
    """按字段构造渠道（不连网）。缺字段抛 NotifyError。"""
    p = platform(pid)
    missing = [f.label for f in p.fields if not str(values.get(f.key, "")).strip()]
    if missing:
        raise NotifyError(f"还没填：{'、'.join(missing)}")
    v = {k: str(x).strip() for k, x in values.items()}
    if pid == "feishu":
        return FeishuBot(v["app_id"], v["app_secret"], target, on_bind)
    if pid == "qq":
        return QQBot(v["app_id"], v["app_secret"], target, on_bind)
    if pid == "dingtalk":
        return DingTalkBot(v["client_id"], v["client_secret"], target, on_bind)
    if pid == "telegram":
        return TelegramBot(v["token"], target, on_bind)
    if pid == "discord":
        return DiscordBot(v["token"], v["channel"], target, on_bind)
    if pid == "wecom":
        return WeComRobot(v["url"])
    return CustomWebhook(v["url"])


def to_dict(p: Platform) -> dict:
    return asdict(p)
