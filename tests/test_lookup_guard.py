"""查东西屡屡扑空：提醒一次，先给查到的、写明没查到的。"""
from cyber_worker.automation.agent.guards.lookups import LookupMisses, gave_up_early

EMPTY = "搜索「口红 价格」 失败：搜到的都和要搜的不相干"
FOUND = "搜索「口红 价格」：8 条结果（只有摘要）\n网页上写着：查询 失败：请重试"


def test_three_misses_are_told_once():
    guard, done = LookupMisses(), []
    for line in (EMPTY, FOUND, "看网页 https://a.example.com 失败：这个网页要登录才能看"):
        done.append(line)
        assert not guard.note(done, [])
    assert not guard.note(done, [])                       # 没有新的，不重复数
    done.append("搜索「口红」：一条结果都没有。换个说法再搜")
    assert "没查到" in guard.note(done, [])
    done.append(EMPTY)
    assert not guard.note(done, [])


def test_a_login_page_counts_once_while_it_stays():
    guard = LookupMisses()
    for _ in range(5):
        assert not guard.note([], ["京东APP扫码登录", "打开"])
    assert not guard.note([], ["你好，请登录", "搜索"])     # 首页上的登录入口不是登录页
    assert not guard.note([], ["扫码登录"])
    assert guard.note([EMPTY], [])


def _walls(guard, done, n):
    """在屏幕上一家家换着试，家家都挡着。"""
    said = []
    for i in range(n):
        done.append(f"打开 https://site{i}.example.com/list")
        said.append(guard.note(done, ["验证码", "请按顺序点选下面的图标", "刷新"]))
        assert not guard.note(done, ["验证码", "请按顺序点选下面的图标", "刷新"])  # 还是那一页：不重复数
    return said


def test_walls_on_screen_count_and_going_on_is_stopped():
    guard, done = LookupMisses(), []
    said = _walls(guard, done, 3)
    assert not any(said[:2]) and "没查到" in said[2]
    assert not guard.hold("open", {}) and not guard.hold("web_search", {})  # 提醒过：还能再试几处
    said = _walls(guard, done, 3)
    assert not any(said[:2]) and "finish" in said[2]
    for tool, args in (("open", {}), ("web_fetch", {}), ("type", {"text": "www.example.com/a"}),
                       ("steps", {"list": [{"tool": "open", "args": {}}]})):
        assert guard.hold(tool, args)
    for tool, args in (("finish", {}), ("ask_user", {}), ("click", {}), ("type", {"text": "机票"})):
        assert not guard.hold(tool, args)
    done.append("用户刚补充：再去官网看看")
    guard.note(done, [])
    assert not guard.hold("open", {})  # 用户让接着找：照他说的


def test_a_page_that_only_mentions_these_words_is_not_a_wall():
    guard = LookupMisses()
    body = "段：这里是一大段正文，讲的是验证码从哪来、为什么要有它，写得很长"
    article = ["网站的安全验证是怎么做的", *(f"第 {i} {body}" for i in range(12))]
    for i in range(6):
        assert not guard.note([f"打开 https://a.example.com/{i}"] * (i + 1), article)
    assert not guard.hold("open", {})


def test_giving_up_after_one_search_sends_it_back_once_more():
    short = "成分讲清了。\n- **差评**：没找到具体内容\n- 替代：没查到更便宜的"
    said, _ = gave_up_early(short, ["搜索「甲」：3 条结果", "看网页 https://a.com"])
    assert "差评" in said and "替代" in said and "再搜一轮" in said
    assert gave_up_early(short, ["搜索「甲」：3 条结果", "搜索「乙」：1 条结果"]) is None, "已经换过说法"
    assert gave_up_early("只有价格没查到。", ["搜索「甲」：3 条结果"]) is None
    assert gave_up_early(short, []) is None
