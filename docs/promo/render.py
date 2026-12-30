"""把 index.html 的画面做成宣传视频和宣传图，放进 docs/assets/promo/。

    uv run --with playwright --with pillow python docs/promo/render.py [stills]

要装 Chrome 和 ffmpeg。只写 stills 就只出图。几幕同时截，再拼起来。"""
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "assets" / "promo"
FPS, PREVIEW_FPS, SIZE, WORKERS = 30, 10, {"width": 1280, "height": 720}, 3


def page_of(p, scale):
    page = p.chromium.launch(channel="chrome").new_page(viewport=SIZE, device_scale_factor=scale)
    page.goto((HERE / "index.html").as_uri() + "#still")
    page.evaluate("() => document.fonts.load('40px Cover').then(() => document.fonts.ready)")
    return page


def scene(job):
    from playwright.sync_api import sync_playwright
    n, seconds, folder = job
    out = Path(folder) / f"{n:02d}.mp4"
    with sync_playwright() as p:
        page = page_of(p, 1.5)
        enc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe",
                                "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-",
                                "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE)
        for i in range(round(seconds * FPS)):
            page.evaluate("([n, t]) => seek(n, t)", [n, i / FPS])
            enc.stdin.write(page.screenshot(type="jpeg", quality=92))
        enc.stdin.close()
        enc.wait()
    return out


def main():
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        page = page_of(p, 1.5)
        lens, names = page.evaluate("() => [LENS, NAMES]")
        for n, name in enumerate(names):
            if name:
                page.evaluate("([n, t]) => seek(n, t, true)", [n, lens[n] - 0.05])
                page.screenshot(path=str(OUT / f"{name}.jpg"), type="jpeg", quality=88)
    if "stills" in sys.argv:
        return
    with tempfile.TemporaryDirectory() as tmp:
        with ProcessPoolExecutor(WORKERS) as pool:
            parts = list(pool.map(scene, [(n, s, tmp) for n, s in enumerate(lens)]))
        listed = Path(tmp) / "list.txt"
        listed.write_text("".join(f"file '{x}'\n" for x in parts))
        run = ["ffmpeg", "-y", "-loglevel", "error"]
        subprocess.run([*run, "-f", "concat", "-safe", "0", "-i", str(listed),
                        "-c", "copy", "-movflags", "+faststart",
                        str(OUT / "promo.mp4")], check=True)
        # README 里自动播放的预览：用动图，点开看高清视频
        subprocess.run([*run, "-i", str(OUT / "promo.mp4"), "-vf", f"fps={PREVIEW_FPS},scale=960:-1:flags=lanczos",
                        f"{tmp}/p%05d.png"], check=True)
        first, *rest = [Image.open(x) for x in sorted(Path(tmp).glob("p*.png"))]
        first.save(OUT / "promo.webp", save_all=True, append_images=rest,
                   duration=round(1000 / PREVIEW_FPS), loop=0, quality=60, method=4)



if __name__ == "__main__":
    main()
