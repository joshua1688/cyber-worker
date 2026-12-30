import json
import re
from types import SimpleNamespace

from cyber_worker.automation import run_trace
from cyber_worker.engine.ports.review import ReviewItem
from cyber_worker.engine.review import headline, headline_of, instruction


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
                              "talk": [{"you": "点进去看啊", "when": 30.0, "answer": False, "reply": "好，这就点进去"},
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
    assert tr["talk"] == [{"t": 0.0, "text": "点进去看啊", "reply": "好，这就点进去"}]  # 保密内容不记


def test_small_talk_while_working_is_placed_on_the_recording_with_its_reply():
    run = _run(chats=[{"you": "加油", "text": "冲就完了", "when": 70.0}])
    tr = run_trace.build(run, recorded=130.0, status="done", answer="")
    assert tr["talk"][-1] == {"t": 40.0, "text": "加油", "reply": "冲就完了"}  # 按录像里的时刻排在插话后面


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


def test_tool_arguments_and_step_details_are_kept_for_debugging():
    run = _run()
    run.asks[1].update(args=run_trace.brief_args({"shape": "follow", "looks": ["绿点", "红点"], "note": "长" * 500}),
                       record=[{"waypoints": [[10, 20], [300, 40]], "on": 0.93}])
    click = run_trace.build(run, recorded=130.0, status="done", answer="")["steps"][1]
    assert click["args"]["looks"] == ["绿点", "红点"] and len(click["args"]["note"]) == run_trace.ARG_MAX + 1
    assert click["record"] == [{"waypoints": [[10, 20], [300, 40]], "on": 0.93}]
    assert "args" not in run_trace.build(_run(), recorded=130.0, status="done", answer="")["steps"][0]


def test_brief_args_cuts_long_lists_and_turns_odd_values_into_text():
    out = run_trace.brief_args({"list": list(range(100)), "n": 3, "x": None, "obj": object})
    assert len(out["list"]) == run_trace.ARG_ITEMS + 1 and out["list"][-1] == "…"
    assert out["n"] == 3 and out["x"] is None and isinstance(out["obj"], str)


def test_a_step_that_changed_nothing_is_marked():
    run = _run()
    run.asks[0].update(idle=1, steps=["点「好」"])
    run.asks[1].update(idle=1, steps=["点「好」", "点「下一步」"])  # 两下里有一下起了作用
    steps = run_trace.build(run, recorded=100.0, status="done", answer="")["steps"]
    assert steps[0]["idle"] is True and "idle" not in steps[1]


# 过程栏上不该出现的：工具名、参数、本机路径
INTERNAL = re.compile(r"[a-z]+_[a-z]+|/Users/|borrow|takeover|: ?true|失败：")


def _on_page(tr) -> str:
    return "\n".join([tr["text"], tr["answer"], *(s["think"] + s["did"] for s in tr["steps"]),
                      *(x["text"] + x.get("reply", "") for x in tr["talk"])])


def _post(**meta) -> ReviewItem:
    base = {"occasion": "moments", "platform": "微信朋友圈", "confirm": True,
            "media": [{"kind": "image", "path": "/Users/a/b.png"}]}
    return ReviewItem(id=3, created_at="", source="assistant", app="微信", to="我", draft="试一下",
                      meta=json.dumps({**base, **meta}))


def test_nothing_written_for_the_model_reaches_the_page(tmp_path):
    item = _post()
    asks = [{"at": 1.0, "tool": "device", "thought": "打开微信", "did": [
                "device 失败：还没有打开任何程序。先用 open 带 borrow: true 借手机 / 平板，再做这一步"]},
            {"at": 2.0, "tool": "video_find", "thought": "",
             "did": ["video_find 失败：groups 里的镜头号都不在这个视频里，用工具给你的镜头号"]},
            {"at": 3.0, "tool": "click", "thought": "",
             "did": ["操作 e12（发布）失败：界面变了，它已经不在画面上了。看当前画面重新决定"]},
            {"at": 4.0, "tool": "web_search", "thought": ""}, {"at": 5.0, "tool": "fail", "thought": ""}]
    raw = instruction(item, "平板（vivo Pad3 Pro）")
    assert INTERNAL.search(raw)  # 交给助手的那段确实带着内部的东西
    tr = run_trace.build(_run(text=raw, shown=headline(item), asks=asks), recorded=100.0, status="failed", answer="没发成")
    assert not INTERNAL.search(_on_page(tr)) and tr["text"] == "把这张图分享到朋友圈"
    assert [s["did"] for s in tr["steps"]] == ["没成：还没有打开任何程序", run_trace.DID_NOTHING,
                                               "没点成：界面变了，它已经不在画面上了",
                                               "想了一下", "没做成，停下来说了原因"]
    assert [s["ok"] for s in tr["steps"]] == [False, False, False, True, False]

    step = tr["steps"][0]
    old = {**tr, "text": raw, "steps": [{**step, "did": asks[0]["did"][0], "ok": True}, {**step, "did": "fail"}]}
    video = tmp_path / "发朋友圈-120000.mp4"
    run_trace.write(video, old)  # 以前存下的：打开时换成人话
    got = run_trace.load(video)
    assert not INTERNAL.search(_on_page(got)) and got["text"] == "把这张图分享到朋友圈" and not got["steps"][0]["ok"]


def test_the_headline_is_recovered_from_every_kind_of_instruction():
    video = [{"kind": "video", "path": "/Users/a/b.mp4"}]
    for meta in ({}, {"media": []}, {"media": video}, {"confirm": False},
                 {"occasion": "post", "platform": "哔哩哔哩", "title": "标题", "media": video}):
        for device in ("", "平板（vivo Pad3 Pro）"):
            item = _post(**meta)
            assert headline_of(instruction(item, device)) == headline(item)
    assert headline_of("帮我看看这次要发朋友圈的文案") == ""  # 你自己说的话不动
