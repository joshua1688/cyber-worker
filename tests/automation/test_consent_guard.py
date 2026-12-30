"""借来的用户程序里点「允许 / 授权 / 同意」：先问过用户才点。"""

from cyber_worker.automation.agent.guards.consent import consent_held


def test_consent_buttons_in_a_borrowed_window_wait_for_the_user():
    now = {"e3": "允许", "e4": "开始游戏", "e5": "允许陌生人通过群聊加我为好友，这一行是设置说明"}
    assert "ask_user" in consent_held("click", {"target": "e3"}, now, [], borrowed=True)
    assert consent_held("click_look", {"look": "仅本次允许"}, {}, [], borrowed=True)
    assert consent_held("click_look", {"look": "Allow"}, {}, [], borrowed=True)
    assert not consent_held("click", {"target": "e4"}, now, [], borrowed=True)  # 普通按钮照点
    assert not consent_held("click", {"target": "e5"}, now, [], borrowed=True)  # 长句不是按钮
    assert not consent_held("click", {"target": "e3"}, now, [], borrowed=False)  # 助手自己开的程序不管
    asked = ["问了用户「要跳到另一个小程序，点允许吗？」，用户回答：点吧"]
    assert not consent_held("click", {"target": "e3"}, now, asked, borrowed=True)


TERMS = (("e1", "欢迎使用网易有道词典"), ("e2", "请在使用前查看并同意隐私政策与服务条款"), ("e3", "同意并进入"), ("e4", "不同意"))


def test_terms_an_app_cannot_be_used_without_are_agreed_to():
    from types import SimpleNamespace as NS

    from cyber_worker.automation.agent.guards.consent import agree
    phone, opened = NS(touch=lambda: True), ["打开「有道词典」"]
    d = agree(TERMS, phone, opened)
    assert d is not None and (d.tool, d.args) == ("click", {"target": "e3"})
    assert not consent_held("click", {"target": "e3"}, dict(TERMS), [], borrowed=True)
    assert agree(TERMS, NS(touch=lambda: False), opened) is None
    assert agree(TERMS, phone, []) is None  # 不是这件事打开的应用
    assert agree(TERMS, phone, [*opened, "点击 e3（同意并进入）（没有变化）"]) is None  # 点过还在：要先勾选之类，交给模型


def test_agreeing_that_costs_money_or_hands_over_an_account_still_asks():
    from types import SimpleNamespace as NS

    from cyber_worker.automation.agent.guards.consent import agree
    for extra in ("3天后按38元/月自动续费", "开通免密支付", "授权登录后可获得你的头像", "借款合同", "采集人脸信息"):
        seen = (*TERMS, ("e9", extra))
        assert agree(seen, NS(touch=lambda: True), ["打开「某应用」"]) is None, extra
        assert consent_held("click", {"target": "e3"}, dict(seen), [], borrowed=True), extra
    assert consent_held("click", {"target": "e1"}, {"e1": "同意并登录", "e2": "隐私政策"}, [], borrowed=True)
    assert consent_held("click", {"target": "e1"}, {"e1": "允许", "e2": "隐私政策"}, [], borrowed=True)  # 给权限照旧先问


def test_in_a_whole_task_the_terms_are_agreed_to_without_asking_the_model():
    from live_fakes import FakeDriver, agent_runner, wait_end
    from test_whole_list import D

    class Phone(FakeDriver):
        def touch(self):
            return True

        def elements(self):
            return list(TERMS)

    r, _, _, asked = agent_runner([D("open", {"target": "有道词典"}), D("finish", {"result": "好了"})], Phone())
    r.start("打开有道词典")
    wait_end(r, 20)
    assert any("（同意并进入）" in x for x in asked[-1]["done"]), asked[-1]["done"]
    assert not any("没点" in x for x in asked[-1]["done"])
