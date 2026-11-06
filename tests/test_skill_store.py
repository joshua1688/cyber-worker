"""技能分好几层（通用 → 大类 → 小类 → 具体程序）：整条链一起给，工具、维度往下继承，认归类到最细的一层。"""

from pathlib import Path

from cyber_worker.adapters.skill_store import SkillStore, tree


def _skill(root: Path, name: str, extends: str, body: str = "x", tools: str = "", keywords=(), aliases=(), dims=None):
    lines = ["---", f"name: {name}", "description: d"] + ([f"allowed-tools: {tools}"] if tools else [])
    lines += ["metadata:", f"  title: {name}题", f"  extends: {extends}"]
    if keywords:
        lines += ["  keywords:", *[f"  - {k}" for k in keywords]]
    if aliases:
        lines += ["  aliases:", *[f"  - {a}" for a in aliases]]
    if dims:
        lines += ["  dimensions:", *[f"    {k}: {v}" for k, v in dims.items()]]
    (root / name).mkdir()
    (root / name / "SKILL.md").write_text("\n".join([*lines, "---", body]), encoding="utf-8")


def _store(tmp_path: Path) -> SkillStore:
    _skill(tmp_path, "games", "general", "所有游戏", keywords=("游戏",), dims={"出错代价": "能重来"})
    _skill(tmp_path, "puzzle", "games", "益智", tools="grid calc", keywords=("扫雷",))
    _skill(tmp_path, "rpg", "games", "角色扮演", tools="read_all", keywords=("副本",), dims={"出错代价": "花钱的不能重来"})
    _skill(tmp_path, "minesweeper", "puzzle", "扫雷规则", aliases=("扫雷",))
    _skill(tmp_path, "chat", "general", "聊天", keywords=("聊天",))
    return SkillStore(tmp_path)


def test_the_whole_chain_is_given_top_down_and_tools_are_inherited(tmp_path):
    layers = _store(tmp_path).layers("玩练习扫雷", ("练习扫雷",))
    assert [e.key for e in layers.entries] == ["games", "puzzle", "minesweeper"]
    assert set(layers.tools) == {"grid", "calc"} and layers.tolerant


def test_unknown_apps_go_to_the_deepest_matching_layer(tmp_path):
    s = _store(tmp_path)
    assert s.category_of("超级扫雷游戏").key == "puzzle"  # 游戏、扫雷都对上：要更细的那层
    assert s.category_of("小游戏合集").key == "games"
    assert s.title_of("puzzle") == "games题 › puzzle题"


def test_a_lower_layer_can_change_a_dimension(tmp_path):
    s = _store(tmp_path)
    layers = s.layers("刷副本", ("某副本游戏",))
    assert [e.key for e in layers.entries] == ["games", "rpg"]
    assert not layers.tolerant  # 角色扮演里花钱的不能重来


def test_tree_shows_the_hierarchy_and_flags_broken_links(tmp_path):
    _store(tmp_path)
    _skill(tmp_path, "lost", "nowhere")
    _skill(tmp_path, "a", "b")
    _skill(tmp_path, "b", "a")
    text, problems = tree(tmp_path, detail=True)
    assert ("└ games题（games）\n  ├ puzzle题（puzzle）  [工具：grid calc]\n"
            "  │ └ minesweeper题（minesweeper）  [认名字：扫雷]") in text
    assert any("lost" in p and "nowhere" in p for p in problems)
    assert any("绕成了圈" in p for p in problems)


def test_the_real_skills_have_no_broken_links():
    _, problems = tree()
    assert problems == []
