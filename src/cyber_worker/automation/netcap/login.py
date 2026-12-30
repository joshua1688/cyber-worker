"""从接口响应看出「要登录才给」（访问控制拒绝）：画面上不一定有登录墙，数据里看得出来。

算一次拒绝：401 / 407；或者响应里的提示（message / msg / error …）说要登录，同时状态码 ≥ 400 或业务码不是成功；
或者要的是内容，回来的却是一张登录页（标题说登录、带密码框或扫码登录）。
只问「我是谁」的接口（导航栏、账号信息、未读消息）没登录也会这么回，那不算内容被挡。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

LOGIN_WORDS = re.compile(r"登录|登陆|未授权|请先登|sign[\s_-]?in|log[\s_-]?in|logged[\s_-]?in|unauthori[sz]ed|"
                         r"authenticat|need[_\s-]?login|not[_\s-]?login|session expired|会话过期", re.I)
SELF_INFO = re.compile(r"(^|/)(nav|navbar|user/?info|userinfo|me|self|account|passport|login|logout|unread|notice|"
                       r"notification|msgfeed|session|token|captcha|qrcode|sso|oauth|auth|config|settings|report|"
                       r"log|track|stat|ping|heartbeat)(/|\?|$|\.)", re.I)
MESSAGE_KEYS = ("message", "msg", "error", "errmsg", "error_msg", "err_msg", "errormsg", "error_description", "detail",
                "reason", "tips", "toast", "prompt", "status_msg", "description")
CODE_KEYS = ("code", "errno", "err_no", "error_code", "errcode", "status_code", "ret", "retcode", "status")
OK_CODES = {"0", "200", "ok", "success", "true", "1000"}
LOGIN_PAGE = re.compile(r"<title[^>]*>[^<]{0,40}(登录|登陆|sign\s?in|log\s?in)[^<]{0,40}</title>", re.I)
LOGIN_FORM = re.compile(r"type=[\"']?password|扫码登录|二维码登录|qrcode[-_]?login", re.I)
BODY_MAX = 64 * 1024   # 拒绝的响应都很小；大的是正常内容


@dataclass(frozen=True)
class Refusal:
    url: str
    status: int
    said: str          # 接口自己的话（「账号未登录」），没写就是状态码


def _said(data: object) -> tuple[str, str]:
    """(提示, 业务码)：顶层和 data / error 里一层。"""
    if not isinstance(data, dict):
        return "", ""
    layers = [data] + [v for k, v in data.items() if k in ("error", "data", "result", "meta") and isinstance(v, dict)]
    said = code = ""
    for layer in layers:
        for k in MESSAGE_KEYS:
            v = layer.get(k)
            if isinstance(v, str) and v.strip() and not said:
                said = v.strip()
        for k in CODE_KEYS:
            v = layer.get(k)
            if isinstance(v, (int, str)) and not isinstance(v, bool) and str(v).strip() and not code:
                code = str(v).strip().lower()
        if layer.get("need_login") is True or layer.get("needLogin") is True or layer.get("login_required") is True:
            said = said or "need_login"
            code = code or "need_login"
    return said, code


def said_of(body: bytes | None) -> str:
    """响应里接口自己说的那句（「访问权限不足」）；没有是空。"""
    try:
        data = json.loads(body or b"")
    except ValueError:
        return ""
    return _said(data)[0][:60]


def outcome_of(body: bytes | None) -> tuple[str, str]:
    """响应里接口自己说的（提示, 业务码）：HTTP 200 也可能是「已经领过」「未登录」。没写是空。"""
    try:
        data = json.loads(body or b"")
    except ValueError:
        return "", ""
    said, code = _said(data)
    return said[:200], code


def refusal(url: str, status: int, body: bytes | None) -> Refusal | None:
    path = url.split("://", 1)[-1].split("/", 1)[-1] if "://" in url else url
    if SELF_INFO.search("/" + path.split("?")[0]):
        return None
    if status in (401, 407):
        return Refusal(url, status, f"HTTP {status}")
    if not body or len(body) > BODY_MAX:
        return None
    text = body.decode("utf-8", "replace").strip()
    try:
        data = json.loads(text) if text[:1] in "{[" else None
    except ValueError:
        data = None
    if data is None and text[:1] == "<" and LOGIN_PAGE.search(text) and LOGIN_FORM.search(text):
        return Refusal(url, status, "回来的是登录页")
    said, code = _said(data)
    if not said or not LOGIN_WORDS.search(said):
        return None
    if status >= 400 or (code and code not in OK_CODES):
        return Refusal(url, status, said[:60])
    return None
