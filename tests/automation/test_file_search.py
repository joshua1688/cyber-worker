"""找文件：在哪都找得到（电脑、另外的盘、手机、聊天软件里），按名字、来源、种类、时间；隐藏的、程序自己的不算。"""
import os
import time
from types import SimpleNamespace

import pytest

from cyber_worker.automation import file_search, user_places
from cyber_worker.automation.agent.tools import find_files, local_files
from cyber_worker.automation.file_wanted import looser, received, side_said, wanted
from cyber_worker.automation.io.android import files as phone_files
from cyber_worker.automation.live import LiveRunner
from cyber_worker.engine.planner import Decision

WECHAT = "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/id/msg/file/"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(file_search, "_index", lambda *_: None)
    monkeypatch.setattr(user_places, "disks", lambda: [])
    monkeypatch.setattr(local_files.Path, "home", classmethod(lambda cls: tmp_path))
    for i, name in enumerate(("Desktop/租房合同 旧版.docx", "Documents/家里/租房合同 新版.docx", "Downloads/发票.pdf",
                              WECHAT + "报价单.numbers", "Library/租房合同.docx", ".cache/租房合同.docx",
                              "图库.photoslibrary/租房合同.jpg")):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
        os.utime(p, (1_700_000_000 + i, 1_700_000_000 + i))
    return tmp_path


def names(home, *what):
    return [p.name for p in file_search.find(wanted(*what), home).files]


def test_finds_files_wherever_the_user_keeps_them(home):
    assert names(home, "租房合同") == ["租房合同 新版.docx", "租房合同 旧版.docx"]
    assert names(home, "旧版 合同") == ["租房合同 旧版.docx"] and names(home, " ") == []


def test_by_where_it_came_from_and_what_kind(home):
    assert names(home, "微信") == ["报价单.numbers"] and names(home, "微信 合同") == []
    assert names(home, "下载", "文档") == ["发票.pdf"] and names(home, "桌面", "图片") == []


def test_only_the_last_few_days(home):
    p = home / "Downloads" / "IMG_839201.jpg"
    p.write_bytes(b"x")
    old = wanted("", "图片", 1)
    assert file_search.find(old, home).files == [p]
    assert file_search._newest([p], 1) == [p] and old.days == 1 and wanted(days="x").days == 0


def test_locked_chat_folders_are_reported_not_skipped_silently(home, monkeypatch):
    def scan(folder):
        raise PermissionError(folder)

    monkeypatch.setattr(user_places.os, "scandir", scan)
    assert user_places.chat_folders(home) == ([], ("微信",))


def test_falls_back_to_what_is_written_inside(home, monkeypatch):
    bill = home / "Downloads" / "发票.pdf"
    monkeypatch.setattr(file_search, "_index", lambda _r, q: [] if "kMDItemFSName" in q else [bill])
    monkeypatch.setattr(file_search, "_walk", lambda _r: [])
    assert file_search.find(wanted("价税合计"), home).files == []
    assert file_search.written_inside(wanted("价税合计"), home) == [bill]


def test_other_disks_are_searched_and_readable(home, tmp_path_factory, monkeypatch):
    usb = tmp_path_factory.mktemp("usb")
    monkeypatch.setattr(user_places, "disks", lambda: [usb])
    monkeypatch.setattr(file_search, "_indexed", lambda _d: False)
    for name in ("照片/毕业照.jpg", "Windows/毕业照.jpg", ".藏/毕业照.jpg"):
        (usb / name).parent.mkdir()
        (usb / name).write_bytes(b"x")
    found = file_search.find(wanted("毕业照"), home, lambda p: local_files.checked(str(p), home)[0] is not None).files
    assert [str(p.relative_to(usb)) for p in found] == ["照片/毕业照.jpg"]
    assert local_files.untouchable(usb / "新的.txt", home)  # 存和搬还是只在主文件夹里
    assert local_files.checked("/etc/hosts", home)[0] is None


