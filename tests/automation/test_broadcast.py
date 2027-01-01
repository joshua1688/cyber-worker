"""广播输出：H.264 编码器回退、fragmented MP4 可解码、按回合录像的恒定帧率与元数据、保留策略。"""
import datetime as dt
import json
import os

import numpy as np
import pytest

av = pytest.importorskip("av")

from cyber_worker.automation.broadcast.encoder import ENCODERS, VideoSpec, VideoWriter, pick_encoder  # noqa: E402
from cyber_worker.automation.broadcast.recorder import RoundRecorder  # noqa: E402
from cyber_worker.automation.broadcast.retention import prune  # noqa: E402


def decoded(path):
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        return sum(1 for _ in c.decode(v)), v.codec_context.width, v.codec_context.height


def test_picks_an_available_h264_encoder():
    assert pick_encoder() in ENCODERS


def test_writer_produces_decodable_mp4_with_even_size(tmp_path):
    out = tmp_path / "a.mp4"
    w = VideoWriter(str(out), VideoSpec(161, 97, fps=10, bitrate=500_000))
    rng = np.random.default_rng(0)
    for _ in range(12):
        w.write(rng.integers(0, 255, (97, 161, 3), np.uint8))
    w.close()
    assert decoded(out) == (12, 160, 96)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_round_recorder_constant_frame_rate_and_sidecars(tmp_path):
    clock = Clock()
    rec = RoundRecorder(tmp_path, VideoSpec(64, 48, fps=10, bitrate=200_000), clock=clock,
                        now=lambda: dt.datetime(2026, 11, 15, 14, 18, 5))
    path = rec.start("贪吃蛇", 2)
    frame = np.full((48, 64, 3), 120, np.uint8)
    for t in (0.0, 0.05, 0.5, 1.0):              # 帧到达不规则：按挂钟补齐到 10 fps
        clock.t = t
        rec.push(frame)
    assert rec.end(score=45, reason="撞墙") == path
    assert path.name == "贪吃蛇-第2局-11月15日14点18分.mp4" and path.parent.name == "2026-11-15"
    n, _, _ = decoded(path)
    assert n == 11
    meta = json.loads(path.with_suffix(".json").read_text())
    assert meta["score"] == 45 and meta["round"] == 2 and meta["seconds"] == 1.1
    assert path.with_suffix(".jpg").exists()


def test_two_recordings_in_the_same_minute_do_not_share_a_name(tmp_path):
    def rec(second):
        return RoundRecorder(tmp_path, VideoSpec(64, 48, fps=10), now=lambda: dt.datetime(2026, 11, 16, 9, 5, second))
    first, second = rec(1), rec(40)
    assert first.start("算房贷", None).name == "算房贷-11月16日9点05分.mp4"
    assert second.start("算房贷", None).name == "算房贷-11月16日9点05分40秒.mp4"
    first.discard()
    second.discard()


def test_round_without_frames_leaves_nothing(tmp_path):
    rec = RoundRecorder(tmp_path, VideoSpec(64, 48, fps=10))
    p = rec.start("g", 1)
    assert rec.end() is None and not p.exists()


def test_task_recording_has_no_round_and_can_be_discarded(tmp_path):
    clock = Clock()
    rec = RoundRecorder(tmp_path, VideoSpec(64, 48, fps=10), clock=clock, now=lambda: dt.datetime(2026, 11, 16, 9, 0, 1))
    path = rec.start("算房贷", None, "帮我算一下房贷")
    assert path.name == "算房贷-11月16日9点00分.mp4"
    meta = json.loads(path.with_suffix(".json").read_text())
    assert meta["round"] is None and meta["title"] == "帮我算一下房贷"
    rec.push(np.zeros((48, 64, 3), np.uint8))
    rec.discard()
    assert not rec.recording and not list(tmp_path.rglob("*.*"))


def test_a_finished_task_recording_is_named_after_its_goal(tmp_path):
    clock = Clock()
    rec = RoundRecorder(tmp_path, VideoSpec(64, 48, fps=10), clock=clock, now=lambda: dt.datetime(2026, 11, 16, 9, 0, 1))
    rec.start("打开把2", None, "打开 http://… 从第 1 关一直过到第 23 关")
    for _ in range(3):
        rec.push(np.zeros((48, 64, 3), np.uint8))
        clock.t += 0.1
    path = rec.end(title="从第1关过到第23关")
    assert path.name == "从第1关过到第23关-11月16日9点00分.mp4"
    assert sorted(f.name for f in path.parent.iterdir()) == [
        f"从第1关过到第23关-11月16日9点00分.{x}" for x in ("jpg", "json", "mp4")]


