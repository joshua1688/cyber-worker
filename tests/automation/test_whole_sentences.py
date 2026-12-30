"""剪下一段时两头不切在半句话中间。"""
import itertools

from cyber_worker.automation.media.auto_edit import whole_sentences
from cyber_worker.engine.planner.tools.media import said_times

LINES = [(0, 8, "第一句说完了没有别的。"), (10, 20, "第二句前半截，"), (20, 29, "后半截也说完了没有。"),
         (40, 52, "第三句单独说一件事情。"), (60, 70, "最后一句收个尾就结束。")]


def listen(lo: float, hi: float) -> list[dict]:
    return [{"start": a, "end": b, "text": t} for a, b, t in LINES if b > lo and a < hi]


def test_both_ends_move_to_whole_sentences():
    # 开头切在第二句中间：从这句开头起；结尾切在第三句中间：等它说完
    assert whole_sentences.align([(22, 45)], 100, listen) == [(9.85, 52.15)]
    # 只差一点就到句子边上：挪到近的那边，不多带一整句
    assert whole_sentences.align([(28.4, 40.6)], 100, listen) == [(29, 40)]


def test_silence_and_the_ends_of_the_video_stay():
    assert whole_sentences.align([(33, 56)], 100, listen) == [(33, 56)]
    assert whole_sentences.align([(0, 100)], 100, listen) == [(0, 100)]


def test_times_the_user_gave_are_exact():
    assert said_times(["把 1:20 到 2:00 剪下来"], [(80, 120)]) and said_times(["前 30 秒单独剪出来"], [(0, 30)])
    assert not said_times(["挑最精彩的 5 段，每段剪成一条短视频"], [(30, 75)])


def test_clips_of_one_video_keep_off_each_other():
    apart = whole_sentences.apart
    assert apart([(56, 122)], [(30, 77)]) == [(77, 122)] and apart([(10, 40)], [(30, 77)]) == [(10, 30)]
    assert apart([(40, 60)], [(30, 77)]) == [] and apart([(80, 90)], [(30, 77)]) == [(80, 90)]
    assert apart([(10, 100)], [(30, 77)]) == [(77, 100)]  # 中间被占掉的留长的那半


def test_neighbours_never_overlap_nor_cut_a_sentence_in_any_order():
    """相邻的几段不管先剪哪段：挪到整句以后都不重叠，每头都不落在一小句中间。"""
    clips = [(5.0, 24.0), (24.0, 46.0), (46.0, 66.0)]
    for order in itertools.permutations(clips):
        taken: list = []
        for one in order:
            taken += whole_sentences.align([one], 100, listen, taken)
        done = sorted(taken)
        assert len(done) == 3, order
        assert all(x[1] <= y[0] for x, y in itertools.pairwise(done)), (order, done)
        assert not any(a + 0.3 < t < b - 0.3 for one in done for t in one for a, b, _ in LINES), (order, done)
    together = whole_sentences.align(clips, 100, listen)  # 一次给几段也一样
    assert all(x[1] <= y[0] for x, y in itertools.pairwise(together))


def test_a_clip_next_to_exact_times_starts_after_the_clause_it_would_split():
    """前一段是用户给的死时间、停在半句上：后一段从这小句说完开始，不重也不从半句起。"""
    assert whole_sentences.align([(45, 65)], 100, listen, [(20, 45)]) == [(52, 70.15)]


def _told(*said):
    rows = [{"start": float(a), "end": float(b), "text": t} for a, b, t in said]
    return lambda lo, hi: [r for r in rows if r["end"] > lo and r["start"] < hi]


LISTED = _told((0, 4, "大盘今天又跌了。"), (4, 8, "关键是三个问题。"), (8, 12, "第一，投资不可持续。"),
               (12, 16, "第二，监管有风险。"), (16, 20, "第三，利率太高。"), (20, 24, "第二天就反弹了。"))


def test_a_clip_starting_at_the_second_point_goes_back_to_the_first():
    assert whole_sentences.align([(12, 20)], 60, LISTED) == [(3.85, 20.0)]           # 连同「关键是三个问题」
    assert whole_sentences.align([(12, 20)], 60, LISTED, [(0, 12)]) == [(12, 20)]    # 前面那段已经剪过：不重复
    assert whole_sentences.align([(20, 24)], 60, LISTED) == [(20, 24)]               # 「第二天」不是列举


def test_a_second_point_without_a_first_stays_put():
    listen = _told((0, 4, "昨天聊过一半。"), (4, 8, "第二，监管有风险。"))
    assert whole_sentences.align([(4, 8)], 60, listen) == [(4, 8)]


def test_a_clip_ending_on_half_a_paired_clause_takes_the_other_half():
    listen = _told((0, 4, "风险一直都在。"), (4, 6, "这些问题非但没有解决。"),
                   (6.1, 8, "反而还在恶化。"), (9.5, 12, "那就更难反转了。"))
    assert whole_sentences.align([(0, 6)], 60, listen) == [(0, 8.15)]
    assert whole_sentences.align([(0, 4)], 60, listen) == [(0, 4)]
    said = _told((0, 4, "虽然很贵但是值得。"), (4.1, 8, "下面说第二件事情。"))
    assert whole_sentences.align([(0, 4)], 60, said) == [(0, 4)]      # 两半都在这句里了


def test_a_span_measured_by_picture_only_moves_when_talk_carries_it():
    said = _told((0, 4, "风险一直都在。"), (4, 6, "这些问题非但没有解决。"), (6.1, 8, "反而还在恶化。"))
    assert whole_sentences.align_spoken([(0, 6)], 60, said) == [(0, 8.15)]
    joined = _told((0, 4, "这些都不重要，"), (4, 8, "关键是三个问题。"), (8, 12, "说完了这一段话。"))
    assert whole_sentences.align_spoken([(4.05, 12)], 60, joined) == [(4.05, 12)]   # 逗号连着上文，也从这一小句讲起
    few = _told((9, 12, "这些问题非但没有解决。"), (12.1, 14, "反而还在恶化。"))
    assert whole_sentences.align_spoken([(0, 12)], 60, few) == [(0, 12)]


def test_the_lead_in_starts_at_its_own_clause():
    said = _told((0, 4, "这些都不重要，"), (4, 8, "关键是三个问题。"), (8, 12, "第一，投资不可持续。"),
                 (12, 16, "第二，监管有风险。"))
    assert whole_sentences.align([(12, 16)], 60, said) == [(3.85, 16)]


def test_a_short_shot_that_overlaps_nothing_is_kept():
    shots = [(0.0, 0.86), (5.95, 6.87), (12.1, 13.8)]
    assert whole_sentences.apart(shots, [(40.0, 50.0)]) == shots
    assert whole_sentences.apart([(5.0, 6.5)], [(5.6, 9.0)]) == []  # 让出来以后只剩一点点：不要
