"""游戏智能体骨架：输入动作映射、环境接口、世界状态与自我识别、安全护盾、选项与目标仲裁。"""
import pytest

from cyber_worker.game import grid_sim
from cyber_worker.game.behavior import HierarchicalAgent
from cyber_worker.game.envs import Action, ActionMap, Binding, GridEnv, WindowEnv, common_defaults
from cyber_worker.game.planning import GridShield
from cyber_worker.game.state import attached_to, from_grid, identify_self


def snake(body, goals, heading="right", walls=(), pits=(), w=8, h=6):
    world = grid_sim.World(w, h, set(walls), list(body), list(goals), [], snake=True, heading=heading)
    world.pits = set(pits)
    return world


# ---- 输入动作映射 ----

def test_action_validation():
    with pytest.raises(ValueError):
        Action("move")
    with pytest.raises(ValueError):
        Action("point_at", (1,))
    with pytest.raises(KeyError):
        Action("fly")
    assert Action("skill_3").name == "skill_3"


def test_button_axis_and_diagonal_synthesis():
    m = common_defaults("g")
    ev = m.compile(Action("jump", hold=0.2))
    assert [(e.op, e.code) for e in ev] == [("down", "space"), ("up", "space")]
    assert ev[1].at == pytest.approx(0.2)
    diag = m.compile(Action("move", "up_left"))
    assert {e.code for e in diag if e.op == "down"} == {"up", "left"}
    with pytest.raises(KeyError):
        m.compile(Action("skill_1"))


def test_motion_input_sequence_is_ordered_in_time():
    m = ActionMap("fighter")
    m.bind("skill_1", Binding(sequence=[["down"], ["down", "right"], ["right", "a"]], step=0.05))
    downs = [(e.code, round(e.at, 2)) for e in m.compile(Action("skill_1")) if e.op == "down"]
    times = [t for _, t in downs]
    assert times == sorted(times) and times[0] == 0 and times[-1] > times[0]
    assert [c for c, _ in downs][-2:] == ["right", "a"]


def test_binding_provenance_user_wins(tmp_path):
    m = common_defaults("g")
    assert m.bind("jump", Binding(keys=["w"]), "user")
    assert not m.bind("jump", Binding(keys=["up"]), "model")
    assert m.bindings["jump"].keys == ["w"]
    p = tmp_path / "g.bindings.json"
    m.save(p)
    back = ActionMap.load(p, "g")
    assert back.bindings["jump"].keys == ["w"] and back.provenance["jump"] == "user"


# ---- 环境接口 ----

def test_grid_env_follows_gymnasium_step_contract():
    env = GridEnv(lambda rng: snake([(2, 2), (1, 2), (0, 2)], [(3, 2)]), max_steps=5)
    obs, _ = env.reset(seed=1)
    assert obs.me.position == (2, 2) and [t.role for t in obs.of_role("good")] == ["good"]
    obs, reward, terminated, truncated, _ = env.step(Action("move", "right"))
    assert reward == 1 and not terminated and not truncated


def test_window_env_sends_compiled_inputs_in_order():
    sent = []

    class Win:
        def key_down(self, k): sent.append(("down", k))
        def key_up(self, k): sent.append(("up", k))

    class Clock:
        now = 0.0
        def monotonic(self): return self.now
        def sleep(self, s): self.now += s

    env = WindowEnv(Win(), common_defaults("g"), frames=lambda: None, hud=lambda f: {"score": 3}, clock=Clock())
    env.reset()
    sent.clear()
    _, reward, *_ = env.step(Action("move", "left"))
    assert sent == [("down", "left"), ("up", "left")] and reward == 0


# ---- 世界状态与自我识别 ----

def test_self_identification_by_contingency_not_appearance():
    before = {1: (5, 5), 2: (2, 2), 3: (4, 5), 9: (7, 1)}
    after = {1: (6, 5), 2: (2, 2), 3: (5, 5), 9: (7, 2)}          # 9 自己在动（向下），与动作方向无关
    movers = identify_self(before, after, (1, 0))
    assert movers[:1] in ([1], [3]) and 2 not in movers and 9 not in movers
    assert set(attached_to(1, {k: after[k] for k in movers})) == {1, 3}


def test_from_grid_keeps_self_out_of_things():
    s = from_grid(snake([(2, 2), (1, 2)], [(5, 5)], walls=[(0, 0)], pits=[(4, 4)]))
    assert s.me.position == (2, 2)
    assert sorted(t.kind for t in s.things) == ["危险", "奖励", "障碍"]


# ---- 安全护盾 ----

def test_shield_excludes_terminal_and_self_trapping_moves():
    w = snake([(0, 1), (1, 1), (2, 1), (3, 1)], [], heading="left", w=6, h=3)
    allowed = {a.value for a in GridShield().allowed(from_grid(w), [Action("move", d) for d in ("up", "down", "left")])}
    assert "left" not in allowed and allowed <= {"up", "down"}


# ---- 选项与目标仲裁 ----

def test_hierarchical_agent_collects_in_grid_env():
    env = GridEnv(lambda rng: snake([(1, 3), (0, 3)], [(6, 1)], w=8, h=6), max_steps=30)
    obs, _ = env.reset(seed=0)
    agent, total = HierarchicalAgent(), 0.0
    for _ in range(30):
        obs, r, done, trunc, _ = env.step(agent.act(obs))
        total += r
        if done or trunc or total:
            break
    assert total >= 1 and not done


