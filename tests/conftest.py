import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(autouse=True)
def _daytime(monkeypatch):
    """夜间免打扰默认开着：没给钟的都当是中午，半夜跑测试结果也一样。"""
    from cyber_worker.engine.quiet_hours import QuietHours
    monkeypatch.setattr(QuietHours.__init__, "__defaults__", (lambda: datetime(2027, 1, 1, 12),))


@pytest.fixture(autouse=True)
def _no_real_devices(monkeypatch):
    """测试起的工作室不看电脑上真插着的手机、平板：不然会多推一条消息，还会动到真设备。"""
    server = sys.modules.get("cyber_worker.studio.server")
    if server is not None:
        watch = server.DeviceWatch
        monkeypatch.setattr(server, "DeviceWatch", lambda *a, **kw: watch(*a, **{**kw, "find_adb": lambda: None}))
