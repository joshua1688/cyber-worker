"""应用图标：图片整理、内置图标表只认完整的名字，以及找图标的先后。"""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from fakes import FakeIO
from PIL import Image, ImageDraw

from cyber_worker.studio import app_icons
from cyber_worker.studio.state import Studio


def png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def opened(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data)).convert("RGBA")


def rounded(size=200, margin=0, color=(255, 0, 0, 255)) -> Image.Image:
    img = Image.new("RGBA", (size, size))
    box = (margin, margin, size - margin - 1, size - margin - 1)
    ImageDraw.Draw(img).rounded_rectangle(box, radius=(size - 2 * margin) // 6, fill=color)
    return img


def test_a_rounded_icon_fills_the_square_without_a_tile():
    out = opened(app_icons.tidy(png(rounded())))
    assert out.size == (app_icons.SIZE, app_icons.SIZE)
    assert out.getpixel((0, 0))[3] < 128  # 圆角还是透明的，没垫白底
    assert out.getpixel((64, 2))[:3] == (255, 0, 0)


def test_the_clear_margin_of_a_program_icon_is_cut_off():
    out = opened(app_icons.tidy(png(rounded(margin=40))))
    assert out.getpixel((64, 2))[3] == 255  # 边上的透明空白没了，图标占满


def test_an_irregular_transparent_icon_gets_a_white_tile():
    img = Image.new("RGBA", (200, 200))
    ImageDraw.Draw(img).polygon([(100, 0), (199, 199), (0, 199)], fill=(0, 0, 0, 255))
    out = opened(app_icons.tidy(png(img)))
    assert out.getpixel((0, 0)) == (255, 255, 255, 255)


@pytest.mark.parametrize("bad", [b"not an image", b"", png(Image.new("RGBA", (10, 10)))])
def test_files_that_are_no_picture_are_refused(bad):
    with pytest.raises(ValueError):
        app_icons.tidy(bad)


def test_the_catalog_matches_whole_names_and_aliases_only():
    assert app_icons.find(["微信"]) == app_icons.find(["WeChat"]) == app_icons.find(["wechat"])
    assert app_icons.find(["微信"]) is not None
    assert app_icons.find(["微信读书"]) != app_icons.find(["微信"])
    assert app_icons.find(["微"]) is None
    assert app_icons.find(["张三丰"]) is None
    assert app_icons.find(["实习僧"]) is None  # 在表里但还没有干净的图标
    assert app_icons.find(["没有这个", "QQ"]) == app_icons.find(["QQ"])


def test_every_catalog_icon_exists_and_opens():
    for items in app_icons._names().values():
        for item in items:
            if item.get("icon"):
                assert app_icons.tidy((app_icons.ICONS / item["icon"]).read_bytes())


def test_browsers_do_not_count_as_the_app():
    assert app_icons.is_browser("Google Chrome") and app_icons.is_browser("chrome.exe")
    assert not app_icons.is_browser("QQ")


@pytest.fixture
def studio(tmp_path):
    io_ = FakeIO()
    io_.icons = {}
    st = Studio.__new__(Studio)
    st.app = SimpleNamespace(io=io_, user_data=tmp_path)
    return st


def workflow(st, platform, app, title=None):
    d = st.root / platform / "workflows"
    d.mkdir(parents=True)
    title_line = f"  title: {title}\n" if title else ""
    text = f"name: a\nplatform: {platform}\nwindow:\n  app: {app}\n  width: 800\n  height: 600\n{title_line}steps: []\n"
    (d / "a.yaml").write_text(text, encoding="utf-8")


def test_the_program_icon_comes_first_and_is_kept(studio):
    workflow(studio, "QQ", "QQ")
    studio.app.io.icons["QQ"] = png(rounded(color=(0, 0, 255, 255)))
    got = opened(studio.app_icon("QQ"))
    assert got.getpixel((64, 64))[:3] == (0, 0, 255)
    assert (studio.root / "QQ" / "icon-program.png").is_file()  # 存下来，导出应用包时跟着走


def test_a_browser_app_uses_the_catalog_not_the_browser_icon(studio):
    workflow(studio, "Google-Chrome", "Google Chrome", "小红书 - Google Chrome")
    studio.app.io.icons["Google Chrome"] = png(rounded(color=(0, 0, 255, 255)))
    assert studio.app_icon("Google-Chrome") == app_icons.bundled(app_icons.find(["小红书"]))


def test_an_unknown_app_has_no_icon_and_a_custom_one_wins(studio):
    workflow(studio, "我的博客", "Blog")
    assert studio.app_icon("我的博客") is None
    studio.set_app_icon("我的博客", png(rounded()))
    assert opened(studio.app_icon("我的博客")).getpixel((64, 64))[:3] == (255, 0, 0)
    studio.reset_app_icon("我的博客")
    assert studio.app_icon("我的博客") is None


def test_built_in_apps_with_the_same_name_follow_the_system():
    mac, win = app_icons.find(["计算器"], "mac"), app_icons.find(["计算器"], "windows")
    assert mac and win and mac != win
    assert app_icons.find(["Calculator"], "mac") == mac
    assert app_icons.find(["CalculatorApp"], "mac") == win  # 只有 Windows 叫这个名字，在哪都认得
    assert app_icons.find(["notepad"]) is not None and app_icons.find(["WINWORD"]) == app_icons.find(["Word"])


def test_the_program_reader_gets_the_usual_window_title(studio):
    workflow(studio, "计算器", "ApplicationFrameHost", "计算器")
    studio.app_icon("计算器")
    assert studio.app.io.icon_titles == {"ApplicationFrameHost": "计算器"}
