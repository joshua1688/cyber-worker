"""类型检查的渐进名单（pyproject.toml 的 [[tool.mypy.overrides]] ignore_errors）：只许删不许加。

真正的检查是 `uv run mypy`（和 ruff 一起，改完代码就跑）。
"""

import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"
CEILING = 158  # 2026-11-27 开检查时的数量：修好一个模块就把它从名单删掉，再把这个数调小


def _skipped() -> list[str]:
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]["mypy"]
    return [m for o in config.get("overrides", []) if o.get("ignore_errors") for m in o["module"]]


def test_type_check_exemptions_only_shrink():
    skipped = _skipped()
    assert len(skipped) == len(set(skipped))
    assert len(skipped) <= CEILING, "暂不检查的模块只许减少：新代码要过 mypy"