def test_an_apps_own_icons_and_logs_are_not_the_users_files():
    app = "/sdcard/Android/data/com.tencent.mobileqq/"
    assert received(app + "Tencent/QQfile_recv/报价.xlsx", 900) and received(app + "x/pic.jpg", 90_000)
    assert not received(app + "poke/icon.png", 2_000) and not received(app + "files/msflogs/a.zip", 90_000)
    assert received("/sdcard/Download/小图.png", 200)


def test_the_phone_is_asked_in_one_safe_command():
    said = phone_files.command(wanted("微信 a'b*", "文档", 2))
    assert "-ipath '*micromsg*'" in said and "-iname '*.numbers'" in said and "-mtime -2" in said
    assert "'*a'\"'\"'b\\**'" in said  # 引号和星号都不会变成别的意思
    got = phone_files.parse("1700000000 2048 /sdcard/Download/报价 单.xlsx\nfind: x\n", "S1", "手机")
    assert [(f.path, f.size) for f in got] == [("phone://S1/sdcard/Download/报价 单.xlsx", 2048)]


def test_the_phone_copy_only_takes_storage_paths(tmp_path):
    for bad in ("phone://S1/data/x", "phone://S1/sdcard/../data/x", "/sdcard/x"):
        with pytest.raises(phone_files.AdbError):
            phone_files.DeviceFiles(tmp_path).fetch(bad)


def test_the_assistant_gets_full_paths_or_is_told_what_to_do(home):
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    on_phone = phone_files.PhoneFile("phone://S1/sdcard/Download/租房合同.pdf", "手机", time.time(), 10)
    r.phone_files = SimpleNamespace(search=lambda want, _ok: [on_phone] if want.words == ("租房合同",) else [],
                                    fetch=lambda _p: home / "Downloads" / "发票.pdf")
    said = find_files.look(r, None, Decision("", "read_file", {"find": "租房合同"}))
    assert said.index("phone://S1") < said.index(str(home / "Desktop")) and "ask_user" in said
    nothing = find_files.look(r, None, Decision("", "read_file", {"find": "护照"}))
    assert "拖进聊天框" in nothing and "{" not in nothing


def test_guessed_limits_are_dropped_when_nothing_matches(home):
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    said = find_files.look(r, None, Decision("", "read_file", {"find": "租房合同", "kind": "图片", "days": 1}))
    assert wanted("年度", "PPT").kind == "ppt" and list(looser(wanted("年度", "PPT"))) == []  # 明说的格式不放宽
    assert "不限时间、种类时" in said and "租房合同 新版.docx" in said
    assert [less for less, _ in looser(wanted("微信", "图片", 2))] == ["时间"]  # 没写名字时别的不放宽，不然什么都算


def test_any_chat_app_wherever_the_system_keeps_its_folder(home, monkeypatch):
    own = "Library/Application Support/"
    for name in ("Library/Group Containers/6N38.ru.keepcoder.Telegram/报价.pdf", own + "DingTalkMac/报价.docx",
                 own + "别的软件/报价.pdf", own + "LarkShell/log/报价.pdf",
                 own + "com.apple.SiriSignals/报价.pdf"):
        (home / name).parent.mkdir(parents=True)
        (home / name).write_bytes(b"x")
    assert set(names(home, "报价")) == {"报价单.numbers", "报价.pdf", "报价.docx"} and names(home, "钉钉 报价") == ["报价.docx"]
    assert names(home, "Telegram", "文档") == ["报价.pdf"]
    (home / "Library/Containers/com.tencent.xinWeChat/Data/Downloads").symlink_to(home / "Downloads")
    assert names(home, "微信 发票") == []


def test_a_format_in_the_words_is_a_kind_and_half_a_match_is_better_than_nothing(home):
    assert names(home, "微信 numbers") == ["报价单.numbers"]
    assert names(home, "合同 word") == ["租房合同 新版.docx", "租房合同 旧版.docx"]
    assert "-iname '*.apk'" in phone_files.command(wanted("apk"))
    less, last = list(looser(wanted("租房合同 预算")))[-1]
    assert "对上" in less and file_search.find(last, home).files[0].name == "租房合同 新版.docx"
    assert " -o " in phone_files.command(last) and " || " in file_search._query(last)


