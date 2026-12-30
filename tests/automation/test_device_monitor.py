"""盯手机上的聊天：从设备直接截图；锁着屏、开着别的、不是她的聊天就先不读；系统浮层不当成消息。不碰真设备。"""
import random

import numpy as np
import pytest
from fakes import FakeIO

from cyber_worker.adapters.monitors import ScreenWatch, workflow_specs
from cyber_worker.automation.io.android import device, screen
from cyber_worker.automation.io.android.peek import PEEK_EVERY, Peek
from cyber_worker.automation.io.base import CalibrationError, WindowGeometry
from cyber_worker.automation.monitor_setup import SetupError, build_on_device
from cyber_worker.automation.runner import Runner, RunStatus
from cyber_worker.automation.schema import Workflow
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect

SOUL = screen.DeviceApp("S1", "手机", "Soul", "cn.soul")
TITLE = TextBox("小林", 80, 60, 60, 16, 0.9)


class Phone:
    """假手机：每次截图换下一屏，屏上的字由 texts 给。"""

    def __init__(self, *screens):
        self.screens, self.n, self.why = list(screens), -1, ""

    def locate(self, serial, package, name):
        if self.why:
            raise CalibrationError(self.why)
        return WindowGeometry(0, 0, 400, 900, scale=1.0, device=serial)

    def screenshot(self, serial):
        self.n = min(self.n + 1, len(self.screens) - 1)
        shot = np.full((900, 400, 3), 255, np.uint8)
        shot[:, :, 0] = self.n  # 认字按这个知道是哪一屏
        return shot

    def read(self, img):
        boxes = [TITLE, *(TextBox(t, 60, 200 + 60 * i, 200, 18, 0.9)
                          for i, t in enumerate(self.screens[int(img[0, 0, 0])]))]
        if img.shape[0] >= 900:
            return boxes
        if img.shape[0] < 150:
            return [TITLE] if self.titled else []
        return [TextBox(b.text, b.x, b.y - (900 * 0.95 - img.shape[0]), b.w, b.h, b.score) for b in boxes[1:]]

    titled = True


def setup(tmp_path, phone):
    io = screen.DeviceRoutedIO(FakeIO(lambda: np.zeros((10, 10, 3), np.uint8)), phone.locate, phone.screenshot)
    runner = Runner(io, ScreenshotStorage(tmp_path / "shots"), SqliteAuditStore(connect(":memory:")), rng=random.Random(0),
                    sleep=lambda s: None, ocr=phone)
    built = build_on_device(io.locate_window, io.capture, phone.read, SOUL, "小林", "和小林的聊天")
    phone.n = -1
    path = tmp_path / "p" / "soul" / "workflows" / "lin.yaml"
    path.parent.mkdir(parents=True)
    built.workflow.model_copy(update={"name": "lin"}).dump(path)
    watch = ScreenWatch(tmp_path / "p", io, lambda app, workflow, v, dry, idle, w: runner.run(workflow, variables=v),
                        tmp_path / "s", ocr=phone, peek=Peek(lambda serial: None))
    return watch, workflow_specs("soul", "lin", Workflow.load(path))[0], Workflow.load(path), runner


def test_the_monitor_sits_under_her_name_and_never_waits_for_the_mouse(tmp_path):
    watch, m, workflow, _ = setup(tmp_path, Phone(["你好"]))
    step = workflow.steps[0]
    assert (workflow.window.device, workflow.window.package, step.find, workflow.read_only) == ("S1", "cn.soul", "小林", True)
    assert step.y == 88 and step.y + step.h == 855 and watch.idle_wait(m) == 0


def test_an_overlay_that_fades_is_not_read_as_a_message(tmp_path):
    toast = ["你好", "已粘贴到 Soul"]
    phone = Phone(toast, toast, ["你好"], ["你好"])
    _, _, workflow, runner = setup(tmp_path, phone)
    r = runner.run(workflow)
    assert r.status is RunStatus.OK and "已粘贴" not in "".join(b.text for b in r.reads[0].blocks)


def test_locked_other_app_other_chat_or_in_use_waits_without_a_failure(tmp_path):
    phone = Phone(["你好"])
    watch, m, workflow, runner = setup(tmp_path, phone)
    assert watch.blocked(m) == ""
    phone.why = "手机锁着屏，解开以后接着看"
    assert watch.blocked(m) == phone.why
    phone.why, phone.titled = "", False
    assert "不是和「小林」的聊天" in watch.blocked(m)
    assert runner.run(workflow).status is RunStatus.ABORTED
    watch.device_in_use = lambda serial: serial == "S1"
    assert "助手正在用" in watch.blocked(m)


def test_not_on_her_chat_says_how_to_get_there():
    phone = Phone(["你好"])
    with pytest.raises(SetupError, match="点开和对方的聊天"):
        build_on_device(lambda w: phone.locate("S1", "", ""), lambda g: phone.screenshot("S1"), phone.read, SOUL, "张三", "x")


@pytest.mark.parametrize("words, name", [
    ("手机上的 Soul", "Soul"), ("Soul", "Soul"), ("手机（Pixel 6）", "QQ"), ("scrcpy", "QQ")])
def test_an_app_on_the_phone_is_found_by_what_people_call_it(monkeypatch, tmp_path, words, name):
    monkeypatch.setattr(screen.device_adb, "connected_devices", lambda: [("S1", "手机", "Pixel 6")])
    monkeypatch.setattr(screen.device_adb, "find_adb", lambda: tmp_path / "adb")
    monkeypatch.setattr(device, "apps", lambda dev: {"Soul": "cn.soul", "QQ": "com.qq"})
    monkeypatch.setattr(screen, "front_package", lambda dev: "com.qq")
    assert screen.find_app(words).name == name


class Dark:
    """自己熄了屏的手机：有没有新通知、为什么熄的。"""

    def __init__(self, reason="timeout", secure=False, notice=0):
        self.reason, self.secure, self.notice, self.on = reason, secure, notice, False

    def shell(self, command, timeout=0, check=True):
        if "window policy" in command:
            return (f"      showing={str(not self.on).lower()}\n      secure={str(self.secure).lower()}\n"
                    f"      screenState=SCREEN_STATE_{'ON' if self.on else 'OFF'}\n")
        if "notification" in command:
            return (f"  NotificationRecord(0x1: pkg=cn.soul user=0)\n  mUpdateTimeMs={self.notice}\n"
                    "  NotificationRecord(0x2: pkg=com.other user=0)\n  mUpdateTimeMs=999\n") if self.notice else ""
        if "dumpsys power" in command:
            return f"  mLastSleepReason={self.reason}\n"
        if "dismiss-keyguard" in command:
            self.on = True
        return ""


def test_a_phone_that_dozed_off_is_woken_once_per_new_notification():
    now = [0.0]
    phone = Dark(notice=5)
    peek = Peek(lambda serial: phone, clock=lambda: now[0])
    assert peek.wake("S1", "cn.soul")
    phone.on = False
    assert not peek.wants("S1", "cn.soul")   # 同一条通知只看一次
    phone.notice = 6
    assert peek.wants("S1", "cn.soul")
    phone.notice, now[0] = 5, PEEK_EVERY
    assert peek.wants("S1", "cn.soul")       # 没通知也隔一阵看一次


def test_a_phone_locked_by_hand_or_with_a_password_is_left_alone():
    for phone in (Dark(reason="power_button", notice=5), Dark(secure=True, notice=5)):
        assert not Peek(lambda serial, p=phone: p).wake("S1", "cn.soul") and not phone.on
