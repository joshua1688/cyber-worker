"""待审队列：放进去、点头去发、不发、发完记结果。"""

import pytest

from cyber_worker.engine.review import Review, instruction
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.review_queue import SqliteReviewQueue


class Assistant:
    def __init__(self):
        self.said, self.run = [], None
        self.busy = False

    def start(self, text):
        if self.busy:
            raise RuntimeError("忙")
        self.said.append(text)
        self.run = {"id": f"r{len(self.said)}", "status": "running"}
        return self.run["id"]

    def state(self):
        return self.run


def review():
    a = Assistant()
    return Review(SqliteReviewQueue(connect(":memory:")), a.start, a.state), a


def test_an_approved_item_is_sent_with_the_users_words():
    r, a = review()
    item_id = r.add(app="练习朋友圈", to="王五", draft="辛苦啦", said="今天又加班到十点", why="在吐槽加班")
    r.approve(item_id, "辛苦了，早点休息")
    r.tick()
    assert a.said == ["打开练习朋友圈，回复「王五」说的「今天又加班到十点」：辛苦了，早点休息"]
    assert r.queue.get(item_id).status == "sending"
    a.run["status"], a.run["result"] = "done", "已发送"
    r.tick()
    got = r.queue.get(item_id)
    assert got.status == "sent" and got.edited and got.result == "已发送"


def test_a_busy_assistant_is_tried_again_later():
    r, a = review()
    item_id = r.add(app="QQ", to="张三", draft="好")
    r.approve(item_id, "好")
    a.busy = True
    r.tick()
    assert r.queue.get(item_id).status == "approved"
    a.busy = False
    r.tick()
    assert r.queue.get(item_id).status == "sending"


def test_rejected_items_are_never_sent_and_need_a_known_reason():
    r, a = review()
    item_id = r.add(app="QQ", to="张三", draft="好")
    with pytest.raises(ValueError):
        r.reject(item_id, "随便")
    r.reject(item_id, "不像我")
    r.tick()
    assert a.said == [] and r.queue.get(item_id).reason == "不像我"
    with pytest.raises(ValueError, match="处理过了"):
        r.approve(item_id, "好")


def test_a_failed_send_is_recorded():
    r, a = review()
    item_id = r.add(app="QQ", to="张三", draft="好")
    r.approve(item_id, "好")
    r.tick()
    a.run.update(status="failed", error="画面上看不到「张三」，不能发")
    r.tick()
    assert r.queue.get(item_id).status == "failed" and "看不到" in r.queue.get(item_id).result


def test_the_instruction_keeps_the_text_word_for_word():
    from cyber_worker.engine.ports.review import ReviewItem
    item = ReviewItem(1, "", "assistant", "", "周末徒步群", "原稿", final="改过的：去的！")
    assert instruction(item) == "给「周末徒步群」发：改过的：去的！"


def test_the_app_name_is_not_repeated_in_the_target():
    from cyber_worker.engine.ports.review import ReviewItem
    item = ReviewItem(1, "", "assistant", "练习朋友圈", "练习朋友圈 · 王五", "辛苦啦")
    assert instruction(item) == "打开练习朋友圈，给「王五」发：辛苦啦"


def test_feedback_tells_the_model_how_the_user_handled_its_drafts():
    r, _ = review()
    edited = r.add(app="QQ", to="张三", draft="好的呢~", said="明天八点？")
    r.approve(edited, "好，八点见")
    disliked = r.add(app="QQ", to="李四", draft="哈哈哈哈好滴")
    r.reject(disliked, "不像我")
    text = r.feedback()
    assert "你写「好的呢~」，用户改成「好，八点见」" in text and "「哈哈哈哈好滴」，用户说不像自己说的话" in text