def test_only_the_side_the_user_means_is_searched_first(home, monkeypatch):
    r, asked = LiveRunner(None), []
    r._begin = lambda *a, **k: None
    on_phone = phone_files.PhoneFile("phone://S1/sdcard/Download/发票.pdf", "手机", time.time(), 10)
    r.phone_files = SimpleNamespace(search=lambda want, _ok: asked.append(want) or ([on_phone] if "发票" in want.words else []))

    def said(**args):
        return find_files.look(r, None, Decision("", "read_file", args))
    assert "phone://S1" not in said(find="发票", where="电脑") and not asked
    got = said(find="发票", where="手机")
    assert "phone://S1" in got and str(home) not in got
    assert "手机上没有，在电脑上" in said(find="租房合同", where="手机")


def test_all_the_words_inside_beats_one_word_in_the_name(home, monkeypatch):
    note = home / "Documents" / "新建文本.txt"
    note.write_text("搬家公司报价", "utf-8")
    monkeypatch.setattr(file_search, "written_inside", lambda *_: [note])
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    said = find_files.look(r, None, Decision("", "read_file", {"find": "搬家 发票"}))
    assert said.index("新建文本.txt") < said.index("只有其中一个词") < said.index("发票.pdf")


def test_sources_by_any_name_and_several_at_once(home):
    assert names(home, "WeChat Files") == ["报价单.numbers"] == names(home, "微信 QQ") == names(home, "微信和QQ 收到的文件")
    assert wanted("微信 QQ").words == () and len(wanted("微信 QQ").places) == 1


def test_words_inside_a_recent_archive_are_found(home):
    import zipfile
    with zipfile.ZipFile(home / "Downloads/IMG_1.zip", "w") as z:
        z.writestr("通知.txt", "冬令营报名".encode("gb18030"))
        z.writestr("名单.csv", "姓名")
    (home / "Downloads/坏的.zip").write_bytes(b"x")
    assert [p.name for p in file_search.packed(wanted("冬令营 名单"), home)] == ["IMG_1.zip"]
    assert not file_search.packed(wanted("夏令营"), home) and not file_search.packed(wanted(""), home)


def test_pictures_an_app_made_for_itself_are_not_received_files():
    box = "/Users/me/Library/Containers/com.tencent.qq/Data/nt_data/"
    for made in ("Video/2026-12/Thumb/a.png", "avatar/user/a.jpg", "Cache/a.mp4", "nt_temp/a.jpg", "Emoji/a.gif"):
        assert not received(box + made, 90_000)
    assert received(box + "Pic/2026-12/Ori/a.jpg", 90_000) and received(box + "nt_temp/报价.xlsx", 900)
    assert not received(box + "app_data/ilink/account.txt", 90_000)
    assert received("/Users/me/Documents/cache/a.jpg", 90_000)  # 用户自己的文件夹叫什么都行


def test_the_side_the_user_named_is_the_side_searched():
    assert side_said("看看我电脑上微信最近收到了哪些文件") == "电脑" and side_said("手机里那份合同") == "手机"
    for said in ("找一下那份合同", "手机上那份存到电脑上", "电脑上和手机上都找找", "把合同存到电脑上"):
        assert not side_said(said)


def test_a_searched_app_folder_is_said_to_be_done(home):
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    on_phone = phone_files.PhoneFile("phone://S1/sdcard/Tencent/QQ/单子.pdf", "手机", time.time(), 10)
    r.phone_files = SimpleNamespace(search=lambda _want, _ok: [on_phone])
    got = {x: find_files.look(r, None, Decision("", "read_file", {"find": x}), "看看电脑上最近收到的") for x in ("微信", "QQ")}
    assert "报价单.numbers" in got["微信"] and "都在上面" in got["微信"] and "单子.pdf" not in got["微信"]
    assert "电脑上没有" in got["QQ"] and "没有收到的文件" in got["QQ"]


def test_a_source_is_the_folder_not_the_file_name():
    assert not wanted("微信").fits("/Users/me/Desktop/项目/docs/wechat.md")
    assert wanted("微信").fits("/sdcard/Download/WeiXin/报价.xlsx") and wanted("截图").fits("/sdcard/DCIM/Screenshot_1.png")


