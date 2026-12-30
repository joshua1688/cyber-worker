"""往设备上装应用的硬规矩：用户说了要装才装；核对不出是不是原版的，问过再装。"""
from __future__ import annotations

import re

from cyber_worker.engine.planner.checks import form, rule
from cyber_worker.engine.planner.situation import Rejected, Situation

WANTS = re.compile(r"(?<![别不假服包西着])装(?!作|饰|修|备)|安装|下载|install", re.I)
REFUSES = re.compile(r"(?:别|不要|不用|先不|不)(?:再)?(?:安?装|下载)")
PACKAGE = re.compile(r"[A-Za-z]\w*(?:\.\w+)+")
UNVERIFIED = "没装：核对不出"  # automation/agent/tools/install 说「先问」时的开头


def agreed(said: str) -> bool:
    return bool(WANTS.search(said)) and not REFUSES.search(said)


@form("find_app")
def _find_form(tool: str, args: dict, s: Situation) -> dict:
    if not str(args.get("name") or "").strip():
        raise Rejected("find_app 要写 name：应用的全名")
    return args


@form("install_app")
def _install_form(tool: str, args: dict, s: Situation) -> dict:
    if not PACKAGE.fullmatch(str(args.get("package") or "").strip()):
        raise Rejected("install_app 的 package 要写包名（com.… 这样）：先用 find_app 查，不要猜")
    url, path = str(args.get("url") or "").strip(), str(args.get("path") or "").strip()
    if bool(url) == bool(path):
        raise Rejected("install_app 要写 url（下载地址）或 path（下好的文件），写一个")
    if url and not url.startswith(("https://", "http://")):
        raise Rejected("install_app 的 url 要写完整的网址")
    return args


@rule("install_app")
def _install_rule(tool: str, args: dict, s: Situation) -> dict:
    said = [s.task, *s.steers, *s.new_words]
    if not any(agreed(x) for x in said) or any(REFUSES.search(x) for x in said[-1:]):
        raise Rejected("用户还没说要装：先 ask_user 问要不要在设备上装这个应用")
    if args.get("unverified_ok"):
        asked = next((i for i, x in enumerate(s.done) if UNVERIFIED in x), None)
        if asked is None or not (s.steers or s.new_words):
            raise Rejected("unverified_ok 只能在程序说核对不出、你问过用户、他说照装以后才写")
    return args
