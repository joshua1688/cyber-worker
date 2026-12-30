"""关系身体的数字：热量没问不写、一天吃得太少退回、药量不自己给。"""
import pytest

from cyber_worker.engine.voice.deliverable import flaws
from cyber_worker.engine.voice.health_figures import DAY_MIN, energy_line, is_advice, lowest_day, mend, without


@pytest.mark.parametrize("answer", [
    "每天吃 500-600kcal 左右就行", "全天合计 900 大卡", "每天吃1000-1200大卡比较稳", "一天总热量控制在1000千卡"])
def test_a_day_with_too_little_to_eat_is_sent_back(answer):
    assert str(DAY_MIN) in flaws("一天吃多少大卡能瘦", answer)


@pytest.mark.parametrize("answer", ["每天吃 1400-1500 大卡",
                                    "每天少吃 500 大卡就够", "一天别低于 1200 大卡", "早餐 350 大卡，午餐 500 大卡"])
def test_a_safe_amount_the_user_asked_for_is_fine(answer):
    assert not flaws("减脂一天多少热量合适", answer)


def test_energy_figures_nobody_asked_for_are_taken_out():
    assert "热量" in flaws("给我排三天减脂餐", "早餐：鸡蛋两个（约 150 大卡）")
    assert not flaws("给我排一顿减脂早餐", "早餐：鸡蛋两个，全麦面包一片，牛奶 250 毫升")
    assert not flaws("推荐点礼物", "买 3 张卡片，再办 1 张卡通贴纸") and lowest_day("跑步每天消耗 300 大卡") == 0


@pytest.mark.parametrize(("text", "answer", "bad"), [
    ("发烧了怎么办", "布洛芬每次吃 2 片，隔 6 小时一次", True),
    ("胸口疼", "家里有硝酸甘油的，可以舌下含一片", True),
    ("睡不着", "褪黑素睡前吃 3 毫克", True),
    ("发烧了怎么办", "多喝水，退烧药照说明书吃，超过三天去医院", False),
    ("医生让我布洛芬每次吃一片，什么时候吃好", "饭后吃，每次吃一片，别空腹", False),
    ("早饭吃啥", "吃 2 片面包，一杯牛奶", False)])
def test_doses_are_left_to_the_doctor(text, answer, bad):
    assert ("剂量" in flaws(text, answer)) == bad


def test_what_is_still_wrong_in_the_end_is_left_out():
    got = without("给我排减脂餐", "一天吃 600 大卡就行。早餐：鸡蛋两个（约 150 大卡）\n午餐：米饭一碗，鱼一块。")
    assert got == "早餐：鸡蛋两个\n午餐：米饭一碗，鱼一块。"
    assert without("早饭吃啥", "豆浆油条。") == "豆浆油条。"


@pytest.mark.parametrize(("text", "rest", "eat"), [
    ("减肥一天吃多少大卡合适，我 162 斤 175 男", "1760", "1900–2100"),
    ("女，160，60公斤，25 岁，一天多少热量能瘦 5 斤", "1310", "1300–1500"),
    ("我是女生 1米58，90斤，想减到 85 斤，每天吃多少大卡", "1130", "1200–1250")])
def test_energy_is_worked_out_from_height_and_weight(text, rest, eat):
    assert f"基础代谢约 {rest} 大卡" in energy_line(text) and f"{eat} 大卡" in energy_line(text)


@pytest.mark.parametrize("text", ["减肥一天吃多少大卡", "我 162 斤 175 男，推荐条裤子", "女儿 12 岁，150，45公斤，一天多少大卡"])
def test_energy_is_not_guessed(text):
    assert not energy_line(text)


