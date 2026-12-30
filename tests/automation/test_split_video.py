import json
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

from cyber_worker.automation.media import split_video as sv


def _talk(n: int, every: float = 10.0) -> list[dict]:
    """n 句话，每句 every 秒（最后 0.6 秒停顿），第 k 句写「第k句。」"""
    return [{"start": k * every, "end": k * every + every - 0.6, "text": f"第{k}句话说完了。"} for k in range(n)]


def test_piece_count_fills_pieces_under_the_limit():
    mb = 1 << 20
    assert sv.piece_count(40 * mb, 50 * mb) == 1
    assert sv.piece_count(90 * mb, 50 * mb) == 2
    assert sv.piece_count(108 * mb, 50 * mb) == 3
    assert sv.room(50 * mb) <= 50_000_000  # 平台按 1000 进位算也不超


def test_the_cut_lands_after_a_sentence_and_never_past_full():
    t, how = sv.choose_cut(_talk(30), 300.0, 85.0, 70.0, 100.0, [0.0, 50.0, 95.0])
    assert how == "sentences" and 85 <= t <= 100
    assert any(k * 10 - 0.6 < t < k * 10 for k in range(1, 30))


def test_a_cut_never_goes_before_a_sentence_that_carries_on():
    talk = _talk(30)
    talk[10]["text"] = "而且后面还是在说同一件事。"  # 切在第 10 句前面就把一个意思切开了
    t, _ = sv.choose_cut(talk, 300.0, 85.0, 70.0, 100.0, [0.0])
    assert abs(t - 89.7) < 0.2


def test_the_model_only_picks_among_candidates_before_full():
    asked = []

    def ask(system, user):
        asked.append(user)
        return {"pick": 0}
    t, _ = sv.choose_cut(_talk(30), 300.0, 70.0, 60.0, 100.0, [0.0], ask)
    assert asked and "到 1:40 就装满了" in asked[0]
    assert 70 <= t <= 100


def test_no_speech_cuts_at_the_quietest_keyframe():
    loud = np.ones(3000, np.float32)
    loud[900] = 0.0  # 第 90 秒最安静
    assert sv.choose_cut([], 300.0, 85.0, 70.0, 100.0, [80.0, 90.0, 96.0], loud=loud) == (90.0, "quiet")
    assert sv.choose_cut([], 300.0, 85.0, 70.0, 100.0, [80.0, 90.0, 96.0])[0] == 96.0  # 没声音：装得最满的


def _movie(path, seconds: int = 24, noisy_from: int = 12) -> None:
    """前半安静、后半满屏噪点：码率前后差很多，按时长平均切一定有一段超。"""
    from cyber_worker.automation.broadcast.encoder import VideoSpec, VideoWriter
    rng = np.random.default_rng(1)
    w = VideoWriter(str(path), VideoSpec(320, 240, fps=10, bitrate=1_500_000, gop_seconds=1.0), audio=True)
    for k in range(seconds * 10):
        noisy = k >= noisy_from * 10
        img = rng.integers(0, 255, (240, 320, 3), np.uint8) if noisy else np.full((240, 320, 3), k % 255, np.uint8)
        w.write(img)
        w.write_audio(rng.integers(-3000, 3000, (4800, 2), np.int16))
    w.close()


def _length(path) -> float:
    import av
    with av.open(str(path)) as c:
        frames = [float(f.pts * f.time_base) for f in c.decode(c.streams.video[0])]
        assert frames and frames[0] < 0.2
        return frames[-1]


def test_every_piece_is_full_but_never_over_and_nothing_is_missing(tmp_path):
    src = tmp_path / "片.mp4"
    _movie(src)
    limit = src.stat().st_size // 3
    got = sv.split(src, tmp_path / "out", limit)
    sizes = [(tmp_path / "out" / f"片 第{k}段.mp4").stat().st_size for k in range(1, len(got["pieces"]) + 1)]
    assert got["copied"] and len(sizes) >= 3
    assert all(s <= sv.room(limit) for s in sizes)
    assert all(s >= sv.room(limit) * 0.6 for s in sizes[:-1])
    spans = list(json.loads((tmp_path / "out" / "pieces.json").read_text()).values())
    assert spans[0][0] == 0 and spans[-1][1] > 23.5
    assert all(b[0] <= a[1] for a, b in pairwise(spans))  # 前后接得上，不漏
    for p, (a, b) in zip(got["pieces"], spans, strict=True):
        assert abs(_length(p) - (b - a)) < 0.5


def test_copying_over_the_limit_moves_the_cut_earlier(tmp_path, monkeypatch):
    src = tmp_path / "片.mp4"
    _movie(src)
    monkeypatch.setattr(sv, "FILL", 1.06)  # 算大小时故意算多：第一次出来会超
    limit = src.stat().st_size // 3
    got = sv.split(src, tmp_path / "out", limit)
    assert got["copied"]
    assert all(Path(p).stat().st_size <= sv.room(limit) for p in got["pieces"])


def test_encoding_shrinks_until_it_fits_or_gives_up(tmp_path, monkeypatch):
    src = tmp_path / "片.mp4"
    _movie(src)
    limit = src.stat().st_size // 2
    monkeypatch.setattr(sv, "COPY_VIDEO", ())
    scales = []

    def render(video, a, b, out, rate, sound, cover=None, tick=None, scale=1.0):
        scales.append(scale)
        out.write_bytes(b"x" * int(limit * 1.5 * scale ** 2))  # 不听码率的编码器：只有缩画面才变小
    monkeypatch.setattr(sv, "render_piece", render)
    got = sv.split(src, tmp_path / "out", limit)
    assert not got["copied"] and min(scales) < 1
    assert all(Path(p).stat().st_size <= sv.room(limit) for p in got["pieces"])
    monkeypatch.setattr(sv, "render_piece", lambda v, a, b, out, *r: out.write_bytes(b"x" * limit * 2))
    with pytest.raises(ValueError):
        sv.split(src, tmp_path / "out2", limit)


def test_a_platform_with_few_replies_left_does_not_split_into_too_many(tmp_path):
    from cyber_worker.infra.notify.base import TwoWay
    big = tmp_path / "长.mp4"
    big.write_bytes(b"x" * 100)
    made = tmp_path / "split"

    def split(path, limit):
        made.mkdir()
        out = [made / f"{k}.mp4" for k in range(3)]
        for p in out:
            p.write_bytes(b"x" * 40)
        return [str(p) for p in out]
    ch = TwoWay("c")
    ch.split_video = split
    assert ch._split([str(big)], 50, most=1) == [str(big)] and not made.exists()  # 明显放不下：不白切
    assert ch._split([str(big)], 50, most=2) == [str(big)] and not made.exists()  # 切出来多了：删掉，照旧说太大
    assert len(ch._split([str(big)], 50, most=3)) == 3


def test_captions_use_the_recorded_spans(tmp_path):
    from cyber_worker.infra.notify.base import piece_captions
    (tmp_path / "pieces.json").write_text('{"a.mp4": [0, 60], "b.mp4": [57, 100]}')
    got = piece_captions("片", [str(tmp_path / "a.mp4"), str(tmp_path / "b.mp4")])
    assert got[str(tmp_path / "b.mp4")] == ("片", "第 2 段（共 2 段）· 0分57秒 – 1分40秒")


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
