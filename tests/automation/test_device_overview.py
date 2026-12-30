"""接着的设备是什么样：自己装的和自带的分开、锁屏电量网络、名单在后台读。"""
import types

from cyber_worker.automation.io.android import device, overview
from cyber_worker.automation.io.android.keyguard import ScreenState
from cyber_worker.engine import device_apps
from cyber_worker.engine.planner.conversation import update
from cyber_worker.engine.planner.prompt import describe
from cyber_worker.engine.planner.situation import Situation
from cyber_worker.studio.wiring.installed import DeviceCache

LISTED = """[server] List of apps:
 * 设置                             com.android.settings
 * com.android.angle              com.android.angle
 * 抖音                             com.ss.android.ugc.aweme
 - 赛博打工人                          com.cyberworker.phone
 - 铁路12306                        com.MobileTicket
"""
STATUS = """  status: 5
  level: 80
Active default network: 100
  NetworkAgentInfo{network{100}  handle{1}  ni{WIFI CONNECTED extra: } created=x
  mCurrentFocus=Window{1 u0 com.MobileTicket/.Main}
"""


def test_own_apps_come_apart_from_the_built_in_ones():
    own, builtin = overview.split(device.parse_apps(LISTED))
    assert own == ("抖音", "铁路12306") and builtin == ("设置",)  # 出厂预装的抖音算自己的；后台组件、本项目的应用不列


def test_the_state_line_says_only_what_was_read():
    names = {"com.MobileTicket": "铁路12306"}
    assert overview.describe(STATUS, ScreenState(), names) == "没锁屏，电量 80%，插着电，连着 Wi-Fi，正开着「铁路12306」"
    locked = overview.describe(STATUS, ScreenState(locked=True, secure=True), names)
    assert "锁着屏" in locked and "自己解开" in locked and "正开着" not in locked
    assert overview.network("Active default network: none") == "没有网"
    assert overview.describe("", None, {}) == "读不到现在的状态"


def test_an_unreadable_list_is_said_and_not_shown_as_empty(monkeypatch):
    def fail(adb):
        raise device.DeviceActionError("没读到设备上的应用名单")
    monkeypatch.setattr(device, "list_apps", fail)
    monkeypatch.setattr(overview.keyguard, "state", lambda adb: None)
    text = overview.read(types.SimpleNamespace(shell=lambda *a, **k: STATUS), "手机（A）").text()
    assert "没读到设备上的应用名单" in text and "0 个" not in text


def test_any_one_of_the_apps_is_enough_and_unknown_is_not_missing():
    assert device_apps.missing("groupbuy", {"com.sankuai.meituan"}) == ()
    assert device_apps.missing("groupbuy", {"com.tencent.mm"}) == ("抖音", "美团")
    assert device_apps.missing("groupbuy", None) == () and device_apps.missing("album", set()) == ()


def test_the_list_is_read_in_the_background_and_again_when_devices_change():
    now, label, reads = [0.0], ["手机（A）"], []

    def read():
        reads.append(label[0])
        return frozenset({label[0]})
    cache = DeviceCache(lambda: label[0], read, None, clock=lambda: now[0] + 1)
    assert cache() is None
    cache.wait()
    assert cache() == {"手机（A）"} and len(reads) == 1
    now[0] = 100.0  # 过了一阵：先交旧的，后台重新读
    assert cache() == {"手机（A）"}
    cache.wait()
    assert len(reads) == 2
    label[0] = ""
    assert cache() is None and len(reads) == 2


def test_the_assistant_sees_what_is_installed_and_hears_when_it_changes():
    s = Situation(task="看看", devices=("手机（A）：微信",))
    assert "手机（A）：微信" in describe(s)
    more = Situation(task="看看", devices=("手机（A）：微信、豆包",))
    assert "豆包" in update(s, more) and "手机（A）" not in update(s, s)