def _video(day_dir, name, size, mtime):
    day_dir.mkdir(parents=True, exist_ok=True)
    v = day_dir / f"{name}.mp4"
    v.write_bytes(b"x" * size)
    v.with_suffix(".json").write_text("{}")
    os.utime(v, (mtime, mtime))
    return v


def test_prune_only_by_total_size_oldest_first(tmp_path):
    old = _video(tmp_path / "2026-01-01", "old", 10, 1)    # 再旧，没超容量就留着
    a = _video(tmp_path / "2026-11-14", "a", 600, 2)
    b = _video(tmp_path / "2026-11-15", "b", 600, 3)
    (tmp_path / "notes").mkdir()                             # 不是日期目录：不动
    prune(tmp_path, max_bytes=1000)
    assert not old.exists()  # 超了从最旧的删起：old 先删，还超再删 a
    assert not a.exists() and not a.with_suffix(".json").exists() and not a.parent.exists()
    assert b.exists() and (tmp_path / "notes").exists()


def test_rtmp_push_reaches_a_local_listener():
    """RTMP 端到端：本机用 FFmpeg 的监听模式当接收端，推流方发 FLV，接收端能解出画面。"""
    import socket
    import threading
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"rtmp://127.0.0.1:{port}/live/test"
    got = []

    def listen():
        try:
            with av.open(url, options={"listen": "1", "timeout": "10"}) as c:
                for _ in c.decode(c.streams.video[0]):
                    got.append(1)
        except av.FFmpegError:
            pass                                             # 推流方断开时接收端报流结束

    th = threading.Thread(target=listen, daemon=True)
    th.start()
    import time
    time.sleep(0.5)
    w = VideoWriter(url, VideoSpec(64, 48, fps=10, bitrate=200_000, cbr=True))
    for i in range(20):
        w.write(np.full((48, 64, 3), i * 10, np.uint8))
    w.close()
    th.join(10)
    assert len(got) >= 15


def test_episode_capture_records_one_file_per_round(tmp_path):
    """画面源（JPEG 字节 + 时间戳）→ 每局一个文件；没打完的一局在 close 时也存下来。"""
    import time

    import cv2

    from cyber_worker.automation.broadcast.episode import EpisodeCapture
    state = {"at": 0.0, "v": 0}

    def frame():
        img = np.full((90, 160, 3), state["v"] % 255, np.uint8)
        return cv2.imencode(".jpg", img)[1].tobytes()

    cap = EpisodeCapture(tmp_path, frame, lambda: state["at"], fps=20)
    cap.start("贪吃蛇", 1)
    for i in range(8):
        state["at"], state["v"] = i * 0.08, i * 30
        time.sleep(0.08)
    cap.mark("streak", "连拿 3")
    cap.end(score=3)
    cap.start("贪吃蛇", 2)
    for i in range(4):
        state["at"] = 10 + i
        time.sleep(0.08)
    cap.close(reason="停掉了")
    deadline = time.time() + 10
    while len(cap.saved) < 2 and time.time() < deadline:
        time.sleep(0.05)
    assert not cap.errors and len(cap.saved) == 2
    first = cap.saved[0]
    assert decoded(first)[1:] == (160, 90) and decoded(first)[0] >= 4
    meta = json.loads(first.with_suffix(".json").read_text())
    assert meta["score"] == 3 and meta["marks"][0]["kind"] == "streak"
    assert json.loads(cap.saved[1].with_suffix(".json").read_text())["reason"] == "停掉了"


def test_watermark_is_drawn_top_right_only():
    from cyber_worker.automation.broadcast.watermark import apply
    img = np.full((720, 1280, 3), 30, np.uint8)
    out = apply(img)
    diff = np.argwhere((out != img).any(axis=2))
    assert len(diff) and diff[:, 0].max() < 720 * 0.15 and diff[:, 1].min() > 1280 * 0.6
    assert (img == 30).all()                                  # 原图不改
    from PIL import ImageFont

    from cyber_worker.automation.broadcast.watermark import _font
    assert isinstance(_font(40), ImageFont.FreeTypeFont)     # 用的是随程序带的字体，不是缺字时的默认字


