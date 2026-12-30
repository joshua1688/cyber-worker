"""Windows 程序图标里不碰 Win32 的部分：从应用包清单找 logo、挑最大的变体、像素转 PNG。"""

from __future__ import annotations

import io

from PIL import Image

from cyber_worker.automation.io import win_icons

MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10">
  <Properties><Logo>Assets\\StoreLogo.png</Logo></Properties>
  <Applications>
    <Application Id="Helper" Executable="Helper.exe">
      <uap:VisualElements Square44x44Logo="Assets\\Helper.png" Square150x150Logo="Assets\\HelperTile.png"/>
    </Application>
    <Application Id="App" Executable="CalculatorApp.exe">
      <uap:VisualElements Square150x150Logo="Assets\\Tile.png" Square44x44Logo="Assets\\AppList.png"/>
    </Application>
  </Applications>
</Package>"""


def test_the_manifest_gives_the_app_list_logo_of_the_matching_program():
    assert win_icons.manifest_logo(MANIFEST, "calculatorapp.exe") == "Assets\\AppList.png"
    assert win_icons.manifest_logo(MANIFEST, "other.exe") == "Assets\\Helper.png"  # 对不上就第一个
    assert win_icons.manifest_logo("not xml") is None


def test_the_biggest_plain_variant_wins_and_high_contrast_ones_are_skipped(tmp_path):
    assets = tmp_path / "Assets"
    assets.mkdir()
    for name in ["AppList.scale-200.png", "AppList.targetsize-48.png", "AppList.targetsize-256.png",
                 "AppList.targetsize-256_altform-unplated.png", "AppList.targetsize-256_altform-lightunplated.png",
                 "AppList.targetsize-256_contrast-black.png", "AppListOther.targetsize-256.png", "Tile.png"]:
        (assets / name).write_bytes(b"x")
    got = win_icons.pick_logo(tmp_path, "Assets\\AppList.png")
    assert got is not None and got.name == "AppList.targetsize-256_altform-unplated.png"
    assert win_icons.pick_logo(tmp_path, "Assets\\Tile.png").name == "Tile.png"
    assert win_icons.pick_logo(tmp_path, "Missing\\X.png") is None


def test_scale_variants_count_as_their_pixel_size(tmp_path):
    for name in ["Logo.scale-100.png", "Logo.scale-400.png", "Logo.targetsize-96.png"]:
        (tmp_path / name).write_bytes(b"x")
    assert win_icons.pick_logo(tmp_path, "Logo.png").name == "Logo.scale-400.png"  # 176 > 96


def test_icon_pixels_become_png_with_the_mask_when_there_is_no_alpha():
    red = bytes([0, 0, 255, 255]) * 4  # BGRA，带透明通道
    img = Image.open(io.BytesIO(win_icons.bgra_png(red, 2, 2))).convert("RGBA")
    assert img.getpixel((0, 0)) == (255, 0, 0, 255)
    old = bytes([0, 0, 255, 0]) * 4  # 老图标：透明通道全是 0
    mask = bytes([0, 0, 0, 0]) + bytes([255, 255, 255, 0]) * 3  # 黑 = 不透明
    img = Image.open(io.BytesIO(win_icons.bgra_png(old, 2, 2, mask))).convert("RGBA")
    assert img.getpixel((0, 0))[3] == 255 and img.getpixel((1, 0))[3] == 0
