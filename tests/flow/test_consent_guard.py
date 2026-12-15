"""借来的用户程序里点「允许 / 授权 / 同意」：先问过用户才点。"""

from cyber_worker.flow.agent.guards.consent import consent_held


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
