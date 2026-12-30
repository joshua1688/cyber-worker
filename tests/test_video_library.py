"""视频库：每个视频一个文件夹（英文固定名）；以前平铺的搬过去，brief.json 里的路径跟着改。"""
import json
from pathlib import Path

from cyber_worker.automation.media import library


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


def test_a_second_video_with_the_same_name_gets_a_file_named_like_its_folder(tmp_path):
    import json

    from cyber_worker.automation.media import library
    for name, file in (("徒步 (2)", "徒步 (2).mp4"), ("徒步 (2)-2", "徒步 (2).mp4")):   # 以前：第二个文件还叫原名
        d = tmp_path / name
        d.mkdir()
        (d / file).write_bytes(b"x")
        (d / "info.json").write_text("{}", encoding="utf-8")
    (tmp_path / "徒步 (2)-2" / "brief.json").write_text(
        json.dumps({"video": str(tmp_path / "徒步 (2)-2" / "徒步 (2).mp4")}), encoding="utf-8")
    library.migrate(tmp_path)
    assert sorted(v.stem for v in library.videos(tmp_path)) == ["徒步 (2)", "徒步 (2)-2"]   # 一个名字认一个视频
    brief = json.loads((tmp_path / "徒步 (2)-2" / "brief.json").read_text(encoding="utf-8"))
    assert brief["video"].endswith("徒步 (2)-2/徒步 (2)-2.mp4")


def test_resolution_label_follows_the_short_side_like_video_sites():
    from cyber_worker.automation.media.library import res_label
    assert res_label(402, 720) == "360p"      # 竖屏：看短边，不是高
    assert res_label(1920, 1080) == "1080p" and res_label(1080, 1920) == "1080p"
    assert res_label(1280, 590) == "720p"     # 太扁的宽屏按长边 16:9 折算
    assert res_label(0, 0) == ""


def _video(folder: Path, title: str = "") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{folder.name}.mp4").write_bytes(b"x")
    (folder / "info.json").write_text(json.dumps({"title": title or folder.name}, ensure_ascii=False))
    return folder / f"{folder.name}.mp4"


def test_series_folders_hold_episodes_like_single_videos(tmp_path):
    single = _video(tmp_path / "周末徒步")
    series = library.make_series(tmp_path, "山野厨房", "山野厨房")
    ep = _video(series / "山野厨房 第01集")
    assert set(library.videos(tmp_path)) == {single, ep}
    assert library.in_library(tmp_path, ep) and library.in_library(tmp_path, single)
    assert not library.in_library(tmp_path, tmp_path / "山野厨房" / "x" / "y" / "z.mp4")
    assert library.video_id(ep) == "山野厨房/山野厨房 第01集/山野厨房 第01集.mp4"
    assert library.video_id(single) == "周末徒步/周末徒步.mp4"
    assert library.series_of(ep) == series and library.series_of(single) is None
    assert library.make_series(tmp_path, "周末徒步", "周末徒步").name == "周末徒步-2"   # 同名的是单个视频：不往里塞
    renamed = library.rename(tmp_path, ep, "山野厨房 第02集", "山野厨房 第2集")       # 剧集里改名：还在剧集里
    assert renamed.parent.parent == series
    back = library.move_to(renamed, tmp_path)                                        # 拿出来单放：挪空的剧集文件夹删掉
    assert back.parent.parent == tmp_path and not series.exists()


def test_old_numbered_picks_are_grouped_into_a_series(tmp_path, monkeypatch):
    for n in (1, 2, 3):
        _video(tmp_path / f"臨時夫妻 第1-3集 ({n})")
    _video(tmp_path / "别的 (1)")                                                    # 只有一个：不算一部剧
    (tmp_path / "臨時夫妻 第1-3集 (2)" / "brief.json").write_text(json.dumps(
        {"video": str(tmp_path / "臨時夫妻 第1-3集 (2)" / "臨時夫妻 第1-3集 (2).mp4")}, ensure_ascii=False))
    monkeypatch.chdir(tmp_path.parent)                                               # 工作室给的是相对路径
    assert library.group_numbered(Path(tmp_path.name)) == 3
    series = tmp_path / "臨時夫妻"
    assert library.series_title(series) == "臨時夫妻"
    assert sorted(d.name for d in series.iterdir() if d.is_dir()) == ["臨時夫妻 第01集", "臨時夫妻 第02集", "臨時夫妻 第03集"]
    ep2 = series / "臨時夫妻 第02集"
    assert json.loads((ep2 / "brief.json").read_text())["video"] == str(ep2 / "臨時夫妻 第02集.mp4")
    assert json.loads((ep2 / "info.json").read_text())["title"] == "臨時夫妻 第2集"
    assert (tmp_path / "别的 (1)").is_dir()
    assert library.series_name("【短剧】临时夫妻 第1-4集") == "临时夫妻"
    assert library.series_name("纪录片（全12集）") == "纪录片"


