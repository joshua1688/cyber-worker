"""show 积木（kind=blocks）：结构检查、图换成卡片里的图、截图存进图片库。"""
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

from cyber_worker.engine.planner import blocks


def test_a_mixed_tree_is_checked_and_kept_in_order():
    tree = blocks.check([
        {"type": "section", "title": "朋友圈", "blocks": [
            {"type": "message", "who": "张三", "text": "终于看到海了", "time": "2 小时前",
             "images": [{"shot": 3}, {"capture": "2026-12-04/a.png", "tag": "最好看", "mark": True}]}]},
        {"type": "images", "layout": "grid", "cols": 9, "ratio": "4/3", "images": [{"file": "/tmp/x.png"}], "extra": 1},
        {"type": "table", "columns": ["", {"shot": 1}], "rows": [["价格", "¥599"]], "best": [[0, 1]]},
        {"type": "bars", "bars": [{"label": "周一", "value": "3.1"}]},
    ])
    assert tree[1]["cols"] == blocks.MAX_COLS and "extra" not in tree[1]  # 列数限住，不认识的字段扔掉
    assert tree[3]["bars"][0]["value"] == 3.1
    refs = blocks.image_refs(tree)
    assert [next(iter(r)) for r in refs] == ["shot", "capture", "file", "shot"]


@pytest.mark.parametrize("bad, words", [
    ([{"type": "poster"}], "type 只能是"),
    ([{"type": "images", "layout": "compare", "images": [{"shot": 1}]}], "compare"),
    ([{"type": "images", "images": [{"tag": "x"}]}], "其中一个"),
    ([{"type": "section", "blocks": [{"type": "section", "blocks": [{"type": "section", "blocks": [
        {"type": "section", "blocks": [{"type": "text", "text": "深"}]}]}]}]}], "套得太深"),
    ([{"type": "link", "url": "javascript:alert(1)"}], "完整网址"),
    ([], "要写 blocks"),
])
def test_wrong_blocks_say_what_to_fix(bad, words):
    with pytest.raises(blocks.BlockError, match=words):
        blocks.check(bad)


def test_the_form_check_turns_errors_into_a_rejection():
    from cyber_worker.engine.planner.checks import FORM
    from cyber_worker.engine.planner.situation import Rejected
    with pytest.raises(Rejected, match="积木不对"):
        for f in FORM["show"]:
            f("show", {"kind": "blocks", "blocks": [{"type": "kv"}]}, NS(done=[]))
    with pytest.raises(Rejected, match="target"):
        for f in FORM["screenshot"]:
            f("screenshot", {}, NS(done=[]))


def _png(path: Path, color) -> Path:
    import cv2
    cv2.imwrite(str(path), np.full((40, 60, 3), color, np.uint8))
    return path


def test_local_files_go_into_the_image_store_and_repeats_share_one_picture(tmp_path):
    from cyber_worker.automation.agent.tools import show_blocks
    from cyber_worker.automation.media import captures
    f = _png(tmp_path / "海边.png", 120)
    rt = NS(capture_dir=tmp_path / "captures", video_dir=tmp_path / "videos", _brief_folder=lambda n: None,
            _analysed=lambda: [])
    tree = blocks.check([{"type": "images", "images": [{"file": str(f), "caption": "这张"}, {"file": str(f)}]}])
    card, why = show_blocks.build(rt, {"blocks": tree, "title": "图"})
    assert why == "" and len(card["pics"]) == 1  # 同一张只放一次
    assert card["blocks"][0]["images"] == [{"pic": 0, "caption": "这张"}, {"pic": 0}]
    pic = card["pics"][0]
    assert pic["store"] == "captures" and pic["source"] == "file" and "60×40" in pic["about"]
    assert captures.resolve(tmp_path / "captures", pic["image"]).is_file()


def test_a_missing_picture_fails_with_the_reason(tmp_path):
    from cyber_worker.automation.agent.tools import show_blocks
    rt = NS(capture_dir=tmp_path / "c", video_dir=tmp_path, _brief_folder=lambda n: None, _analysed=lambda: [])
    tree = blocks.check([{"type": "images", "images": [{"file": str(tmp_path / "没有.png")}]}])
    card, why = show_blocks.build(rt, {"blocks": tree})
    assert card is None and "找不到这个文件" in why
    tree = blocks.check([{"type": "images", "images": [{"shot": 2}]}])
    card, why = show_blocks.build(rt, {"blocks": tree})
    assert card is None and "没对上是哪个视频" in why


