import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(autouse=True)
def _no_real_devices(monkeypatch):
    """测试起的工作室不看电脑上真插着的手机、平板：不然会多推一条消息，还会动到真设备。"""
    server = sys.modules.get("cyber_worker.studio.server")
    if server is not None:
        watch = server.DeviceWatch
        monkeypatch.setattr(server, "DeviceWatch", lambda *a, **kw: watch(*a, **{**kw, "find_adb": lambda: None}))
