import numpy as np

from cyber_worker.flow.media import split_video as sv


def _talk(n: int, every: float = 10.0) -> list[dict]:
    """n 句话，每句 every 秒（最后 0.6 秒停顿），第 k 句写「第k句。」"""
    return [{"start": k * every, "end": k * every + every - 0.6, "text": f"第{k}句话说完了。"} for k in range(n)]


def test_piece_count_leaves_room_under_the_limit():
    assert sv.piece_count(40, 50) == 1
    assert sv.piece_count(108, 50) == 3
    assert sv.piece_count(90, 50) == 2


def test_cuts_land_between_sentences_close_to_even():
    cuts, how = sv.choose_cuts(_talk(30), 300.0, 3)
    assert how == "sentences" and len(cuts) == 2
    for c in cuts:  # 都在两句之间的停顿里
        assert any(k * 10 - 0.6 < c < k * 10 for k in range(1, 30))
    assert abs(cuts[0] - 100) < 5 and abs(cuts[1] - 200) < 5


def test_a_cut_never_goes_before_a_sentence_that_carries_on():
    talk = _talk(30)
    talk[10]["text"] = "而且后面还是在说同一件事。"  # 切在第 10 句前面就把一个意思切开了
    cuts, _ = sv.choose_cuts(talk, 300.0, 3)
    assert all(abs(c - 99.7) > 0.5 for c in cuts)


def test_the_model_picks_among_candidates_near_the_even_spot():
    asked = []

    def ask(system, user):
        asked.append(user)
        return {"pick": 0}
    cuts, _ = sv.choose_cuts(_talk(30), 300.0, 2, ask)
    assert asked and "平均位置在 2:30" in asked[0]
    assert 112 <= cuts[0] <= 188  # 模型只在范围里的候选里挑


def test_no_speech_cuts_at_the_quietest_spot():
    loud = np.ones(3000, np.float32)
    loud[1100] = 0.0  # 第 110 秒最安静
    cuts, how = sv.choose_cuts([], 300.0, 3, loud=loud)
    assert how == "quiet" and abs(cuts[0] - 110.0) < 0.2


def test_channels_send_pieces_and_clean_them_up(tmp_path):
    from cyber_worker.infra.notify.base import TwoWay
    big = tmp_path / "长视频.mp4"
    big.write_bytes(b"x" * 100)
    small = tmp_path / "短.mp4"
    small.write_bytes(b"x" * 10)
    pieces_dir = tmp_path / "split"
    pieces_dir.mkdir()

    def split(path, limit):
        out = []
        for k in (1, 2):
            p = pieces_dir / f"长视频 第{k}段.mp4"
            p.write_bytes(b"x" * 40)
            out.append(str(p))
        return out
    ch = TwoWay("c")
    ch.split_video = split
    got = ch._split([str(big), str(small)], 50)
    assert got == [str(pieces_dir / "长视频 第1段.mp4"), str(pieces_dir / "长视频 第2段.mp4"), str(small)]
    assert ch._captions[got[1]] == ("长视频", "第 2 段（共 2 段）")  # 读不出时长：不写时间
    ch._done_pieces()
    assert not pieces_dir.exists() and not ch._captions
    ch.split_video = lambda p, limit: []  # 切不了：原样留着，照旧说太大
    assert ch._split([str(big)], 50) == [str(big)]


def test_piece_captions_say_where_each_piece_sits_in_the_whole(monkeypatch):
    from cyber_worker.infra.notify import base, video_meta
    secs = {"a": 294.4, "b": 410.7}  # 带小数：累加后再舍零头，和播放器一致
    monkeypatch.setattr(video_meta, "seconds", lambda q: secs[q])
    got = base.piece_captions("穿越 第03集", ["a", "b"])
    assert got == {"a": ("穿越 第03集", "第 1 段（共 2 段）· 0分0秒 – 4分54秒"),
                   "b": ("穿越 第03集", "第 2 段（共 2 段）· 4分54秒 – 11分45秒")}


def test_spoken_time_is_written_in_words():
    from cyber_worker.engine.units import spoken_time
    assert (spoken_time(0), spoken_time(294), spoken_time(3725)) == ("0分0秒", "4分54秒", "1小时2分5秒")
    assert spoken_time(270.6) == "4分30秒"  # 播放器显示 4:30
