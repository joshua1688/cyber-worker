"""飞书、钉钉机器人：发消息走开放平台 REST API（tenant / app access token），收消息走长连接子进程（inbound.py）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

from cyber_worker.engine.ports.notify import Notice, NotifyError

from .base import TwoWay
from .http import call, plain

RESTART_GAP = (2, 5, 15, 30, 60)  # 长连接子进程退出后的重启退避（秒）
TOKEN_MARGIN = 300               # access token 提前这么多秒刷新


class _LongConnection(TwoWay):
    """收消息：拉起 inbound 子进程，读它的 JSON 行；子进程退出就按退避重启。"""
    kind = ""

    def __init__(self, ident: str, secret: str, target: str = "", on_bind=None):
        super().__init__(target, on_bind)
        self.ident, self.secret = ident.strip(), secret.strip()
        if not self.ident or not self.secret:
            raise NotifyError("两项都要填")
        self._token, self._token_until = "", 0.0
        self._proc: subprocess.Popen | None = None

    def _listen(self) -> None:
        fails = 0
        while not self._stop.is_set():
            env = {**os.environ, "CW_NOTIFY_ID": self.ident, "CW_NOTIFY_SECRET": self.secret}
            self._proc = proc = subprocess.Popen([sys.executable, "-m", "cyber_worker.infra.notify.inbound", self.kind],
                                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True)
            for line in proc.stdout:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("state") == "error":
                    self._set("error", msg.get("error", ""))
                elif msg.get("state") == "connected":
                    fails = 0
                    if self.target:
                        self._set("connected")
                elif "text" in msg:
                    self._heard(msg["text"], msg.get("target", ""))
            proc.wait()
            fails += 1
            self._stop.wait(RESTART_GAP[min(fails - 1, len(RESTART_GAP) - 1)])

    def stop(self) -> None:
        super().stop()
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()

    def token(self) -> str:
        if self._token and time.time() < self._token_until:
            return self._token
        self._token, ttl = self._fetch_token()
        self._token_until = time.time() + max(60, ttl - TOKEN_MARGIN)
        return self._token

    def _fetch_token(self) -> tuple[str, int]:
        raise NotImplementedError

    def check(self) -> None:
        self.token()


class FeishuBot(_LongConnection):
    kind = "feishu"
    BASE = "https://open.feishu.cn/open-apis"

    def _fetch_token(self) -> tuple[str, int]:
        r = call("POST", f"{self.BASE}/auth/v3/tenant_access_token/internal", {"app_id": self.ident, "app_secret": self.secret})
        if r.get("code", 0) != 0:
            raise NotifyError(f"飞书不认这组 App ID / App Secret：{r.get('msg', '')}")
        return r["tenant_access_token"], int(r.get("expire", 7200))

    def _send_to(self, target: str, notice: Notice) -> None:
        r = call("POST", f"{self.BASE}/im/v1/messages?receive_id_type=chat_id",
                 {"receive_id": target, "msg_type": "text", "content": json.dumps({"text": plain(notice)}, ensure_ascii=False)},
                 headers={"Authorization": f"Bearer {self.token()}"})
        if r.get("code", 0) != 0:
            raise NotifyError(f"飞书没发出去：{r.get('msg', '')}")


class DingTalkBot(_LongConnection):
    """企业内部应用机器人：robotCode 与 Client ID（AppKey）相同；主动推送用单聊批量发送接口（oToMessages/batchSend）。"""
    kind = "dingtalk"
    BASE = "https://api.dingtalk.com/v1.0"

    def _fetch_token(self) -> tuple[str, int]:
        r = call("POST", f"{self.BASE}/oauth2/accessToken", {"appKey": self.ident, "appSecret": self.secret})
        if not r.get("accessToken"):
            raise NotifyError(f"钉钉不认这组 Client ID / Client Secret：{r.get('message', '')}")
        return r["accessToken"], int(r.get("expireIn", 7200))

    def _send_to(self, target: str, notice: Notice) -> None:
        call("POST", f"{self.BASE}/robot/oToMessages/batchSend",
             {"robotCode": self.ident, "userIds": [target], "msgKey": "sampleText",
              "msgParam": json.dumps({"content": plain(notice)}, ensure_ascii=False)},
             headers={"x-acs-dingtalk-access-token": self.token()})
