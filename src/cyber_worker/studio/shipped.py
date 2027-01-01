"""项目自带的工作流（adapters/<应用>/workflows/*.yaml）装进用户的工作流库，软件更新后跟着换新版。

装的时候另存一份原样（user_data/shipped/）。下次启动拿它和用户现在的比：没改过就换成新版，改过的留着不动。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from cyber_worker.automation.schema import Workflow

log = logging.getLogger(__name__)

# 不算改过：跑的时候程序自己记的（失败几次），和用户给它设的自动运行（换新版时带过去）
_OWN = {"misses", "missed_at", "auto"}


def _content(path: Path) -> dict | None:
    """工作流的内容；读不了（没有、写坏了）是空的。按现在的格式读出来比，写法、默认值不同不算不一样。"""
    try:
        return Workflow.load(path).model_dump(mode="json", exclude=_OWN)
    except Exception:  # noqa: BLE001 —— 用户改坏了、旧格式：当成改过，不去动它
        return None


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    os.replace(part, path)  # 写到一半断了也不会留下半个工作流


def _replace(src: Path, dest: Path) -> None:
    auto = Workflow.load(dest).auto
    _write(dest, src.read_bytes())
    if auto is not None:
        workflow = Workflow.load(dest)
        workflow.auto = auto
        workflow.dump(dest)


def _extras(workflow: Path) -> dict[str, bytes]:
    """工作流带着的文件：画面和锚点（.pages.yaml、.anchors/）、参考图、每一步的小图。画面排最后：写到一半断了，下次还会补。"""
    folder, stem = workflow.parent, workflow.stem + "."
    files = [p for top in folder.glob("*") if top.name.startswith(stem) and top != workflow
             for p in ([top] if top.is_file() else sorted(top.rglob("*"))) if p.is_file() and not p.name.startswith(".")]
    files.sort(key=lambda p: p.name.endswith(".pages.yaml"))
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in files}


def _copy_extras(src: Path, dest: Path, original: Path) -> bool:
    """带着的文件跟着装、跟着换。用户重新截过图、改过锚点的一个都不动。"""
    new, now, was = _extras(src), _extras(dest), _extras(original)
    for name, data in new.items():
        if was.get(name) != data:
            _write(original.parent / name, data)
    pages = f"{src.stem}.pages.yaml"
    if all(now.get(k) == v for k, v in new.items()) or (pages in now and now != was):
        return False
    for name, data in new.items():
        if now.get(name) != data:
            _write(dest.parent / name, data)
    return True


def install(builtin: Path, library: Path, originals: Path) -> list[Path]:
    """没有的装上（删了的也补回来），没改过的换成新版。返回这次装了、换了哪些。"""
    changed = []
    for src in sorted(builtin.glob("*/workflows/*.yaml")):
        if src.name.endswith(".pages.yaml"):
            continue
        at = Path(src.parent.parent.name) / "workflows" / src.name
        dest, original = library / at, originals / at
        try:
            if not dest.exists():
                _copy_extras(src, dest, original)
                _write(dest, src.read_bytes())
                changed.append(dest)
            else:
                new, now = _content(src), _content(dest)
                if now is None or (now != new and now != _content(original)):
                    continue  # 用户改过：原样也不更新，以后他改回去了还能接着换新
                more = _copy_extras(src, dest, original)
                if now != new:
                    _replace(src, dest)
                if more or now != new:
                    changed.append(dest)
            if not original.exists() or original.read_bytes() != src.read_bytes():
                _write(original, src.read_bytes())
        except OSError:  # 一个装不上（没权限、盘满）不挡启动
            log.exception("自带的工作流没装上：%s", at)
    return changed
