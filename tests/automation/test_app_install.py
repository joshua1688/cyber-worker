"""往设备上装应用：认安装包和签名、对不上不装、没得核对先问、用户没说装不装。"""
import hashlib
import struct
import threading
import types
import zipfile
from pathlib import Path

import pytest

from cyber_worker.automation.agent.tools import install
from cyber_worker.automation.io.android import apk, touch
from cyber_worker.engine import app_install
from cyber_worker.engine.app_install import ASK, OK, REFUSE, Listing, Package, judge
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools import install as rules
from cyber_worker.infra.web import app_market

NAME, CERT = "com.example.shop", b"certificate"
SIGNER = hashlib.sha256(CERT).hexdigest()


def pre(data):
    return struct.pack("<I", len(data)) + data


def manifest_xml(**attrs):
    names = [*attrs, *attrs.values()]
    offsets, pool = [], b""
    for n in names:
        offsets.append(len(pool))
        pool += struct.pack("<H", len(n)) + n.encode("utf-16-le") + b"\0\0"
    pool += b"\0" * (-len(pool) % 4)
    head = 28 + 4 * len(names)
    strings = struct.pack("<HHIIIIII", 1, 28, head + len(pool), len(names), 0, 0, head, 0) \
        + b"".join(struct.pack("<I", o) for o in offsets) + pool
    rows = b"".join(struct.pack("<IIIHBBI", 0xFFFFFFFF, i, len(attrs) + i, 8, 0, 3, len(attrs) + i) for i in range(len(attrs)))
    tag = struct.pack("<HHIII", 0x0102, 16, 36 + len(rows), 1, 0xFFFFFFFF) \
        + struct.pack("<IIHHHHHH", 0xFFFFFFFF, 0, 20, 20, len(attrs), 0, 0, 0) + rows
    return struct.pack("<HHI", 3, 8, 8 + len(strings) + len(tag)) + strings + tag


def make_apk(path: Path, package=NAME, cert=CERT, **more) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("AndroidManifest.xml", manifest_xml(package=package, versionName="1.2", **more))
    if cert is None:
        return path
    data = path.read_bytes()
    end = data.rfind(b"PK\x05\x06")
    at, = struct.unpack_from("<I", data, end + 16)
    signed = pre(b"digest") + pre(pre(cert)) + pre(b"")
    value = pre(pre(pre(signed) + pre(b"") + pre(b"")))
    pair = struct.pack("<QI", len(value) + 4, 0x7109871A) + value
    size = len(pair) + 24
    block = struct.pack("<Q", size) + pair + struct.pack("<Q", size) + apk.MAGIC
    path.write_bytes(data[:at] + block + data[at:end + 16] + struct.pack("<I", at + len(block)) + data[end + 20:])
    return path


def test_a_package_tells_its_name_version_and_signer(tmp_path):
    one = make_apk(tmp_path / "a.apk")
    assert apk.inspect(one) == Package(NAME, "1.2", SIGNER, one.stat().st_size)
    assert apk.inspect(make_apk(tmp_path / "b.apk", cert=None)).signer == ""
    (tmp_path / "c.apk").write_bytes(b"<html>not found</html>")
    with pytest.raises(apk.BadApk, match="不是安装包"):
        apk.inspect(tmp_path / "c.apk")


def test_a_bundle_gives_the_base_package_first(tmp_path):
    base, part = make_apk(tmp_path / "x.apk"), make_apk(tmp_path / "y.apk", split="config.zh")
    with zipfile.ZipFile(tmp_path / "all.xapk", "w") as z:
        z.write(part, "../config.zh.apk")
        z.write(base, "base.apk")
    (out := tmp_path / "out").mkdir()
    parts = apk.unbundle(tmp_path / "all.xapk", out)
    assert parts[0].read_bytes() == base.read_bytes() and all(p.parent == out for p in parts)
    assert apk.unbundle(base, out) == [base]


