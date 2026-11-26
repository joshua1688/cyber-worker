"""自动精剪：字级别的卡壳 / 语气词 / 结巴规则、说错重来只删模型确认过的、综合判断（停顿缩短、长空闲快进、要删的一定删）、出片。"""
from __future__ import annotations

import json

import numpy as np

from cyber_worker.flow.live import edit_card, recording_named
from cyber_worker.flow.media.auto_edit import disfluency, plan, signals
from cyber_worker.flow.media.auto_edit.disfluency import Cut

HOP = signals.HOP


def words_of(text: str, start: float = 0.0, step: float = 0.2) -> list[tuple[float, str]]:
    return [(round(start + i * step, 3), w) for i, w in enumerate(text)] + [(round(start + len(text) * step, 3), "|")]


def flat_db(seconds: float, level: float = -20.0) -> np.ndarray:
    return np.full(int(seconds / HOP), level, np.float32)


def test_only_lone_hesitations_are_cut_at_word_level():
    got = disfluency.word_cuts(words_of("嗯我就就要学音乐啊，呃，仅仅是好啊，当然呃怎么做？"), flat_db(5), HOP)
    # 开头的「嗯」、自成一截的「呃，」剪；「啊」、结巴、夹在话里的「当然呃怎么」不剪
    assert [(c.kind, c.text.split("【")[1][0]) for c in got] == [("hesitation", "嗯"), ("hesitation", "呃")]


def test_hesitation_cut_reaches_where_the_sound_really_stops():
    """识别给的下一个标点时间比声音早结束：尾音拖到真安静下来那一点才切完，不留半个音。"""
    words = [(0.2, "我"), (0.5, "说"), (0.8, "呃"), (1.0, "，"), (1.6, "好"), (1.8, "|")]
    db = flat_db(2.0, -15)
    db[int(1.25 / HOP):int(1.55 / HOP)] = -45  # 「呃」的尾音一直响到 1.25 秒
    cut = disfluency.word_cuts(words, db, HOP)[0]
    assert 1.2 <= cut.end <= 1.3 and cut.start <= 0.8


def test_filler_only_sentences_and_retake_candidates():
    sentences = [{"start": 0, "end": 1, "text": "嗯，"}, {"start": 1, "end": 2, "text": "我就就要学音乐，"},
                 {"start": 2, "end": 4, "text": "我就要学音乐制作，"}, {"start": 4, "end": 5, "text": "这是正经话"}]
    assert [c.text for c in disfluency.filler_only(sentences)] == ["嗯，"]
    assert disfluency.retake_candidates(sentences) == [1]


def test_retakes_are_cut_only_when_the_model_confirms():
    sentences = [{"start": 0, "end": 1, "text": "没有工作。"}, {"start": 1, "end": 3, "text": "没有工作了之后，我们怎么生活"}]
    asked = []
    def ask(system, user):
        asked.append(user)
        return {"retake": False}
    assert disfluency.retakes(sentences, ask) == [] and "【？】没有工作。" in asked[0]
    assert [c.kind for c in disfluency.retakes(sentences, lambda s, u: {"retake": True})] == ["retake"]
    assert disfluency.retakes(sentences, None) == []  # 没有模型：不删


def no_picture(seconds: float) -> signals.Visual:
    ts = np.arange(0, seconds, signals.STEP)
    return signals.Visual(ts, np.zeros(len(ts)), np.zeros(len(ts)))


def talk(db: np.ndarray, spans) -> list[dict]:
    """在 db 里放几段说话（-10 dB），背景 -60；返回对应的句子。"""
    db[:] = -60
    for a, b in spans:
        db[int(a / HOP):int(b / HOP)] = -10
    return [{"start": a, "end": b, "text": "说了一句话"} for a, b in spans]


def test_long_pause_shrinks_and_the_cut_lands_just_before_the_next_sentence():
    db = flat_db(10)
    sentences = talk(db, [(0.1, 4), (6, 9.8)])  # 中间停了 2 秒
    p = plan.decide(db, HOP, no_picture(10), sentences, [], 10.0)
    assert [r["kind"] for r in p.removed] == ["pause"]
    cut = p.removed[0]
    assert abs(cut["to"] - (6.0 - plan.CUT_LEAD)) < 0.03          # 剪辑点在下一句开口前一点点
    assert abs(cut["from"] - (4.0 + plan.PAUSE_TO - plan.CUT_LEAD)) < 0.03  # 停顿留在上一句之后
    assert abs((p.out_time(6.0) - p.out_time(4.0)) - plan.PAUSE_TO) < 0.05


def test_normal_pauses_and_pauses_after_questions_are_kept():
    db = flat_db(12)
    sentences = talk(db, [(0.1, 3), (3.9, 6), (7.3, 11.9)])  # 0.9 秒的换句停顿；问句后 1.3 秒
    sentences[1]["text"] = "你觉得呢？"
    p = plan.decide(db, HOP, no_picture(12), sentences, [], 12.0)
    assert p.removed == [] and p.spans == [[0.0, 12.0]]


