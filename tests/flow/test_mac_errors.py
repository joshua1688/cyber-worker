"""macOS 找窗口失败时的提示：osascript 的报错随系统语言变，按错误码说人话、说怎么办。"""

import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS")


@pytest.fixture
def osascript(monkeypatch):
    from cyber_worker.flow.io import macos

    def fail(stderr):
        monkeypatch.setattr(macos.subprocess, "run",
                            lambda *a, **k: subprocess.CompletedProcess(a, 1, "", stderr))
        return macos._osascript
    return fail


def test_app_not_open_says_open_it(osascript):
    from cyber_worker.flow.io.base import CalibrationError

    run = osascript("execution error: “System Events”遇到一个错误：不能获得“process \"QQ\"”。 (-1728)")
    with pytest.raises(CalibrationError, match="找不到 QQ 的窗口，请先打开它"):
        run("...", "QQ")


def test_no_permission_points_to_settings(osascript):
    from cyber_worker.flow.io.base import CalibrationError

    run = osascript("execution error: osascript is not allowed assistive access. (-25211)")
    with pytest.raises(CalibrationError, match="辅助功能"):
        run("...", "QQ")


def test_unknown_error_keeps_the_original_and_says_what_to_do(osascript):
    from cyber_worker.flow.io.base import CalibrationError

    run = osascript("execution error: something odd (-1)")
    with pytest.raises(CalibrationError, match="something odd.*再试一次"):
        run("...", "QQ")
