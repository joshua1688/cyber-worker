"""意外的错：记下类型和经过哪几处代码，不带用户的内容。"""
from cyber_worker.automation import crash
from cyber_worker.automation.agent.common import window_share
from cyber_worker.engine import privacy


def caught(go):
    try:
        go()
    except Exception as e:  # noqa: BLE001
        return crash.summary(e)
    return ""


def test_places_in_our_code_are_kept_and_data_in_the_message_is_not():
    said = caught(lambda: privacy.redact(None))
    assert said.startswith("TypeError: ") and "engine/privacy.py:" in said and "/Users" not in said
    assert caught(lambda: {}["张三的地址"]) == "KeyError"


class Window:
    def __init__(self, rect):
        self.rect = rect

    def frame(self):
        return self.rect


def test_window_is_noted_as_a_share_of_the_screen():
    screen = (100.0, 50.0, 1000.0, 500.0)
    assert window_share(Window((200.0, 100.0, 500.0, 250.0)), screen) == [0.1, 0.1, 0.5, 0.5]
    assert window_share(Window((900.0, 100.0, 500.0, 250.0)), screen) == [0.8, 0.1, 0.2, 0.5]
    assert window_share(Window((5000.0, 100.0, 500.0, 250.0)), screen) is None
    assert window_share(None, screen) is None and window_share(Window(None), screen) is None
