import sys

import pytest

from cyber_worker.adapters import games


@pytest.mark.skipif(sys.platform != "darwin", reason="只在 macOS 上装")
def test_a_changed_page_is_swapped_in_and_an_up_to_date_game_is_left_alone(tmp_path, monkeypatch):
    signed = []
    monkeypatch.setattr(games, "_sign", signed.append)
    app = tmp_path / "贪吃蛇.app"
    (app / "Contents/MacOS").mkdir(parents=True)
    (app / "Contents/Resources").mkdir()
    (app / "Contents/MacOS/game").write_bytes(b"x")
    (app / "Contents/Resources/index.html").write_text("旧的")
    assert games.install(tmp_path) == ["贪吃蛇"]
    assert (app / "Contents/Resources/index.html").read_bytes() == (games.HERE / "snake/index.html").read_bytes()
    assert signed == [app]
    assert games.install(tmp_path) == []


def test_nothing_is_installed_off_macos(tmp_path, monkeypatch):
    monkeypatch.setattr(games.sys, "platform", "win32")
    assert games.install(tmp_path) == []
