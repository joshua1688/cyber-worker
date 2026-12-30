"""自动精剪：字级别的卡壳 / 语气词 / 结巴规则、说错重来只删模型确认过的、综合判断（停顿缩短、长空闲快进、要删的一定删）、出片。"""
from __future__ import annotations

import json

import numpy as np

from cyber_worker.automation.live import edit_card
from cyber_worker.automation.media.auto_edit import disfluency, plan, signals
from cyber_worker.automation.media.auto_edit.disfluency import Cut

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

    from cyber_worker.automation.broadcast.encoder import AUDIO_RATE, VideoSpec, VideoWriter
    from cyber_worker.automation.media.auto_edit import render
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


def test_edit_card_lists_each_cut(tmp_path):
    out = tmp_path / "edits" / "徒步"
    out.mkdir(parents=True)
    (out / "edit.json").write_text(json.dumps({"kept": 7.0, "spans": [[0, 1.5], [3.5, 9]],
                                                "removed": [{"from": 1.5, "to": 3.5, "kind": "pause"}]}))
    card = edit_card({"title": "徒步", "duration": 9.0, "kept": 7.0, "counts": {"pause": 1}}, out, tmp_path / "edits")
    assert card == {"kind": "edit", "id": "徒步", "title": "徒步", "duration": 9.0, "kept": 7.0, "counts": {"pause": 1},
                    "marks": [[1.5, "pause"]]}


def test_spoken_cuts_only_remove_what_was_said():
    p = plan.only_cuts(100.0, [Cut(80.0, 100.0, "manual", ""), Cut(10.0, 20.0, "manual", "")])
    assert p.spans == [[0.0, 10.0], [20.0, 80.0]] and p.ff == []
    assert [r["kind"] for r in p.removed] == ["manual", "manual"] and abs(p.kept - 70) < 1e-6


def test_spoken_cut_inside_a_fast_forward_is_not_played_fast():
    db = flat_db(30)
    db[:] = -60
    p = plan.decide(db, HOP, no_picture(30), [], [Cut(10.0, 20.0, "manual", "")], 30.0)
    assert p.ff and not any(a < 15.0 < b for a, b, _ in p.ff)
    assert not any(a < 15.0 < b for a, b in p.spans)


def test_cut_flags_are_parsed():
    from cyber_worker.automation.media.auto_edit.__main__ import parse_cut
    assert parse_cut("80-end") == (80.0, None) and parse_cut("12.5-30") == (12.5, 30.0)