def test_clip_windows():
    from cyber_worker.automation.broadcast.export import window
    marks = [{"t": 10, "kind": "big"}, {"t": 70, "kind": "streak"}, {"t": 75, "kind": "best"}, {"t": 80, "kind": "died"}]
    assert window("all", 100, marks) == (0.0, 100)
    assert window("last", 100, marks) == (70, 100)
    assert window("highlight", 100, marks) == (47, 77)          # 70、75 两个高光在一个 30 秒窗口里
    assert window("highlight", 100, []) == (70, 100)
    assert window("last", 20, marks) == (0.0, 20)


def test_export_trims_and_scales(tmp_path):
    from cyber_worker.automation.broadcast.export import export
    src = tmp_path / "a.mp4"
    w = VideoWriter(str(src), VideoSpec(320, 180, fps=10, bitrate=300_000))
    for i in range(50):
        w.write(np.full((180, 320, 3), i * 5, np.uint8))
    w.close()
    src.with_suffix(".json").write_text(json.dumps({"seconds": 5.0, "marks": []}))
    out = export(src, tmp_path / "b.mp4", "all", height=90)
    n, width, height = decoded(out)
    assert (width, height) == (160, 90) and n == 50


def test_live_stream_subprocess_goes_live_and_stops():
    """开播端到端：LiveStream 拉起推流子进程，帧源的 JPEG 推到本机 RTMP 接收端，状态到 live，停播后回到 off。"""
    import io
    import socket
    import threading
    import time

    from PIL import Image

    from cyber_worker.automation.broadcast.stream import LiveStream, Quality
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"rtmp://127.0.0.1:{port}/live/test"
    got, states = [], []

    def listen():
        try:
            with av.open(url, options={"listen": "1", "timeout": "15"}) as c:
                for f in c.decode(c.streams.video[0]):
                    got.append((f.width, f.height))
        except av.FFmpegError:
            pass

    th = threading.Thread(target=listen, daemon=True)
    th.start()
    time.sleep(0.5)
    buf = io.BytesIO()
    Image.new("RGB", (320, 200), (40, 90, 160)).save(buf, "JPEG")
    jpeg, n = buf.getvalue(), [0]

    def version():
        n[0] += 1
        return n[0]

    out = LiveStream(lambda: jpeg, version, on_status=lambda s: states.append(s["state"]))
    out.start(url, Quality("t", "t", 360, 400_000))
    deadline = time.monotonic() + 15
    while len(got) < 10 and time.monotonic() < deadline:
        time.sleep(0.1)
    out.stop()
    th.join(10)
    assert "live" in states and states[-1] == "off"
    assert len(got) >= 10 and got[0] == (640, 360)  # 16:9 画布，letterbox


def test_scene_feed_shares_one_source_and_stops_after_linger(monkeypatch):
    """录像和推流共用一个场景源：第一个 acquire 才开，最后一个 release 后过一会儿才关；起不来就 ready=False。"""
    from cyber_worker.automation.broadcast import scene as scene_mod
    monkeypatch.setattr(scene_mod, "LINGER", 0.05)
    made = []

    class Src:
        def __init__(self, ok=True):
            self.ok, self.stopped = ok, False
            made.append(self)

        def start(self):
            return self.ok

        def frame(self):
            return b"jpeg"

        def frame_at(self):
            return 1.0

        def stop(self):
            self.stopped = True

    feed = scene_mod.SceneFeed(Src)
    assert feed.acquire() and feed.acquire() and len(made) == 1 and feed.frame() == b"jpeg"
    feed.release()
    import time
    time.sleep(0.1)
    assert feed.ready and not made[0].stopped  # 还有一个在用
    feed.release()
    time.sleep(0.15)
    assert not feed.ready and made[0].stopped
    bad = scene_mod.SceneFeed(lambda: Src(ok=False))
    assert not bad.acquire() and not bad.ready
    assert not scene_mod.SceneFeed(None).acquire()


