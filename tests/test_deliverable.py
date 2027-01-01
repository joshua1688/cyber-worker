"""写好的东西交出去之前：字数上限、没填的空、原样又要一遍。"""
import json

import pytest

from cyber_worker.engine.chat import quick_chat, whole_ending
from cyber_worker.engine.voice.deliverable import asked_again, days_missing, flaws, most_chars


class Llm:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return json.dumps({"asks": "别的", "route": "chat", "tone": "平时", "act": "直接答",
                           "answer": self.answers.pop(0)}, ensure_ascii=False)


@pytest.mark.parametrize(("text", "most"), [
    ("写个 60 字以内的开场白", 60), ("简介别超过80个字", 80), ("最多 200 字", 200),
    ("写一篇 800 字的作文", 0), ("改几个字", 0)])
def test_the_most_characters_the_user_allows(text, most):
    assert most_chars(text) == most


@pytest.mark.parametrize("answer", ["老师好，孩子XX今天发烧", "房东您好，我是（你的名字），晚两天交",
                                    "【日期】到店自提", "我找某某"])
def test_a_blank_left_for_the_user_to_fill_is_sent_back(answer):
    assert "空" in flaws("帮我写条消息", answer)


@pytest.mark.parametrize(("text", "answer"), [
    ("帮我写条消息", "尺码我要 XXL 的，周三到就行（不急）"),
    ("给我一个请假模板", "老师好，我是XX"),
    ("把XX改成张三", "XX 已经换掉了")])
def test_ordinary_words_are_not_taken_for_a_blank(text, answer):
    assert not flaws(text, answer)


def test_asking_for_the_same_thing_again_is_a_new_request():
    plan = "给我排一份一周的健身计划，每天 30 分钟，不用器械"
    week = "周一：深蹲。周二：平板支撑。周三：开合跳。周四：弓步蹲。周五：俯卧撑。周六：波比跳。周日：拉伸。"
    assert asked_again(plan + "。", plan)
    longer = "给我排一份一周的健身计划（写清会不会伤膝盖、要不要热身），每天 30 分钟，不用器械"
    assert asked_again(plan, longer)  # 多一段括号里的说明，还是同一件事
    assert not asked_again(plan.replace("30", "45"), plan) and not asked_again("在干嘛", "在干嘛")
    llm = Llm(week)
    got = quick_chat(llm, plan, ((plan, week),), deai=False)
    assert "平板支撑" in got and len(llm.asked) == 1                      # 没有被当成重复自己退回去
    assert "之前的对话" not in llm.asked[0][-1].content


def test_an_answer_over_the_limit_is_written_once_more():
    llm = Llm("今天真是一个特别特别值得大家一起庆祝的好日子呀", "大家晚上好，开吃")
    assert "开吃" in quick_chat(llm, "写个 10 字以内的开场白", deai=False)
    assert "10 字以内" in llm.asked[1][-1].content and "写够" not in llm.asked[0][-1].content


def test_a_sentence_cut_in_half_is_not_left_at_the_end():
    assert whole_ending("你爸现在情况稳吗？\n\n你今晚要是睡不着，") == "你爸现在情况稳吗？"
    assert whole_ending("先吃饭，再说。") == "先吃饭，再说。" and whole_ending("等一下，") == "等一下，"


@pytest.mark.parametrize(("text", "answer", "short"), [
    ("给我做一份 7 天减脂计划", "早餐：鸡蛋\n周一三五：快走", True),
    ("排个三天的健身安排", "第1天\n深蹲\n第2天\n跳绳\n第3天\n拉伸", False),
    ("给我一周食谱", "\n".join(f"**周{d}**：粥" for d in "一二三四五六日"), False),
    ("排个一周的健身安排", "周一三五：慢跑\n周二、周四：跳绳\n周六到周日：休息", False),
    ("给我一周食谱", "周一三五：粥\n周二四六：面\n周日：饺子", True),
    ("三天前的计划改一下", "改好了", False), ("一周最多瘦一斤，三餐怎么安排", "早餐：鸡蛋", False)])
def test_a_plan_for_some_days_is_written_day_by_day(text, answer, short):
    assert bool(days_missing(text, answer)) == short


@pytest.mark.parametrize(("text", "size", "bad"), [
    ("写一段三百字左右的开场白", 541, True), ("写一段三百字左右的开场白", 320, False), ("大概 200 字介绍我自己", 90, True),
    ("五十字左右就行", 52, False), ("他写了三百字", 900, False)])
