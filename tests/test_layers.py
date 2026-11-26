"""分层守门（import-linter 那类契约）：内层不依赖外层。

engine 只依赖 engine（外部能力都走 engine/ports）；flow 不依赖 studio / adapters / infra / game；
infra、adapters 不依赖 studio。子进程的启动入口自己接线（composition root），可以用 infra。
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "cyber_worker"

FORBIDDEN = {
    "engine": {"flow", "studio", "adapters", "infra", "game", "bootstrap", "cli", "config"},
    "flow": {"studio", "adapters", "infra", "game", "bootstrap", "cli"},
    "infra": {"studio", "adapters", "game", "bootstrap", "cli"},
    "adapters": {"studio", "game", "bootstrap", "cli"},
}

ENTRY_POINTS = {  # 子进程入口（python -m …）：这个进程自己的接线点
    "flow/media/video_brief.py",
    "flow/media/auto_edit/__main__.py",
}


def _imports(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("cyber_worker."):
            yield node.lineno, node.module.split(".")[1]
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith("cyber_worker."):
                    yield node.lineno, a.name.split(".")[1]


def test_inner_layers_do_not_import_outer_ones():
    bad = []
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT).as_posix()
        layer = rel.split("/")[0]
        if layer not in FORBIDDEN or rel in ENTRY_POINTS:
            continue
        bad += [f"{rel}:{line} → {dst}" for line, dst in _imports(path) if dst in FORBIDDEN[layer]]
    assert not bad, "内层依赖了外层：\n" + "\n".join(bad)
