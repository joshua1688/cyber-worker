"""语音识别结果的整理：中日文字之间多出来的空格去掉，英文单词之间的不动。"""
from types import SimpleNamespace

from cyber_worker.infra.speech.sense_voice import sentences, tidy


def test_spaces_between_japanese_words_are_removed_but_english_kept():
    assert tidy("面白い 経験 し ちゃっ た なぁ。") == "面白い経験しちゃったなぁ。"
    assert tidy("After early nightfall, the yellow lamps") == "After early nightfall, the yellow lamps"
    assert tidy("我们 到了 OK 吧") == "我们到了 OK 吧"


def test_sentences_come_out_tidy():
    r = SimpleNamespace(text="すごい 強いのね。", tokens=["すごい", " ", "強いのね", "。"], timestamps=[0.0, 0.3, 0.4, 0.9])
    assert [s.text for s in sentences(r, 10.0, 2.0)] == ["すごい強いのね。"]
