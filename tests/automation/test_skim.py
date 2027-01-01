"""划了几屏没划到头，不能下「最早」「没有」这种要看完才说得出口的结论。"""
from types import SimpleNamespace as NS

from cyber_worker.automation.agent.guards.finish import add_read_gap, over_claims, place_note, read_long_enough
from cyber_worker.automation.agent.guards.skim import MIDWAY, UNKNOWN, left_unfinished, skimmed, started_midway, unseen_above

TRAIN = ["借用 手机 的窗口", "点击 e4（周日 12.27）（画面没有变化）",
         "滚动 up（手指往下划）（新出现：17:24）", "滚动 up（手指往下划）"]


def test_a_claim_over_a_list_seen_only_in_part_is_sent_back():
    assert "看了 3 屏" in over_claims("下午最早一班是 17:24，12 点到 17 点之间没有车", TRAIN)
    assert "只算读到的部分" in add_read_gap("一共 5 趟", TRAIN)
    assert not over_claims("G810 17:46 开，¥136 起", TRAIN)                       # 只说看到的
    assert not over_claims("只看了 17:12 到 17:46，这里面最便宜的是 G810", TRAIN)   # 说清了看了哪一段


def test_scrolling_to_the_end_reading_it_all_or_moving_on_is_not_skimming():
    assert not skimmed([*TRAIN, "滚动 up（到头了：再往这边滚也不会有新内容）"])
    assert not skimmed([*TRAIN, "滚动 down（滚到了：已经到底，下面没有了）"])
    assert not skimmed([*TRAIN, "滚动读全部（到头了）：看过的内容都在"])
    assert not skimmed([*TRAIN, "点击 e9（G810）"])
    assert not skimmed(["滚动 down 失败：没有这个编号"]) and not skimmed([])


def test_a_read_that_began_in_the_middle_has_not_seen_what_is_above():
    read = "截长图读全部（到头了，一共读到 97 段）：看过的内容都在"
    done = [*TRAIN, "内容没读全（只划着看了 3 屏）……", read]
    assert "上面还有没看" in over_claims("G826 最早出发", done)
    assert not over_claims("只看了 16:19 以后的，这里面最早的是 G826", done)
    assert not unseen_above([*TRAIN, "滚动 up（到头了：再往这边滚也不会有新内容）", read])   # 先滚到了顶再读
    assert not unseen_above(["打开 12306", read]) and not unseen_above(TRAIN)


def test_a_list_left_half_seen_is_still_half_seen_after_looking_at_one_of_its_items():
    listed = ["点击 e1（热映）", "滚动 down（手指往上划）", "滚动 down（手指往上划）（程序替你接着划了 6 屏。路上的字）"]
    detail = ["scroll_to_item：滚到了「八仙」", "点击 e2（八仙）", "按 back"]
    assert "看了 9 屏" in over_claims("评分最高的三部是……", [*listed, *detail])
    assert not over_claims("八仙讲的是八个凡人", [*listed, *detail])
    assert not left_unfinished([*listed, "滚动 down（到头了：再往这边滚也不会有新内容）", *detail])
    assert not left_unfinished([*listed, *detail, "滚动读全部（到头了）：看过的内容都在"])
    assert not left_unfinished([*TRAIN, "点击 e9（G810）"])          # 划两三下找入口


def test_an_app_reopened_halfway_down_its_list_has_not_been_seen_whole_at_the_bottom():
    middle, top = "滚动位置：停在中间，上面和下面都还有内容", "滚动位置：在最上面，下面还有内容"
    opened = ["打开「淘票票」（整个画面换了）", "按 back"]
    assert started_midway(opened, middle) and not started_midway(opened, top)
    # 不报位置的列表：要比出最快的才先回顶，随便看看的不动
    assert started_midway(opened, "", "下午最快的三趟") and not started_midway(opened, "", "看看有什么车")
    assert not started_midway(opened, top, "下午最快的三趟")
    assert started_midway([], "", "下午最快的三趟")  # 上一件事留着的窗口：没有「打开」那一步
    assert not started_midway(["点击 [e3]「搜索」"], "", "下午最快的三趟")
    assert not started_midway([*opened, "滚动 down（手指往上划）", "点击 e1", "按 back"], middle)  # 自己划到这的
    top_first = [*opened, f"滚动 up到尽头（{MIDWAY}）（到头了）"]
    assert not skimmed(top_first) and "看了 2 屏" in skimmed([*top_first, "滚动 down（手指往上划）"])


def test_going_back_to_the_top_or_jumping_to_the_bottom_does_not_show_what_is_between():
    down = ["打开「淘票票」", "滚动 down（手指往上划）（程序替你接着划了 5 屏）"]
    assert "看了 7 屏" in over_claims("有评分的只有两部", [*down, "滚动 up到尽头（到头了）"])
    assert skimmed([*down, "滚动 down到尽头（到头了）"])
    assert not skimmed([*down, "滚动 up到尽头（到头了）", "滚动 down（到头了：再往这边滚也不会有新内容）"])


