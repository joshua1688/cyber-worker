"""意外的错记成几行（类型和经过哪几处代码），给出错报告用：开发者没有它没法查，里面不带用户的内容。"""
from __future__ import annotations

import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
FRAMES = 6  # 最里面几层
_CODE_ONLY = (AttributeError, TypeError, NameError, ImportError, IndexError, ZeroDivisionError)  # 消息里只会提到代码


def summary(e: BaseException) -> str:
    own = []
    for f in traceback.extract_tb(e.__traceback__):
        path = Path(f.filename)
        if path.is_relative_to(HERE):
            own.append(f"{path.relative_to(HERE).as_posix()}:{f.lineno} {f.name}")
    said = f": {e}" if type(e) in _CODE_ONLY else ""
    return "\n".join([f"{type(e).__name__}{said}", *own[-FRAMES:]])