def test_arbiter_commits_after_stall_when_scene_is_static():
    walls = [(5, 0), (5, 2), (6, 3), (7, 3)]      # 口袋：经 (5, 1) 进入后身子堵住入口，到达后无逃生路径
    w = snake([(3, 1), (2, 1), (1, 1)], [(6, 1)], walls=walls)
    agent = HierarchicalAgent()
    st = from_grid(w)
    assert agent.arbiter.update(st).option in ("explore", "survive")      # 目标无逃生路径：先不收集
    agent.arbiter.t = agent.arbiter.static_since + 200
    agent.arbiter.gain_at = 0
    assert agent.arbiter.update(st).option == "commit"


def test_unexplained_stall_escalates_to_planner_and_goal_is_applied():
    """打转且局面在变（程序解释不了）：异步升级给高层规划器，回复经 propose 生效；局面静止时不升级。"""
    from concurrent.futures import ThreadPoolExecutor

    from cyber_worker.game.behavior import Escalation, Goal
    from cyber_worker.game.behavior.arbiter import Arbiter

    calls = []

    def planner(state, facts):
        calls.append(facts)
        return Goal("survive", source="planner")

    class Sync(ThreadPoolExecutor):
        def submit(self, fn, *a):
            from concurrent.futures import Future
            f = Future()
            f.set_result(fn(*a))
            return f

    arb = Arbiter()
    esc = Escalation(arb, planner, Sync())
    st = from_grid(snake([(2, 2), (1, 2)], [(5, 5)]))
    arb.t, arb.gain_at, arb.static_since = 200, 0, 190           # 目标 10 步前刚变：局面在变
    esc.tick(st)
    assert len(calls) == 1 and calls[0]["steps_without_reward"] == 200
    esc.tick(st)
    assert arb.proposed is not None and arb.proposed.source == "planner"

    arb2 = Arbiter()
    esc2 = Escalation(arb2, planner, Sync())
    arb2.t, arb2.gain_at, arb2.static_since = 200, 0, 0          # 停滞期间局面一直静止：交给 commit，不升级
    esc2.tick(st)
    assert len(calls) == 1


def test_shield_late_excludes_turns_that_die_one_step_late():
    """按键晚一格生效（延迟补偿）：先直行一格再转向会撞墙的转向要排除；直行本身不受影响。"""
    w = snake([(2, 1), (1, 1)], [], heading="right", walls=[(3, 0)], w=6, h=3)
    cands = [Action("move", d) for d in ("up", "down", "right")]
    on_time = {a.value for a in GridShield().allowed(from_grid(w), cands)}
    late = {a.value for a in GridShield().allowed(from_grid(w), cands, late=True)}
    assert "up" in on_time and "up" not in late and "right" in late


def test_explore_heads_for_least_visited_area_instead_of_circling():
    """安全探索：不在访问过的区域打转，往访问最少的方向走。"""
    from cyber_worker.game.behavior.options import Explore
    w = snake([(3, 2), (2, 2), (1, 2)], [], heading="right", w=10, h=5)
    visits = {(x, y): 5 for x in range(5) for y in range(5)}     # 左半边都走过很多次
    a = Explore(visits).act(from_grid(w), None)
    assert a is not None and a.value == "right"


def test_arbiter_explores_only_when_no_target_is_known():
    """信息增益：无已知目标 → 探索；目标可见但不可达 → 保命等待。"""
    from cyber_worker.game.behavior.arbiter import Arbiter
    empty = from_grid(snake([(3, 2), (2, 2), (1, 2)], [], w=10, h=5))
    assert Arbiter().update(empty).option == "explore"

    known = from_grid(snake([(3, 2), (2, 2), (1, 2)], [(9, 4)], walls=[(8, 4), (9, 3)], w=10, h=5))
    known.partial = True                       # 地图随移动展开：目标暂不可达时仍探索，不原地保命
    arb = Arbiter()
    assert arb.update(known).option in ("explore", "collect")


# ---- 同一个通用智能体，换模板就换游戏 ----

def test_one_model_agent_plays_three_genres():
    """贪吃蛇（网格）、跑酷（横版）、俄罗斯方块（下落摆放）：同一个 ModelAgent 类，只换模板，都能拿分且不输。"""
    import random

    import numpy as np

    from cyber_worker.game import runner_sim
    from cyber_worker.game.behavior import ModelAgent
    from cyber_worker.game.eval.falling_bench import H, W, piece
    from cyber_worker.game.genre.templates.falling import Falling, State
    from cyber_worker.game.genre.templates.grid_move import GridMove
    from cyber_worker.game.genre.templates.runner import Runner
    from cyber_worker.game.state import from_falling, from_runner

    w = snake([(2, 2), (1, 2), (0, 2)], [(6, 4)], w=10, h=8)
    agent = ModelAgent(GridMove(), depth=3, collect_depth=4, horizon=6)
    for _ in range(40):
        grid_sim.step(w, agent.act(from_grid(w)) or w.heading, "none")
        assert not w.dead
    assert w.score >= 2

    s = runner_sim.make("cave", random.Random(1))
    agent = ModelAgent(Runner(), depth=4, horizon=6)
    for _ in range(80):
        runner_sim.step(s, agent.act(from_runner(s)))
        assert not s.dead

    rng, t = random.Random(2), Falling()
    agent = ModelAgent(t, depth=1, collect_depth=1, horizon=1)
    board, cur, nxt, cleared = np.zeros((H, W), int), piece(rng), piece(rng), 0
    for _ in range(40):
        after, r, dead = t.step(State(board, cur, nxt), agent.act(from_falling(State(board, cur, nxt))))
        assert not dead
        board, cur, nxt, cleared = after.board, nxt, piece(rng), cleared + r
    assert cleared > 0
