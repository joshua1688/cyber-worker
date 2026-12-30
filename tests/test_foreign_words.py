"""中文回答里冒出来的外文词：找得准、只换那一个词。"""

import json

import pytest

from cyber_worker.engine.voice.foreign_words import put_right, strays


class Llm:
    def __init__(self, words):
        self.words, self.asked = words, 0

    def chat(self, messages, **kw):
        self.asked += 1
        return json.dumps({"words": self.words}, ensure_ascii=False)


@pytest.mark.parametrize(("answer", "known", "found"), [
    ("人均五六十的馆子 plenty", "帮我排行程", ["plenty"]), ("每月捐款 barely 够跑服务器", "", ["barely"]),
    ("用 git 提交就行", "git 怎么用", []), ("他说「look 好看」", "", []), ("看 https://a.com/plenty 这里", "", []),
    ("这个词（plenty）是很多的意思", "", []), ("Total is plenty here", "", [])])
def test_only_words_nobody_brought_up_are_found(answer, known, found):
    assert [w for w, _ in strays(answer, [known])] == found


def test_only_that_word_is_replaced_and_names_stay():
    llm = Llm({"plenty": "很多", "chiikawa": "chiikawa"})
    assert put_right(llm, "- 馆子 plenty，随便挑\n- 买个 chiikawa 挂件", []) == "- 馆子很多，随便挑\n- 买个 chiikawa 挂件"
    assert put_right(llm, "都是中文", []) == "都是中文" and llm.asked == 1
