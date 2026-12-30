from cyber_worker.automation.io.mac import console_pages as P

FOOT = ["────", "❯", "────", "  status"]


class Pager:
    """一屏 20 行的对话程序：翻一次走半屏，不在最底下时最上面钉着提问、最后一行多几个字。"""

    def __init__(self, lines, pinned="❯ question"):
        self.lines, self.pinned, self.room = lines, pinned, 16
        self.bottom = self.at = max(0, len(lines) - self.room)

    def frame(self):
        body = self.lines[self.at:self.at + self.room]
        if self.at < self.bottom:
            body = [self.pinned, *body[1:-1], body[-1] + "   Jump to bottom"]
        return [*body, *FOOT]

    def press(self, key):
        self.at = max(0, min(self.bottom, self.at + (-8 if key == "pageup" else 8)))


def test_a_long_answer_is_whole_and_the_page_goes_back_down():
    lines = ["banner a", "banner b", "banner c", "", "❯ question", *[f"line {i}" for i in range(70)]]
    pager = Pager(lines)
    got = P.collect(pager.frame, pager.press, "question", 30)
    assert [x for x in got if x.startswith("line")] == [f"line {i}" for i in range(70)] and pager.at == pager.bottom


def test_everything_when_nothing_was_seen_before():
    lines = [f"line {i}" for i in range(50)]
    pager = Pager(lines, pinned="line 0")
    got = P.collect(pager.frame, pager.press, "", 30)
    assert [x for x in got if x.startswith("line")][-49:] == lines[1:]


def test_a_screen_that_cannot_page_is_left_as_it_is():
    pager = Pager(["a", "b", "c"])
    assert P.collect(pager.frame, pager.press, "", 30)[:3] == ["a", "b", "c"]


def test_the_same_question_pinned_on_top_is_not_where_it_was_asked():
    assert P.since(["❯ question", "line 5"], "question") is None
    assert P.since(["old", "❯\xa0question", "line 1"], "question\nmore") == ["❯\xa0question", "line 1"]