def test_condense_drops_least_important_sentences_first_and_keeps_the_edges():
    from cyber_worker.automation.media.auto_edit import condense
    sentences = [{"start": i * 10.0, "end": i * 10.0 + 9, "text": f"这是视频里的第{i}句话"} for i in range(10)]
    p = plan.Plan(100.0, [[0.0, 100.0]])
    marks = [(5, ""), (5, ""), (1, "重复"), (4, ""), (2, "跑题"), (3, ""), (1, "举例"), (5, ""), (5, ""), (5, "")]
    cuts = condense.choose(p, sentences, marks, 70.0)
    dropped = {round(c.start + plan.CUT_LEAD) // 10 for c in cuts}
    assert dropped == {2, 4, 6} and all(c.kind == condense.KIND for c in cuts)
    assert cuts[0].text.startswith("重复 · ")
    assert condense.tempo_for(75, 70) == round(75 / 70, 3) and condense.tempo_for(70.5, 70) == 1.0
    assert condense.tempo_for(200, 70) == condense.TEMPO_MAX
    sentences[2]["text"] = "这个行业。"  # 太短的不单独删：可能是后一句断出来的主语
    dropped = {round(c.start + plan.CUT_LEAD) // 10 for c in condense.choose(p, sentences, marks, 70.0)}
    assert 2 not in dropped


def test_tempo_speeds_up_kept_spans_and_keeps_the_sound_length_in_step(tmp_path):
    import av

    from cyber_worker.automation.broadcast.encoder import AUDIO_RATE, VideoSpec, VideoWriter
    from cyber_worker.automation.media.auto_edit import render
    src = tmp_path / "src.mp4"
    w = VideoWriter(str(src), VideoSpec(64, 64, fps=30), audio=True)
    tone = (np.sin(np.arange(AUDIO_RATE // 30) / AUDIO_RATE * 2 * np.pi * 440) * 8000).astype(np.int16)
    for i in range(30 * 4):
        w.write(np.full((64, 64, 3), i % 255, np.uint8))
        w.write_audio(np.stack([tone, tone], axis=1))
    w.close()
    p = plan.Plan(4.0, [[0.0, 4.0]], tempo=1.25)
    assert abs(p.kept - 3.2) < 1e-6 and abs(p.out_time(2.0) - 1.6) < 1e-6
    seconds = render.render(src, p, tmp_path / "fast.mp4")
    assert abs(seconds - 3.2) < 0.1
    with av.open(str(tmp_path / "fast.mp4")) as c:
        assert abs(float(c.duration / 1e6) - 3.2) < 0.2
    long = (np.sin(np.arange(AUDIO_RATE) / AUDIO_RATE * 2 * np.pi * 440) * 8000).astype(np.int16)
    y = render.stretch(np.stack([long, long], axis=1), 1.25)
    assert abs(len(y) - AUDIO_RATE / 1.25) < AUDIO_RATE * 0.02
    peak = np.argmax(np.abs(np.fft.rfft(y[:AUDIO_RATE // 2, 0].astype(float)))) * 2
    assert abs(peak - 440) < 5  # 变速不变调


def test_condense_joins_clauses_into_whole_sentences():
    from cyber_worker.automation.media.auto_edit import condense
    got = condense.units([{"start": 0.0, "end": 1.0, "text": "为什么用 Opus 5."}, {"start": 1.1, "end": 1.5, "text": "5，"},
                          {"start": 1.6, "end": 3.0, "text": "因为它好用。"}, {"start": 3.1, "end": 4.0, "text": "这是下一句，"},
                          {"start": 5.0, "end": 6.0, "text": "停了很久"}])
    assert [u["text"] for u in got] == ["为什么用 Opus 5.5，因为它好用。", "这是下一句，", "停了很久"]


def test_condense_joins_a_few_stranded_words_to_the_sentence_before():
    from cyber_worker.automation.media.auto_edit import condense
    got = condense.units([{"start": 0.0, "end": 2.0, "text": "其实把他们开掉是对他们最好的。"},
                          {"start": 3.0, "end": 3.5, "text": "帮助。"},
                          {"start": 4.5, "end": 6.0, "text": "或者是做他们最好的福报。"}])
    assert [u["text"] for u in got] == ["其实把他们开掉是对他们最好的。帮助。", "或者是做他们最好的福报。"]
    assert got[0]["end"] == 3.5


def test_flash_frames_between_two_cuts_are_removed():
    p = plan.only_cuts(10.0, [Cut(2.0, 4.0, "manual", ""), Cut(4.05, 6.0, "manual", "")])
    assert p.spans == [[0.0, 2.0], [6.0, 10.0]]


def test_quicken_fast_forwards_only_the_silent_parts_to_meet_a_ceiling():
    from cyber_worker.automation.media.auto_edit import condense
    p = plan.Plan(duration=100.0, spans=[[0.0, 100.0]])
    talk = [{"start": 10.0, "end": 20.0, "text": "说话"}]
    got = condense.quicken(p, talk, 60.0)
    assert round(got.kept, 1) <= 60.0
    voiced = [s for s in got.spans if s[0] < 20.0 and s[1] > 10.0]
    assert voiced and all(s[0] <= 10.0 and s[1] >= 20.0 for s in voiced)  # 说话那段原速留着
    assert all(k <= condense.QUIET_MAX for _, _, k in got.ff)


def test_quicken_stops_at_the_cap_and_choose_with_core_drops_core_sentences():
    from cyber_worker.automation.media.auto_edit import condense
    p = condense.quicken(plan.Plan(duration=100.0, spans=[[0.0, 100.0]]), [], 10.0)
    assert round(p.kept, 1) == round(100 / condense.QUIET_MAX, 1)  # 最多快进到 QUIET_MAX，剩下的交给上层问用户
    sentences = [{"start": i * 10.0, "end": i * 10.0 + 8, "text": "这是很要紧的一句话"} for i in range(10)]
    marks = [(5, "")] * 10
    whole = plan.Plan(duration=100.0, spans=[[0.0, 100.0]])
    assert condense.choose(whole, sentences, marks, 50.0, slack=0.0) == []  # 都是核心：不删
    assert condense.choose(whole, sentences, marks, 50.0, slack=0.0, core=True)  # 用户选了硬压：删


def test_time_cut_on_its_own_is_not_counted_again_as_a_pause():
    """停顿里又单独删了句子：停顿只算剩下的，各条加起来等于真正少掉的。"""
    from cyber_worker.automation.media.auto_edit import removals
    plan_ = {"duration": 20.0, "spans": [[0, 2], [15, 20]], "ff": [], "removed": [
        {"from": 2, "to": 15, "kind": "pause", "text": ""}, {"from": 3, "to": 7, "kind": "condense", "text": "甲"},
        {"from": 7.1, "to": 12, "kind": "condense", "text": "乙"}]}
    got = removals.of_plan(plan_)
    assert [(r["kind"], r["from"], r["to"]) for r in got] == [
        ("pause", 2, 3), ("condense", 3, 7), ("condense", 7.1, 12), ("pause", 12, 15)]
    assert {r["out"] for r in got} == {2.0} and abs(sum(r["to"] - r["from"] for r in got) - 13) < 0.2
    covered = {**plan_, "removed": [{"from": 3, "to": 7, "kind": "pause", "text": ""},
                                    {"from": 2.9, "to": 7, "kind": "condense", "text": "甲"}]}
    assert [r["kind"] for r in removals.of_plan(covered)] == ["condense"]  # 整段都是删掉的句子：不再列停顿
