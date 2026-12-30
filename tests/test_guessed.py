"""没查到又写了个猜的数：抓出来；查到的、算出来的、没给数的不算。"""
from cyber_worker.engine.voice import guessed
from cyber_worker.engine.voice.guessed import after_not_found, flaw


def test_a_figure_guessed_after_not_found_is_caught():
    line = "- 往年位次：河南具体分数没查到，参考其水平，大概率在 **550–565 分、位次 5–7 万**"
    assert len(after_not_found(line, ())) == 1
    ask, told = flaw(line, ())
    assert "只写没查到" in ask and "猜的" in told


def test_known_figures_and_plain_not_found_pass():
    assert not after_not_found("没查到河南的，一般是 563 分", {"563"})
    assert not after_not_found("具体号源没查到，大医院一般要提前抢", ())
    assert not after_not_found("2025 年第一段线 563 分，估计明年差不多", ())
    assert not after_not_found("学费没查到。\n民办估计 10 万", ())  # 说的是两件事


def test_a_guess_in_the_next_bullet_of_the_same_item_is_caught():
    answer = "**1. 某大学**\n- 录取位次：**没查到确切数据**\n- 招生少，估计在 550-580 分区间\n\n**2. 另一所**\n- 估计 500 分"
    assert after_not_found(answer, ()) == ["估计在 550-580 分"]


def test_contents_guessed_from_a_name_are_sent_back():
    for said in ("以上是根据片名、类型和阵容的推断", "剧情片，从阵容看是中外合拍", "从配音阵容和片名看是国产动画喜剧"):
        assert guessed.by_name("评分最高的三部各讲什么", said), said
    for fine in ("名字很好听", "从剧情看是喜剧", "按名字排好了", "大概率保守治疗就行", "看标题就想点"):
        assert guessed.by_name("评分最高的三部各讲什么", fine) is None, fine
    assert guessed.by_name("猜猜这部讲什么", "从片名看是喜剧") is None
