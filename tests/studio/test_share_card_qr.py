"""人格卡分享图上的二维码：扫出来是项目主页。"""
import re
from pathlib import Path

import segno

from cyber_worker.studio import updates


def test_the_share_card_qr_is_the_project_page():
    js = (Path(updates.__file__).parent / "static/persona/share.js").read_text(encoding="utf-8")
    drawn = [int(r, 16) for r in re.search(r'REPO_QR = "([0-9a-f ]+)"', js)[1].split()]
    want = segno.make(f"https://github.com/{updates.REPO}", error="m", micro=False).matrix
    assert drawn == [int("".join(str(int(v)) for v in row), 2) for row in want]
