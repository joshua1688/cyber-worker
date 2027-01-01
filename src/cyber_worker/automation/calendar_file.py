"""日历文件（iCalendar，RFC 5545）：补齐必填的几样，不然有的日历软件不收；时间、标题照写的，不动。"""
from __future__ import annotations

import datetime as dt
import re
import uuid

_EVENT = re.compile(r"BEGIN:(VEVENT|VTODO)\r?\n(.*?)END:\1", re.S)


def completed(text: str, now: dt.datetime | None = None) -> str:
    """每个日程没有编号（UID）、生成时间（DTSTAMP）的补上；没写日历头尾的包起来；换行用 CRLF。"""
    stamp = (now or dt.datetime.now(dt.UTC)).strftime("%Y%m%dT%H%M%SZ")

    def fill(m: re.Match) -> str:
        have = {line.split(":")[0].split(";")[0].upper() for line in m[2].splitlines()}
        more = "" if "UID" in have else f"UID:{uuid.uuid4()}\n"
        more += "" if "DTSTAMP" in have else f"DTSTAMP:{stamp}\n"
        return f"BEGIN:{m[1]}\n{more}{m[2]}END:{m[1]}"
    out = _EVENT.sub(fill, text.strip())
    if not out.startswith("BEGIN:VCALENDAR"):
        out = f"BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//cyber-worker//CN\n{out}\nEND:VCALENDAR"
    return "\r\n".join(out.splitlines()) + "\r\n"
