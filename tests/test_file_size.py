"""源文件长度守门（ratchet）：一个文件超过 MAX_LINES 就不通过。

已经超的列在 LEGACY 里，数字是它现在的上限：只许变短，不许变长；拆到 MAX_LINES 以下就从名单里删掉。
拆分计划见 docs/agent-architecture.md。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_LINES = 1000
SUFFIXES = {".py", ".js", ".css", ".swift"}

LEGACY = {
    "src/cyber_worker/flow/live.py": 5642,
    "src/cyber_worker/studio/static/style.css": 3778,
    "src/cyber_worker/studio/static/assistant.js": 3293,
    "src/cyber_worker/flow/io/mac_live.py": 3246,
    "src/cyber_worker/studio/static/editor.js": 2985,
    "src/cyber_worker/game/agent.py": 1738,
    "src/cyber_worker/studio/static/persona.js": 1616,
    "src/cyber_worker/engine/planner.py": 1533,
    "src/cyber_worker/game/runner_controller.py": 1374,
    "src/cyber_worker/studio/server.py": 1073,
    "src/cyber_worker/game/entity_model.py": 1049,
    "tests/flow/test_live.py": 4825,
    "tests/studio/test_studio_api.py": 1731,
    "tests/test_planner.py": 1358,
}


def _lines(path: Path) -> int:
    with path.open("rb") as f:
        return sum(1 for _ in f)


def _sources():
    for top in ("src", "tests"):
        for path in (ROOT / top).rglob("*"):
            if path.suffix in SUFFIXES and "__pycache__" not in path.parts:
                yield path.relative_to(ROOT).as_posix(), path


def test_no_source_file_grows_past_its_limit():
    too_long = []
    for rel, path in _sources():
        n, limit = _lines(path), LEGACY.get(rel, MAX_LINES)
        if n > limit:
            too_long.append(f"{rel}: {n} 行（上限 {limit}）")
    assert not too_long, "文件太长，按职责拆到新模块里：\n" + "\n".join(too_long)


def test_legacy_list_only_holds_files_still_over_the_limit():
    stale = [rel for rel in LEGACY
             if not (ROOT / rel).exists() or _lines(ROOT / rel) <= MAX_LINES]
    assert not stale, "这些已经拆好了，从 LEGACY 里删掉：" + "、".join(stale)


def test_legacy_limits_follow_the_file_down():
    """拆短了就把上限跟着降下来，省得又长回去。"""
    loose = [f"{rel}: 现在 {_lines(ROOT / rel)} 行，上限还写着 {limit}"
             for rel, limit in LEGACY.items()
             if (ROOT / rel).exists() and _lines(ROOT / rel) < limit - 50]
    assert not loose, "把 LEGACY 里的上限改成现在的行数：\n" + "\n".join(loose)
