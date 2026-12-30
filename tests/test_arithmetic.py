"""回答里写明白的算式、合计，程序重算：算错的说出正确的数，看不懂的、对的一律不响。"""
import pytest

from cyber_worker.engine.voice.arithmetic import wrong


@pytest.mark.parametrize(("text", "right"), [
    ("399×24 = 4788，比交的还多", "9576"),
    ("720 元 × 12 × 15 ≈ 18 万", "129600"),
    ("每月多 100 元，一年多 1500 元", "1200"),
    ("80–120 元/节，一周 2 节，一年 80–100 节，3000–4000。", "6400–12000"),
    ("| 项目 | 计算 | 金额 |\n|---|---|---|\n| 基础 | 8433 × 15% | 1965 元 |", "1265"),
    ("| 餐 | 花费 |\n|---|---|\n| 早 | 约8元 |\n| 午 | 约15元 |\n| 晚 | 约10元 |\n| **合计** | 约45元 |", "33"),
])
def test_a_wrong_result_comes_back_with_the_right_one(text, right):
    assert right in "".join(wrong(text))


@pytest.mark.parametrize("text", [
    "399×6 = 2394，拿回 3980-2394-1194 = 392 元。",
    "100–150 元/节，一周 1–2 节，一年 40–50 节，4000–5000 能拿下。",
    "面霜 65 元 / 85g，约 66 ml", "2026-12-31 约 40 人", "（8433+8433）÷2×15×1%=1265",
    "720×12×15≈13 万", "每月多 935 元，一年多 1.1 万",
    "| 餐 | 花费 |\n|---|---|\n| 早 | 8元 |\n| 午 | 看心情 |\n| 晚 | 10元 |\n| 合计 | 45元 |",
])
def test_right_or_unreadable_sums_are_left_alone(text):
    assert wrong(text) == []


PRICES = ("| 渠道 | 价格 | 备注 |\n|---|---|---|\n| 天猫 | 19.31元 | 实付 |\n| 天猫 | 26.41元 | 活动 |\n"
          "| 京东 | ~50元 | 两件 100 元 |\n\n")


def test_what_is_saved_must_fit_the_price_table():
    assert "30.69" in "".join(wrong(PRICES + "**最便宜：天猫，省约 24元**"))
    for right in ("最便宜：天猫，省约 31 元", "最便宜：天猫，比活动价省 7.1 元", "最便宜：天猫", "领券再省 24 元"):
        assert wrong(PRICES + right) == []
    assert wrong(PRICES + "换个话题。\n\n最便宜的办法能省 24 元") == []


def test_a_total_table_must_agree_with_the_details_above_it():
    details = ("| 时间 | 去哪 | 花多少 |\n|---|---|---|\n| 9:00 | 看塔和灵山寺 | **45 元**（22.5×2） |\n"
               "| 12:00 | 素面 | 约 50 元 |\n\n")
    total = "| 项目 | 金额 |\n|---|---|\n| 灵山寺门票 | {} 元 |\n| 午餐 | 50 元 |\n| **总计** | {} 元 |"
    assert "45" in "".join(wrong(details + total.format(150, 200)))
    assert wrong(details + total.format(45, 95)) == []


@pytest.mark.parametrize("tail", [
    "| 看塔（可选） | 80 元 |\n| **合计** | 330 元 |",
    "| 不含看塔 | 330 元 |\n| 看塔 | 80 元 |\n| 总计 | 410 元 |"])
def test_subtotals_and_optional_rows_are_not_added_twice(tail):
    assert wrong("| 项目 | 金额 |\n|---|---|\n| 车 | 30 元 |\n| 午饭 | 150 元 |\n| 晚饭 | 150 元 |\n" + tail) == []
