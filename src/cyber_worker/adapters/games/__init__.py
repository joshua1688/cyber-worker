"""项目自带的小游戏：装成 ~/Applications 里的普通程序，助手按程序名打开它们。

每个游戏一个文件夹（games/<id>/index.html），程序外壳是 launcher.swift，装的时候用系统自带的 swiftc 编译。
没装就装上，页面改了就换成新的；你删了，下次打开工作室补回来。只在 macOS 上装。
"""

from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).parent
LAUNCHER = HERE / "launcher.swift"
APPS_DIR = Path.home() / "Applications"
COMPILE_TIMEOUT = 180  # 第一次编译 Swift 要几十秒


@dataclass(frozen=True)
class Game:
    folder: str  # games/ 下的文件夹
    name: str  # 程序名：你说这个名字，助手就开它
    bundle: str
    width: int  # 窗口内容大小（点）
    height: int


GAMES = (Game("snake", "贪吃蛇", "com.cyberworker.game.snake", 600, 560),)


def _plist(game: Game) -> bytes:
    return plistlib.dumps({
        "CFBundleDisplayName": game.name, "CFBundleName": game.name, "CFBundleExecutable": "game",
        "CFBundleIdentifier": game.bundle, "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0",
        "LSMinimumSystemVersion": "12.0", "NSHighResolutionCapable": True,
        "CWContentWidth": game.width, "CWContentHeight": game.height,
    })


def _stale_plist(app: Path, game: Game) -> bool:
    try:
        return plistlib.loads((app / "Contents/Info.plist").read_bytes()) != plistlib.loads(_plist(game))
    except (OSError, ValueError, plistlib.InvalidFileException):
        return True


def _sign(app: Path) -> None:
    subprocess.run(["codesign", "--force", "--sign", "-", str(app)], capture_output=True, timeout=60, check=True)


def _build(game: Game, dest: Path) -> None:
    """在临时目录里搭好整个 .app（编译外壳、放页面、签名），成功了再挪过去：半成品不会出现在应用程序里。"""
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp) / dest.name
        (app / "Contents/MacOS").mkdir(parents=True)
        (app / "Contents/Resources").mkdir()
        subprocess.run(["swiftc", "-O", str(LAUNCHER), "-o", str(app / "Contents/MacOS/game")],
                       capture_output=True, timeout=COMPILE_TIMEOUT, check=True)
        (app / "Contents/Info.plist").write_bytes(_plist(game))
        shutil.copyfile(HERE / game.folder / "index.html", app / "Contents/Resources/index.html")
        _sign(app)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(app), dest)


def install(apps_dir: Path = APPS_DIR) -> list[str]:
    """装上缺的游戏、换掉页面过时的。返回这次装了或更新了哪些；装不上（没有 swiftc 等）的跳过，不影响工作室。"""
    if sys.platform != "darwin":
        return []
    done = []
    for game in GAMES:
        dest = apps_dir / f"{game.name}.app"
        page = (HERE / game.folder / "index.html").read_bytes()
        shipped = dest / "Contents/Resources/index.html"
        try:
            if not (dest / "Contents/MacOS/game").is_file():
                if dest.exists():
                    shutil.rmtree(dest)
                _build(game, dest)
            elif not shipped.is_file() or shipped.read_bytes() != page or _stale_plist(dest, game):
                shipped.write_bytes(page)
                (dest / "Contents/Info.plist").write_bytes(_plist(game))
                _sign(dest)  # 改了里面的文件，签名要重做，不然系统不让打开
            else:
                continue
        except (OSError, subprocess.SubprocessError):
            continue
        done.append(game.name)
    return done
