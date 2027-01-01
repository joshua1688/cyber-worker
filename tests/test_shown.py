"""给用户看的字里不出现内部参数（编号、工具名、图片库编号、占位说明、整串路径）。"""
import pytest

from cyber_worker.engine.shown import for_user


@pytest.mark.parametrize("raw, shown", [
    ("直接拖，从苹果(e290)拖到虚线圆圈的位置。", "直接拖，从苹果拖到虚线圆圈的位置。"),
    ("拖动「[图片，没写名字：要知道是什么得放大看]」到「虚线圆圈」", "拖动「图片」到「虚线圆圈」"),
    ("[图片：苹果]在左边", "苹果在左边"),
    ("点 e12 号按钮", "点那个按钮"),
    ("让 w2 去查天气", "让帮手去查天气"),
    ("game1 还在跑，先等", "后台还在跑，先等"),
    ("截好了，截图编号 2026-12-04/c0d758e425d1654d.png", "截好了，"),
    ("全文存为结果 #3，接着看", "全文，接着看"),
    ("用 video_find 找第一次出现", "找第一次出现"),
    ("把 target=e12 点一下", "把那个点一下"),
    ("打开 bilibili.com/video/BV1x?from=11&p=2 看看", "打开 bilibili.com/video/BV1x?from=11&p=2 看看"),  # 网址参数不动
    ("链接里带上 from=11 再打开", "链接里带上 from=11 再打开"),
    ("分析 /Users/someone/videos/海贼王/海贼王.mp4 这个视频", "分析海贼王.mp4 这个视频"),
    ("iPhone e15 型号", "iPhone e15 型号"),       # 挨着英文词：是型号
    ("视频是 mp4 格式，h264 编码", "视频是 mp4 格式，h264 编码"),
])
def test_internal_parameters_never_reach_the_user(raw, shown):
    assert for_user(raw) == shown


def test_answers_keep_plain_words_and_lose_only_what_is_clearly_internal():
    assert for_user("show 的图 {\"capture\": \"x\"} 和 e12 都在", strict=False) == "show 的图 和 e12 都在"


def test_a_run_snapshot_shows_cleaned_steps():
    from cyber_worker.automation.agent.state import Step
    from cyber_worker.automation.live import Run
    run = Run("r1", "拖苹果")
    run.steps.append(Step("拖动「[图片，没写名字：要知道是什么得放大看]」", "从苹果(e290)拖过去"))
    st = run.snapshot()["steps"][0]
    assert st["name"] == "拖动「图片」" and st["think"] == "从苹果拖过去"


@pytest.mark.parametrize("raw, shown", [
    ("验证失败，新题是选包含苹果的方格，用task模式处理", "验证失败，新题是选包含苹果的方格，处理"),
    ("换成 `look` 再找一次", "再找一次"),
    ("用 app 打开相册", "用 app 打开相册"),
])
def test_single_word_field_names_are_dropped_only_when_named_as_such(raw, shown):
    assert for_user(raw) == shown


def test_web_addresses_are_kept_as_they_are():
    url = "http://127.0.0.1:8765/play.html?from=1"
    assert for_user(f"打开 {url}") == f"打开 {url}"
    assert for_user(f"打开 {url} ，用 e12 点开始") == f"打开 {url}，用那个点开始"


def test_a_long_address_is_shortened_in_steps_but_kept_in_answers():
    """带着整段参数的网址在步骤里能占满一屏：只留前面一截。回答正文里的要能点，保持完整。"""
    url = "https://github.com/someone/project/issues/new?title=" + "%E5%81%9A" * 60
    assert for_user(f"打开 {url}") == "打开 github.com/someone/project/issues/new…"
    assert for_user(f"看这里 {url}", strict=False) == f"看这里 {url}"


def test_indented_list_points_keep_their_indent():
    """清单里分点再分点：行首的缩进是排版，不能被并成一个空格。"""
    text = "1. 第一个月\n   - 刀工\n      - 切土豆丝"
    assert for_user(text, strict=False) == text


def test_capture_file_names_never_reach_the_user():
    assert for_user("和上次那张（1344188afc5a0d27.jpg）内容基本一样", strict=False) == "和上次那张内容基本一样"
    assert for_user("截图编号 2026-12-11/9aedaf8c426493e7.jpg", strict=False) == ""
    assert for_user("文件 report.jpg 在桌面", strict=False) == "文件 report.jpg 在桌面"


def test_advice_for_the_model_never_reaches_the_user():
    """失败原因里写给模型的半句（换个叫法再试、去问用户）：模型照看，页面、通知上去掉，事实那半句留着。"""
    from cyber_worker.engine import fuzzy
    from cyber_worker.engine.shown import for_user, to_model
    for fact, advice in (("这台电脑上没找到「记事簿」这个程序。", "换它的英文名再试一次，还没有再告诉用户"),
                         ("记事本开着，但没有看得见的窗口（可能最小化了）", "告诉用户先把它打开"),
                         ("还不能自己操作选文件的窗口", "用 ask_user 请用户选好")):
        for strict in (True, False):
            assert for_user(fact + to_model(advice), strict=strict) == fact
    near = fuzzy.hint("记事簿", fuzzy.rank("记事簿", ["记事本", "日历"]))
    assert "记事本" in for_user(near) and "ask_user" not in for_user(near) and "告诉用户" not in for_user(near)


def test_code_in_an_answer_is_left_exactly_as_written():
    code = '```python\ndata = {"name": "x"}\nrows = [r for r in f if r.isdigit()]   # 只留数字\nprint(\n    len(rows),\n)\n```'
    said = for_user(f"改成这样（e290）：\n\n{code}\n\n再跑 `main()` 就行（）", strict=False)
    assert code in said and "`main()`" in said and "e290" not in said and "（）" not in said
    half = "先看：\n\n```python\nprint()"
    assert for_user(half, strict=False) == half


def test_list_items_left_empty_by_an_edit_are_dropped():
    assert for_user("## 限时免费\n\n- 甲，到 1 月 8 日\n- \n- \n\n## 打折\n1. 乙\n2.", strict=False).split() == \
        ["##", "限时免费", "-", "甲，到", "1", "月", "8", "日", "##", "打折", "1.", "乙"]
    assert "---" in for_user("上\n\n---\n\n下", strict=False)