def test_live_stream_switch_keeps_start_time():
    """直播中换清晰度：旧子进程退出、新子进程按新尺寸推，状态不经过 off，开播时间不变。"""
    import io
    import socket
    import threading
    import time

    from PIL import Image

    from cyber_worker.automation.broadcast.stream import LiveStream, Quality

    def listener():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        url, got = f"rtmp://127.0.0.1:{port}/live/test", []

        def run():
            try:
                with av.open(url, options={"listen": "1", "timeout": "15"}) as c:
                    for f in c.decode(c.streams.video[0]):
                        got.append((f.width, f.height))
            except av.FFmpegError:
                pass
        threading.Thread(target=run, daemon=True).start()
        return url, got

    a_url, a_got = listener()
    b_url, b_got = listener()
    time.sleep(0.5)
    buf = io.BytesIO()
    Image.new("RGB", (320, 200), (40, 90, 160)).save(buf, "JPEG")
    jpeg, n, states = buf.getvalue(), [0], []

    def version():
        n[0] += 1
        return n[0]

    out = LiveStream(lambda: jpeg, version, on_status=lambda s: states.append(dict(s)))
    out.start(a_url, Quality("a", "a", 360, 400_000))
    deadline = time.monotonic() + 15
    while not (states and states[-1].get("state") == "live" and a_got) and time.monotonic() < deadline:
        time.sleep(0.1)
    started = out.status["started"]
    out.switch(b_url, Quality("b", "b", 720, 800_000))
    deadline = time.monotonic() + 15
    while len(b_got) < 5 and time.monotonic() < deadline:
        time.sleep(0.1)
    after = states[next(i for i, s in enumerate(states) if s["state"] == "switching"):]
    out.stop()
    assert b_got and b_got[0] == (1280, 720)
    assert all(s["state"] != "off" for s in after[:-1]) and out.status["state"] == "off"
    assert any(s["state"] == "live" and s.get("started") == started for s in after)


def test_round_recording_carries_audio_in_sync(tmp_path):
    """声音按时间戳放上时间线：中间没声音补静音，录像结束补到和画面一样长；导出片段也带声音。"""
    from cyber_worker.automation.broadcast.export import export
    from cyber_worker.automation.broadcast.recorder import RoundRecorder
    clock = {"t": 100.0}
    rec = RoundRecorder(tmp_path, VideoSpec(64, 48, fps=10), clock=lambda: clock["t"], audio=True)
    path = rec.start("贪吃蛇", 1)
    tone = (np.sin(np.arange(4800) / 48000 * 2 * np.pi * 440) * 8000).astype(np.int16)
    for i in range(30):                                   # 3 秒画面
        clock["t"] = 100.0 + i / 10
        rec.push(np.full((48, 64, 3), i * 8, np.uint8))
        if i in (0, 20):                                  # 0 秒和 2 秒处各一段 0.1 秒的声音，中间是空的
            rec.push_audio(clock["t"], np.stack([tone, tone], 1))
    rec.end(score=3)
    with av.open(str(path)) as c:
        assert c.streams.audio, "录像里要有声音轨"
        pcm = np.concatenate([f.to_ndarray()[0] for f in c.decode(c.streams.audio[0])])
    sec = len(pcm) / 48000
    assert 2.9 <= sec <= 3.2                              # 补到和画面一样长
    loud = np.abs(pcm[int(2.0 * 48000):int(2.08 * 48000)]).mean()
    quiet = np.abs(pcm[int(1.0 * 48000):int(1.5 * 48000)]).mean()
    assert loud > 0.05 and quiet < 0.005                  # 2 秒处有声音，中间是静音
    clip = export(path, tmp_path / "clip.mp4", "all", 48)
    with av.open(str(clip)) as c:
        assert c.streams.audio and sum(f.samples for f in c.decode(c.streams.audio[0])) > 2.5 * 48000


def test_planar_float_audio_to_interleaved_int16():
    mac_audio = pytest.importorskip("cyber_worker.automation.io.mac_audio")
    left, right = np.full(4, 0.5, np.float32), np.full(4, -0.25, np.float32)
    pcm = mac_audio.to_int16(np.concatenate([left, right]).tobytes(), 4)   # 非交错：先左声道再右声道
    assert pcm.shape == (4, 2) and pcm[0, 0] == 16383 and pcm[0, 1] == -8191
    mono = mac_audio.to_int16(np.full(3, 1.0, np.float32).tobytes(), 3, channels=1)
    assert mono.shape == (3, 2)