def test_the_store_keeps_out_paths_outside_it(tmp_path):
    from cyber_worker.automation.media import captures
    _png(tmp_path / "外面.png", 9)
    with pytest.raises(captures.CaptureError):
        captures.resolve(tmp_path / "captures", "../外面.png")


def test_a_screenshot_crops_the_element_by_its_own_frame(tmp_path):
    import cv2

    from cyber_worker.automation.agent.tools import screenshot
    from cyber_worker.automation.live import LiveRunner, Run
    from cyber_worker.automation.media import captures
    screen = np.zeros((600, 800, 3), np.uint8)
    screen[100:200, 300:500] = (0, 0, 255)  # 那张图：窗口里 (300, 100) 起 200×100
    driver = NS(geometry=lambda: NS(x=1000.0, y=50.0, width=800.0, height=600.0, scale=1.0), capture=lambda: screen,
                rect=lambda ref: (1300.0, 150.0, 200.0, 100.0), reveal=lambda ref: None, app_name=lambda: "微信",
                elements=lambda: [("e5", "图片")])
    r = LiveRunner(None, sleep=lambda s: None)
    r.capture_dir = tmp_path
    r._seen_label = lambda d, ref: "图片"
    said = r._screenshot(Run("r1", "截图"), NS(tool="screenshot", args={"target": "e5"}, think=""), driver)
    assert screenshot.CAPTURED in said and "216×116" in said, said  # 四边各留 8
    rel = said.split("截图编号 ")[1].split("（")[0]
    got = cv2.imread(str(captures.resolve(tmp_path, rel)))
    assert got.shape == (116, 216, 3) and (got[8:-8, 8:-8] == (0, 0, 255)).all() and (got[:8] == 0).all()
    info = captures.meta(tmp_path, rel)
    assert info["source"] == "capture" and info["box"] == [0.365, 0.1533, 0.27, 0.1933] and "微信" in info["where"]
    assert captures.resolve(tmp_path, info["from"]).is_file()  # 整张画面也存了：看是在哪截的


def test_a_screenshot_of_the_browser_tab_strip_says_it_is_not_page_content(tmp_path):
    from cyber_worker.automation.agent.tools import screenshot
    from cyber_worker.automation.live import LiveRunner, Run
    screen = np.zeros((600, 800, 3), np.uint8)
    screen[10:30, 100:200] = (0, 0, 255)  # 标签页上的字
    screen[200:260, 300:500] = (0, 255, 0)  # 网页里的大字
    rects = {"e9": (100.0, 10.0, 100.0, 20.0), "e1": (300.0, 200.0, 200.0, 60.0)}
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0), capture=lambda: screen,
                rect=lambda ref: rects[ref], reveal=lambda ref: None, app_name=lambda: "浏览器",
                page_frame=lambda: (0.0, 60.0, 800.0, 540.0))  # 网页从 60 往下，上面是标签栏和地址栏
    r = LiveRunner(None, sleep=lambda s: None)
    r.capture_dir = tmp_path
    r._seen_label = lambda d, ref: "Example Domain"
    said = r._screenshot(Run("r1", "截图"), NS(tool="screenshot", args={"target": "e9"}, think=""), driver)
    assert screenshot.OUTSIDE_PAGE in said, said
    said = r._screenshot(Run("r2", "截图"), NS(tool="screenshot", args={"target": "e1"}, think=""), driver)
    assert screenshot.CAPTURED in said and screenshot.OUTSIDE_PAGE not in said, said


def test_a_loose_box_from_looking_snaps_to_the_picture_edges():
    from cyber_worker.automation.agent.tools.screenshot import snap
    img = np.full((400, 600, 3), 246, np.uint8)
    img[100:210, 200:310] = (40, 120, 200)  # 图：(200, 100) 起 110×110
    loose = (196 / 600, 97 / 400, 313 / 600, 212 / 400)  # 看图框的：四边各多出几像素白边
    x0, y0, x1, y1 = snap(img, loose)
    assert (round(x0 * 600), round(y0 * 400), round(x1 * 600), round(y1 * 400)) == (200, 100, 310, 210)
    busy = np.random.default_rng(1).integers(0, 255, (400, 600, 3), np.uint8)  # 四周不是一个底色：原样
    assert snap(busy, loose) == loose


