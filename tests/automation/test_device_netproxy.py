"""手机 / 平板接进抓包：用一个记命令的假 adb，不碰真设备。"""

from cyber_worker.automation.io.android import adb as adb_mod
from cyber_worker.automation.io.android import netproxy


class FakeAdb:
    def __init__(self, root=False, proxy=""):
        self.calls, self.root, self.proxy, self.files = [], root, proxy, set()

    def run(self, *args, check=True, timeout=0):
        self.calls.append(("run", *args))
        return ""

    def shell(self, command, check=True, timeout=0):
        self.calls.append(("shell", command))
        if command == "id":
            return "uid=0(root)" if self.root else "uid=2000(shell)"
        if command == "su -c id":
            return ""
        if command.startswith("settings get global http_proxy"):
            return self.proxy or "null"
        if command.startswith("settings put global http_proxy"):
            self.proxy = command.split()[-1]
        if command.startswith("ls "):
            return " ".join(self.files)
        if command.startswith("sh ") and self.root:
            self.files.add("83fb82df.0")
            return "CW_OK"
        return ""

    def push(self, src, dst):
        self.calls.append(("push", dst))


def _net(tmp_path, dev, asked=None, port=5555):
    pem = tmp_path / "ca.pem"
    pem.write_text("PEM")
    net = netproxy.DeviceNet(lambda: port, lambda: (pem, "83fb82df.0"), tmp_path / "devices.json",
                             ask=lambda *a: asked.append(a) if asked is not None else None,
                             find_adb=lambda: tmp_path / "adb")
    net._adb = lambda serial: dev
    return net


def test_rooted_device_gets_the_system_certificate_and_the_proxy(tmp_path):
    dev, asked = FakeAdb(root=True), []
    assert _net(tmp_path, dev, asked).on("S1") == ""
    assert dev.proxy == "127.0.0.1:5555" and ("run", "reverse", "tcp:5555", "tcp:5555") in dev.calls
    assert "83fb82df.0" in dev.files and asked == []


def test_unrooted_device_is_asked_once_to_install_the_certificate(tmp_path):
    dev, asked = FakeAdb(), []
    net = _net(tmp_path, dev, asked)
    net.on("S1")
    net.off("S1")
    net.on("S1")
    assert len(asked) == 1 and ("push", netproxy.USER_CA) in dev.calls
    assert dev.proxy == "127.0.0.1:5555"


def test_giving_back_restores_no_proxy_and_a_users_own_proxy_is_left_alone(tmp_path):
    dev = FakeAdb(root=True)
    net = _net(tmp_path, dev)
    net.on("S1")
    net.off("S1")
    assert dev.proxy == netproxy.OFF and ("run", "reverse", "--remove", "tcp:5555") in dev.calls
    theirs = FakeAdb(root=True, proxy="10.0.0.2:8080")
    assert "没改它" in _net(tmp_path, theirs).on("S2") and theirs.proxy == "10.0.0.2:8080"


def test_leftover_proxy_is_cleared_when_the_device_comes_back(tmp_path):
    dev = FakeAdb(root=True)
    net = _net(tmp_path, dev)
    net.on("S1")              # 拔线前没还回来
    net.leftovers(["S1"])     # 再插上
    assert dev.proxy == netproxy.OFF


def test_no_capture_means_the_device_is_left_alone(tmp_path):
    dev = FakeAdb(root=True)
    assert _net(tmp_path, dev, port=0).on("S1") == "" and dev.calls == []


def test_unplugged_device_is_not_an_error(tmp_path):
    class Gone(FakeAdb):
        def shell(self, command, check=True, timeout=0):
            raise adb_mod.AdbError("device not found")
    _net(tmp_path, Gone()).off("S1")


def test_device_proxy_lets_a_host_through_after_one_failed_handshake_and_tags_records(tmp_path):
    from cyber_worker.automation.netcap.certs import Authority
    from cyber_worker.automation.netcap.model import Exchange
    from cyber_worker.automation.netcap.proxy import CaptureProxy
    got = []
    p = CaptureProxy(Authority(tmp_path / "ca"), got.append, client="device", fail_limit=1)
    p._shook.add("a.test")
    p._failed["a.test"] = 1
    assert p._passed("a.test")  # 浏览器解开过，别的应用不信证书：也放行，不然那个应用一直连不上
    web = CaptureProxy(Authority(tmp_path / "ca"), got.append)
    web._shook.add("a.test")
    web._failed["a.test"] = 9
    assert not web._passed("a.test")
    p.on_exchange(Exchange(id="x", started=0, method="GET", url="http://a.test/"))
    assert got[0].client == "device"


def _reader(data: bytes, eof: bool = True):
    import asyncio
    r = asyncio.StreamReader()
    r.feed_data(data)
    if eof:
        r.feed_eof()
    return r


def test_first_bytes_tell_http_from_other_protocols():
    import asyncio

    from cyber_worker.automation.netcap import http1

    async def go():
        assert await http1.sniff_method(_reader(b"GET / HTTP/1.1\r\n"), 0.2) == (b"GET ", True)
        assert (await http1.sniff_method(_reader(b"\x10\x1a\x00\x04MQTT"), 0.2))[1] is False   # MQTT CONNECT
        assert (await http1.sniff_method(_reader(b"HELLO world"), 0.2))[1] is False
        assert await http1.sniff_method(_reader(b"", eof=False), 0.1) == (b"", False)          # 等服务器先开口
        head = await http1.read_head(_reader(b"/x HTTP/1.1\r\nHost: a\r\n\r\n"), b"GET ")
        assert head is not None and head.first == "GET /x HTTP/1.1"
    asyncio.run(go())
