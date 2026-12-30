"""视频简报：镜头边界检测、网格图、文字按镜头对齐、整条流水线、助手的后台任务。"""
import json

import numpy as np
import pytest
from PIL import Image

from cyber_worker.automation.vision import grid_image
from cyber_worker.automation.vision.shots import AdaptiveCuts, Shot, detect
from cyber_worker.engine.ports.speech import Segment


def frames(colors, seconds_each=2.0, fps=10):
    """每段一种底色、一个慢慢移动的方块（镜头里在动，但不是切镜头）。"""
    n = int(seconds_each * fps)
    for k, c in enumerate(colors):
        for i in range(n):
            img = np.full((36, 64, 3), c, np.uint8)
            x = 5 + i
            img[10:20, x:x + 8] = 255
            yield (k * n + i) / fps, img


def test_cuts_land_where_the_picture_changes_and_motion_inside_a_shot_is_ignored():
    shots = detect(frames([(200, 40, 40), (40, 160, 60), (40, 60, 200)]), 6.0)
    assert [s.index for s in shots] == [1, 2, 3]
    assert [round(s.start, 1) for s in shots] == [0.0, 2.0, 4.0]
    assert shots[-1].end == 6.0 and shots[0].middle == pytest.approx(1.0)


def test_cuts_closer_than_the_minimum_shot_length_are_dropped():
    cuts = AdaptiveCuts(window=1, min_shot=0.6)
    scores = [1] * 7 + [60, 1, 60] + [1] * 5 + [60, 1, 1]
    out = [cuts.push(t / 10, s) for t, s in enumerate(scores)]
    assert [x for x in out if x is not None] == [0.7, 1.5]     # 0.9 秒那一下离 0.7 太近；开头 0.6 秒内也不切


def test_a_video_without_cuts_is_one_shot():
    shots = detect(frames([(90, 90, 90)]), 2.0)
    assert [(s.index, s.start, s.end, s.repeat) for s in shots] == [(1, 0.0, 2.0, False)]
    assert 0.3 <= shots[0].keyframe <= 1.7                     # 代表帧不取两头


