"""待审队列：放进去、点头去发、不发、发完记结果。"""

import pytest

from cyber_worker.engine.review import Review, instruction
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.review_queue import SqliteReviewQueue


class Assistant:
    def __init__(self):
        self.said, self.run = [], None
        self.busy = False

    def start(self, text, one_off=False, review_item=0, shown="", post=None):
        if self.busy:
            raise RuntimeError("忙")
        self.said.append(text)
        self.one_off = one_off
        self.run = {"id": f"r{len(self.said)}", "status": "running"}
        return self.run["id"]

    def state(self):
        return self.run


def review():
    a = Assistant()
    return Review(SqliteReviewQueue(connect(":memory:")), a.start, a.state), a


def test_a_failed_item_can_be_sent_again():
    r, a = review()
    item_id = r.add(app="小红书", to="我", draft="正文", meta={"occasion": "post", "platform": "小红书", "title": "标题"})
    with pytest.raises(ValueError):
        r.resend(item_id)  # 还没发过
    r.approve(item_id)
    r.tick()
    a.run["status"] = "failed"
    r.tick()
    assert r.queue.get(item_id).status == "failed"
    r.resend(item_id)
    r._ready.clear()  # 不等两次发送之间的间隔
    r.tick()
    got = r.queue.get(item_id)
    assert got.status == "sending" and not got.result and len(a.said) == 2
    assert "已经发出去了" in a.said[1] and "等" not in a.said[0] and "先问我" in a.said[1]  # 查重，发布前再问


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



def test_sends_in_the_same_app_are_spaced_out():
    """同一个应用连着发要隔一会儿，发得越多隔得越久；别的应用不用跟着等。"""
    import random
    t = [0.0]
    a = Assistant()
    r = Review(SqliteReviewQueue(connect(":memory:")), a.start, a.state, clock=lambda: t[0], rng=random.Random(1))
    ids = [r.add(app="练习朋友圈", to=n, draft="好") for n in ("王五", "赵六")]
    other = r.add(app="练习聊天记录", to="张三", draft="好")
    for i in (*ids, other):
        r.approve(i, "好")
    r.tick()
    a.run["status"] = "done"
    r.tick()  # 第一条发完；同一应用的下一条还得等，别的应用的先发
    assert r.queue.get(ids[1]).status == "approved" and r.queue.get(other).status == "sending"
    a.run["status"] = "done"
    r.tick()
    t[0] = 7.9
    r.tick()
    assert r.queue.get(ids[1]).status == "approved"
    t[0] = 25.0
    r.tick()
    assert r.queue.get(ids[1]).status == "sending"
    t[0] = 100.0
    gaps = [r.gap("练习地图") for _ in range(4)]  # 半小时里发得越多，隔得越久
    assert gaps[0] >= 8 and gaps[3] >= 8 + 3 * 4


def test_posts_are_handed_over_as_one_off_tasks():
    r, a = review()
    post = r.add(app="微信", to="朋友圈", draft="今天去爬山了", meta={"occasion": "moments"})
    r.approve(post, "今天去爬山了")
    r.tick()
    assert a.said and a.one_off  # 朋友圈每次内容不同：助手不存、不复用工作流
    r, a = review()
    chat = r.add(app="微信", to="张三", draft="好的")
    r.approve(chat, "好的")
    r.tick()
    assert a.said and not a.one_off
