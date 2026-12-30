"""macOS 输入法判断：读系统偏好里记的当前输入法（在程序里直接问系统只拿得到启动时那个）。"""

import sys
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS")

# 实机抓的 `defaults read com.apple.HIToolbox AppleSelectedInputSources`
DOUBAO = """(
        {
        "Bundle ID" = "com.bytedance.inputmethod.doubaoime";
        "Input Mode" = "com.bytedance.inputmethod.doubaoime.pinyin";
        InputSourceKind = "Input Mode";
    }
)"""
ABC = """(
        {
        InputSourceKind = "Keyboard Layout";
        "KeyboardLayout ID" = 252;
        "KeyboardLayout Name" = ABC;
    }
)"""


def test_input_method_counts_keyboard_layout_does_not():
    from cyber_worker.automation.io.macos import ime_from_defaults

    assert ime_from_defaults(DOUBAO) is True
    assert ime_from_defaults(ABC) is False
    assert ime_from_defaults('( { InputSourceKind = "Keyboard Input Method"; } )') is True
    assert ime_from_defaults('( { InputSourceKind = "Non Keyboard Input Method"; } )') is False  # 表情与符号
    assert ime_from_defaults("") is False


def test_watch_answers_from_cache_and_refreshes_in_the_background():
    """按键回调里不等：第一次读完再答，之后拿缓存，过期了后台去读新的。"""
    from cyber_worker.automation.io.macos import _ImeWatch

    now = {"ime": True}
    reads = []
    gate = threading.Event()

    def read():
        reads.append(1)
        if len(reads) > 1:
            gate.wait(2)  # 后台那次读得慢
        return now["ime"]

    w = _ImeWatch(read)
    assert w.active() is True and len(reads) == 1  # 第一次：等它读完
    now["ime"] = False  # 你切到了 ABC
    w._at -= 1  # 缓存过期
    assert w.active() is True  # 不等：先答缓存的，后台去读
    gate.set()
    for _ in range(100):
        if w._value is False:
            break
        time.sleep(0.01)
    assert w.active() is False and len(reads) == 2


def test_read_failure_counts_as_no_ime():
    from cyber_worker.automation.io.macos import _ImeWatch

    def broken():
        raise OSError("defaults 不在")

    assert _ImeWatch(broken).active() is False
