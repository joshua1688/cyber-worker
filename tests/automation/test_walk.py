"""只看得到眼前时：连着走到该做决定的地方停下，程序记地图（去过哪、死路、没走过的路）。"""

from cyber_worker.automation import walk
from cyber_worker.automation.walk import Map, keys_to, keys_to_thing, worth_stopping

MAZE = ["#######",
        "#S...##",
        "###.###",
        "#K....#",
        "#######"]


class Maze:
    """一个第一人称迷宫：画面上写朝向和前左右，像练习程序那样。"""

    def __init__(self, rows=MAZE):
        self.rows, self.r, self.c, self.f, self.key, self.walked = rows, 1, 1, 1, False, 0
        self.msg = ""

    def _see(self, d):
        dr, dc = walk.MOVE[d % 4][1], walk.MOVE[d % 4][0]
        t = self.rows[self.r + dr][self.c + dc]
        return "墙" if t == "#" else "钥匙" if t == "K" and not self.key else "通路"

    def texts(self):
        return [f"已走 {self.walked} 步。钥匙：{'已拿到' if self.key else '还没有'}",
                f"面朝{walk.HEADS[self.f]}。前方：{self._see(self.f)}  "
                f"左边：{self._see(self.f + 3)}  右边：{self._see(self.f + 1)}",
                *([self.msg] if self.msg else [])]

    def press(self, key):
        self.msg = ""
        if key == "Left":
            self.f = (self.f + 3) % 4
        elif key == "Right":
            self.f = (self.f + 1) % 4
        elif key == "Up":
            dc, dr = walk.MOVE[self.f]
            if self.rows[self.r + dr][self.c + dc] == "#":
                self.msg = "撞墙了"
                return
            self.r, self.c, self.walked = self.r + dr, self.c + dc, self.walked + 1
            if self.rows[self.r][self.c] == "K" and not self.key:
                self.key, self.msg = True, "捡到钥匙了！"


def test_walking_a_corridor_stops_at_the_side_opening():
    m = Maze()
    before = m.texts()
    m.press("Up")
    assert worth_stopping(before, m.texts()) == ""  # 走廊里接着走
    before = m.texts()
    m.press("Up")
    assert "右边通路" in worth_stopping(before, m.texts())  # 到岔路口了


def test_a_wall_ahead_and_news_stop_the_walk():
    assert worth_stopping(["面朝东。前方：通路  左边：墙  右边：墙"], ["面朝东。前方：墙  左边：墙  右边：墙"]) == "前面是墙"
    assert "捡到钥匙" in worth_stopping(["已走 3 步", "面朝西。前方：通路  左边：墙  右边：墙"],
                                       ["已走 4 步", "面朝西。前方：通路  左边：墙  右边：墙", "捡到钥匙了！"])
    assert worth_stopping(["a"], ["a"]) == "画面没有变化，走不动了"


def test_the_map_counts_moves_and_finds_dead_ends_and_open_ways():
    maze, m = Maze(), Map()
    m.look(maze.texts())
    for key in ["Up", "Up", "Up", "Up"]:  # 东边走到头：(3,0) 再往东一格是死路
        before = maze.texts()
        maze.press(key)
        m.pressed(key, before, maze.texts())
    assert m.pos == (3, 0)
    before = maze.texts()
    maze.press("Up")  # 撞墙：不挪
    m.pressed("Up", before, maze.texts())
    assert m.pos == (3, 0) and (3, 0) in m.dead_ends()
    assert ((2, 0), 2) in m.frontier()  # (2,0) 往南还没走
    assert "还没走过的路：(2,0)往南" in m.summary()


def test_keys_to_turns_and_walks_back_along_known_cells():
    maze, m = Maze(), Map()
    m.look(maze.texts())
    for key in ["Up", "Up", "Up"]:
        before = maze.texts()
        maze.press(key)
        m.pressed(key, before, maze.texts())
    keys = keys_to(m, (1, 0))
    assert keys == ["Right", "Right", "Up", "Up"]  # 掉头往西走两格
    for key in keys:
        before = maze.texts()
        maze.press(key)
        m.pressed(key, before, maze.texts())
    assert m.pos == (1, 0) and keys_to(m, (9, 9)) is None


def test_no_compass_no_map():
    m = Map()
    m.pressed("Up", ["分数 3"], ["分数 4"])
    assert not m.on and m.summary() == ""


def test_walking_to_a_thing_seen_on_the_way():
    maze, m = Maze(["#######",
                    "#S..K##",
                    "#######"]), Map()
    m.look(maze.texts())
    for key in ["Up", "Up"]:
        before = maze.texts()
        maze.press(key)
        m.pressed(key, before, maze.texts())
    assert m.seen.get((3, 0)) == "钥匙"
    keys, cell = keys_to_thing(m, "钥匙")
    assert keys == ["Up"] and cell == (3, 0)
    for key in ["Right", "Right", "Up"]:  # 掉头走一格以后再去拿
        before = maze.texts()
        maze.press(key)
        m.pressed(key, before, maze.texts())
    keys, _ = keys_to_thing(m, "钥匙")
    assert keys == ["Right", "Right", "Up", "Up"]
    assert keys_to_thing(m, "宝箱") is None


def test_blocked_things_stay_listed_apart_from_the_rest():
    m = Map()
    m.look(["面朝东。前方：栅栏（关着）  左边：墙  右边：通路"])
    for i in range(5):  # 后来又看到好几样东西：被挡住的那个不能被挤掉
        m.seen[(9, i)] = f"东西{i}"
    text = m.summary()
    assert "被挡住过的：(1,0)栅栏（关着）" in text
    assert "看到过：(9,1)东西1" in text and "栅栏" not in text.split("被挡住过的")[0]
