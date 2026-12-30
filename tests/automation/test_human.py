"""像人一样操作的节奏和落点（automation/act/human.py）。"""
import random
import statistics

from cyber_worker.automation.act import human


def test_aim_stays_inside_and_clusters_near_the_middle():
    rng = random.Random(0)
    rect = (100, 200, 120, 40)
    pts = [human.aim(rect, rng) for _ in range(2000)]
    for x, y in pts:
        assert 100 + 120 * 0.1 - 1e-9 <= x <= 220 - 120 * 0.1 + 1e-9
        assert 200 + 40 * 0.1 - 1e-9 <= y <= 240 - 40 * 0.1 + 1e-9
    xs = [x for x, _ in pts]
    assert abs(statistics.median(xs) - 160) < 2  # 中心最多
    assert len({(round(x), round(y)) for x, y in pts}) > 300  # 不是每次同一个点


def test_tiny_target_is_hit_in_the_middle():
    assert human.aim((10, 10, 4, 4), random.Random(0)) == (12, 12)


def test_timings_are_skewed_not_uniform():
    rng = random.Random(1)
    dwell = [human.press_dwell(rng) for _ in range(3000)]
    assert 0.08 < statistics.median(dwell) < 0.11
    assert statistics.mean(dwell) > statistics.median(dwell)  # 右偏：偶尔拖得长
    assert min(dwell) >= 0.05 and max(dwell) <= 0.25
    assert len({round(x, 4) for x in dwell}) > 1000


def test_pause_after_words_and_punctuation():
    rng = random.Random(2)
    after_letter = statistics.median(human.key_flight(rng, "a") for _ in range(3000))
    after_space = statistics.median(human.key_flight(rng, " ") for _ in range(3000))
    assert after_space > after_letter * 1.5


def test_chinese_comes_out_in_small_groups():
    rng = random.Random(3)
    plan = human.typing_plan("周日回家吃饭吗？ok", rng)
    assert "".join(p for p, _ in plan) == "周日回家吃饭吗？ok"
    groups = [p for p, _ in plan if human._cjk(p[0])]
    assert all(1 <= len(g) <= 4 for g in groups) and len(groups) < 7
    assert plan[0][1] == 0.0 and all(w > 0 for _, w in plan[1:])


def test_hand_profile_is_stable_per_name_and_follows_persona():
    a, b = human.HandProfile.of("小张"), human.HandProfile.of("小张")
    assert a == b
    assert human.HandProfile.of("小张", talk=9, lively=9).speed > a.speed > human.HandProfile.of("小张", talk=1, lively=1).speed


def test_only_chat_apps_type_at_human_pace():
    from cyber_worker.adapters.skill_store import SkillStore
    from cyber_worker.studio.wiring.planner import chatty
    skills = SkillStore()
    assert chatty(skills, "微信") and chatty(skills, "QQ") and chatty(skills, "Telegram")
    assert not chatty(skills, "Safari") and not chatty(skills, "计算器") and not chatty(skills, "五子棋")


class _Typer:
    hand = human.DEFAULT

    def __init__(self, app):
        self.app, self.typed = app, []

    def app_name(self):
        return self.app

    def type_char(self, ch):
        self.typed.append(ch)


def _typing_time(app: str) -> float:
    from cyber_worker.automation.live import LiveRunner, Step
    r = LiveRunner(None)
    waits = []
    r._sleep = waits.append
    r.chatty = lambda program: program == "微信"
    driver = _Typer(app)
    r._type_text(Step("输入", ""), driver, "周日回家吃饭吗", "周日回家吃饭吗")
    assert "".join(driver.typed) == "周日回家吃饭吗"
    return sum(waits)


def test_agent_types_like_a_person_only_in_chat_apps():
    chat = [_typing_time("微信") for _ in range(20)]  # 节奏是随机的：一次可能偏快，看平均
    assert sum(chat) / len(chat) > 1.0  # 七个中文字：拼音、选字，一两秒
    assert _typing_time("计算器") < 0.5  # 别的地方照旧快


def test_aim_only_picks_points_that_hit_the_control():
    rng = random.Random(4)
    # 控件左半边被别的东西盖着：命中测试只认右半边
    pts = [human.aim((0, 0, 100, 40), rng, hits=lambda x, y: x > 50) for _ in range(500)]
    assert all(x > 50 or (x, y) == (50, 20) for x, y in pts)
    assert len({round(x) for x, _ in pts}) > 10
    # 哪儿都点不中：退回中心
    assert human.aim((0, 0, 100, 40), rng, hits=lambda x, y: False) == (50, 20)


def test_how_text_goes_in_depends_on_what_it_is_for():
    """对外发布整段放，聊天和评论再长也像人一样打；没说的看长短和程序。"""
    from cyber_worker.automation.agent.state import Step
    from cyber_worker.automation.live import LiveRunner

    class Device:
        def __init__(self, device):
            self.device, self.sent = device, []

        def app_name(self):
            return "微信"

        def pastes_only(self):
            return self.device

        def takes_whole(self):
            return True

        def type_char(self, ch):
            self.sent.append(("打", ch))

        def insert_text(self, text, check):
            self.sent.append(("整段", text))

    def ways(text, purpose, device=True, chat=True):
        r = LiveRunner.__new__(LiveRunner)
        r.chatty, r.hand_of = (lambda program: chat), None
        r._check, r._sleep, r._typed = (lambda: None), (lambda s: None), (lambda step, ch, driver=None: None)
        d = Device(device)
        r._type_text(Step("输入", ""), d, text, text, purpose)
        assert "".join(x for _, x in d.sent) == text
        return {w for w, _ in d.sent}
    long = "周末去爬山的照片发一下\n" * 5
    assert ways("试一下", "publish") == {"整段"} and ways(long, "publish") == {"整段"}
    assert ways("试一下", "talk") == {"打"} and ways(long, "talk", device=False, chat=False) == {"打"}
    assert ways("在吗", "") == {"打"} and ways("在吗", "", chat=False) == {"整段"}  # 设备上的搜索框：一次粘好
    assert ways(long, "") == {"整段"} and ways("咖啡机", "", device=False, chat=False) == {"打"}