def test_pictures_named_by_a_code_are_told_in_one_line(home):
    folder = home / "Library/Containers/com.tencent.qq/Data/Library/Application Support/QQ/nt_data/Pic/2026-12/Ori"
    folder.mkdir(parents=True)
    for i in range(6):
        (folder / f"{i}a3f9c0d1e2b4a5968778695a4b3c2d1.jpg").write_bytes(b"x" * 40_000)
    (folder.parent / "报价.pdf").write_bytes(b"x")
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    said = find_files.look(r, None, Decision("", "read_file", {"find": "QQ", "where": "电脑"}))
    assert "6 个图片" in said and said.count("a3f9c0d1") == 1 and "报价.pdf" in said


def test_a_format_the_user_never_said_does_not_hide_the_file(home):
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    (home / "Downloads" / "设备清单.txt").write_text("投影仪")

    def look(kind, said):
        return find_files.look(r, None, Decision("", "read_file", {"find": "设备清单", "kind": kind}), said)
    assert "不限种类时" in look("PDF", "设备那张清单帮我核一下") and "设备清单.txt" in look("PDF", "设备那张清单帮我核一下")
    assert "不限种类时" not in look("PDF", "设备清单那个 pdf 帮我核一下")
    assert "不限种类时" not in look("PPT", "设备清单的幻灯片呢")  # 同一种格式的别的叫法


def test_subtitles_and_mails_are_found_when_the_kind_was_guessed_wrong():
    want = wanted("换灯泡", "视频")
    assert not want.fits("/下载/换灯泡教程.srt") and any(w.fits("/下载/换灯泡教程.srt") for _, w in looser(want))
    assert wanted("换灯泡 字幕").fits("/下载/换灯泡教程.srt") and wanted("体检", "文档").fits("/下载/体检安排.eml")


def test_a_lone_name_match_also_lists_files_that_say_the_words(home):
    export = home / "Downloads" / "orders_export.json"
    export.write_text('{"我的合同": "旧版"}', "utf-8")
    (home / "Downloads" / "别的.json").write_text("{}", "utf-8")
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None

    def look(said, **args):
        return find_files.look(r, None, Decision("", "read_file", args), said)
    got = look("商城导出的合同", find="旧版", kind="Word")
    assert "名字对得上的有 1 个" in got and got.index("租房合同") < got.index("orders_export.json") and "别的.json" not in got
    assert "orders_export" not in look("旧版合同，Word 的", find="旧版", kind="Word"), "用户说了是 Word"


def test_a_photo_with_a_numbered_name_is_found_by_what_is_written_on_it(home, monkeypatch):
    import cv2
    import numpy as np

    from cyber_worker.automation import picture_text
    noise = np.random.default_rng(1).integers(0, 255, (200, 200, 3), np.uint8)
    for i, name in enumerate(("IMG_1.jpg", "IMG_2.jpg")):
        cv2.imwrite(str(home / "Downloads" / name), np.roll(noise, i * 40, axis=0))
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    texts = iter(["菜单", "蓝海健身 价目表"])  # 最近的先认
    r.ocr = lambda _img: [SimpleNamespace(text=next(texts))]
    picture_text._read.clear()

    def said(find):
        return find_files.look(r, None, Decision("", "read_file", {"find": find, "kind": "图片", "days": 1}))
    got = said("价目表")
    assert "里面写着这几个字" in got and got.count("IMG_") == 1
    assert said("价目表") == got  # 认过的不再认：texts 已经用完
    other = said("停车位")  # 字也对不上：列最近的几张让它看，不说没有
    assert "IMG_1.jpg" in other and "IMG_2.jpg" in other and "像的写 path 打开" in other


def test_nothing_matching_lists_what_is_new_in_the_usual_places(home):
    for name in ("Downloads/pos_export_1230.json", "Documents/项目/代码/config.json"):
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text("{}", "utf-8")
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    said = find_files.look(r, None, Decision("", "read_file", {"find": "收银", "kind": "表格", "days": 1}))
    assert "pos_export_1230.json" in said and "config.json" not in said  # 埋在项目里的不列