def _jpg(w, h) -> bytes:
    import cv2
    return cv2.imencode(".jpg", np.full((h, w, 3), 90, np.uint8))[1].tobytes()


def test_a_web_image_is_downloaded_as_the_original(tmp_path, monkeypatch):
    from cyber_worker.automation.agent.tools import screenshot
    from cyber_worker.automation.live import LiveRunner, Run
    from cyber_worker.automation.media import captures, web_image
    screen = np.zeros((600, 800, 3), np.uint8)
    screen[100:200, 300:500] = (0, 0, 255)
    asked = []
    big = (_jpg(1600, 800), ".jpg", (1600, 800))
    monkeypatch.setattr(web_image, "fetch", lambda url, ref: (asked.append((url, ref)), big)[1])
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0), capture=lambda: screen,
                rect=lambda ref: (300.0, 100.0, 200.0, 100.0), reveal=lambda ref: None, app_name=lambda: "Safari",
                image_url=lambda ref, rect: "https://example.com/big.jpg", page_url=lambda: "https://example.com/post")
    r = LiveRunner(None, sleep=lambda s: None)
    r.capture_dir = tmp_path
    r._seen_label = lambda d, ref: "海边"
    said = r._screenshot(Run("r1", "存图"), NS(tool="screenshot", args={"target": "e5"}, think=""), driver)
    assert "原图" in said and "1600×800" in said, said
    assert asked == [("https://example.com/big.jpg", "https://example.com/post")]
    rel = said.split("截图编号 ")[1].split("（")[0]
    info = captures.meta(tmp_path, rel)
    assert rel.endswith(".jpg") and info["source"] == "web" and info["where"] == "https://example.com/big.jpg"
    assert screenshot.CAPTURED in said


def test_a_placeholder_smaller_than_the_picture_falls_back_to_a_screenshot(tmp_path, monkeypatch):
    from cyber_worker.automation.live import LiveRunner, Run
    from cyber_worker.automation.media import web_image
    screen = np.zeros((600, 800, 3), np.uint8)
    screen[100:200, 300:500] = (0, 0, 255)
    monkeypatch.setattr(web_image, "fetch", lambda url, ref: (_jpg(20, 10), ".jpg", (20, 10)))
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0), capture=lambda: screen,
                rect=lambda ref: (300.0, 100.0, 200.0, 100.0), reveal=lambda ref: None,
                image_url=lambda ref, rect: "https://example.com/lazy.gif")
    r = LiveRunner(None, sleep=lambda s: None)
    r.capture_dir = tmp_path
    r._seen_label = lambda d, ref: "海边"
    said = r._screenshot(Run("r1", "存图"), NS(tool="screenshot", args={"target": "e5"}, think=""), driver)
    assert "原图" not in said and "216×116" in said, said


def test_fetch_reads_data_urls_and_refuses_what_is_not_an_image():
    import base64

    from cyber_worker.automation.media import web_image
    got = web_image.fetch("data:image/jpeg;base64," + base64.b64encode(_jpg(30, 20)).decode())
    assert got is not None and got[1] == ".jpg" and got[2] == (30, 20)
    assert web_image.fetch("data:image/png;base64," + base64.b64encode(b"not an image").decode()) is None
    assert web_image.fetch("blob:https://example.com/abc") is None


def test_a_card_that_leaves_out_every_screenshot_is_sent_back():
    from cyber_worker.engine.planner.checks import FORM
    from cyber_worker.engine.planner.situation import Rejected
    done = ["截好了「海边」：截图编号 2026-12-04/0123456789abcdef.png（110×110）。要给用户看就用 show"]
    with pytest.raises(Rejected, match="一张都没放进卡片"):
        for f in FORM["show"]:
            f("show", {"kind": "list", "rows": [{"title": "赵六 · 爬山"}]}, NS(done=done))
    ok = {"kind": "blocks", "blocks": [{"type": "images", "images": [{"capture": "2026-12-04/0123456789abcdef.png"}]}]}
    for f in FORM["show"]:
        ok = f("show", ok, NS(done=done)) or ok


