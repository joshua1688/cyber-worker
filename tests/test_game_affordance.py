"""自己摸键：每个键按一下、按住，量出「我」怎么变；不认名字，换什么游戏都一样。"""
import numpy as np
import pytest

from cyber_worker.game import affordance as af
from cyber_worker.game import contingency as cg

FPS = 30


class Game:
    """假游戏：空格起跳（弹 100 像素、0.5 秒落回）、按住 down 变矮一半、按住 left 往左走；
    右边一直有东西往左滚（画面在动）。dead=True：停在结束画面，不出新画面。"""

    def __init__(self, keys=None):
        self.t, self.jump_at, self.held, self.dead = 0.0, None, set(), False
        self.keys = keys or {"space": "jump", "down": "duck", "left": "walk"}
        self.x = 100.0
        self.img = np.full((400, 960, 3), 240, np.uint8)
        self.items = []

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def grab(self):
        self.t += 1 / FPS
        if self.dead:
            return self.img, 0.0  # 结束画面：时间不变 = 没有新画面
        if self.keys.get(next(iter(self.held), "")) == "walk":
            self.x -= 150 / FPS
        self.items = self.scene()
        img = np.full((400, 960, 3), 240, np.uint8)
        for (x, y, w, h), _ in self.items:
            img[int(y):int(y + h), max(0, int(x)):max(0, int(x + w))] = 60
        self.img = img
        return img, self.t

    def segment(self, _):
        return self.items

    def scene(self):
        lift = 0.0
        if self.jump_at is not None and 0 <= self.t - self.jump_at <= 0.5:
            s = (self.t - self.jump_at) / 0.5
            lift = 4 * 100 * s * (1 - s)
        h = 25 if any(self.keys.get(k) == "duck" for k in self.held) else 50
        me = (self.x, 300 - h - lift, 40, h)
        return [(me, "me"), (((800 - 200 * self.t) % 900, 280, 20, 20), "x")]

    def tap(self, k):
        if self.keys.get(k) == "jump":
            self.jump_at = self.t

    def down(self, k):
        self.held.add(k)
        self.tap(k)

    def up(self, k):
        self.held.discard(k)


@pytest.fixture
def game(monkeypatch):
    g = Game()
    monkeypatch.setattr(cg.time, "monotonic", g.clock)
    monkeypatch.setattr(af.time, "monotonic", g.clock)
    monkeypatch.setattr(af.time, "sleep", g.sleep)
    return g


def _disc(g):
    return af.Discovery(g.grab, g.segment, g.tap, g.down, g.up)


def test_each_key_is_measured_by_what_it_does_to_me(game):
    table = _disc(game).run(af.candidates(["space", "down"]))
    assert table["space"]["tap"].kind == "impulse" and 80 < table["space"]["tap"].lift < 110
    assert 0.35 < table["space"]["tap"].air < 0.6
    assert table["down"]["hold"].kind == "shrink" and table["down"]["hold"].height < 0.6
    assert table["left"]["hold"].kind == "move" and table["left"]["hold"].velocity[0] < -100
    assert table["right"]["tap"].kind == "none" and table["w"]["hold"].kind == "none"
    assert af.pick(table, "impulse")[0] == "space" and af.pick(table, "shrink")[0] == "down"


def test_names_do_not_matter_only_effects(game):
    """换一套键（x 起跳、z 变矮）：照样摸出来。"""
    game.keys = {"x": "jump", "z": "duck"}
    table = _disc(game).run(af.candidates(["x", "z"]))
    assert af.pick(table, "impulse")[0] == "x" and af.pick(table, "shrink")[0] == "z"


def test_a_frozen_screen_counts_as_not_tried(game):
    d = _disc(game)
    me = (100.0, 250.0, 40.0, 50.0)
    game.dead = True
    got, _ = d.measure("space", me, held=False)  # revive 不管用：一直停着
    assert got.kind == "unknown"


def test_dangerous_keys_are_never_tried():
    keys = af.candidates(["Enter", "esc", "cmd+q", "x"])
    assert keys[0] == "x" and not ({"enter", "esc", "cmd+q"} & set(keys))


def test_the_table_survives_a_save_and_only_missing_ones_are_redone(game, tmp_path):
    d = _disc(game)
    table = d.run(["space", "down"])
    af.save(tmp_path / "g.bindings.json", table)
    back = af.load(tmp_path / "g.bindings.json")
    assert back["space"]["tap"].kind == "impulse" and back["down"]["hold"].kind == "shrink"
    t0 = game.t
    assert d.run(["space", "down"], known=back) == back and game.t == t0  # 都量过了：一个键也不按


def test_a_frozen_screen_is_revived_and_tried_again(game):
    """停在结束画面：先让游戏重新动起来（revive），再把这个键试一次。"""
    revived = []
    d = af.Discovery(game.grab, game.segment, game.tap, game.down, game.up,
                     revive=lambda: (revived.append(1), setattr(game, "dead", False)))
    game.dead = True
    got, _ = d.measure("space", (100.0, 250.0, 40.0, 50.0), held=False)
    assert revived and got.kind == "impulse"


def test_motion_it_already_had_is_not_counted_as_the_keys_effect():
    """本来就一直往左走（每秒 200 像素）：按键后照旧往左走，不算按键让它走。"""
    path = [(i / FPS, (500 - 200 * i / FPS, 250, 40, 50)) for i in range(40)]
    at = 10 / FPS
    assert af.effect(path, path[10][1], at, held=True).kind == "none"


def test_the_guessed_key_and_direction_are_tried_first(game):
    """猜的（space, 往上）先试：一下就认出来，不用把别的键都按一遍。"""
    pressed = []
    d = af.Discovery(game.grab, game.segment, lambda k: (pressed.append(k), game.tap(k)),
                     lambda k: (pressed.append(k), game.down(k)), game.up)
    me, key = d.find_me(["w", "a", "space"], hints=["space"])
    assert key == "space" and set(pressed) == {"space"} and me is not None  # 猜对了：别的键一个都不用按


def test_a_right_claim_is_confirmed_without_trying_other_keys(game):
    pressed = []
    d = af.Discovery(game.grab, game.segment, lambda k: (pressed.append(k), game.tap(k)),
                     lambda k: (pressed.append(k), game.down(k)), game.up)
    _, verdicts = d.verify([af.Claim("space", "up"), af.Claim("down", "down")], ["w", "a", "left"])
    assert all(v.ok for v in verdicts) and set(pressed) == {"space", "down"}


def test_a_wrong_claim_is_corrected_by_finding_the_key_that_really_does_it(game):
    """模型说 w 是跳，其实是 space：按 w 不对，再去别的键里找，找到 space。"""
    d = _disc(game)
    _, verdicts = d.verify([af.Claim("w", "up")], ["a", "space", "left"])
    v = verdicts[0]
    assert not v.ok and v.key == "space" and "改用" in v.words()