def test_about_so_many_characters_means_close_to_it(text, size, bad):
    assert ("字左右" in flaws(text, "好" * size)) == bad


def test_a_name_from_another_matter_is_sent_back():
    from cyber_worker.engine.voice.deliverable import other_names
    before = ["看看工作群昨天的消息，我在群里叫小林", "- 老周说：表格今天交", "我叫小赛"]
    ask = "替我写一封搞笑的检讨书，说我把老板的绿植浇死了，他特别心疼"
    assert other_names(ask, "此致敬礼，检讨人：小林", before) == ["小林"]
    assert other_names(ask, "老周看了都摇头", before) == ["老周"]
    report = "帮我写一份今天的工作日报，今天做了：改了首页的两个问题，换了新的图标，开了例会"  # 「改了」不是接着改前面那份
    assert other_names(report, "小林 工作日报", before) == ["小林"]
    assert other_names("刚才列的那几件事，帮我写成一段回复，说我这边都收到了", "小林：都收到了", before) == []
    assert other_names(ask + "，署名小林", "检讨人：小林", before) == []
    assert other_names(ask, "小赛代笔，小时候也浇死过", before, mine="你叫「小赛」") == []


def test_words_from_another_matter_are_not_slipped_into_what_the_user_said():
    """用户的词中间塞进了别的事里的字：退回。自己换个说法、用户这次就提到了的、没有前文的不算。"""
    from cyber_worker.engine.voice.deliverable import grafted
    before = ["明天下午三点评审会，准备五分钟", "上次那份「需求评审会」纪要发我", "校外实践课改到周四"]
    report = "帮我写一份今天的工作日报，能直接交的那种，今天修了三个问题，开了需求会"
    assert grafted(report, "2. 参加需求评审会", before) == [("需求会", "需求评审会")]
    assert "照用户的说法" in flaws(report, "2. 参加需求评审会", before=before)
    leave = "给班主任写个请假条，孩子发烧了，今天的手工课去不了，作业明天补上"
    assert grafted(leave, "今天的手工实践课请假", before) == [("手工课", "手工实践课")]
    assert not grafted(report, "2. 参加需求会", before)
    assert not grafted(report + "，晚上还有评审会", "参加需求评审会", before)


@pytest.mark.parametrize("line", ["参加需求评审会", "参加需求评审会议", "参加了需求讨论会", "开了需求沟通会议"])
def test_words_put_inside_the_users_own_are_taken_out_without_any_history(line):
    from cyber_worker.engine.voice.deliverable import as_told
    report = "帮我写一份今天的工作日报，能直接交的那种。今天做了：改了登录页的三个问题，开了需求会，写了下周的测试计划"
    got = as_told(report, f"一、今日工作\n1. 修改登录页三个问题。\n2. {line}。\n3. 编写下周测试计划。")
    assert "需求会。" in got and "修改登录页三个问题。" in got and "编写下周测试计划。" in got


@pytest.mark.parametrize("text, answer", [
    ("帮我写一份日报：开了需求会", "1. 参加了需求会。"),
    ("帮我写一份日报：开了需求会", "需求会上过了三个问题。"),
    ("掉头发什么情况要去看医生", "去看皮肤科医生。"),
    ("写一篇讲看医生的说明", "挂号以后按科室排队，由分诊台安排看皮肤科医生。"),
])
def test_ordinary_wording_is_left_alone(text, answer):
    from cyber_worker.engine.voice.deliverable import as_told
    assert as_told(text, answer) == answer


def test_a_study_or_an_institution_never_read_is_not_cited():
    """没查过的研究、机构、年份不能写成依据；用户自己说的、前面读到过的，还有平常的话不算。"""
    from cyber_worker.engine.voice.deliverable import unread_sources
    for made_up in ("研究表明每天走路有用", "2019 年某期刊有相关综述", "这个是营养学会推荐的量", "WHO 标准是 25 克"):
        assert unread_sources(made_up, ("晚饭后散步好吗",)), made_up
        assert "没查过" in flaws("晚饭后散步好吗", made_up)
    assert not unread_sources("研究表明每天走路有用", ("我看到研究表明每天走路有用，真的吗",))
    for plain in ("我研究了一下你的日程", "2026 年你打算去哪", "他在大学教书，推荐你问他", "USB 接口的标准线就行"):
        assert not unread_sources(plain, ("随便聊聊",)), plain


