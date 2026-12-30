"""动手之前页面就知道窗口在画面的哪一块：新手引导靠它把正在用的窗口取出来放。"""
import threading
from types import SimpleNamespace as NS

from cyber_worker.automation.agent.tools.screen import ScreenTools
from cyber_worker.automation.agent.tools.show import ShowTools


class Tools(ScreenTools, ShowTools):
    def __init__(self, driver):
        self.run = NS(window=None)
        self.version, self._lock, self._glider = 0, threading.RLock(), None
        self.worker = NS(run=self.run, driver=driver, aimed=None)

    @property
    def _w(self):
        return self.worker

    def _motion(self):
        return False


def test_the_window_is_known_before_the_first_click():
    tools, step = Tools(NS(frame=lambda: (100, 200, 400, 300))), NS()
    tools._mark(step, (0, 0, 1000, 1000), (150, 250, 20, 20))
    assert tools.run.window == (0.1, 0.2, 0.4, 0.3) and step.at == (0.16, 0.26)


def test_a_driver_that_has_no_window_is_left_alone():
    tools, step = Tools(NS()), NS()
    tools._mark(step, (0, 0, 1000, 1000), (150, 250, 20, 20))
    assert tools.run.window is None and step.at == (0.16, 0.26)
