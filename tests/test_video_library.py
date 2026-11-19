"""视频库：每个视频一个文件夹（英文固定名）；以前平铺的搬过去，brief.json 里的路径跟着改。"""
import json

from cyber_worker.flow.media import library


def test_old_flat_videos_move_into_their_own_folders(tmp_path, monkeypatch):
    trashed = []
    monkeypatch.setattr(library, "trash", lambda p: trashed.append(p.name))
    (tmp_path / "徒步.mp4").write_bytes(b"v")
    (tmp_path / "徒步.json").write_text('{"url": "u"}')
    (tmp_path / "徒步.jpg").write_bytes(b"j")
    old = tmp_path / "徒步-分镜"
    (old / "分镜").mkdir(parents=True)
    (old / "分镜" / "镜头01.jpg").write_bytes(b"s")
    (old / "网格图-1.jpg").write_bytes(b"g")
    (old / "网格图-2.jpg").write_bytes(b"g")
    (old / "文字稿.md").write_text("稿")
    (old / "brief.json").write_text(json.dumps({"shots": [{"image": str(old / "分镜" / "镜头01.jpg")}],
                                                 "grids": [str(old / "网格图-1.jpg"), str(old / "网格图-2.jpg")],
                                                 "transcript": str(old / "文字稿.md")}, ensure_ascii=False))
    (tmp_path / "徒步-分镜-2").mkdir()            # 更早一次分析（较旧的那个）
    import os
    os.utime(tmp_path / "徒步-分镜-2", (0, 0))
    (tmp_path / "半截.mp4.part").write_bytes(b"p")
    assert library.migrate(tmp_path) == 1
    folder = tmp_path / "徒步"
    assert sorted(p.name for p in folder.iterdir()) == ["brief.json", "cover.jpg", "grid-1.jpg", "grid-2.jpg", "info.json",
                                                         "shots", "transcript.md", "徒步.mp4"]
    brief = json.loads((folder / "brief.json").read_text())
    assert brief["shots"][0]["image"] == str(folder / "shots" / "shot01.jpg") and brief["grids"][1] == str(folder / "grid-2.jpg")
    assert not old.exists() and trashed == ["徒步-分镜-2"]
    assert (tmp_path / "半截" / "半截.mp4.part").exists()
    assert library.videos(tmp_path) == [folder / "徒步.mp4"]
    assert library.migrate(tmp_path) == 0                       # 搬过的不再搬


def test_folder_names_and_where_briefs_go(tmp_path):
    (tmp_path / "徒步").mkdir()
    (tmp_path / "徒步" / "info.json").write_text("{}")
    assert library.folder_for(tmp_path, "徒步") == tmp_path / "徒步-2"            # 同名的已经下好了
    (tmp_path / "下一半").mkdir()
    assert library.folder_for(tmp_path, "下一半") == tmp_path / "下一半"          # 没下完的接着用
    inside = tmp_path / "徒步" / "徒步.mp4"
    assert library.brief_dir(tmp_path, inside) == tmp_path / "徒步"
    outside = tmp_path.parent / "桌面上的.mp4"
    assert library.brief_dir(tmp_path, outside) == tmp_path / "桌面上的"


def test_summary_and_found_results_live_in_the_video_folder(tmp_path):
    library.save_json(tmp_path, library.SUMMARY, {"overall": "海边日落"})
    library.save_json(tmp_path, library.FOUND, {"green hair": [{"shot": 3, "start": 1.0}]})
    assert library.load_json(tmp_path, library.SUMMARY) == {"overall": "海边日落"}
    assert library.load_json(tmp_path, "nothing.json") is None
    (tmp_path / library.BRIEF).write_text("{}")
    library.clear_brief(tmp_path)  # 重新分析：派生结果跟着清掉
    assert not (tmp_path / library.SUMMARY).exists() and not (tmp_path / library.FOUND).exists()


def test_names_the_program_made_up_are_spotted():
    for made in ("wsyzym3u8 2026-11-18 22.13", "wsyzym3u8 2026-11-18 22.13-2", "index", "index-2", "player-4", "master"):
        assert library.auto_named(made), made
    for real in ("我屁股太扁了", "海边日落 2026", "x36xhzz"):
        assert not library.auto_named(real), real


def test_videos_are_found_by_what_they_are_about(tmp_path):
    for name, overall in (("wsyzym3u8 2026-11-18 22.13", "海贼王：草帽海贼团启航"), ("海边日落", "傍晚在海边拍日落")):
        folder = tmp_path / name
        folder.mkdir()
        library.save_json(folder, library.BRIEF, {"shots": [{"index": 1, "text": "出发"}]})
        library.save_json(folder, library.SUMMARY, {"overall": overall, "parts": []})
    assert [f.name for f in library.by_content(tmp_path, "海贼王")] == ["wsyzym3u8 2026-11-18 22.13"]
    assert library.by_content(tmp_path, "火星") == []
    assert library.about(tmp_path / "海边日落") == "傍晚在海边拍日落"


def test_a_transcript_of_noise_is_spotted():
    assert library.speech_poor({"shots": [{"text": "The.The.The.你。The。The.The.The.The."}]})
    assert not library.speech_poor({"shots": [{"text": "今天我准备去练臀，因为屁股太扁了"}, {"text": "这个动作太轻松了"}]})
