"""交差时附上要给用户的本机文件（attachments）：放进聊天里「下载的文件」卡片，从聊天软件派来的活还会把文件本身传回那个会话。"""
from __future__ import annotations

import uuid
from pathlib import Path

from cyber_worker.automation import user_places

ATTACH_MAX = 10  # 一次最多附几个文件
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v")
SECRET_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".toml", ".env", ".pem", ".key", ".p12", ".keychain", ".kdbx")


def refused(path: str, home: Path | None = None) -> str:
    """这个路径能不能发出去：能回空，不能回一句原因。只发主文件夹和另外的盘里看得见的普通文件，不发隐藏文件夹里的和配置、数据库、密钥这类。"""
    home = (home or Path.home()).resolve()
    p = Path(path).expanduser()  # 相对路径（工具结果里的 user_data/…）按工作室的目录算
    try:
        p = p.resolve()
        inside = user_places.within(p, home)
    except (OSError, ValueError):
        inside = None
    if inside is None:
        return f"「{p.name}」是系统放东西的地方，或者那个盘没接上，不发"
    if any(part.startswith(".") for part in inside.parts):
        return f"「{p.name}」在隐藏文件夹里或是隐藏文件，不发"
    if p.suffix.lower() in SECRET_SUFFIXES:
        return f"「{p.name}」是配置 / 数据库 / 密钥这类文件，不发"
    if not p.is_file():
        return f"「{p.name}」没找到（路径不对，或者是文件夹）"
    return ""


def file_row(key: str, path: Path) -> dict:
    """一个现成的本机文件 → 下载卡片上的一行（和浏览器下的文件同一张卡片）。"""
    size = path.stat().st_size if path.exists() else 0
    ext = (path.suffix[1:] or "文件").upper()[:4]
    kind = "video" if path.suffix.lower() in VIDEO_SUFFIXES else "file"
    return {"id": key, "name": path.name, "kind": kind, "ext": ext, "size": size, "got": size, "status": "done",
            "path": str(path), "error": "", "site": ""}


def problems(paths: list[str]) -> str:
    """交差前看一遍：有不能发的回一句给模型的话（改了再交差），都行回空。"""
    bad = [why for p in paths[:ATTACH_MAX] if (why := refused(p))]
    return ("files 里有发不了的：" + "；".join(bad) + "。改成对的完整路径（先查到文件在哪），或者去掉它再交差") if bad else ""


def attach(rt, run, paths: list[str]) -> None:
    """把文件放上卡片（先过 problems）。"""
    for p in list(dict.fromkeys(paths))[:ATTACH_MAX]:
        real = Path(p).expanduser().resolve()
        rows = (getattr(run, "files", None) or {}).get("items") or []
        # 和抓取清单同一套编号：卡片上的打开、在文件夹中显示照样能用；同一个文件又存了一版，还是那一行
        key = next((r["id"] for r in rows if r.get("path") == str(real)), f"l-{uuid.uuid4().hex[:8]}")
        rt._list_files[key] = str(real)
        rt._files_row(run, file_row(key, real))
