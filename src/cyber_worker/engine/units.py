"""给人看的文件大小：全项目一个写法（网页上是 common.js 的 fileSize，规则一样）。"""
from __future__ import annotations

UNITS = ("B", "KB", "MB", "GB", "TB")
STEP = 1024


def file_size(n: float) -> str:
    """单位跟着大小走：满 1 GB 写 GB，满 1 MB 写 MB……；不到 10 留一位小数（3.2 GB），10 以上取整（386 MB）。"""
    n = max(0.0, float(n or 0))
    unit = 0
    while n >= STEP and unit < len(UNITS) - 1:
        n /= STEP
        unit += 1
    if unit == 0:
        return f"{round(n)} B"
    text = f"{n:.1f}".removesuffix(".0") if n < 10 else str(round(n))
    if text == str(STEP) and unit < len(UNITS) - 1:  # 1023.6 MB 四舍五入成 1024：进一位写 1 GB
        text, unit = "1", unit + 1
    return f"{text} {UNITS[unit]}"


def spoken_time(seconds: float) -> str:
    """写成字的时间：4分54秒、1小时2分5秒。聊天软件不会把它当成视频里能点的时间点（「4:54」会变成链接）。
    零头舍掉，和播放器显示的一样（270.6 秒的视频播放器写 4:30，不是 4:31）。"""
    total = max(0, int(seconds))
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}小时{m}分{s}秒" if h else f"{m}分{s}秒"
