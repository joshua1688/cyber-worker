"""保密内容：账号密码只在打字那一下换进去，显示成圆点"""

from __future__ import annotations

import re
import time

from cyber_worker.automation.agent.base import (
    LiveError,
)
from cyber_worker.automation.agent.state import (
    ACTIVE,
)
from cyber_worker.engine import planner

# 用户给的保密内容（账号 / 密码 / 验证码）：模型只看得到代号 {密码1}，真值只在打字那一下换进去
SECRET_KINDS, SECRET_REF = planner.SECRET_KINDS, planner.SECRET_NAME


CODED = ("密码",)  # 只有密码给模型代号；账号、验证码照原文给


HOLD_WAIT = 4 * 3600.0  # 「回电脑前再弄」：问题最多再等这么久


SHORT_SECRET = 4  # 这么短的真值只按整个词换（「12」不能把「2012」换掉一半）


def seal(x, found: list[tuple[str, str]]):
    """字符串、列表、元组、字典里出现的真值换成 {代号}（found：(真值, 代号)，长的在前）。"""
    if isinstance(x, str):
        for value, name in found:
            if len(value) < SHORT_SECRET:
                x = re.sub(rf"(?<![^\W_]){re.escape(value)}(?![^\W_])", f"{{{name}}}", x)
            else:
                x = x.replace(value, f"{{{name}}}")
        return x
    if isinstance(x, tuple):
        return tuple(seal(v, found) for v in x)
    if isinstance(x, list):
        return [seal(v, found) for v in x]
    if isinstance(x, dict):
        return {k: seal(v, found) for k, v in x.items()}
    return x


class SecretsMixin:
    """LiveRunner 的一部分（mixin）：保密内容：账号密码只在打字那一下换进去，显示成圆点"""

    def give_secrets(self, worker: str, values: dict) -> list[str]:
        """用户在选项里填了账号 / 密码 / 验证码：真值留在这件事的内存里，只能在现在这个网站（程序）上填；
        模型只拿到代号（{密码1}），在等回答的就是回答。返回代号。"""
        with self._lock:
            w = self._workers.get(worker or self._focus or "")
            if w is None or w.run is None or w.run.status not in ACTIVE:
                raise LiveError("现在没有在干活的帮手")
            run, driver = w.run, w.driver
        bundle, host = driver.where() if driver is not None and hasattr(driver, "where") else ("", "")
        names, chips, plain = [], [], []
        for kind in SECRET_KINDS:
            value = str(values.get(kind) or "")
            if not value:
                continue
            if kind not in CODED:  # 账号不算秘密：照原文给模型
                plain.append(f"{kind}是「{value}」")
                chips.append({"kind": kind, "text": value})
                continue
            n = 1 + sum(x["kind"] == kind for x in w.secrets.values())
            name = f"{kind}{n}"
            w.secrets[name] = {"value": value, "kind": kind, "bundle": bundle, "host": host}
            names.append(f"{{{name}}}")
            chips.append({"kind": kind, "text": "" if kind == "密码" else value})  # 页面上：账号、验证码照写，密码画圆点
        if not names and not plain:
            raise LiveError("没填内容")
        where = host or "这个程序"
        with self._lock:
            run.told += 1
            run.talk.append({"you": "（保密内容）", "secrets": chips, "at": len(run.steps), "heard": False, "reply": "",
                             "answer": True, "q": run.note})
            self.version += 1
        coded = (f"{'、'.join(names)}（保密：你只看得到代号）。要填就用 type，text 写代号，程序会把真的内容"
                 f"填进去；只能在 {where} 上填。不要说出、复述、猜它们") if names else ""
        w.inbox.put("我给了" + "；".join(x for x in ("，".join(plain), coded) if x))
        return names

    def _secret_lines(self) -> tuple[tuple[str, str], ...]:
        return tuple((name, f"{s['kind']}，只能在 {s['host'] or '给的那个程序'} 上填") for name, s in self._w.secrets.items())

    def _seal(self, x):
        """要交给模型的文字里，用户给的保密内容（真值）换成代号：屏幕上读到的、做过的事、插的话都算。"""
        found = sorted(((s["value"], name) for name, s in self._w.secrets.items() if s["value"]), key=lambda v: -len(v[0]))
        return seal(x, found) if found else x

    def _reveal(self, text: str) -> str:
        """给你看的回答：代号换回你给的账号、验证码，密码只写圆点。"""
        def back(m):
            got = self._w.secrets.get(m.group(1))
            return m.group(0) if got is None else "••••••" if got["kind"] == "密码" else got["value"]
        return SECRET_REF.sub(back, text)

    def _unseal(self, text: str, driver) -> tuple[str, str]:
        """type 的文字里的保密代号换成真值（真的打进去的）和圆点（页面上一个个显示的）。
        不是这件事给的代号、或者现在不在给的那个网站上：不填，抛 LiveError。"""
        real, look = text, text
        bundle, host = driver.where() if hasattr(driver, "where") else ("", "")
        for name in dict.fromkeys(SECRET_REF.findall(text)):
            s = self._w.secrets.get(name)
            if s is None:
                raise LiveError(f"没有叫「{name}」的保密内容：只能用用户给你的代号")
            if (s["host"] and s["host"] != host) or (s["bundle"] and s["bundle"] != bundle):
                raise LiveError(f"「{name}」只能在 {s['host'] or '给的那个程序'} 上填，现在的页面不是那里，没填")
            real = real.replace(f"{{{name}}}", s["value"])
            look = look.replace(f"{{{name}}}", "•" * len(s["value"]))
        return real, look

    def hold_answer(self, worker: str) -> None:
        """你在聊天软件里说「回电脑前再弄」：正在问的问题多等一阵（HOLD_WAIT），等你回到电脑前在窗口里登录。"""
        with self._lock:
            w = self._workers.get(worker or self._focus or "")
            if w is not None and w.run is not None and w.run.status == "waiting":
                w.hold_until = time.monotonic() + HOLD_WAIT