def test_prune_drops_stale_fragments_but_keeps_one_being_written(tmp_path):
    """没有元数据的录像：半小时没再写的是中途断掉的残片，删掉；刚在写的（正在录的那局）留着。"""
    import os
    import time as _t

    from cyber_worker.automation.broadcast.retention import prune
    day = tmp_path / dt.date.today().isoformat()
    day.mkdir()
    old, live, done = day / "a.mp4", day / "b.mp4", day / "c.mp4"
    for f in (old, live, done):
        f.write_bytes(b"x")
    (day / "c.json").write_text("{}")
    stale = _t.time() - 3600
    os.utime(old, (stale, stale))
    os.utime(done, (stale, stale))
    prune(tmp_path, 1 << 30)
    assert not old.exists() and live.exists() and done.exists()


def test_marks_close_together_count_as_one_highlight(tmp_path):
    from cyber_worker.automation.broadcast.recorder import RoundRecorder
    clock = {"t": 0.0}
    rec = RoundRecorder(tmp_path, VideoSpec(32, 32, fps=10), clock=lambda: clock["t"])
    rec.start("贪吃蛇", 1)
    for i in range(300):                                   # 30 秒
        clock["t"] = i / 10
        rec.push(np.zeros((32, 32, 3), np.uint8))
        if i in (50, 80, 200):                             # 5 秒、8 秒（离上一个太近，并掉）、20 秒
            rec.mark("streak")
    assert [m["t"] for m in rec.meta["marks"]] == [5.1, 20.1]
    rec.end()


def test_live_output_connects_when_opened():
    """推流地址连不上时，打开输出就报错（不是写第一帧时），推流子进程才不会先报「直播中」。"""
    with pytest.raises(OSError):
        VideoWriter("rtmp://127.0.0.1:1/live/x", VideoSpec(64, 64), encoder=pick_encoder(), timeout=2)


def test_stream_watermark_sits_on_the_picture_not_the_bars():
    import io

    from PIL import Image

    from cyber_worker.automation.broadcast.stream_worker import prepare
    from cyber_worker.automation.broadcast.watermark import apply
    b = io.BytesIO()
    Image.new("RGB", (1920, 1200), (20, 40, 60)).save(b, "PNG")
    out = prepare(b.getvalue(), 1280, 720, apply)
    bar = 64  # 1920×1200 放进 1280×720：左右各 64 像素黑边
    assert out[:, -bar:].max() == 0