def test_a_claim_made_without_scrolling_while_the_screen_says_there_is_more_is_sent_back():
    """程序替它跳回最上面以后，一屏没往下看就说「最高的是…」：数划了几屏数不出来，看画面报的位置。"""
    more, top = "滚动位置：在最上面，下面还有内容", ["打开「哔哩哔哩」", "滚动 up到尽头（到头了）（整个画面换了）"]
    claim = "播放量最高的是钟文泽，205.6 万"
    assert "下面还有" in over_claims(claim, top, more) and "没读全" in add_read_gap(claim, top, more)
    assert not over_claims(claim, top, "滚动位置：已经到底，上面还有内容")
    assert not over_claims("这个视频是钟文泽发的", top, more)
    assert not over_claims(claim, [*top, "滚动 down（到头了）", "滚动 up到尽头（到头了）"], more)
    assert not over_claims(claim, ["打开「哔哩哔哩」", "滚动读全部（到头了，一共 80 条）", "滚动 up到尽头（到头了）"], more)


def test_a_detail_page_with_more_below_says_nothing_about_the_list_read_before():
    more = "滚动位置：在最上面，下面还有内容"
    done = ["打开「淘票票」", "滚动 up（到头了）", "滚动 down（到头了）", "点击 [e9]「八仙」（整个画面换了）"]
    assert not over_claims("评分最高的三部是……", done, more)


def test_an_answer_from_the_first_screen_of_a_list_that_reports_no_position_is_sent_back():
    """手机 12306 真出过：打开时停在列表中间，一下没划就说「最快的三趟」。"""
    claim, opened = "下午最快的三趟都在这里", ["借用 手机（Pixel 6） 的窗口"]
    assert "这一屏" in over_claims(claim, opened, UNKNOWN)
    assert not over_claims(claim, opened)  # 电脑窗口：不归这里管
    assert not over_claims("G1 13:05 开", opened, UNKNOWN)
    phone, computer = NS(place_note=str, touch=lambda: True), NS(place_note=str, touch=lambda: False)
    assert place_note(phone) == UNKNOWN and not place_note(computer) and not place_note(None)


def test_a_read_that_used_its_whole_time_is_noted_not_sent_back():
    """读满一分半的列表，退回去接着读多花了 5 分钟，答案没变：交差时程序写明没读到底就行。"""
    timed = "滚动读（读了 90 秒还没到头，先读到这里；一共读到 600 段）：…够回答就直接往下做，照实说只看了这些"
    assert read_long_enough([timed]) and "没读到底" in add_read_gap("播放最高的是甲", [timed])
    assert not read_long_enough(["滚动 down", "滚动 down"]) and not read_long_enough([])
    assert not read_long_enough(["滚动 up（手指往下划）", timed])  # 从中间往下读的：上面还有没看的


def test_a_list_the_program_found_settled_is_not_called_unread():
    """12306 真出过：程序读完、说够了，交差时又说「只看了打开时的这一屏」，白退回一次。"""
    done = ["借用 手机（Pixel 6） 的窗口", "打开「铁路12306」（整个画面换了）",
            "滚动读（读到这里就够了；一共读到 161 段）：直接照它回答，不用再往下读"]
    for note in (UNKNOWN, "滚动位置：下面还有"):
        assert not over_claims("最快的三趟都是 39 分钟", done, note)
    assert over_claims("最快的三趟都是 39 分钟", done[:2], UNKNOWN)


def test_going_back_for_details_after_a_whole_read_is_not_an_unread_list():
    """淘票票真出过：整列读到底了，回去划着找其中两部点进去看，交差时说「列表没划到头」。"""
    whole = ["打开「淘票票」", "滚动读全部（到头了，点开了 0 处折叠，一共读到 292 段）：…"]
    back = ["点击 e1（甲）", "按 back", "滚动 up", "滚动 up（程序替你接着划了 6 屏）", "点击 e2（乙）"]
    assert not left_unfinished([*whole, *back])
    assert left_unfinished([*whole, "打开「大众点评」", *back[2:]])  # 换了应用，是另一个列表
    assert left_unfinished([whole[0], *back[2:]])


def test_a_task_done_by_searching_in_the_background_says_nothing_about_the_screen():
    """只在后台搜、读网页：屏幕上停着什么都不关这件事。"""
    searched = ["搜索「保温杯 价格」：8 条结果（只有摘要）", "看网页 https://a.example.com：正文"]
    assert not over_claims("最便宜的是第一款", searched, UNKNOWN)
    assert over_claims("最便宜的是第一款", ["借用 手机（Pixel 6） 的窗口", *searched[:1]], UNKNOWN)

