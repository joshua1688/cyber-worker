"""给人看的文件大小：全项目一个写法（网页上是 common.js 的 fileSize，规则一样）。"""
from __future__ import annotations

UNITS = ("B", "KB", "MB", "GB", "TB")
STEP = 1024


def file_size(n: float) -> str:
    """单位跟着大小走：满 1 GB 写 GB，满 1 MB 写 MB……；不到 10 留一位小数（3.2 GB），10 以上取整（386 MB）。"""
    n = max(0.0, float(n or 0))
    unit = 0
    while round(n) >= STEP and unit < len(UNITS) - 1:
        n /= STEP
        unit += 1
    if unit == 0:
        return f"{round(n)} B"
    text = f"{n:.1f}".removesuffix(".0") if n < 10 else str(round(n))
    return f"{text} {UNITS[unit]}"


def spoken_time(seconds: float) -> str:
    """写成字的时间：4分54秒、1小时2分5秒。聊天软件不会把它当成视频里能点的时间点（「4:54」会变成链接）。
    零头舍掉，和播放器显示的一样（270.6 秒的视频播放器写 4:30，不是 4:31）。"""
    total = max(0, int(seconds))
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}小时{m}分{s}秒" if h else f"{m}分{s}秒"


def span_text(seconds: float) -> str:
    """用了多久：45 秒、7 分 45 秒、2 分钟、1 小时 5 分钟（网页上是 common.js 的 spanText，规则一样）。"""
    total = max(0, int(seconds + 0.5))
    parts = [(n, unit) for n, unit in ((total // 3600, "小时"), (total // 60 % 60, "分"), (total % 60, "秒")) if n]
    if not parts:
        return "0 秒"
    if parts[-1][1] == "分":
        parts[-1] = (parts[-1][0], "分钟")
    return " ".join(f"{n} {unit}" for n, unit in parts)