def test_a_message_with_only_a_quote_takes_it_as_its_own_words():
    got = blocks.check([{"type": "message", "who": "周一", "quote": "海边走了一圈", "images": [{"shot": 1}]}])[0]
    assert got["text"] == "海边走了一圈" and "quote" not in got
    reply = blocks.check([{"type": "message", "who": "周一", "quote": "几点到？", "text": "七点"}])[0]
    assert reply["quote"] == "几点到？" and reply["text"] == "七点"


def test_answer_blocks_heading_list_callout_code():
    out = blocks.check([
        {"type": "heading", "text": "三种说法"},
        {"type": "list", "ordered": True, "items": [{"title": "直接自然", "quote": "这周有空聚聚吗？"}, "轻松一点"]},
        {"type": "callout", "tone": "warning", "text": "第一次见面选人多的地方"},
        {"type": "code", "lang": "终端", "text": "ffmpeg -i a.mp4 a.mp3\n"},
    ])
    assert out[1] == {"type": "list", "ordered": True, "items": [{"title": "直接自然", "quote": "这周有空聚聚吗？"}, "轻松一点"]}
    assert out[2]["tone"] == "warning" and out[3]["text"] == "ffmpeg -i a.mp4 a.mp3"


def test_answer_blocks_say_what_is_missing():
    with pytest.raises(blocks.BlockError, match="items"):
        blocks.check([{"type": "list"}])
    assert blocks.check([{"type": "callout", "tone": "loud", "text": "x"}])[0]["tone"] == "note"  # 语气写错：按说明画


def test_list_items_may_have_points_under_them_up_to_three_levels():
    """一条下面再分点：items 往里缩一层，最多三层。"""
    deep = {"text": "c", "items": ["d"]}
    got = blocks.check([{"type": "list", "ordered": True, "items": [
        {"title": "先存钱", "items": ["房租", {"text": "吃饭", "ordered": True, "items": ["早饭"]}]}]}])
    assert got[0]["items"][0]["items"][1] == {"text": "吃饭", "items": ["早饭"], "ordered": True}
    with pytest.raises(blocks.BlockError):
        blocks.check([{"type": "list", "items": [{"text": "a", "items": [{"text": "b", "items": [deep]}]}]}])


def test_a_full_card_keeps_what_fits_and_says_how_many_were_left_out():
    many = [{"type": "message", "who": f"人{i}", "text": "早"} for i in range(blocks.MAX_BLOCKS + 5)]
    out = blocks.check(many)
    assert len(out) == blocks.MAX_BLOCKS + 1 and out[-1] == {"type": "text", "text": "还有 5 条没放下"}


def test_a_post_without_a_readable_name_is_kept_and_an_empty_one_dropped():
    out = blocks.check([{"type": "message", "text": "今天去爬山"}, {"type": "message", "who": "张三"},
                        {"type": "message", "who": "李四", "text": "好"}])
    assert [(b["who"], b["text"]) for b in out] == [(blocks.NO_NAME, "今天去爬山"), ("李四", "好")]


def test_a_read_block_is_filled_with_what_was_read_with_its_photos():
    from cyber_worker.automation.agent.tools.feed_pics import expand_read, feed_items
    lines = ["张三：周六爬山", "（2小时前）", "李四：好", "王五：去年的"]
    items = [{"who": "张三", "text": "周六爬山", "time": "2小时前", "rows": (0, 2)},
             {"who": "李四", "text": "好", "time": "", "rows": (2, 3)},
             {"who": "王五", "text": "去年的", "time": "", "rows": (3, 4)}]
    feed = feed_items(items, lines, {1: ["d/a.png"]}, span=(0, 3))  # 范围外的那条不放
    out = blocks.check(expand_read([{"type": "read", "to": 9}], feed))
    assert [(b["who"], b.get("images")) for b in out] == [("张三", [{"capture": "d/a.png"}]), ("李四", None)]
    with pytest.raises(ValueError):
        expand_read([{"type": "read"}], [])  # 没读过：说清先读


