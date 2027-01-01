"""用户自己的文件：搬到别的文件夹、改名，做完能一键搬回去。"""
from __future__ import annotations

from pathlib import Path

from cyber_worker.automation import file_moves
from cyber_worker.automation.agent.tools.local_files import untouchable
from cyber_worker.studio.commands import Done, command

ROWS_MAX = 12  # 卡片上最多列几个，再多写「还有几个」


@command("doc.move", "把用户文件夹里的文件搬走、改名（助手用 move_files）", agent=False, params={"properties": {
    "folder": {"type": "string", "description": "在哪个文件夹里（完整路径）"},
    "moves": {"type": "array", "items": {"type": "object"}, "description": "[{from, to}]，相对 folder"}},
    "required": ["folder", "moves"]})
def move(ctx, a: dict) -> Done:
    folder = Path(a["folder"]).expanduser()
    if not folder.is_dir():
        raise ValueError(f"没有「{a['folder']}」这个文件夹")
    pairs = [(str(m.get("from") or ""), str(m.get("to") or "")) for m in a["moves"]]
    done, failed, made = file_moves.move_all(folder, pairs, untouchable)

    def short(p: Path) -> str:
        return p.relative_to(folder).as_posix() if p.is_relative_to(folder) else str(p)

    rows = [{"label": "文件", "before": short(src), "after": short(dst)} for src, dst in done[:ROWS_MAX]]
    if len(done) > ROWS_MAX:
        rows.append({"label": "文件", "before": "", "after": f"还有 {len(done) - ROWS_MAX} 个"})
    bad = f"；没动的 {len(failed)} 个：" + "；".join(failed[:20]) if failed else ""
    if not done:
        raise ValueError(f"一个都没动{bad}" if failed else "这些文件本来就在那、就叫这个名字，不用动")
    return Done(rows, f"搬好、改好 {len(done)} 个{bad}。用户能在卡片上一键撤销",
                undo=lambda: file_moves.put_back(done, made))
