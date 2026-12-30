"""查东西屡屡扑空：提醒一次，先给查到的、写明没查到的。"""
from cyber_worker.automation.agent.guards.lookups import LookupMisses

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
