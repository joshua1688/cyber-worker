"""往设备上装应用（sideload）前的判断：包是不是用户要的那个、签名对不对得上、能不能直接装。

改过的包换不了原来的签名：和已知的签名、另一家来源的签名对得上，就是原版；对不上一定不装；
没有东西可对的不替用户决定，先问。
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from cyber_worker.engine.units import file_size

# 包名 → 开发者签名证书的 SHA-256（2026-12-25 核对）。抖音的来自官网，豆包、12306 和已经装在真机上的对过，
# 其余取自应用市场当时的包：以后换了签名就装不上，要重新核对再改
SIGNERS = {
    "com.ss.android.ugc.aweme": "5182ae3b1b85337bb182cf24882449f84447ded18e296a747a9f6a0a2622512e",
    "com.taobao.taobao": "c5e9bc4c5cc7a34482c627cb9a76b88e30b509d0da3ba54a66274200e19c2743",
    "com.jingdong.app.mall": "a5fdbfa8a769a9f2041c7f6706a52b8d981c0f12a6f10e989a9f583a43ed217d",
    "com.xunmeng.pinduoduo": "dd3923e78df33f08b0fb4a533ab1e860425ca7f6777fbe14f85a6cf5687143d6",
    "com.sankuai.meituan": "73a611c3a01dc6e11388873daeee1e556ad9e5768e5c222055f508a24c3a8215",
    "com.taobao.idlefish": "e4c15e30502f8da0e878e0fe73877403b8d99f8f761809507a6512ecfed84909",
    "me.ele": "3542d5a0ae703e13044b8007675c4fc72c146cc908bef109be966d30b87fcae8",
    "com.xingin.xhs": "f375f0f6af7c94c364b35cd6f6a66d64aefae66e32f935b48773c0faad04c121",
    "com.zhihu.android": "bd8450557cb3965c051f1611d4286a5f029b909cae3de757ec152d0563c3f7fa",
    "com.larus.nova": "ff04b47ec9dd20b79f758af67a184926db00ac55cfd2a01e03fba9a1dca9de2a",
    "com.MobileTicket": "53a2508d2efcef95deadf8ff74ef41eadcd1e96fbcc49b53d741787806c01904",
}
OK, ASK, REFUSE = "ok", "ask", "refuse"


@dataclass(frozen=True)
class Listing:
    """应用市场里的一条。developer、listed_size 来自另一家市场，没查到是空的。"""
    name: str
    package: str
    url: str = ""
    size: int = 0
    developer: str = ""
    listed_size: int = 0
    source: str = ""

    def line(self) -> str:
        mb = f"，{file_size(self.size)}" if self.size else ""
        return f"「{self.name}」包名 {self.package}{mb}，开发公司：{self.developer or '没查到'}（{self.source}）"


@dataclass(frozen=True)
class Package:
    """安装包里写着的。"""
    package: str
    version: str
    signer: str  # 开发者签名证书的 SHA-256，没有新式签名是空的
    size: int = 0


def judge(got: Package, wanted: str, market: Listing | None = None, market_signer: str = "",
          from_market: bool = False) -> tuple[str, str]:
    """（ok / ask / refuse, 原因）。market：市场里同一个包名的那条；market_signer：那边的包的签名；
    from_market：这个包就是从那个市场下的（自己跟自己对不算，改看另一家市场标的大小）。"""
    if got.package != wanted:
        return REFUSE, f"这个安装包是 {got.package}，不是要装的 {wanted}"
    if known := SIGNERS.get(wanted):
        return (OK, "签名和官方的一致") if got.signer == known else (REFUSE, "签名和官方的对不上，可能被人改过")
    if not from_market and market_signer and got.signer:
        if got.signer == market_signer:
            return OK, f"签名和{market.source if market else '应用市场'}上的一致"
        return REFUSE, "签名和应用市场上的对不上，两边有一个不是原版"
    if from_market and market and market.developer and market.listed_size == got.size > 0:
        return OK, f"和另一家市场标的开发公司（{market.developer}）、大小都对得上"
    who = f"，市场上写的开发公司是{market.developer}" if market and market.developer else ""
    return ASK, f"没有别的来源能核对它是不是原版{who}"


FAILURES = (  # 系统回的安装失败代码 → 给人看的原因和怎么办
    ("USER_RESTRICTED", "手机没让装：请用户在手机上点「允许」或「继续安装」；没弹出来就到开发者选项里打开「USB 安装」，再装一次"),
    ("VERIFICATION_FAILURE", "手机自己的安全检查没让装：别绕过去，告诉用户"),
    ("UPDATE_INCOMPATIBLE", "手机上已经有一个同名的，签名不一样，装不上去：不要替用户卸载，问他"),
    ("VERSION_DOWNGRADE", "手机上装着的比这个还新，不用装"),
    ("INSUFFICIENT_STORAGE", "手机空间不够：请用户腾点地方"),
    ("NO_MATCHING_ABIS", "这个安装包和手机的处理器不配，换一个来源的"),
    ("OLDER_SDK", "手机的系统版本太旧，装不了这个版本"),
    ("MISSING_SPLIT", "这个安装包不完整，换一个来源的"),
)


def explain(error: str) -> str:
    return next((why for code, why in FAILURES if code in error), "手机没装上，换一个来源的安装包试一次")


def best(listings: Sequence[Listing], package: str) -> Listing | None:
    return next((x for x in listings if x.package == package), None)
