"""按台词核对说话人、认名字：模型只能改拿不准的句子、只能改成已有的声音。"""

from __future__ import annotations

from cyber_worker.engine.speaker_fix import fix


class FakeLLM:
    def __init__(self, reply):
        self.reply, self.seen = reply, []

    def chat(self, messages, **kw):
        self.seen.append(messages)
        return self.reply


SAID = [{"text": "你现在运行的模型是什么？", "speaker": 1, "sure": True},
        {"text": "张总，", "speaker": 1, "sure": False},
        {"text": "我现在运行的模型是……", "speaker": 2, "sure": True}]


def test_only_unsure_lines_move_and_only_to_known_voices():
    llm = FakeLLM('{"fix": [{"n": 2, "to": 2}, {"n": 1, "to": 2}, {"n": 2, "to": 9}],'
                  ' "names": {"声音1": "张总", "2": "龙虾", "7": "谁", "1": "别的"}}')
    changes, names, _ = fix(llm, SAID)
    assert changes == {1: 2}                               # 第 1 句拿得准不改，声音9 不存在不改
    assert names == {"1": "张总", "2": "龙虾"}              # 没有的声音不认，先认的名字不被覆盖
    asked = llm.seen[0][1].content
    assert "2　声音1（拿不准）　张总，" in asked and "1　声音1　你现在" in asked


def test_one_voice_or_a_bad_answer_changes_nothing():
    assert fix(FakeLLM("{}"), [{"text": "好。", "speaker": 1, "sure": False}]) == ({}, {}, set())
    assert fix(FakeLLM('{"fix": "不知道", "names": ["张总"]}'), SAID) == ({}, {}, set())


def test_lyrics_need_both_the_model_and_background_music():
    said = [{"text": "So you're a tough guy,", "speaker": 1, "sure": True, "event": "背景音乐"},
            {"text": "like it really rough guy", "speaker": 1, "sure": True, "event": "背景音乐"},
            {"text": "我今天化了个妆。", "speaker": 2, "sure": True, "event": "说话"}]
    _, names, lyrics = fix(FakeLLM('{"lyrics": [1, "声音2"], "names": {"1": "歌手"}}'), said)
    assert lyrics == {1} and names == {}                   # 声音2 不在背景音乐上：不信；歌词不起名字


def test_a_batch_that_moves_too_many_lines_is_not_trusted():
    said = [{"text": f"第{i}句", "speaker": 1 + i % 2, "sure": False} for i in range(10)]
    wild = '{"fix": [' + ",".join(f'{{"n": {i + 1}, "to": {2 - i % 2}}}' for i in range(10)) + '], "names": {"1": "小美"}}'
    changes, names, _ = fix(FakeLLM(wild), said)
    assert changes == {} and names == {"1": "小美"}         # 十句全改：改动不用，名字照用
