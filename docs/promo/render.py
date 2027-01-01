"""把 index.html 做成宣传视频（带音效）和 README 里自动播放的动图，放进 docs/assets/promo/。

    uv run --with playwright --with pillow --with numpy python docs/promo/render.py
    … render.py sound [曲风]    只换声音，几秒就好；曲风见 sound.STYLES

要装 Chrome 和 ffmpeg。整片切成几段同时截，再拼起来配上声音。"""
import json
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import sound
from PIL import Image

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "assets" / "promo"
FPS, SIZE, WORKERS, PIECES = 30, {"width": 1280, "height": 720}, 4, 12
PREVIEW_FPS, PREVIEW_SPEED, PREVIEW_WIDTH = 8, 1.5, 880
# 画面整块画完才许截，不然偶尔会缺一角
STEADY = ["--run-all-compositor-stages-before-draw", "--disable-checker-imaging", "--disable-partial-raster"]
DRAWN = "t => new Promise((ok) => { seek(t); requestAnimationFrame(() => requestAnimationFrame(ok)); })"
FFMPEG = ["ffmpeg", "-y", "-loglevel", "error"]


def open_page(p):
    page = p.chromium.launch(channel="chrome", args=STEADY).new_page(viewport=SIZE, device_scale_factor=1.5)
    page.goto((HERE / "index.html").as_uri() + "#still")
    page.evaluate("() => document.fonts.load('40px Cover').then(() => document.fonts.ready)")
    return page


def piece(job):
    from playwright.sync_api import sync_playwright
    n, first, last, folder = job
    out = Path(folder) / f"{n:02d}.mp4"
    with sync_playwright() as p:
        page = open_page(p)
        enc = subprocess.Popen([*FFMPEG, "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-",
                                "-c:v", "libx264", "-preset", "slower", "-crf", "34", "-pix_fmt", "yuv420p",
                                str(out)], stdin=subprocess.PIPE)
        for i in range(first, last):
            page.evaluate(DRAWN, i / FPS)
            enc.stdin.write(page.screenshot(type="jpeg", quality=92))
        enc.stdin.close()
        if enc.wait():
            raise RuntimeError(f"第 {n} 段没编出来")
    return out


def dub(length, cues, marks, style, out=OUT / "promo.mp4"):
    """画面不动，只把声音换掉。"""
    with tempfile.TemporaryDirectory() as tmp:
        sound.write(Path(tmp) / "sound.wav", length, cues, marks, style)
        subprocess.run([*FFMPEG, "-i", str(OUT / "promo.mp4"), "-i", f"{tmp}/sound.wav", "-map", "0:v", "-map", "1:a",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest",
                        "-movflags", "+faststart", f"{tmp}/new.mp4"], check=True)
        shutil.copy(f"{tmp}/new.mp4", out)


def main():
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        length, cues, marks = json.loads(open_page(p).evaluate("() => JSON.stringify([LENGTH, CUES, MARKS])"))
    if "sound" in sys.argv:
        dub(length, cues, marks, sys.argv[2] if len(sys.argv) > 2 else sound.DEFAULT)
        return
    frames = round(length * FPS)
    with tempfile.TemporaryDirectory() as tmp:
        cuts = [round(frames * i / PIECES) for i in range(PIECES + 1)]
        with ProcessPoolExecutor(WORKERS) as pool:
            parts = list(pool.map(piece, [(i, cuts[i], cuts[i + 1], tmp) for i in range(PIECES)]))
        listed = Path(tmp) / "list.txt"
        listed.write_text("".join(f"file '{x}'\n" for x in parts))
        sound.write(Path(tmp) / "sound.wav", length, cues, marks)
        subprocess.run([*FFMPEG, "-f", "concat", "-safe", "0", "-i", str(listed), "-i", f"{tmp}/sound.wav",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart",
                        str(OUT / "promo.mp4")], check=True)
        # README 里的动图没有声音，放快一点
        subprocess.run([*FFMPEG, "-i", str(OUT / "promo.mp4"), "-vf",
                        f"setpts=PTS/{PREVIEW_SPEED},fps={PREVIEW_FPS},scale={PREVIEW_WIDTH}:-1:flags=lanczos",
                        f"{tmp}/p%05d.png"], check=True)
        first, *rest = [Image.open(x) for x in sorted(Path(tmp).glob("p*.png"))]
        first.save(OUT / "promo.webp", save_all=True, append_images=rest,
                   duration=round(1000 / PREVIEW_FPS), loop=0, quality=55, method=4)


if __name__ == "__main__":
    main()