def test_head_and_tail_silence_are_trimmed():
    db = flat_db(12)
    sentences = talk(db, [(3, 8)])  # 开口前空了 3 秒，说完后空了 4 秒
    p = plan.decide(db, HOP, no_picture(12), sentences, [], 12.0)
    assert [r["kind"] for r in p.removed] == ["head", "tail"]
    assert abs(p.spans[0][0] - (3 - plan.HEAD_KEEP)) < 0.03 and abs(p.spans[-1][1] - (8 + plan.TAIL_KEEP)) < 0.03


def test_long_silent_stretch_becomes_fast_forward():
    db = flat_db(30)
    db[:] = -60  # 录屏：没人说话、画面也没变
    p = plan.decide(db, HOP, no_picture(30), [], [], 30.0)
    assert len(p.ff) == 1 and p.ff[0][2] > 10  # 压成一小段快进
    shown = (p.ff[0][1] - p.ff[0][0]) / p.ff[0][2]
    assert plan.FF_SHORT <= shown <= plan.FF_LONG
    assert p.removed[-1]["kind"] == "fast_forward" and p.spans[0] == [0.0, plan.IDLE_KEEP]


def test_new_picture_in_a_silent_stretch_is_kept():
    db = flat_db(30)
    db[:] = -60
    vis = no_picture(30)
    vis.score[vis.ts == 15.0] = 50  # 第 15 秒冒出几个字
    p = plan.decide(db, HOP, vis, [], [], 30.0)
    assert any(a <= 15.0 < b for a, b in p.spans)


def test_cuts_inside_speech_are_always_removed():
    db = flat_db(6)
    sentences = talk(db, [(0.5, 5.5)])
    p = plan.decide(db, HOP, no_picture(6), sentences, [Cut(2.0, 2.15, "hesitation", "当然【呃】怎么")], 6.0)
    assert not any(a < 2.1 < b for a, b in p.spans)  # 只有 0.15 秒，照样剪
    hes = next(r for r in p.to_json()["removed"] if r["kind"] == "hesitation")
    assert hes["out"] == round(p.out_time(2.0), 2)


def test_render_keeps_picture_and_sound_in_step(tmp_path):
    import av

    from cyber_worker.flow.broadcast.encoder import AUDIO_RATE, VideoSpec, VideoWriter
    from cyber_worker.flow.media.auto_edit import render
    src = tmp_path / "src.mp4"
    w = VideoWriter(str(src), VideoSpec(64, 64, fps=30), audio=True)
    tone = (np.sin(np.arange(AUDIO_RATE // 30) / AUDIO_RATE * 2 * np.pi * 440) * 8000).astype(np.int16)
    for i in range(30 * 4):  # 4 秒
        w.write(np.full((64, 64, 3), i % 255, np.uint8))
        w.write_audio(np.stack([tone, tone], axis=1))
    w.close()
    p = plan.Plan(4.0, [[0.0, 1.0], [2.0, 3.0]], [[3.0, 4.0, 4.0]])
    out = tmp_path / "cut.mp4"
    seconds = render.render(src, p, out, cover=tmp_path / "cover.jpg")
    assert abs(seconds - 2.25) < 0.1 and (tmp_path / "cover.jpg").is_file()
    with av.open(str(out)) as c:
        assert {s.type for s in c.streams} == {"video", "audio"}
        assert abs(float(c.duration / 1e6) - 2.25) < 0.2


def test_edit_card_and_recording_lookup(tmp_path):
    out = tmp_path / "edits" / "徒步"
    out.mkdir(parents=True)
    (out / "edit.json").write_text(json.dumps({"kept": 7.0, "removed": [{"out": 1.5, "kind": "pause"}]}))
    card = edit_card({"title": "徒步", "duration": 9.0, "kept": 7.0, "counts": {"pause": 1}}, out, tmp_path / "edits")
    assert card == {"kind": "edit", "id": "徒步", "title": "徒步", "duration": 9.0, "kept": 7.0, "counts": {"pause": 1},
                    "marks": [[1.5, "pause"]]}
    rec = tmp_path / "recordings" / "2026-11-22"
    rec.mkdir(parents=True)
    (rec / "打开ht-194807.json").write_text(json.dumps({"title": "打开 http://127.0.0.1:8765/gaun…"}))
    (rec / "打开ht-194807.mp4").write_bytes(b"x")
    found = recording_named(tmp_path / "recordings", "打开 http://127.0.0.1:8765/gaun… · 没录完")
    assert found == rec / "打开ht-194807.mp4"
    assert recording_named(tmp_path / "recordings", "家庭群") is None

