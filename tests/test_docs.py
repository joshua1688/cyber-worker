"""项目说明：CLAUDE.md 每次开工都整份读进来，只放规矩和目录；细节在 docs/reference/，每份都要列在目录里。"""

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
MAX_BYTES = 20_000


def test_claude_md_stays_small():
    size = len((ROOT / "CLAUDE.md").read_bytes())
    assert size <= MAX_BYTES, f"CLAUDE.md 有 {size} 字节：把功能细节移到 docs/reference/ 对应的那份"


def test_every_reference_is_listed_and_exists():
    listed = set(re.findall(r"^\| `docs/reference/([\w-]+\.md)`", (ROOT / "CLAUDE.md").read_text("utf-8"), re.M))
    assert listed == {p.name for p in (ROOT / "docs/reference").glob("*.md")}