def _stat(t, value, colors=None):
    from cyber_worker.automation.vision.shots import FrameStats
    thumb = np.full((18, 32, 3), value, np.float32)
    hist = np.zeros(48, np.float32)
    hist[colors if colors is not None else int(value) // 16] = 1.0
    return FrameStats(t, hist, 100.0, 128.0, 40.0, thumb)


def test_the_same_picture_is_merged_next_door_and_marked_when_it_comes_back():
    from cyber_worker.automation.vision.shots import dedupe
    pics = {0: 10, 1: 12, 2: 200, 3: 11}                    # 第 1、2 个一样，第 4 个又回到第 1 个的画面
    frames_ = [_stat(t / 10, pics[t // 10]) for t in range(40)]
    shots = [Shot(i + 1, i, i + 1, i + 0.5) for i in range(4)]
    out = dedupe(shots, frames_)
    assert [(s.index, s.start, s.end, s.repeat) for s in out] == [(1, 0, 2, False), (2, 2, 3, False), (1, 3, 4, True)]


def test_a_one_take_is_split_when_the_camera_reaches_new_things():
    from cyber_worker.automation.vision.shots import subshots
    frames_ = [_stat(t / 10, 50, colors=0 if t < 50 else 20) for t in range(100)]  # 5 秒后拍到的颜色全变了
    assert subshots(frames_, 0.0, 10.0) == [(0.0, 5.0), (5.0, 10.0)]
    assert subshots([_stat(t / 10, 50) for t in range(100)], 0.0, 10.0) == [(0.0, 10.0)]   # 一直不动：不分


def test_grid_grows_by_squares_up_to_six_by_six_then_splits_pages_evenly():
    imgs = [Image.new("RGB", (160, 90), (i * 6, 0, 0)) for i in range(40)]
    assert [grid_image.columns(n) for n in (1, 4, 5, 9, 10, 36, 37, 143)] == [1, 2, 3, 3, 4, 6, 7, 12]
    grid = grid_image.compose(imgs, cell=64, border=4)       # 40 张：7 × 7 的方阵，最后一行没满就不画
    assert grid.size == (7 * 64 + 8 * 4, 6 * 36 + 7 * 4)       # 格子跟着 16:9：64 × 36
    many = [Image.new("RGB", (160, 90)) for _ in range(143)]
    sheets = grid_image.pages(many, cell=32, border=2)
    assert len(sheets) == 4 and len({im.size for im in sheets}) == 1   # 36 + 36 + 36 + 35：都是 6 × 6
    two = grid_image.pages(imgs, cell=32, border=2)                     # 40 张：均分 20 + 20，都是 5 列 × 4 行
    assert len(two) == 2 and two[0].size == two[1].size == (5 * 32 + 6 * 2, 4 * 18 + 5 * 2)
    odd = grid_image.pages(imgs[:37], cell=32, border=2)               # 37 张：19 + 18，大小一样
    assert len(odd) == 2 and odd[0].size == odd[1].size == (5 * 32 + 6 * 2, 4 * 18 + 5 * 2)
    uneven = grid_image.pages(many[:85], cell=32, border=2)            # 85 张：29 + 28 + 28，6 列 × 5 行
    assert len({im.size for im in uneven}) == 1 and uneven[0].size == (6 * 32 + 7 * 2, 5 * 18 + 6 * 2)
    assert len(grid_image.pages(many[:36], cell=32, border=2)) == 1     # 36 张正好一张 6 × 6


def test_each_sentence_goes_to_the_shot_it_starts_in():
    from cyber_worker.automation.media.video_brief import assign
    shots = [Shot(1, 0, 3), Shot(2, 3, 7), Shot(3, 7, 9)]
    segs = [Segment(0.1, 1, "大家好，"), Segment(2.9, 4, "今天做红烧肉，"), Segment(3.2, 6, "先切肉。"), Segment(8, 9, "好了。")]
    assert [[x.text for x in g] for g in assign(shots, segs)] == [["大家好，", "今天做红烧肉，"], ["先切肉。"], ["好了。"]]


def _video(path, colors, seconds_each=1.5, fps=20):
    av = pytest.importorskip("av")
    from cyber_worker.automation.broadcast.encoder import pick_encoder
    with av.open(str(path), "w") as o:
        v = o.add_stream(pick_encoder(), rate=fps)
        v.width, v.height, v.pix_fmt = 160, 90, "yuv420p"
        for c in colors:
            for i in range(int(seconds_each * fps)):
                img = np.full((90, 160, 3), c, np.uint8)
                img[30:50, 10 + i:30 + i] = 255
                for p in v.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
                    o.mux(p)
        for p in v.encode(None):
            o.mux(p)


class FakeSpeech:
    sample_rate = 16_000

    def transcribe(self, samples, progress=None):
        return [Segment(0.2, 1.0, "第一句。"), Segment(2.0, 2.8, "第二句。")]


def test_pipeline_writes_shots_grid_and_a_transcript_per_shot(tmp_path, monkeypatch):
    from cyber_worker.automation.media import video_brief
    _video(tmp_path / "菜.mp4", [(200, 40, 40), (40, 160, 60), (40, 60, 200)])
    monkeypatch.setattr(video_brief, "audio_of", lambda path, rate: np.zeros(rate * 4, np.float32))
    brief = video_brief.make(tmp_path / "菜.mp4", tmp_path / "out", FakeSpeech())
    assert [r["index"] for r in brief.shots] == [1, 2, 3]
    assert [r["text"] for r in brief.shots] == ["第一句。", "第二句。", ""]
    assert not any(r["repeat"] for r in brief.shots)
    assert all((tmp_path / "out" / "shots" / f"shot0{i}.jpg").exists() for i in (1, 2, 3))
    assert brief.grids == [str(tmp_path / "out" / "grid.jpg")]
    md = (tmp_path / "out" / "transcript.md").read_text(encoding="utf-8")
    assert "## 镜头 2（0:01–0:03）\n第二句。" in md and "（没有说话）" in md
    assert not brief.shots[2]["continued"]
    assert json.loads((tmp_path / "out" / "brief.json").read_text(encoding="utf-8"))["speech"] is True


def test_a_shot_inside_a_long_sentence_says_it_continues():
    from cyber_worker.automation.media.video_brief import spoken
    seg = [Segment(1.0, 6.0, "一句很长的话。")]
    assert spoken(Shot(2, 3, 4), seg) and not spoken(Shot(3, 6, 8), seg)


def test_brief_text_for_the_model_lists_each_shot():
    from cyber_worker.automation.live import brief_text
    done = {"seconds": 9, "speech_ok": True, "speech": True, "grids": ["g.jpg"],
            "shots": [{"index": 1, "start": 0, "end": 3, "text": "大家好"}, {"index": 2, "start": 3, "end": 9, "text": ""}]}
    text = brief_text(done, __import__("pathlib").Path("/x/菜-分镜"))
    assert "2 个分镜" in text and "镜头1（0:00–0:03）：大家好" in text and "镜头2（0:03–0:09）：（没有说话）" in text


def test_video_tool_works_only_once_the_video_skill_is_loaded():
    import pytest

    from cyber_worker.adapters.skill_store import SkillStore
    from cyber_worker.engine.planner import Rejected, Situation, check
    layers = SkillStore().layers("把这个视频拆成分镜 ~/Downloads/菜.mp4")
    assert "video_brief" in layers.tools
    raw = {"tool": "video_brief", "args": {"path": "~/Downloads/菜.mp4"}, "think": "拆分镜"}
    assert check(raw, Situation(task="x", allowed_tools=layers.tools)).tool == "video_brief"
    with pytest.raises(Rejected):   # 工具列表每步都一样（缓存），没加载技能时由 check 拦下
        check(raw, Situation(task="x"))


def test_label_font_is_the_default_size_not_a_tiny_fallback():
    assert grid_image._font(32).size == 32


def test_transnet_finds_the_cuts_when_the_model_is_here():
    from pathlib import Path

    from cyber_worker.automation.vision.shots import TransNet
    model = Path("user_data/models/shots/transnetv2.onnx")
    if not model.exists():
        pytest.skip("本机还没有下载 TransNetV2")
    shots = detect(frames([(200, 40, 40), (40, 160, 60), (40, 60, 200)], seconds_each=3.0, fps=20), 9.0, model=model)
    assert [round(s.start) for s in shots] == [0, 3, 6]
    assert isinstance(TransNet(model).workers, int)


def test_time_labels_read_like_video_sites():
    assert [grid_image.clock(t) for t in (0, 41.7, 547, 3725)] == ["0:00", "0:41", "9:07", "1:02:05"]
    imgs = [Image.new("RGB", (160, 90), (200, 200, 200)) for _ in range(4)]
    with_time = grid_image.compose(imgs, cell=128, times=[0, 5, 10, 15])
    without = grid_image.compose(imgs, cell=128)
    assert with_time.size == without.size and with_time.tobytes() != without.tobytes()


def test_video_card_keeps_shots_text_and_paths_inside_the_videos_folder(tmp_path):
    from cyber_worker.automation.live import video_card
    out = tmp_path / "徒步-分镜"
    done = {"video": str(tmp_path / "徒步.mp4"), "seconds": 84, "speech": True, "speech_ok": True,
            "grids": [str(out / "网格图.jpg")],
            "shots": [{"index": 1, "start": 0, "text": "大家好", "image": str(out / "分镜" / "镜头01.jpg")},
                      {"index": 1, "start": 30, "text": "", "repeat": True, "image": str(out / "分镜" / "镜头01.jpg")},
                      {"index": 2, "start": 40, "text": "", "image": "/elsewhere/x.jpg"}]}
    card = video_card(done, out, tmp_path, {"overall": "一次爬山", "parts": []})
    assert card["title"] == "徒步" and card["folder"] == "徒步-分镜" and card["grids"] == ["徒步-分镜/网格图.jpg"]
    assert [(s["n"], s["text"], s["image"], bool(s["repeat"])) for s in card["shots"]] == [
        # 重复的画面不单独算一格；文件夹外的图不给
        (1, "大家好", "徒步-分镜/分镜/镜头01.jpg", False), (1, "", "", True), (2, "", "", False)]
    assert card["summary"]["overall"] == "一次爬山"


def test_video_summary_must_cover_every_row_in_order():
    from cyber_worker.engine import video_summary as vs
    shots = [{"index": 1, "start": 0}, {"index": 2, "start": 10}, {"index": 3, "start": 20, "end": 30}]
    good = {"overall": "一次爬山。", "parts": [{"from": 1, "to": 2, "text": "出发"}, {"from": 3, "to": 3, "text": "下山"}]}
    assert vs.check(good, shots) == {"overall": "一次爬山。", "parts": [
        {"from": 1, "to": 2, "text": "出发", "start": 0, "end": 20},
        {"from": 3, "to": 3, "text": "下山", "start": 20, "end": 30}]}
    for bad in ({"overall": "x", "parts": [{"from": 1, "to": 2, "text": "a"}]},                       # 漏了 3
                {"overall": "x", "parts": [{"from": 1, "to": 2, "text": "a"}, {"from": 2, "to": 3, "text": "b"}]},  # 重叠
                {"overall": "x", "parts": [{"from": 1, "to": 4, "text": "a"}]},                       # 超出
                {"overall": "", "parts": good["parts"]}, {"overall": "x", "parts": [{"from": 1, "to": 3, "text": ""}]}, None):
        assert vs.check(bad, shots) is None


def test_video_summary_asks_again_with_what_was_wrong_then_gives_up_quietly():
    import json as _json

    from cyber_worker.engine import video_summary as vs
    from cyber_worker.engine.ports.llm import LLMUnavailable

    class Replies:
        def __init__(self, *replies):
            self.replies, self.asked = list(replies), []

        def chat(self, messages, **kw):
            self.asked.append(messages[-1].content)
            reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
            if isinstance(reply, Exception):
                raise reply
            return reply

    shots = [{"index": 1, "start": 0, "text": "大家好"}, {"index": 2, "start": 12, "text": ""}]
    good = _json.dumps({"overall": "打招呼", "parts": [{"from": 1, "to": 2, "text": "开场"}]}, ensure_ascii=False)
    llm = Replies(good)
    assert vs.summarize(llm, "徒步", shots, 20)["parts"] == [{"from": 1, "to": 2, "text": "开场", "start": 0, "end": 20}]
    assert "1　0:00　大家好" in llm.asked[0] and "2　0:12　没有说话" in llm.asked[0]
    wrong = _json.dumps({"overall": "打招呼", "parts": [{"from": 1, "to": 1, "text": "开场"}]}, ensure_ascii=False)
    again = Replies(wrong, good)
    assert vs.summarize(again, "徒步", shots) is not None and "第 2 行" in again.asked[1]  # 说了错在哪，第二次对了
    assert vs.summarize(Replies(wrong), "徒步", shots) is None
    assert vs.summarize(Replies(LLMUnavailable("down")), "徒步", shots) is None
    assert vs.summarize(None, "徒步", shots) is None


def test_video_summary_handles_cut_backs_even_at_the_end():
    from cyber_worker.engine.video_summary import check, shot_lines
    shots = [{"index": 1, "start": 0, "text": "走"}, {"index": 2, "start": 9, "text": "到了"},
             {"index": 1, "start": 20, "text": "又看", "repeat": True}]
    raw = {"overall": "讲周末徒步", "parts": [{"from": 1, "to": 2, "text": "出发"}, {"from": 3, "to": 3, "text": "回头看"}]}
    assert check(raw, shots, 30)["parts"][-1] == {"from": 3, "to": 3, "text": "回头看", "start": 20, "end": 30}
    assert "3　0:20　（回到镜头 1）又看" in shot_lines(shots)


def test_job_progress_lines_for_download_and_analysis():
    from cyber_worker.automation.live import job_progress
    assert job_progress({"got": 24 << 20, "total": 53 << 20, "eta": 12}) == {"pct": 45, "text": "24 MB / 53 MB · 还要 12 秒"}
    assert job_progress({"got": 5 << 20, "total": 0, "eta": None}) == {"pct": None, "text": "5 MB"}
    assert job_progress({"pct": 62, "stage": "转文字", "eta": 61}) == {"pct": 62, "text": "正在转文字 · 还要 2 分钟"}


def test_analysis_meter_weights_shots_speech_and_finish():
    from cyber_worker.automation.media.video_brief import Meter
    said, now = [], [0.0]
    m = Meter(lambda **kw: said.append(kw["progress"]), speech=True, clock=lambda: now[0])
    now[0] = 10
    m.set("shots", 0.5, "找分镜", force=True)
    assert said[-1]["pct"] == 27 and said[-1]["stage"] == "找分镜" and said[-1]["eta"] == 23  # 子进程这边最多算到 90%
    m.set("speech", 1.0)  # 一秒内不再报
    assert len(said) == 1
    now[0] = 20
    m.set("shots", 1.0, "取分镜的画面")
    assert said[-1]["pct"] == 81
    no_speech = Meter(lambda **kw: said.append(kw["progress"]), speech=False, clock=lambda: 0.0)
    no_speech.set("shots", 1.0, force=True)
    assert said[-1]["pct"] == round(0.6 / 0.7 * 90)


def test_a_shot_is_split_by_speaker_and_marked_with_language_only():
    """只写人说的话：不标情绪、不标背景音乐这类声音；不是主语种的句子标语种。"""
    from cyber_worker.automation.media.video_brief import said_text, turns_of
    said = [Segment(0.5, 2, "你好，", speaker=1, lang="中文"), Segment(2, 3, "吃了吗？", speaker=1, lang="中文"),
            Segment(4, 5, "Yes.", speaker=2, lang="英文")]
    turns = turns_of(said, "中文")
    assert [(t["who"], t["text"], t["lang"]) for t in turns] == [(1, "你好，吃了吗？", ""), (2, "Yes.", "英文")]
    assert said_text(turns) == "说话人1：你好，吃了吗？ 说话人2（英文）：Yes."
    assert "张总（英文）：Yes." in said_text(turns_of(said, "中文", {"2": "张总"}))   # 认出名字的用名字
    assert said_text(turns_of([Segment(0, 1, "好。")], "")) == "好。"          # 没分说话人：不写「说话人N」


def test_model_tags_become_plain_words_and_music_junk_is_not_speech():
    from cyber_worker.infra.speech.sense_voice import LANGS, junk, tag
    assert tag("<|en|>", LANGS) == "英文" and tag("<|nospeech|>", LANGS) == "" and tag("", LANGS) == ""
    assert junk("The.") and junk("。") and not junk("好的。")


def test_a_silent_video_is_summarised_from_its_shot_pictures(tmp_path):
    from cyber_worker.automation.media import library
    from cyber_worker.engine import video_summary as vs

    class Sees:
        def chat(self, messages, **kw):
            self.last = messages[-1]
            return '{"overall": "在网页上选图", "parts": [{"from": 1, "to": 1, "text": "选图"}]}'

    grids = [tmp_path / f"g{n}.jpg" for n in range(5)]
    for g in grids:
        g.write_bytes(g.name.encode())
    brief = {"shots": [{"index": 1, "start": 0, "text": ""}], "grids": [str(g) for g in grids]}
    pics = library.silent_grids(brief)
    assert pics == (b"g0.jpg", b"g2.jpg", b"g4.jpg")
    llm = Sees()
    assert vs.summarize(llm, "过关", brief["shots"], 9, pics)["overall"] == "在网页上选图"
    assert llm.last.images == pics and "照图写" in llm.last.content
    assert library.silent_grids({**brief, "shots": [{"index": 1, "start": 0, "text": "大家好"}]}) == ()
