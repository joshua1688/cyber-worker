"""看得见的手：驱动要点、滚、拖之前（before_op），直播窗里的光标先游过去；已经在那儿的不再游。"""
from types import SimpleNamespace as NS


def _setup():
    from cyber_worker.automation.live import LiveRunner, Run, Step
    waits: list = []
    r = LiveRunner(None, sleep=waits.append)
    r._motion = lambda: True
    run = Run("r1", "读一下")
    run.screen = (0.0, 0.0, 1920.0, 1080.0)
    run.steps.append(Step("读全部内容", ""))
    return r, run, waits


def test_the_cursor_glides_to_where_a_tool_scrolls_before_it_scrolls():
    r, run, waits = _setup()
    r._go_to(run, (500.0, 400.0, 8.0, 8.0))
    step = run.steps[-1]
    assert step.glide and waits and waits[0] > 0  # 游过去、等到位
    assert step.at == ((500.0 + 4) / 1920, (400.0 + 4) / 1080)


def test_already_there_it_does_not_glide_again():
    r, run, waits = _setup()
    r._mark(run.steps[-1], run.screen, (100.0, 200.0, 60.0, 30.0))  # 模型这一步刚标过这个按钮
    run.steps[-1].glide = None
    r._go_to(run, (126.0, 211.0, 8.0, 8.0))  # 驱动真去点：落在按钮里
    assert run.steps[-1].glide is None and waits == []


def test_after_a_drag_it_only_notes_where_the_cursor_ended():
    r, run, waits = _setup()
    r._go_to(run, (100.0, 100.0, 8.0, 8.0))
    waits.clear()
    run.steps[-1].glide = None
    r._go_to(run, (900.0, 700.0, 8.0, 8.0), False)  # 拖完松手：光标本来就跟着到了
    assert waits == [] and run.steps[-1].glide is None
    assert r._w.glider.pos == (904.0, 704.0)
    r._go_to(run, (902.0, 702.0, 8.0, 8.0))  # 接着在松手的地方点：不再游
    assert waits == []


def test_nothing_is_drawn_before_the_live_window_is_up():
    r, run, waits = _setup()
    run.screen = None
    r._go_to(run, (500.0, 400.0, 8.0, 8.0))
    assert waits == [] and run.steps[-1].glide is None


def test_wired_drivers_send_their_clicks_through_the_cursor():
    r, run, waits = _setup()
    driver = NS(on_op=None, before_op=None)
    r._wire(run, driver)
    driver.before_op((300.0, 300.0, 8.0, 8.0), True)
    assert run.steps[-1].glide and waits


def test_a_game_clicking_its_own_page_moves_the_cursor_there_and_clicks_on_arrival():
    """游戏进程在后台点网页拿键盘焦点：报了位置，直播窗的光标游过去，点击记在到的那一刻。"""
    r, run, _waits = _setup()
    r._game_focus(run, run.steps[-1], [640.0, 500.0])
    assert run.steps[-1].glide and run.ops and run.ops[-1]["kind"] == "click"
    r._game_focus(run, run.steps[-1], ["坏", None])  # 报得不对：不管


def test_cards_read_from_a_screenshot_are_clicked_where_the_window_is_on_screen():
    """截图认出来的牌是窗口里的位置：点的时候加上窗口在屏幕上的位置。"""
    from cyber_worker.automation.cards.seen import VisionTable
    clicks: list = []
    table = object.__new__(VisionTable)
    table.driver, table.origin = NS(click_at=lambda x, y: clicks.append((x, y))), (1920.0, 100.0)
    table.press((30.0, 40.0))
    assert clicks == [(1950.0, 140.0)]