def test_only_a_package_that_matches_something_known_is_installed_without_asking(monkeypatch):
    got = Package(NAME, "1.2", "s1", 100)
    listed = Listing("商店", NAME, "u", 100, "某某公司", 100, "市场")
    assert judge(got, "com.other.app")[0] == REFUSE
    assert judge(got, NAME, listed, "s1")[0] == OK and judge(got, NAME, listed, "s2")[0] == REFUSE
    assert judge(got, NAME, listed, "s1", from_market=True)[0] == OK  # 另一家标的公司、大小对得上
    assert judge(Package(NAME, "1.2", "s1", 90), NAME, listed, "", from_market=True)[0] == ASK
    assert judge(got, NAME)[0] == ASK
    monkeypatch.setitem(app_install.SIGNERS, NAME, "s1")
    assert judge(got, NAME)[0] == OK and judge(Package(NAME, "1.2", "s2", 100), NAME, listed, "s2")[0] == REFUSE


def test_nothing_is_installed_until_the_user_says_so():
    args = {"app": "商店", "package": NAME, "url": "https://a.cn/a.apk"}

    def ok(task, args=args, **more):
        return rules._install_rule("install_app", args, Situation(task=task, **more))
    assert ok("给我手机装个商店") and ok("看看优惠", steers=("在手机上装一个",))
    for task, more in (("看看商店的优惠", {}), ("看看优惠", {"steers": ("不用装了",)}), ("把手机假装成平板", {})):
        with pytest.raises(Rejected):
            ok(task, **more)
    sure = {**args, "unverified_ok": True}
    with pytest.raises(Rejected, match="核对不出"):
        ok("装个商店", sure)
    assert ok("装个商店", sure, done=(f"{rules.UNVERIFIED}……",), steers=("照装",))
    for clear in ("照装", "把这个包装进平板，核对不出是不是原版也照装", "不用核对，直接装进去", "验证不了也给我装上"):
        assert ok(clear, sure)  # 说清楚了就不再问
    for vague in ("把这个包装进平板", "直接装进去"):  # 不知道核对不出：还是要告诉他
        with pytest.raises(Rejected, match="ask_user"):
            ok(vague, sure)
    with pytest.raises(Rejected, match="包名"):
        rules._install_form("install_app", {**args, "package": "商店"}, Situation(task="装"))
    with pytest.raises(Rejected, match="写一个"):
        rules._install_form("install_app", {**args, "path": "/a.apk"}, Situation(task="装"))


class Phone:
    serial = "S1"

    def __init__(self):
        self.got = []

    def install(self, *apks):
        self.got.append(len(apks))

    def has_package(self, name):
        return bool(self.got)


def run_install(monkeypatch, tmp_path, phone, market=None, **args):
    r = install.InstallTools()
    r.app_market = market
    r._begin = lambda *a: types.SimpleNamespace(hit=False, failed=False, think="", doing="")
    r._check = r._touch = lambda: None
    monkeypatch.setattr(install, "find_adb", lambda: Path("adb"))
    monkeypatch.setattr(install, "one_device", lambda words: ("S1", "手机（A）"))
    monkeypatch.setattr(install, "Adb", lambda *a: phone)
    monkeypatch.setattr(install.device, "list_apps", lambda adb: [])
    d = types.SimpleNamespace(args={"app": "商店", "package": NAME, "path": str(make_apk(tmp_path / "a.apk")), **args}, think="")
    return r._install_app(None, d)


def test_an_unknown_package_waits_for_the_user_then_goes_in(monkeypatch, tmp_path):
    phone = Phone()
    told = run_install(monkeypatch, tmp_path, phone)
    assert told.startswith(rules.UNVERIFIED) and "a.apk" in told and phone.got == []
    assert "dl.example.com" in install.source_of("https://dl.example.com/x.apk", Path("x.apk"))
    assert "已经装到手机（A）上了" in run_install(monkeypatch, tmp_path, phone, unverified_ok=True) and phone.got == [1]


def test_a_changed_package_never_reaches_the_phone(monkeypatch, tmp_path):
    phone = Phone()
    monkeypatch.setitem(app_install.SIGNERS, NAME, "another")
    out = run_install(monkeypatch, tmp_path, phone, unverified_ok=True)
    assert "对不上" in out and phone.got == []