def test_audio_mix_sums_overlapping_sources_and_drops_what_is_too_late():
    from cyber_worker.automation.broadcast.audio import RATE, AudioMix
    mix = AudioMix(10.0, delay=0.25)
    one = np.full((RATE // 10, 2), 1000, np.int16)        # 0.1 秒
    mix.add(10.5, one)                                     # 游戏声音
    mix.add(10.55, one)                                    # 操作音效，和上面重叠 0.05 秒
    out = mix.take(11.0)                                   # 交出到 0.75 秒
    assert len(out) == int(0.75 * RATE)
    assert out[int(0.52 * RATE), 0] == 1000 and out[int(0.57 * RATE), 0] == 2000 and out[int(0.3 * RATE), 0] == 0
    mix.add(10.1, one)                                     # 早于已交出部分：丢掉
    assert not mix.take_until(int(0.8 * RATE)).any()


def test_operation_sounds_reach_the_listener_at_48k():
    from cyber_worker.automation.io.sounds import NullSound, TeeSound
    got = []
    tee = TeeSound(NullSound(), lambda at, pcm: got.append((at, pcm)))
    tee.play("click", button="left")
    tee.play("hover")                                      # 悬停没有声音
    assert len(got) == 1 and got[0][1].dtype == np.int16 and got[0][1].shape[1] == 2 and np.abs(got[0][1]).max() > 0


def test_live_stream_carries_an_audio_track():
    """推流一直带声音轨：送进去的声音在接收端听得到。"""
    import io
    import socket
    import threading
    import time

    from PIL import Image

    from cyber_worker.automation.broadcast.stream import LiveStream, Quality
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"rtmp://127.0.0.1:{port}/live/test"
    loud = []

    def listen():
        try:
            with av.open(url, options={"listen": "1", "timeout": "15"}) as c:
                if not c.streams.audio:
                    return
                for f in c.decode(c.streams.audio[0]):
                    loud.append(float(np.abs(f.to_ndarray()).max()))
                    if len(loud) > 400:
                        break
        except av.FFmpegError:
            pass

    th = threading.Thread(target=listen, daemon=True)
    th.start()
    time.sleep(0.5)
    buf = io.BytesIO()
    Image.new("RGB", (320, 180), (40, 90, 160)).save(buf, "JPEG")
    jpeg = buf.getvalue()
    out = LiveStream(lambda: jpeg, time.monotonic)
    out.start(url, Quality("t", "t", 360, 400_000))
    tone = (np.sin(np.arange(4800) / 48000 * 2 * np.pi * 440) * 8000).astype(np.int16)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline and not any(v > 0.05 for v in loud):
        out.audio(time.monotonic(), np.stack([tone, tone], 1))
        time.sleep(0.1)
    out.stop()
    th.join(10)
    assert loud and max(loud) > 0.05


def test_cursor_track_replays_glides_clicks_and_typing_like_the_page():
    import random

    from cyber_worker.automation.broadcast.cursor import CursorTrack, draw
    from cyber_worker.automation.live import Step

    old = Step("打开计算器", "", action="click", hit=True, at=(0.1, 0.1))
    steps, ops = [old], [{"n": 1, "kind": "click"}]
    track = CursorTrack(lambda: steps, rng=random.Random(0), ops=lambda: ops)
    state, sounds = track.tick(10.0)
    assert sounds == [] and (state is None or "label" not in state)   # 中途开始录：已经按过的不再响一遍；不画底部步骤名
    click = Step("点「=」", "", action="click", at=(0.5, 0.5), glide=[(0.1, 0.1, 0.0), (0.5, 0.5, 0.4)])
    steps.append(click)
    state, _ = track.tick(11.0)
    mid, _ = track.tick(11.2)
    assert state["dart"]["x"] == 0.1 and 0.25 < mid["dart"]["x"] < 0.35   # 照路线游过去
    assert "label" not in mid                                             # 录像里不画底部步骤名
    click.hit = True
    ops.append({"n": 2, "kind": "click"})  # 声音按真实操作出：按下去的那一下
    state, sounds = track.tick(11.5)
    assert state["dart"]["x"] == 0.5 and len(state["ripples"]) == 1 and len(sounds) == 1   # 到了、按下：波纹 + 点击声
    assert sounds[0][1].dtype == np.int16 and sounds[0][1].shape[1] == 2
    steps.append(Step("输入 88*77", "", typed="88"))
    ops += [{"n": 3, "kind": "type", "text": "8"}, {"n": 4, "kind": "type", "text": "8"}]
    state, sounds = track.tick(11.6)
    first, second = (t - 11.6 for t, _ in sounds)
    assert first == 0 and 0.07 < second < 0.11                            # 一个字一声，彼此分得开
    assert state["typed"]["text"] == "输入  88"                           # 打字时是光标旁的「输入 …」
    frame = np.zeros((360, 640, 3), np.uint8)
    out = draw(frame.copy(), state)
    assert out[150:210, 290:350].any() and not out[:40, :40].any()   # 光标、波纹附近画上了，远处不动


def test_cursor_track_follows_the_effect_switches():
    from cyber_worker.automation.broadcast.cursor import CursorTrack
    from cyber_worker.automation.live import Step

    steps = [Step("点「AC」", "", action="click", at=(0.2, 0.2))]   # 「显示操作效果」关着：没有游动路线
    track = CursorTrack(lambda: steps, motion=lambda: False, sound=lambda: False)
    track.tick(1.0)
    steps[0].hit = True
    state, sounds = track.tick(1.1)
    assert sounds == [] and "dart" not in state and "arrow" in state   # 和直播窗一样换成系统箭头；音效关着就没声音


def test_streak_marks_merge_per_chain_and_round_keeps_top():
    from types import SimpleNamespace

    from cyber_worker.automation.broadcast.recorder import RoundRecorder, top_marks
    rec = SimpleNamespace(writer=SimpleNamespace(frames=0), spec=SimpleNamespace(fps=10), meta={})
    for frames, n in ((100, 3), (300, 5), (900, 3)):          # 三连升到五连：同一个点；后来另起一串
        rec.writer.frames = frames
        RoundRecorder.mark(rec, "streak", f"{n} 连", n)
    assert [(m["t"], m["n"], m["text"]) for m in rec.meta["marks"]] == [(10.0, 5, "5 连"), (90.0, 3, "3 连")]
    marks = [{"t": i * 20, "kind": "streak", "n": 3 + i % 3} for i in range(8)] + [{"t": 500, "kind": "best"}]
    kept = top_marks(marks)
    assert len(kept) == 5 and kept[-1]["kind"] == "best" and [m["t"] for m in kept] == sorted(m["t"] for m in kept)


def test_stream_sounds_follow_the_focused_helper_without_replaying_on_switch():
    from cyber_worker.automation.broadcast.cursor import FocusSounds

    a, b = [], []  # 两个帮手做过的操作（live.Run.ops）
    focus = {"id": "w1"}
    heard = []
    fs = FocusSounds(lambda: (focus["id"], {"w1": ([], a), "w2": ([], b)}), lambda: True, lambda at, pcm: heard.append(at))
    fs.tick(1.0)                                   # 第一次只记下已有的
    a.append({"n": 1, "kind": "click"})
    b.append({"n": 1, "kind": "click"})
    fs.tick(1.1)
    assert heard == [1.1]                          # 只有正在直播的 w1 出声
    focus["id"] = "w2"
    fs.tick(1.2)
    assert heard == [1.1]                          # 换到 w2：它刚才那一下不补响
    b.append({"n": 2, "kind": "click"})
    fs.tick(1.3)
    assert heard == [1.1, 1.3]
    quiet = FocusSounds(lambda: ("w1", {"w1": ([], a)}), lambda: False, lambda at, pcm: heard.append(at))
    quiet.tick(2.0)
    a.append({"n": 2, "kind": "click"})
    quiet.tick(2.1)
    assert heard == [1.1, 1.3]                     # 「操作音效」关着：直播里也没有


def test_going_live_hears_the_audio_bus_and_stopping_lets_go():
    from types import SimpleNamespace

    from cyber_worker.automation.broadcast.audio import AudioBus
    from cyber_worker.studio.routes.stream import _hear, _mute

    got = []
    out = SimpleNamespace(audio=lambda at, pcm: got.append(at))
    live = SimpleNamespace(audio=AudioBus(), worker_steps=lambda: ("", {}), sound_on=lambda: True)
    st = SimpleNamespace(live=live, stream=out)
    _hear(st, out)
    assert live.audio.active
    live.audio.push(1.0, np.zeros((480, 2), np.int16))      # 游戏声音进了直播
    assert got == [1.0]
    _hear(st, out)                                          # 重复开播不重复挂
    live.audio.push(2.0, np.zeros((480, 2), np.int16))
    assert got == [1.0, 2.0]
    _mute(st)
    assert not live.audio.active and st.stream_sounds is None   # 停播：不再收，也不再去抓游戏声音


def test_cursor_track_plays_one_sound_per_operation_at_its_moment():
    import random

    from cyber_worker.automation.broadcast.cursor import CursorTrack

    ops = []
    track = CursorTrack(lambda: [], rng=random.Random(0), ops=lambda: ops)
    track.tick(10.0)
    ops.append({"n": 1, "kind": "scroll", "dy": 3, "t": 10.2})
    _, one = track.tick(10.5)
    ops += [{"n": 2, "kind": "scroll", "dy": 3, "t": 10.6}, {"n": 3, "kind": "scroll", "dy": 3, "t": 10.7}]
    _, two = track.tick(10.8)
    assert one and len(two) == 2 * len(one)  # 划一下一阵滚轮声（几格咔哒），两下两阵
    assert min(t for t, _ in two) == 10.6  # 按真正发生的时刻放
    assert track.tick(11.0)[1] == []  # 没有新操作就不响


def test_recording_draws_the_same_operation_effects_as_the_live_window():
    """场景页起来之前录像自己画：和直播窗一样，每个真实操作一个特效
    （波纹按键颜色、双击两圈、长按 / 拖动、悬停、滚动、按键标签）。"""
    import numpy as np

    from cyber_worker.automation.broadcast.cursor import CursorTrack, draw
    from cyber_worker.automation.live import Step
    st = Step("点", "", "click")
    st.at = (0.5, 0.5)
    ops: list[dict] = []
    track = CursorTrack(lambda: [st], ops=lambda: list(ops))
    track.tick(0.0)  # 第一次只记下已有的
    t = 1.0
    for kind, extra in (("click", {"button": "left"}), ("double", {"button": "left"}), ("click", {"button": "right"}),
                        ("hover", {}), ("scroll", {"dy": 3}), ("scroll", {"dy": 2}), ("key", {"label": "ctrl+v"}),
                        ("press", {"button": "left"})):
        ops.append({"n": len(ops) + 1, "kind": kind, "t": t, **extra})
    state, _ = track.tick(t)
    assert {tuple(r[3]) for r in state["ripples"]} == {(33, 196, 94), (245, 158, 10)} and any(r[4] for r in state["ripples"])
    texts = {g["text"] for g in state["tags"]}
    assert "滚动  ↓ 5" in texts and "按键  Ctrl + V" in texts
    assert state["hovers"] and state["presses"] and not state["presses"][0]["dragged"]  # 刚按下：还是原地
    track.cur = {"x": 0.7, "y": 0.5, "fx": 0.7, "fy": 0.5, "t": t, "born": 0.0}  # 光标挪开了
    track.tick(t + 0.1)
    ops.append({"n": len(ops) + 1, "kind": "release", "t": t + 0.2, "button": "left"})
    state, _ = track.tick(t + 0.2)
    assert state["presses"][-1]["dragged"] and "拖动" in {g["text"] for g in state["tags"]}
    frame = np.zeros((540, 960, 3), np.uint8)
    assert draw(frame, state).any()


def test_moves_while_held_turn_the_hold_into_a_drag_and_the_cursor_follows():
    """按住以后按着挪（move 操作，不出声）：光标跟着真实位置走、不回到这一步的位置；挪开了长按就换成拖动。"""
    from cyber_worker.automation.broadcast.cursor import CursorTrack
    from cyber_worker.automation.live import Step
    st = Step("拖", "", "drag")
    st.at = (0.2, 0.5)
    ops: list[dict] = []
    track = CursorTrack(lambda: [st], ops=lambda: list(ops))
    track.tick(0.0)
    ops.append({"n": 1, "kind": "press", "t": 1.0, "button": "left"})
    state, _ = track.tick(1.0)
    assert not state["presses"][0]["dragged"]  # 还在原地：长按的圈
    for i, x in enumerate((0.3, 0.4, 0.5), start=2):
        ops.append({"n": i, "kind": "move", "t": 1.0 + i / 10, "x": x, "y": 0.5})
        state, sounds = track.tick(1.0 + i / 10)
        assert not sounds  # 按着挪不出声
    state, _ = track.tick(2.0)
    assert state["presses"][0]["dragged"]  # 挪开了：换成拖动
    assert abs(track._pos(2.0)["x"] - 0.5) < 1e-6  # 光标停在真实位置，没回到这一步的 0.2


def test_the_cursor_keeps_facing_its_way_when_the_hand_only_corrects_a_little_backwards():
    """拖到最后往回补一两个像素：光标朝向不掉头；拖动那一步光标只跟真实的手，不照预定路线先游过去。"""
    import math

    from cyber_worker.automation.broadcast.cursor import CursorTrack
    from cyber_worker.automation.live import Step
    st = Step("拖", "", "drag")
    st.at, st.drag = (0.9, 0.5), (0.2, 0.5)
    ops: list[dict] = []
    track = CursorTrack(lambda: [st], ops=lambda: list(ops))
    track.tick(0.0)
    ops.append({"n": 1, "kind": "press", "t": 1.0, "button": "left"})
    t = 1.0
    for i, x in enumerate([0.2 + 0.02 * j for j in range(1, 21)] + [0.598, 0.597], start=2):   # 往右一大段，最后往回补一点
        t += 0.05
        ops.append({"n": i, "kind": "move", "t": t, "x": x, "y": 0.5})
        track.tick(t)
        track.tick(t + 0.03)
    assert abs(track.cur["dir"]) < 0.3                       # 还是朝右（0 弧度），没掉头朝左（π）
    assert abs(track._pos(t + 0.1)["x"] - 0.597) < 1e-6       # 停在真实的手那里，没被预定的终点 0.9 拉过去
    assert not math.isnan(track.cur["dir"])