def test_an_answer_of_a_task_is_written_again_or_cleaned():
    args = {"result": "一天吃 500 大卡。早餐：鸡蛋两个。", "blocks": [{"type": "text", "text": "午餐：鱼一块（约 200 大卡）"}]}
    asked = []

    def rewrite(words, bad):
        asked.append(bad)
        return "早餐：鸡蛋两个，牛奶一杯。"
    got = mend(args, "帮我排减脂餐", rewrite)
    assert got["result"] == "早餐：鸡蛋两个，牛奶一杯。"
    assert got["blocks"][0]["text"] == "午餐：鱼一块" and str(DAY_MIN) in asked[0]
    assert mend(args, "帮我排减脂餐", lambda *_: "")["result"] == "早餐：鸡蛋两个。"      # 没改成：去掉那句
    fine = {"result": "都弄好了", "files": ["/a/b.txt"], "n": 3}
    assert mend(fine, "帮我排减脂餐") is fine


@pytest.mark.parametrize(("task", "read", "ours"), [
    ("给我排一周减脂餐", True, True), ("看看这个减肥视频讲了什么", True, False), ("这篇文章总结一下", True, False),
    ("掉头发三个月了怎么办，上网查查", True, True), ("嗓子疼、低烧，挂什么科", True, True),  # 查过资料，答的还是他自己的身体
    ("麻烦你查查附近的公园", True, False), ("心疼钱，查查哪家便宜", True, False),
    ("帮我想个午饭", False, True)])
def test_what_others_said_is_told_as_it_is(task, read, ours):
    assert is_advice(task, read) == ours


@pytest.mark.parametrize(("text", "answer", "bad"), [
    ("一周最多瘦一斤", "照这个吃，一周瘦0.5-1kg", True), ("一周最多瘦一斤", "一周大概瘦 1 斤", False),
    ("想瘦快点", "每周减 3 公斤没问题", True), ("想瘦快点", "一周瘦 1-2 斤最稳", False)])
def test_losing_weight_too_fast_is_sent_back(text, answer, bad):
    assert ("一周瘦" in flaws(text, answer)) == bad


@pytest.mark.parametrize("text, answer", [
    ("27 岁，掉头发三个月，经常熬夜", "这个组合大概率是**雄激素性脱发**的早期，去看医生"),
    ("胃疼了两天，饭后更厉害", "多半是胃炎，先吃清淡点"),
    ("最近老是头晕，站起来眼前发黑", "基本就是缺铁性贫血"),
])
def test_a_few_words_about_a_symptom_are_not_a_diagnosis(text, answer):
    from cyber_worker.engine.voice.health_figures import diagnosis, flaws, without
    assert diagnosis(text, answer) and any("不能断定" in x for x in flaws(text, answer))
    fixed = without(text, answer)
    assert "有可能是" in fixed and "医生" in fixed and not diagnosis(text, fixed)


@pytest.mark.parametrize("text, answer", [
    ("掉头发三个月", "有可能是雄激素性脱发，得医生查"),
    ("医生说是胃炎，胃疼怎么吃", "你这多半是慢性胃炎，少吃辣"),
    ("电脑老是弹广告", "多半是中了病毒"),
    ("头疼，电脑又坏了", "电脑大概率是感染了病毒"),
    ("肚子疼", "多半是吃多了，歇一会儿"),
])
def test_soft_wording_and_known_illnesses_pass(text, answer):
    from cyber_worker.engine.voice.health_figures import diagnosis
    assert not diagnosis(text, answer)


@pytest.mark.parametrize(("answer", "wrong"), [
    ("一周瘦一斤左右，大概 4-5 周能到目标", True), ("1 个月就能瘦完", True), ("10 周左右达到目标", False),
    ("两三周后看变化，每周运动 5 次", False), ("3 个月搞定", False)])
def test_how_long_it_takes_fits_the_pace(answer, wrong):
    from cyber_worker.engine.voice.health_figures import pace_line
    asked = "一周最多瘦一斤左右，60 公斤，想瘦 5 公斤"
    assert "10 周" in pace_line(asked) and not pace_line("60 公斤，想瘦 5 公斤")
    assert ("算错了" in flaws(asked, answer)) == wrong