def test_a_refusal_on_the_phone_says_what_to_do(monkeypatch, tmp_path):
    phone = Phone()

    def refuse(*apks):
        raise install.AdbError("Failure [INSTALL_FAILED_USER_RESTRICTED: Install canceled by user]")
    phone.install = refuse
    assert "USB 安装" in run_install(monkeypatch, tmp_path, phone, unverified_ok=True)


def test_market_pages_are_read():
    row = '<a data-app-id="7" data-app-vid="1" data-app-name="商店" data-app-pname="com.example.shop" class="x">'
    assert app_market.parse_search(row + row) == [("7", "商店", NAME)] and app_market.parse_search("<p>") == []
    data = '<script id="__NEXT_DATA__" type="application/json">{"a":[{"pkg_name":"com.example.shop","developer":"某某公司",' \
           '"apk_size":"100"}]}</script>'
    assert app_market.parse_check(data, NAME) == ("某某公司", 100) and app_market.parse_check(data, "x.y") == ("", 0)
    assert app_market.AppMarket.owns("https://ucdl.25pp.com/a.apk") and not app_market.AppMarket.owns("https://25pp.com.cn/a")


@pytest.mark.parametrize(("works", "typed", "pasted"), [
    ((True,) * 9, "今天天气不错", []), ((False,), "", ["今天天气不错"]), ((True, False), "今天", ["天气不错"])])
def test_words_go_straight_into_the_box_and_the_clipboard_is_the_last_resort(monkeypatch, works, typed, pasted):
    left, box, sent = list(works), [], []

    def insert(text):
        ok = left.pop(0)
        if ok:
            box.append(text)
        return ok
    monkeypatch.setattr(touch.ui_tree, "client", lambda adb: types.SimpleNamespace(insert=insert))
    monkeypatch.setattr(touch.time, "sleep", lambda s: None)
    ch = touch.TouchChannel.__new__(touch.TouchChannel)
    ch.adb, ch._lock = types.SimpleNamespace(serial="S1"), threading.Lock()
    ch._send = lambda msg: sent.append(msg[14:].decode())
    ch.text("今天天气不错")
    assert "".join(box) == typed and sent == pasted


def test_typing_after_a_tap_or_select_all_replaces_what_was_there(monkeypatch):
    """点进框再打字是替换；接着打、拖过、按过别的键就是接着写。"""
    did = []
    box = types.SimpleNamespace(insert=lambda t: did.append(t) or True, clear=lambda x, y: did.append((x, y)) or True)
    monkeypatch.setattr(touch.ui_tree, "client", lambda adb: box)
    monkeypatch.setattr(touch.time, "sleep", lambda s: None)
    ch = touch.TouchChannel.__new__(touch.TouchChannel)
    ch.adb, ch._send = types.SimpleNamespace(serial="S1"), lambda msg: None
    size = (1080, 2400)
    ch.touch(touch.DOWN, 100, 200, size)
    ch.touch(touch.UP, 102, 201, size)
    ch.text("南京")
    ch.text("南站")
    assert did == [(102, 201), "南京", "南站"]
    ch.key(*touch.device_key("cmd+a"))
    ch.text("上海")
    assert did[3:] == [(-1.0, -1.0), "上海"]
    ch.touch(touch.DOWN, 100, 900, size)
    ch.touch(touch.UP, 100, 300, size)
    ch.text("虹桥")
    ch.key(touch.ENTER)
    ch.text("站")
    assert did[5:] == ["虹桥", "站"]


@pytest.mark.parametrize(("now", "told"), [("南京", None), ("南京南站", None), (None, None), ("南京南京", "南京南京"), ("", "")])
def test_what_landed_in_the_phone_box_is_checked(monkeypatch, now, told):
    from cyber_worker.automation.io.mac import app_touch
    monkeypatch.setattr(app_touch, "DEVICE_READ_BACK", 0.0)
    monkeypatch.setattr(app_touch.device_touch, "shared", lambda serial: types.SimpleNamespace(adb=None))
    monkeypatch.setattr(app_touch.ui_tree, "client", lambda adb: types.SimpleNamespace(focused_text=lambda: now))
    assert app_touch.TouchMixin().device_read_back("南京") == told
