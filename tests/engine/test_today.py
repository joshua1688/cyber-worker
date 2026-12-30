"""「这周末、下周末」是几号由程序算。"""
import datetime

import pytest

from cyber_worker.engine.today import now_line


@pytest.mark.parametrize("day, this, following", [
    ("2026-12-30", "这周六 1月2日、周日 1月3日", "下周一 1月4日、下周六 1月9日、下周日 1月10日"),  # 跨年
    ("2027-01-03", "这周六 1月2日、周日 1月3日", "下周一 1月4日、下周六 1月9日"),  # 星期日还算这周
    ("2027-01-04", "这周六 1月9日、周日 1月10日", "下周一 1月11日、下周六 1月16日"),
])
def test_weekends_are_counted_from_monday(day, this, following):
    line = now_line(datetime.datetime.fromisoformat(f"{day}T09:05"))
    assert line.startswith(f"现在：{day} 星期") and " 09:05（" in line
    assert this in line and following in line
