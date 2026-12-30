"""LiveRunner 由很多 mixin 拼成：两处用了同一个名字，后一个会悄悄盖掉前一个的方法。"""
from __future__ import annotations

import types

from cyber_worker.automation.live import LiveRunner


def test_no_attribute_or_other_part_replaces_a_method():
    owners: dict[str, list[str]] = {}
    for part in LiveRunner.__mro__[:-1]:
        for name, value in vars(part).items():
            if isinstance(value, (types.FunctionType, staticmethod, classmethod)) and not name.startswith("__"):
                owners.setdefault(name, []).append(part.__name__)
    set_later = {name for name in vars(LiveRunner(None)) if name in owners}
    assert {n: o for n, o in owners.items() if len(o) > 1 or n in set_later} == {}