def test_one_block_without_content_is_dropped_not_the_whole_card():
    out = blocks.check([{"type": "read"}, {"type": "callout", "title": "有 6 处没接上"}, {"type": "callout"},
                        {"type": "callout", "tone": "红色", "text": "注意"}])
    assert out == [{"type": "read"}, {"type": "callout", "tone": "note", "text": "有 6 处没接上"},
                   {"type": "callout", "tone": "note", "text": "注意"}]


def test_everything_read_goes_on_the_card_not_cut_at_what_the_model_may_write():
    from cyber_worker.automation.agent.tools.feed_pics import expand_read, read_count
    feed = [{"who": f"人{i}", "text": "周末爬山\n[图片]", "time": "1天前", "pics": [f"d/{i}.png"]} for i in range(46)]
    tree = expand_read([{"type": "heading", "text": "最近三天"}, {"type": "read"}], feed)
    out = blocks.check(tree, extra=read_count(tree))
    assert len(out) == 47 and out[1]["text"] == "周末爬山"  # 全放下；图在下面显示了，正文不再写「[图片]」
    assert sum(len(b.get("images", [])) for b in out) == blocks.MAX_IMAGES - 14  # 46 张都在（没超过上限）
    many = [{"who": "张三", "text": "好", "time": "", "pics": [f"d/{i}-{k}.png" for k in range(3)]} for i in range(30)]
    out = blocks.check(expand_read([{"type": "read"}], many), extra=30)
    assert len(out) == 30 and sum(len(b.get("images", [])) for b in out) == blocks.MAX_IMAGES  # 图放满了：条照放


def test_a_post_whose_time_is_past_the_boundary_is_left_out_whole():
    """时间写在一条的最后一行：范围截在那一行时，这条的名字、正文还在范围里，也不能算进来。"""
    import re

    from cyber_worker.automation.agent.tools.feed_pics import feed_items
    lines = ["张三：周六爬山", "（2小时前）", "李四：旧的", "（4天前）"]
    items = [{"who": "张三", "text": "周六爬山", "time": "2小时前", "rows": (0, 2)},
             {"who": "李四", "text": "旧的", "time": "4天前", "rows": (2, 4)}]
    older = re.compile("4天前")
    assert [f["who"] for f in feed_items(items, lines, {}, span=(0, 3), marks=(None, older))] == ["张三"]


def test_read_comments_keep_replies_likes_and_avatars():
    from cyber_worker.automation.agent.tools.feed_pics import expand_read
    from cyber_worker.engine.planner import blocks
    feed = [{"who": "张三", "text": "早点出发", "time": "2小时前", "pics": [], "likes": 326, "replies": 2,
             "avatar": "https://img.example/a.jpg"},
            {"who": "李四", "text": "同感", "time": "1小时前", "pics": [], "parent": 0, "likes": "41"},
            {"who": "王五", "text": "对", "time": "1小时前", "pics": [], "parent": 1}]
    out = expand_read([{"type": "read"}], feed)
    assert out[0]["likes"] == "326" and out[0]["replies"] == "2" and out[0]["avatar"].startswith("https://")
    assert out[1]["reply"] is True and "to" not in out[1]        # 回的是楼主：挂在下面就够了
    assert out[2]["reply"] is True and out[2]["to"] == "李四"     # 回的是楼里另一条：写明回谁
    checked = blocks.check(out)
    assert checked[1]["reply"] is True and checked[2]["to"] == "李四" and checked[0]["avatar"].startswith("https://")


def test_a_slot_that_was_not_read_stays_empty():
    """没读到赞数：时间栏不拿「高赞」顶上；赞数写错了栏就挪回去；真的时间照样留。"""
    from cyber_worker.engine.planner import blocks

    def one(**b):
        return blocks.check([{"type": "message", "who": "甲", "text": "说得好", **b}])[0]
    assert "time" not in one(time="高赞") and "time" not in one(time="置顶")
    moved = one(time="1.2万赞")
    assert moved["likes"] == "1.2万" and "time" not in moved
    for t in ("昨天 21:30", "3 天前", "刚刚", "2026-12-18", "2 hours ago"):
        assert one(time=t)["time"] == t
    assert "likes" not in one(likes="很多") and one(likes="327", replies="12")["replies"] == "12"