def test_series_names_drop_category_tags_and_status(tmp_path):
    assert library.series_name("【華語成人AI-短劇】帶著女友被路人幹 [完結]") == "帶著女友被路人幹"
    assert library.series_name("[字幕组]【纪录片】山野厨房 · 四季的餐桌 [完结] 第1-6集") == "山野厨房 · 四季的餐桌"
    assert library.series_name("海贼王 更新中") == "海贼王" and library.series_name("剧名（全集）") == "剧名"
    for keep in ("The END", "名字 (2024)", "「小白」的故事", "【只有标签】"):          # 名字的一部分、只有标签的：不动
        assert library.series_name(keep) == keep


def test_an_old_series_title_is_tidied_with_its_episodes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path.parent)
    root = Path(tmp_path.name)
    old = "【短剧】山野厨房 [完结]"
    series = library.make_series(root, old, old)
    ep = _video(series / f"{old} 第01集", f"{old} 第1集")
    (ep.parent / "brief.json").write_text(json.dumps({"video": str(ep.resolve())}, ensure_ascii=False))
    assert library.tidy_series(root) == 1
    new = tmp_path / "山野厨房"
    assert not (tmp_path / old).exists() and library.series_title(new) == "山野厨房"
    folder = new / "山野厨房 第01集"
    assert (folder / "山野厨房 第01集.mp4").exists()
    assert json.loads((folder / "info.json").read_text())["title"] == "山野厨房 第1集"
    assert json.loads((folder / "brief.json").read_text())["video"] == str(folder / "山野厨房 第01集.mp4")
    assert library.tidy_series(root) == 0                                              # 改过的不再动


def test_a_video_is_found_by_a_name_copied_with_different_quotes(tmp_path):
    """模型抄名字时把 ’ 写成 '、没抄后面的 #话题：照样认回视频库里那一个；对上好几个就不猜。"""
    from cyber_worker.automation.media import library
    folder = tmp_path / "日常vlog 叫我去喝酒就Let’s go#已喝不欠"
    folder.mkdir()
    video = folder / f"{folder.name}.mp4"
    video.write_bytes(b"x")
    (folder / "info.json").write_text("{}")
    assert library.by_name(tmp_path, "日常vlog 叫我去喝酒就Let's go#已喝不欠") == video
    assert library.by_name(tmp_path, f"/somewhere/{folder.name.replace('’', chr(39))}.mp4") == video
    assert library.by_name(tmp_path, "日常vlog 叫我去喝酒就Let's go") == video
    assert library.by_name(tmp_path, "日常") is None


def test_deleting_the_last_episode_takes_the_empty_series_along(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "to_trash", lambda: True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / ".Trash").mkdir()
    root = tmp_path / "videos"
    series = library.make_series(root, "山野厨房", "山野厨房")
    (series / ".sniff").mkdir()
    one, two = _video(series / "第01集"), _video(series / "第02集")
    assert library.holder_of(one) == one.parent
    library.trash(library.holder_of(one))
    assert library.holder_of(two) == series   # 最后一集：连剧集文件夹一起
    binned = library.trash(series)
    assert not series.exists()
    library.untrash(binned, series)
    assert [v.name for v in library.videos(root)] == [two.name]


def test_listing_skips_a_video_removed_meanwhile(tmp_path):
    a, b = _video(tmp_path / "家庭聚会"), _video(tmp_path / "周末徒步")
    import shutil
    shutil.rmtree(a.parent)
    assert library.videos(tmp_path) == [b]