def test_results_the_user_never_mentioned_are_not_added_to_his_list():
    """用户说做了什么就写什么：后面替他添的「明确方向」「已完成」退回，改不掉就去掉。他自己说过的、计划里的提醒不算。"""
    from cyber_worker.engine.voice.deliverable import as_told, padded
    told = "帮我写周报：搬了办公室，面试了两个人，买了打印机"
    wrote = "本周工作\n1. 搬了办公室，已顺利完成。\n2. 面试了两个人，明确后续人选。\n3. 买了打印机"
    assert padded(told, wrote) == "已顺利完成" and "用户没说过" in flaws(told, wrote)
    assert as_told(told, wrote) == "本周工作\n1. 搬了办公室。\n2. 面试了两个人。\n3. 买了打印机"
    assert not padded("记一下：跑步五公里，已完成", "- 跑步五公里，已完成")
    assert not padded("排个打扫计划，厨房和阳台", "- 打扫厨房，先擦油烟机\n- 打扫阳台，带好手套")
    club = "写个社团小结：办了读书会，换了场地"
    assert as_told(club, "- 办了读书会，达成预期\n- 换了场地，超时半小时") == "- 办了读书会\n- 换了场地，超时半小时"


def test_a_foreign_piece_is_taken_out_even_when_the_right_word_also_appears():
    from cyber_worker.engine.voice.deliverable import as_told
    before = ["周五有个家长座谈会", "下午三点评审会"]
    told = "帮我写一份这周的工作总结，能直接交的那种。这周做了：开了家长会，订了场地"
    wrote = "1. 开了家长座谈会\n2. 订了场地\n下一步：整理家长会的记录"
    assert "照用户的说法" in flaws(told, wrote, before=before)
    assert as_told(told, wrote, before) == wrote.replace("家长座谈会", "家长会")
    assert as_told("帮我写一份今天的工作日报，今天修了三个问题，开了需求会", "- 参加需求评审会", before) == "- 参加需求会"
    noted = "帮我写一份训练总结，能直接发群里的那种，今天跑了步，拉伸了十分钟"
    assert as_told(noted, "- 跑了五公里步", before) == "- 跑了五公里步"


def test_a_question_that_wants_proof_is_handed_over_to_be_looked_up():
    """要出处的不凭记忆答，转去查；就着刚给的答案问的、说「没有来源」的不算。"""
    from cyber_worker.engine.chat import Hunch
    from cyber_worker.engine.voice.deliverable import wants_proof
    for ask in ("喝醋软化血管吗，有出处的才说", "打坐治失眠吗，给我个依据", "隔夜菜能吃吗，标上来源"):
        assert wants_proof(ask), ask
        assert isinstance(quick_chat(Llm("能"), ask, deai=False), Hunch), ask
    assert not wants_proof("他说的没有依据，气死我了") and not wants_proof("我的收入来源是工资")
    llm = Llm("第二条")
    llm.chat = lambda messages, **kw: json.dumps({"asks": "追问", "route": "chat", "tone": "平时", "act": "直接答",
                                                  "answer": "第二条说的"}, ensure_ascii=False)
    assert "第二条" in quick_chat(llm, "这句有出处吗", (("隔夜菜能吃吗", "查到两条"),), deai=False)


def test_asking_which_rule_applies_needs_looking_up():
    from cyber_worker.engine.voice.deliverable import wants_proof
    assert wants_proof("看看我占不占理、依据是哪条规定") and not wants_proof("定几条规矩")


def test_a_follow_up_with_made_up_numbers_goes_back_to_the_source():
    from cyber_worker.engine.chat import Hunch
    before = (("帮我挑一套", "| 月租 | A 4200 | D 4400 |\n| 面积 | 58㎡ | 66㎡ |\n落选的：C 没电梯，E 月租 5200"),)
    made, known = "C 也行：月租 4300，62㎡", "A 便宜 200，D 大 8 平"
    for answer, back in ((made, True), (known, False)):
        llm = type("L", (), {"chat": lambda self, *_a, answer=answer, **_k: json.dumps(
            {"asks": "追问", "route": "chat", "answer": answer}, ensure_ascii=False)})()
        got = quick_chat(llm, "没有电梯也行呢", before, deai=False)
        assert isinstance(got, Hunch) is back, got


def test_a_table_keeps_its_rows():
    from cyber_worker.engine.chat import say
    table = "放宽以后：\n\n| 小区 | 月租 |\n|---|---|\n| A | 4200 |"
    assert say(table) == table


def test_a_bracketed_your_name_is_a_blank():
    from cyber_worker.engine.voice.deliverable import blank
    assert blank("申请人：[您的姓名]") and blank("部门：【部门】")
    assert not blank("【通知】本周五停水") and not blank("见 [官网](http://a.cn)")

