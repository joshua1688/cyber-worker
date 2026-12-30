"""起了名字存下来的请求：抓包记录过几天就清掉，定时重放、以后再用的按名字从这里取。

里面有登录凭证，文件只有自己能读；每次重放成功后换成最新的凭证。"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import threading
from pathlib import Path

KEPT = ("method", "url", "host", "site", "client", "req_headers")


class SavedRequests:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _load(self) -> dict[str, dict]:
        try:
            got = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return got if isinstance(got, dict) else {}

    def names(self) -> list[str]:
        return list(self._load())

    def get(self, name: str) -> tuple[dict, bytes] | None:
        """（请求的地址、方法、头……, 正文）；started 是存的时间，比它晚的请求里找新凭证。"""
        r = self._load().get(name)
        if r is None:
            return None
        return {**r, "id": "", "req_headers": [tuple(h) for h in r["req_headers"]]}, base64.b64decode(r["body"])

    def put(self, name: str, d: dict, body: bytes, at: float) -> None:
        with self._lock:
            got = self._load()
            got[name] = {**{k: d.get(k) or "" for k in KEPT}, "body": base64.b64encode(body).decode(), "started": at}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            with contextlib.suppress(FileNotFoundError):
                tmp.unlink()
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(got, f, ensure_ascii=False, indent=1)
            tmp.replace(self.path)
