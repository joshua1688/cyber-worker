import re
from pathlib import Path

import pytest

from cyber_worker.engine import choice, form

ACTIONS = [{"title": "提交"}, {"title": "先不提交"}]
FIELDS = form.clean_fields([{"type": "toggle", "label": "带上截图", "value": True},
                            {"type": "text", "label": "补充"},
                            {"type": "choice", "label": "急不急", "options": ["急", "不急"]},
                            {"type": "choices", "label": "在哪出现", "options": ["手机", "电脑"]}])


@pytest.mark.parametrize(("reply", "action"), [
    ("提交", 0), ("提交吧", 0), ("好，提交", 0), ("1", 0), ("先不提交", 1), ("不要提交", 1), ("别提交", 1),
    ("不提交", 1), ("2", 1),
    ("先别提交", 1), ("提交，标题改一下", None), ("是不是提交过了", None), ("这是什么", None)])
def test_only_a_clear_yes_counts_as_yes(reply, action):
    assert form.read(reply, ACTIONS, FIELDS).action == action


def test_what_was_filled_in_comes_back_by_name():
    got = form.read("提交\n带上截图：不要\n补充：只有 Safari 会这样：别的浏览器没事\n急不急：不急\n在哪出现：手机、电脑",
                    ACTIONS, FIELDS)
    assert got.action == 0
    assert got.values == {"带上截图": False, "补充": "只有 Safari 会这样：别的浏览器没事", "急不急": "不急",
                          "在哪出现": ["手机", "电脑"]}
    assert form.values_of(form.filled(FIELDS, got.values))["带上截图"] is False
    only = form.read("带上截图：不要", ACTIONS, FIELDS)
    assert only.action is None and only.values == {"带上截图": False} and not only.other
    assert form.read("随便：什么", ACTIONS, FIELDS).other == "随便：什么"  # 没有这一项：不是填的，原话留着
    assert "带上截图：要" in form.as_lines(FIELDS)


@pytest.mark.parametrize("bad", [{"type": "slider", "label": "多少"}, {"type": "text", "label": ""},
                                 {"type": "text", "label": "a：b"},
                                 {"type": "choice", "label": "选", "options": ["一个"]}])
def test_a_field_written_wrong_is_refused(bad):
    with pytest.raises(ValueError):
        form.clean_fields([bad])


def test_the_page_draws_every_kind():
    js = (Path(form.__file__).parents[1] / "studio/static/assistant/form.js").read_text()
    body = js[js.index("export const KINDS"):js.index("export function formBlock")]
    assert set(re.findall(r"^  (\w+): \{", body, re.M)) == set(form.KINDS)


@pytest.mark.parametrize(("reply", "picked"), [("不要发布", 1), ("先别发布", 1), ("不发布", 1), ("发布", 0), ("发布吧", 0),
                                               ("先不发", 1), ("发布，标题改一下", None), ("不要急着发布，标题改一下", 1)])
def test_saying_no_to_publishing_never_publishes(reply, picked):
    assert choice.confirmed(reply, [{"title": "发布"}, {"title": "先不发"}]) == picked


def test_refusing_one_of_several_is_left_to_the_model():
    assert choice.pick("不要打开网页", [{"title": "打开网页"}, {"title": "视频分析"}]) is None


@pytest.mark.parametrize(("field", "said", "value"), [
    ({"type": "number", "min": 1, "max": 10}, "3", 3), ({"type": "number"}, "12.5", 12.5),
    ({"type": "number", "max": 10}, "11", None),
    ({"type": "number"}, "nan", None), ({"type": "number"}, "几个", None),
    ({"type": "date"}, "2027-02-28", "2027-02-28"), ({"type": "date"}, "2027-02-30", None),
    ({"type": "date", "min": "2027-01-01"}, "2026-12-31", None),
    ({"type": "time"}, "8：05", "08:05"), ({"type": "time"}, "25:00", None)])
def test_numbers_dates_and_times_are_checked(field, said, value):
    one = form.clean_fields([{**field, "label": "多少"}])
    got = form.read(f"提交\n多少：{said}", ACTIONS, one)
    assert got.values.get("多少") == value
    assert got.action == (0 if value is not None else None)  # 填的读不懂：不能当成点了提交


def test_required_fields_left_empty_are_named():
    fields = form.clean_fields([{"type": "text", "label": "标题", "required": True}, {"type": "text", "label": "补充"},
                                {"type": "number", "label": "几个", "required": True, "value": 0}])
    assert form.missing(fields) == ["标题"]  # 0 是填了
    assert not form.missing(form.filled(fields, {"标题": "x"}))


def test_a_first_value_goes_through_the_same_check():
    got = form.clean_fields([{"type": "choice", "label": "哪种", "options": ["大", "小"], "value": "中"},
                             {"type": "number", "label": "几个", "value": "3", "min": "1", "max": "9"},
                             {"type": "toggle", "label": "提醒", "value": True}])
    assert [f["value"] for f in got] == ["", 3, True]
    assert got[1]["min"] == 1
    with pytest.raises(ValueError, match="min 比 max 大"):
        form.clean_fields([{"type": "number", "label": "几个", "min": 9, "max": 1}])


def test_blocks_shown_between_inputs_are_not_answers():
    mixed = [{"show": {"type": "text", "text": "先看这个"}}, *FIELDS]
    assert form.values_of(mixed) == form.values_of(FIELDS)
    assert form.filled(mixed, {"补充": "x"})[0] == mixed[0]
    assert form.as_lines(mixed) == form.as_lines(FIELDS)
