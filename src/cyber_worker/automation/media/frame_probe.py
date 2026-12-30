"""看视频里某些时刻的画面、量某段时间里画面在哪一刻换掉（shot boundary localization）。

子进程入口（PyAV 只在子进程里用），一行一个 `@cw {json}`：error、done：
  python -m cyber_worker.automation.media.frame_probe grab 视频 输出目录 秒,秒,… [--width=宽]      → {files, duration}
  python -m cyber_worker.automation.media.frame_probe change 视频 [first:]开始-结束 …
      → {changes: [[开始, 结束] 或 null], duration}
  python -m cyber_worker.automation.media.frame_probe roi 视频                        → {roi: [左, 上, 宽, 高] 或 null, duration}
grab、change 后面可以带 --roi=左,上,宽,高：只看画面里在变的那一块（录屏、小窗）。
changes 的开始 = 第一张变了的画面，结束 = 换完、稳下来的第一张：前一段剪到「开始」，后一段从「结束」起，都不带半截过渡。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from cyber_worker.automation.vision import motion_roi

EVENT = "@cw "
SIZE = (192, 120)     # 比较用的尺寸
EVERY = 0.06          # 量变化时每隔多久取一张
WIDTH = 640           # 给模型看的画面宽
PEAK_MIN = 1.0        # 最大的变化（平均灰度差）不到这么多：这段时间画面没换
STRONG = 0.5          # 到最大变化的几成算「一下大变化」
EDGE = 0.25           # 这一下从哪开始、到哪结束：低于最大变化的几成就算停了
GAP = 2               # 过渡中间允许停几张（手指划的中途、掉帧重复的画面）


def emit(**ev) -> None:
    sys.stdout.write(EVENT + json.dumps(ev, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def transition(ts: list[float], diffs: list[float], first: bool) -> tuple[float, float] | None:
    """diffs[i] = ts[i] 这张和前一张差多少。返回换画面那一下的 (开始, 结束)；没有换是 None。"""
    if not diffs or max(diffs) < PEAK_MIN:
        return None
    peak = max(diffs)
    at = next(i for i, d in enumerate(diffs) if d >= peak * STRONG) if first else diffs.index(peak)
    level = diffs[at] * EDGE

    def reach(step: int) -> int:
        edge, i, quiet = at, at + step, 0
        while 0 <= i < len(diffs) and quiet <= GAP:
            if diffs[i] >= level:
                edge, quiet = i, 0
            else:
                quiet += 1
            i += step
        return edge

    return ts[reach(-1)], ts[min(reach(1) + 1, len(ts) - 1)]


def _decode(container, start: float):
    """从 start 秒前的关键帧开始解码：(时间, 帧)。"""
    s = container.streams.video[0]
    container.seek(int(max(0.0, start) / s.time_base), stream=s)
    for f in container.decode(s):
        if f.pts is not None:
            yield float(f.pts * s.time_base), f


def change(video: Path, lo: float, hi: float, first: bool, roi: motion_roi.Box | None = None) -> tuple[float, float] | None:
    import av
    import cv2
    ts, diffs, prev, last = [], [], None, -1.0
    with av.open(str(video)) as c:
        c.streams.video[0].thread_type = "AUTO"
        for t, f in _decode(c, lo):
            if t > hi:
                break
            if t < lo or t - last < EVERY:
                continue
            last = t
            img = f.to_ndarray(format="gray")
            if roi:
                left, top, right, bottom = motion_roi.pixels(roi, img.shape[1], img.shape[0])
                img = img[top:bottom, left:right]
            g = cv2.resize(img, SIZE, interpolation=cv2.INTER_AREA).astype(np.int16)
            if prev is not None:
                ts.append(t)
                diffs.append(float(np.abs(g - prev).mean()))
            prev = g
    return transition(ts, diffs, first)


def grab(video: Path, out: Path, times: list[float], roi: motion_roi.Box | None = None, width: int = WIDTH) -> list[str]:
    import av
    files = []
    with av.open(str(video)) as c:
        c.streams.video[0].thread_type = "AUTO"
        for i, want in enumerate(times):
            picked = None
            for t, f in _decode(c, want):
                picked = f
                if t >= want - 0.02:
                    break
            if picked is None:
                continue
            img = motion_roi.crop(picked.to_image(), roi)
            img.thumbnail((width, width))
            path = out / f"{i:03d}.jpg"
            img.save(path, quality=88)
            files.append(str(path))
    return files


def main(argv: list[str]) -> int:
    from .video_brief import duration_of, roi_of
    try:
        roi = next((motion_roi.parse(a.removeprefix("--roi=")) for a in argv if a.startswith("--roi=")), None)
        width = next((int(a.removeprefix("--width=")) for a in argv if a.startswith("--width=")), WIDTH)
        argv = [a for a in argv if not a.startswith(("--roi=", "--width="))]
        mode, video = argv[0], Path(argv[1])
        if mode == "grab":
            done: dict = {"files": grab(video, Path(argv[2]), [float(x) for x in argv[3].split(",") if x], roi, width)}
        elif mode == "roi":
            done = {"roi": roi_of(video, duration_of(video))}
        else:
            changes: list[tuple[float, float] | None] = []
            for spec in argv[2:]:
                first, span = spec.startswith("first:"), spec.removeprefix("first:")
                lo, hi = span.split("-")
                changes.append(change(video, float(lo), float(hi), first, roi))
            done = {"changes": changes}
        emit(done={**done, "duration": duration_of(video)})
    except Exception as e:  # noqa: BLE001 —— 子进程：出错告诉父进程一句话
        emit(error=f"{type(e).__name__}: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
