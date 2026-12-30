"""广播输出（录像 + 推流）：平台无关。设计见 docs/live-stream.md。

PyAV 只在子进程里加载（worker.py、export.py 的 __main__）：studio 进程里有 OpenCV，两者自带的 FFmpeg 设备库在 macOS 上类名冲突。
所以这里不预先导入任何会加载 PyAV 的模块，用到时按子模块导入：
  episode.EpisodeCapture（父进程侧，不加载 PyAV）、retention.prune、encoder / recorder / export / watermark（子进程侧）。
"""
