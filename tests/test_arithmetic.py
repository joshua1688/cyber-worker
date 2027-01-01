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


GIFTS = ("三样加起来 455 元，在预算里：\n\n**1. 钓椅**\n- 价格：约 399 元\n\n**2. 坐垫**\n"
         "- 价格：178 元（2 月的价）\n\n**3. 杯子**\n- 价格：约 {} 元起")


def test_the_prices_of_a_numbered_list_are_added_up():
    assert "583.89" in " ".join(wrong(GIFTS.format("6.89")))
    assert not wrong(GIFTS.format("6.89").replace("455", "584"))
    assert not wrong(GIFTS.format("6.89").replace("- 价格：178 元（2 月的价）", "- 价格没查到"))  # 有一样没价
    assert not wrong(GIFTS.format("6.89").replace("三样加起来 455", "前两样加起来 577").replace("前两样", "两样"))
    assert not wrong(GIFTS.format("6.89").replace("178 元", "100-178 元"))


@pytest.mark.parametrize("text", [
    "90680 ÷ 158 ≈ 574：每月这么多", "8.26 × 50 − 7.77 × 50 = 413 − 388.5 = 24.5 元",
    "年应税 = 15000×12 − 2600×12 − 5000×12 = 180000 − 31200 − 60000 = 88800"])
def test_a_right_sum_worked_out_in_stages_is_left_alone(text):
    assert not wrong(text)


def test_a_wrong_stage_is_still_found():
    assert wrong("8.26 × 50 − 7.77 × 50 = 413 − 300 = 113 元")



def test_results_worked_out_right_are_told_apart():
    from cyber_worker.engine.voice.arithmetic import right_results
    assert right_results("合计 12080 ÷ 24 人 = 503 元，不是 480 元；13×320=4160，2×3=7") == {"503", "4160"}


def test_two_columns_that_only_stand_side_by_side_are_no_sum():
    from cyber_worker.engine.voice import arithmetic
    specs = "| 型号 | 内存 | 评分 |\n|---|---|---|\n| 白鹭 S | 12+512 | 4.5 |\n| 云雀 9 | 12+256 | 4.7 |"
    assert not arithmetic.wrong(specs)
    # 写明是算式的、别的行算得对的：照旧查
    assert arithmetic.wrong("| 项目 | 计算 | 金额 |\n|---|---|---|\n| 台灯 | 15×78.5 | 1487.5 |")
    plain = "| 样 | 单子 | 数 |\n|---|---|---|\n| 甲 | 2×30 | 60 |\n| 乙 | 3×40 | 150 |"
    assert arithmetic.wrong(plain) == ["3×40 应该是 120，不是 150"]
