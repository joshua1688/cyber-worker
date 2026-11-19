"""格子对齐多算出来的、棋盘外面的那一行（说明文字、分数栏）要去掉。"""

from types import SimpleNamespace as NS

import numpy as np

from cyber_worker.game.agent import GameAgent


def agent_on(img, box, bg):
    g = object.__new__(GameAgent)
    g.say = lambda *_: None
    g.slow = NS(latest=lambda: (img, 0))
    g.cell, g.box, g.bg = 32, box, bg
    return g


def test_a_row_outside_the_board_is_cut_off():
    img = np.full((600, 600, 3), 30, np.uint8)        # 窗口底色：深灰
    img[70:486, 12:588] = (29, 26, 47)                 # 棋盘：深紫，只差一点
    img[200:232, 100:132] = (200, 40, 40)              # 棋盘上一样东西
    g = agent_on(img, (12, 70, 588, 518), (29, 26, 47))
    g.trim_box()
    assert g.box == (12, 70, 588, 486)
    g.trim_box()                                       # 已经对了：不再动
    assert g.box == (12, 70, 588, 486)


def test_a_board_without_a_plain_background_is_left_alone():
    img = np.random.default_rng(1).integers(0, 255, (600, 600, 3), dtype=np.uint8)   # 背景是图：底色靠不住
    g = agent_on(img, (12, 70, 588, 518), (29, 26, 47))
    g.trim_box()
    assert g.box == (12, 70, 588, 518)


def test_body_color_is_the_cells_main_color_not_its_centre_pixel():
    """身体带高光、尾部收窄：中心像素为高光色；单元格主色必须是身体本色。"""
    import numpy as np

    from cyber_worker.game.agent import cell_color
    bg, green, light, yellow = (21, 16, 32), (95, 211, 111), (165, 240, 169), (255, 216, 74)
    img = np.zeros((96, 96, 3), np.uint8)
    img[:] = bg
    img[38:58, 32:64] = green          # 收细的身子：只占这一格中间的一条
    img[44:52, 44:52] = light          # 正中间的高光
    img[32:64, 64:80] = yellow         # 旁边的头
    assert tuple(int(t) for t in img[48, 48]) == light
    assert cell_color(img, 48, 48, 32, yellow, [bg]) == green


def _snake(body, goals, heading="right", walls=(), w=8, h=6):
    from cyber_worker.game import grid_sim
    return grid_sim.World(w, h, set(walls), list(body), list(goals), [], snake=True, heading=heading)


def test_timed_path_waits_for_own_body_to_move_away():
    """唯一通道被自身占据：静态 BFS 判不可达；时间扩展 BFS 须找到路径（蛇身为时变障碍）。"""
    from cyber_worker.game.agent import shortest_path, timed_path
    # 竖墙分隔棋盘，唯一通道 (4, 2) 被蛇身占据；蛇头在左侧、朝上
    walls = [(4, y) for y in range(6) if y != 2]
    body = [(2, 3), (3, 3), (3, 2), (4, 2), (5, 2), (5, 3)]
    w = _snake(body, [(7, 0)], heading="up", walls=walls)
    assert shortest_path(w, w.head, w.goals) is None
    route = timed_path(w, w.head, w.goals)
    assert route and route[0] != "down"


def test_commit_goes_for_a_goal_that_has_no_way_out():
    """目标位于小口袋、到达后无逃生路径：常规不执行；停滞且局面静止时 commit（拿到后还能活一阵）。"""
    from cyber_worker.game.agent import COMMIT_AFTER, commit_if_stalled, plan_to_goal
    walls = [(5, 0), (5, 2), (6, 3), (7, 3)]   # 口袋：经 (5, 1) 进入右上 2×3 的格子，进去后身子堵住入口
    w = _snake([(3, 1), (2, 1), (1, 1)], [(6, 1)], walls=walls)
    assert plan_to_goal(w) is None
    assert commit_if_stalled(w, "down", COMMIT_AFTER - 1, True) == "down"
    assert commit_if_stalled(w, "down", COMMIT_AFTER, True) == "right"
    assert commit_if_stalled(w, "down", COMMIT_AFTER, False) == "down"      # 目标刚变化：局面非静止，继续等待


def test_commit_never_takes_a_reward_that_traps_at_once():
    """拿到回报的下一步必然终止（墙角死胡同）：commit 也不走这条路线。"""
    from cyber_worker.game.agent import commit_route
    walls = [(5, 0), (5, 2), (7, 2), (6, 2), (7, 0), (6, 0)]   # 到达 (7, 1) 后三面是墙和边界，身后是自己
    w = _snake([(3, 1), (2, 1), (1, 1)], [(7, 1)], walls=walls)
    assert commit_route(w) is None


def test_gain_falls_back_to_hud_score_when_spec_is_unmeasured():
    """开局时模型把「得分」定成「身体格子变多」（count，程序没接这类数据）：进展用 HUD 的分数，不能一直是 0。"""
    from cyber_worker.game import reward_spec
    a = GameAgent.__new__(GameAgent)
    a.score = 7
    a.reward = reward_spec.RewardSpec([{"kind": "count", "what": "蛇的身体方块", "dir": "up", "weight": 1},
                                       {"kind": "alive", "what": "蛇没死", "weight": 0.8}])
    assert a.gain == 7
    a.reward = reward_spec.RewardSpec([{"kind": "number", "what": "得分", "dir": "up", "weight": 1}])
    assert a.gain == a.reward.progress
