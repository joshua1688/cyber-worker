from types import SimpleNamespace

from cyber_worker.flow import run_trace


def _run(**kw):
    asks = [
        {"at": 5.0, "think": 20.0, "act": 1.0, "read": 0.1, "tool": "web_search", "thought": "用 web_search 换几组关键词再搜",
         "llm": {"prefill": 805.3, "out": 400, "first": 10.0, "all": 20.0}, "steps": ["搜索：东莞城市学院 学12"]},
        {"at": 40.0, "think": 10.0, "act": 4.0, "tool": "click", "thought": "点进帖子看看", "llm": {},
         "steps": ["点击「帖子」"], "failed": True},
        {"at": 60.0, "think": 8.0, "act": 0.0, "tool": "finish", "thought": "交差", "did": ["「2004」在来源里找不到"]},
        {"at": 80.0, "think": 9.0, "act": 0.0, "tool": "finish", "thought": "交差"},
    ]
    return SimpleNamespace(**{"text": "多查一下", "began": 100.0, "asks": asks, "exchanges": [[], [{"reply": "x"}], [], []],
                              "talk": [{"you": "点进去看啊", "when": 30.0, "answer": False},
                                       {"you": "（保密内容）", "secrets": ["密码"], "when": 31.0}],
                              "objective": "", **kw})


def test_steps_are_placed_on_the_recording_and_say_what_was_done():
    tr = run_trace.build(_run(), recorded=130.0, status="done", answer="查不到", prompts=True)
    t = [s["t"] for s in tr["steps"]]
    assert t == [None, 10.0, 30.0, 50.0]  # 录像开始前的一步没有时间点
    first, click, rejected, last = tr["steps"]
    assert first["pre"] == 805 and first["dec"] == 40.0 and "web_search" not in first["think"]
    assert click["did"] == "点击「帖子」" and not click["ok"] and click["prompts"]
    assert not rejected["ok"] and last["did"] == "回答了你" and last["ok"] and "prompts" not in last
    assert tr["talk"] == [{"t": 0.0, "text": "点进去看啊"}]  # 保密内容不记


def test_a_step_just_before_the_recording_counts_as_its_start():
    tr = run_trace.build(_run(), recorded=106.5, status="done", answer="")
    assert tr["steps"][0]["t"] == 0.0


def test_written_beside_the_video_and_read_back(tmp_path):
    video = tmp_path / "查宿舍-231030.mp4"
    run_trace.write(video, {"steps": []}, [[], [{"reply": "x"}]])
    assert run_trace.load(video) == {"steps": []}
    assert run_trace.prompts_of(video, 1) == [{"reply": "x"}] and run_trace.prompts_of(video, 0) is None
    run_trace.write(tmp_path / "b.mp4", {"steps": []}, [[], []])  # 没开调试模式：不存提示词
    assert not (tmp_path / "b.prompts.json.gz").exists()
