"""启动时打开浏览器：服务能连上了才打开，连不上就不打开。"""
import socket

from cyber_worker import cli


def test_opens_the_browser_once_the_port_answers(monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        cli._open_when_up("http://localhost:x", port, wait=2)
    assert opened == ["http://localhost:x"]


def test_never_opens_when_nothing_listens(monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cli._open_when_up("http://localhost:x", port, wait=0.5)
    assert opened == []