def test_a_folder_named_like_that_with_such_files_in_it_comes_first(home):
    for name in ("Downloads/出差票/IMG_1.jpg", "Downloads/出差票/IMG_2.jpg", "Documents/出差票据扫描.pdf",
                 "Documents/出差计划/行程.txt"):
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_bytes(b"x")
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    said = find_files.look(r, None, Decision("", "read_file", {"find": "出差", "kind": "图片"}))
    assert "出差票/（文件夹，里面有 2 个图片" in said and "出差计划/（" not in said
    assert said.index("里面有 2 个图片") < said.index("出差票据扫描.pdf")


def test_one_lucky_name_does_not_hide_the_photos_named_by_number(home):
    for name in ("查停车费的截图.jpg", "IMG_4471.jpg", "20261230_081502.jpg", "海报终稿.png"):
        (home / "Downloads" / name).write_bytes(b"x" * 9000)
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    said = find_files.look(r, None, Decision("", "read_file", {"find": "停车", "kind": "图片", "days": 3}))
    assert "查停车费的截图.jpg" in said and "IMG_4471.jpg" in said and "20261230_081502.jpg" in said
    assert "海报终稿.png" not in said  # 名字看得出是什么的，不是要找的那张


def test_matching_file_names_do_not_hide_the_folder_he_meant(home):
    (home / "Downloads" / "出差票").mkdir()
    (home / "Downloads" / "出差票" / "IMG_2201.jpg").write_bytes(b"x" * 9000)
    for i in range(1, 8):
        (home / "Downloads" / f"发票{i}.jpg").write_bytes(b"x" * 9000)
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    said = find_files.look(r, None, Decision("", "read_file", {"find": "票", "kind": "图片"}))
    assert said.index("出差票/（文件夹") < said.index("发票1.jpg")


def test_the_only_match_comes_with_its_contents_and_a_few_with_their_first_lines(home):
    r = LiveRunner(None)
    steps = []
    r._begin = lambda run, name, *a, **k: steps.append(name)
    look = lambda: find_files.look(r, None, Decision("", "read_file", {"find": "桌椅报价"}))  # noqa: E731
    (home / "Desktop/桌椅报价.csv").write_text("名称,小计\n台灯,1187.5\n" + "椅子,389\n" * 8, encoding="utf-8")
    said = look()
    assert "台灯,1187.5" in said and "已经读出来了" in said and steps[-1] == "读文件「桌椅报价.csv」"
    (home / "Downloads/桌椅报价 旧.csv").write_text("名称,数量\n台灯,15\n" + "椅子,1\n" * 900, encoding="utf-8")
    both = look()
    assert "名称,小计" in both and "名称,数量" in both and "没给全的" in both and both.count("10\t椅子") == 1
    (home / "Downloads/桌椅报价 旧.csv").write_text("名称,数量\n台灯,15\n", encoding="utf-8")
    assert "都在这里了，不用再读" in look()


def test_pictures_and_broken_files_are_not_opened_by_the_search(home):
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    r.see = lambda *_: pytest.fail("找文件时不该看图")
    (home / "Desktop/车位照片.jpg").write_bytes(b"x" * 9000)
    assert "已经读出来了" not in find_files.look(r, None, Decision("", "read_file", {"find": "车位照片"}))
    assert "已经读出来了" not in find_files.look(r, None, Decision("", "read_file", {"find": "发票"}))


def test_recordings_named_after_the_task_do_not_crowd_out_the_file(home):
    data = home / "赛博数据"
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    r.phone_files = SimpleNamespace(keep=data / "phone", search=lambda *_: [])
    film = data / "recordings/2027-01-01/查周一日程有没有撞车.mp4"
    film.parent.mkdir(parents=True)
    film.write_bytes(b"x" * 99)
    ask = Decision("", "read_file", {"find": "周一日程"})
    assert film.name in find_files.look(r, None, ask, "周一日程呢")
    (home / "Downloads/周一日程.csv").write_text("事项,开始\n周报,15:00\n", encoding="utf-8")
    said = find_files.look(r, None, ask, "周一日程有没有撞的")
    assert film.name not in said and "周报,15:00" in said
    assert film.name in find_files.look(r, None, ask, "周一日程那段录像")
