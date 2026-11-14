from cyber_worker.engine.style import guess_off


class FakeLLM:
    model = "m"

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return self.answer


def test_guess_reads_row_and_direction():
    llm = FakeLLM('{"row": "temper", "dir": -1}')
    assert guess_off(llm, "我靠，行吧", {"temper": 9, "quirks": ["哈哈哈"]}) == ("temper", -1)
    asked = llm.asked[0][1].content
    assert "脾气：9 / 10" in asked and "「哈哈哈」" in asked


def test_quirk_always_means_less():
    assert guess_off(FakeLLM('{"row": "quirk", "dir": 1}'), "哈哈哈", {}) == ("quirk", -1)


def test_unclear_answer_is_no_guess():
    assert guess_off(FakeLLM('{"row": "none", "dir": 1}'), "好", {}) is None
    assert guess_off(FakeLLM('{"row": "talk", "dir": 3}'), "好", {}) is None
    assert guess_off(FakeLLM("不知道"), "好", {}) is None
