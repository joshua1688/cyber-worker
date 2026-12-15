import json
import os

from cyber_worker.engine import recording_topic
from cyber_worker.studio import recording_topics


class FakeLLM:
    model = "m"

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return self.answer


def test_categorize_reuses_known_and_drops_junk():
    llm = FakeLLM('{"topics": ["发朋友圈", "查天气", "https://x.com", "「看视频」"]}')
    got = recording_topic.categorize(llm, ["发朋友圈配视频", "查广州天气", "打开 x.com", "看一下这个视频"], ["发朋友圈"])
    assert got == ["发朋友圈", "查天气", "", "看视频"]
    assert "发朋友圈" in llm.asked[0][0].content  # 已有的类别交给模型沿用


def test_categorize_wrong_count_is_empty():
    assert recording_topic.categorize(FakeLLM('{"topics": ["查天气"]}'), ["a", "b"], []) == ["", ""]


def _rec(root, name, **meta):
    day = root / "2026-12-10"
    day.mkdir(parents=True, exist_ok=True)
    (day / f"{name}.mp4").write_bytes(b"x")
    (day / f"{name}.json").write_text(json.dumps(meta, ensure_ascii=False))
    os.utime(day / f"{name}.json", (0, 0))  # 早就写完了
    return day / f"{name}.json"


def test_label_once_writes_topic_for_task_recordings_only(tmp_path):
    task = _rec(tmp_path, "发朋友圈-101500", title="发个朋友圈", round=None)
    game = _rec(tmp_path, "贪吃蛇-第1局-101600", game="贪吃蛇", round=1)
    asked = []

    def categorize(titles, known):
        asked.append(titles)
        return ["发朋友圈"] * len(titles)

    assert recording_topics.label_once(tmp_path, categorize, set()) == 1
    assert asked == [["发个朋友圈"]]
    assert json.loads(task.read_text())["topic"] == "发朋友圈" and "topic" not in json.loads(game.read_text())
    assert recording_topics.label_once(tmp_path, categorize, set()) is None  # 都归好了


def test_tags_group_by_topic_and_game():
    items = [{"game": "x", "round": None, "topic": "发朋友圈"}, {"game": "y", "round": None, "topic": "发朋友圈"},
             {"game": "z", "round": None, "topic": "查天气"}, {"game": "贪吃蛇", "round": 1}]
    assert recording_topics.tags(items) == [{"name": "发朋友圈", "n": 2}, {"name": "贪吃蛇", "n": 1}]
    assert [it["tag"] for it in items] == ["发朋友圈", "发朋友圈", "", "贪吃蛇"]  # 只有一条的类别不出
