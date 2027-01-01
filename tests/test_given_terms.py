"""请它算、比的时候，用户给的条件漏了没有。"""
from cyber_worker.engine.chat import say
from cyber_worker.engine.voice.given_terms import unused

JOBS = "一份工作月薪 1 万 5、双休、通勤 1 小时；另一份 1 万 8、大小周、走路 10 分钟。按每小时算哪个划算？"


def test_a_condition_left_out_of_the_sum_is_named():
    assert unused(JOBS, "15000÷160小时=93.75元/时，18000÷200小时=90元/时，第一份划算") == ["通勤 1 小时", "走路 10 分钟"]
    assert unused(JOBS, "算上来回通勤，第一份一天 10 小时；走路那份 8.3 小时，第二份划算") == []


def test_numbers_used_inside_a_sum_or_said_as_a_rate_are_fine():
    solar = "太阳能花 28000 元，每个月省 230 元，电费每年涨 3%，几年能回本"
    sums = [{"calc": "230*12", "is": 2760}, {"calc": "28000/2760", "is": 10}]
    assert unused(solar, "第一年省 2760，涨 3%，约 9 年", sums) == []
    parking = "首小时 6 元，之后每半小时 2 元，一天封顶 40 元，停 4 小时多少钱"
    assert unused(parking, "首小时 6 元，剩 3 小时 6 段 × 2 = 12，共 18 元，没到 40 封顶，4 小时") == []
    assert unused("明天 3 个人去吃饭", "好") == []


def test_one_conversion_per_line_stays_one_per_line():
    text = "350°F ≈ 177°C，烤 25 分钟不变。\n2 杯面粉 ≈ 240g\n3/4 杯糖 ≈ 150g"
    assert say(text) == text


def test_changing_its_mind_halfway_is_not_left_in_a_list_of_ideas():
    from cyber_worker.engine.voice.deliverable import flaws
    ideas = "1. 香薰礼盒（120 元）：新家用得上，拆开就能摆，不占地方。\n" \
            "2. 咖啡套装（80 元）：搬家累了来一杯，体积小，不占台面。\n" \
            "3. 刻字杯（30 元）：搭配前两件刚好 230 元……等等，超预算了。\n换成前两样，200 元整，正好。"
    assert "边写边改" in flaws("送同事什么好，预算 200", ideas)
    assert "边写边改" not in flaws("在吗", "等等，你说啥？")


def test_a_quick_answer_that_skipped_a_condition_goes_to_the_side_that_calculates():
    import json

    from cyber_worker.engine.chat import Hunch, quick_chat

    class LLM:
        model, calls = "x", 0

        def chat(self, messages, **kw):
            self.calls += 1
            return json.dumps({"route": "chat", "act": "直接答", "answer": "93.75 对 90，第一份划算"}, ensure_ascii=False)
    llm = LLM()
    got = quick_chat(llm, JOBS)
    assert isinstance(got, Hunch) and "通勤 1 小时" in got.intent and not got.screen
    assert llm.calls == 1  # 不再凭感觉重写
