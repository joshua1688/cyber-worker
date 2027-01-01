"""read_file 的 find / kind / days：用户不知道文件在哪，电脑、移动硬盘、接着的手机一起找。"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from cyber_worker.automation import file_search, permissions, picture_text
from cyber_worker.automation.file_wanted import KINDS, MEDIA, Wanted, looser, side_said, wanted
from cyber_worker.engine import planner
from cyber_worker.engine.units import file_size

SHOWN = 20  # 最多回几个：再多也挑不过来，让用户说得更准
BUNDLE_FROM = 4  # 同一个文件夹里编号名字的够这么多才合成一行
# 相机、聊天软件给照片起的名字：字母开头加一串数字，看不出拍的是什么
_SHOT = re.compile(r"(?:img|dsc|dscn|pxl|mvimg|wx_camera|mmexport|微信图片|qq图片|image|photo)[-_ (]*\d[\d_\-()~ ]*\w{0,6}"
                   r"|\d{6,}[\d_\-]*", re.I)
_CODED = re.compile(r"(?=.*\d)[0-9a-fA-F_\-{}]{16,}")
FEW = 3  # 名字对上的不超过这么多：可能只是凑巧同名，里面写着这几个字的也列出来
INSIDE = 5  # 按里面写的字找到的最多几个
PICTURE = "图片"
PICTURE_DAYS = 14  # 没说哪天拍的照片：看最近两周的
PICTURE_MIN = 8 * 1024  # 比这小的是图标
UNNAMED = 12  # 名字、里面的字都对不上时，列最近的几个让它自己认
RECENT_DAYS = 7  # 列最近几天的
OWN_WORKS = ("videos", "edits", "downloads", "recordings", "exports")  # 数据文件夹里算用户东西的
OPEN_AT_ONCE = 3  # 对得上的不超过这么多：里面的字一起交回，不用再读一次；好几个的各给开头
HEAD_LINES, HEAD_MAX = 6, 500  # 好几个时每个给开头几行、最多多少字
WHOLE_MAX = 6000  # 只有一个时，这么长以内的整份给，再长的也只给开头
EACH_MAX = 2000   # 两三个时，每个这么长以内的整份给
RECORDED = "recordings"
_FILMED = re.compile(r"录像|录屏|录制|录的|视频|片子")
PHONE, COMPUTER = "手机", "电脑"
SCHEME = "phone://"


def asked(args: dict) -> bool:
    return bool(args.get("find") or args.get("kind") or args.get("days"))


def on_phone(path: str) -> bool:
    return path.strip().startswith(SCHEME)


def _name(args: dict) -> str:
    """要找的是什么，写给用户看。"""
    days, where = int(args.get("days") or 0), args.get("where")
    said = (f"最近 {days} 天" if days else "", str(args.get("find") or ""), str(args.get("kind") or ""))
    return " ".join(x for x in said if x) + (f"（{where}上）" if where in (PHONE, COMPUTER) else "")


def _on_phones(rt: Any, want: Wanted) -> list[Any]:
    from cyber_worker.automation.agent.tools.attach import SECRET_SUFFIXES
    phones = getattr(rt, "phone_files", None)
    return phones.search(want, lambda n: PurePosixPath(n).suffix.lower() not in SECRET_SUFFIXES) if phones is not None else []


def _when(t: float) -> str:
    return f"{datetime.fromtimestamp(t):%Y-%m-%d %H:%M}"


def _line(p: Path) -> tuple[float, str]:
    st = p.stat()
    size = "文件夹" if p.is_dir() else file_size(st.st_size)
    return st.st_mtime, f"- {p}（{size}，{_when(st.st_mtime)}）"


def _bundled(files: Sequence[Path]) -> list[tuple[float, str]]:
    """一个一行；同一个文件夹里名字只是一串编号的（聊天软件存的图片）合成一行：一行行列编号看不出什么，还挤掉有名字的。"""
    coded: dict[tuple[Path, str], list[tuple[float, Path]]] = {}
    rows = []
    for p in files:
        kind = next((k for k in MEDIA if p.suffix.lower() in KINDS[k]), "")
        if kind and _CODED.fullmatch(p.stem):
            coded.setdefault((p.parent, kind), []).append((p.stat().st_mtime, p))
        else:
            rows.append(_line(p))
    for (folder, kind), got in coded.items():
        last, newest = max(got)
        rows += [_line(p) for _, p in got] if len(got) < BUNDLE_FROM else [
            (last, f"- {folder}/ 里 {len(got)} 个{kind}，名字都是编号（最近的 {newest.name}，{_when(last)}）")]
    return rows


def _sides(args: dict) -> tuple[str, ...]:
    """去哪边找：知道在哪边就先只找那边，没有再找另一边；不知道就一起找（空的）。"""
    where = args.get("where")
    return (where, COMPUTER if where == PHONE else PHONE) if where in (PHONE, COMPUTER) else ("",)


def _recent_pictures(want: Wanted, may: Callable[[Path], bool]) -> list[Path]:
    got = file_search.find(Wanted(places=want.places, kind=PICTURE, days=want.days or PICTURE_DAYS), Path.home(), may).files
    return [p for p in got if p.is_file() and p.stat().st_size >= PICTURE_MIN]


def _folders(want: Wanted, may: Callable[[Path], bool]) -> list[str]:
    """名字对得上、里面放着这一种文件的文件夹：「票都拍了照放一个文件夹里」，对得上的是文件夹的名字，不是照片的。"""
    rows = []
    for p in file_search.find(replace(want, kind="", days=0), Path.home(), may).files:
        try:
            n = sum(x.suffix.lower() in KINDS[want.kind] for x in p.iterdir()) if p.is_dir() else 0
        except OSError:
            continue
        if n:
            rows.append((p.stat().st_mtime, f"- {p}/（文件夹，里面有 {n} 个{want.kind}，{_when(p.stat().st_mtime)}）"))
    return [x for _, x in sorted(rows, reverse=True)][:INSIDE]


def _recent(want: Wanted, may: Callable[[Path], bool]) -> list[Path]:
    """什么都对不上时，用户平时放东西的地方最近有哪些：导出来的文件常叫 pos_export_1230，人是打开下载文件夹一眼认出来的。"""
    days = max(want.days, RECENT_DAYS)
    if want.kind in ("视频", "音频", "压缩包", "安装包"):
        return file_search.find(Wanted(kind=want.kind, days=days), Path.home(), may).files[:UNNAMED]
    ends = (*KINDS["文档"], *file_search.EXPORTED)
    got = file_search.find(Wanted(days=days), Path.home(), may).files
    near = [p for p in got if p.suffix.lower() in ends and p.is_file()
            and any(x.name.casefold() in file_search.LOOSE_IN for x in list(p.parents)[:2])]
    return near[:UNNAMED]


def _written(p: Path) -> bool:
    """里面是字、马上读得出来的：图片、录音、扫描件要另外问模型，不在这里读。"""
    from cyber_worker.automation import documents
    try:
        if not p.is_file():
            return False
        if p.suffix.lower() in documents.PDF:
            return bool(documents.lines_of(p))
        return p.suffix.lower() in (*KINDS["文档"], *file_search.EXPORTED, ".log")
    except (OSError, ValueError):
        return False


def _opened(rt: Any, run: Any, d: Any, files: Sequence[Path]) -> str:
    """对得上的就这几个：只有一个的连内容一起给；两三个的各给开头几行，哪个是用户要的一看就知道。"""
    from cyber_worker.automation.agent.tools.local_files import page_of
    if not 0 < len(files) <= OPEN_AT_ONCE or not all(map(_written, files)):
        return ""
    if len(files) == 1 and hasattr(rt, "_read_one"):
        said = rt._read_one(run, replace(d, args={}), files[0])
        if said.startswith("读了") and len(said) <= WHOLE_MAX:
            return f"\n\n就这一个，已经读出来了，是它就不用再读：\n{said}"
    pages = [page_of(p) for p in files]
    whole = [len(x) <= EACH_MAX for x in pages]
    shown = "\n".join(x if ok else page_of(p, 1, HEAD_LINES)[:HEAD_MAX] for p, x, ok in zip(files, pages, whole, strict=True))
    told = "里面写的都在这里了，不用再读" if all(whole) else "里面写的是这些，没给全的（后面写着还有几行）要用再写 path 读"
    return f"\n\n{told}：\n{shown}"


def look(rt: Any, run: Any, d: Any, said: str = "") -> str:
    """said：用户的原话，点明了在哪边、模型没写时照他说的。"""
    from cyber_worker.automation.agent.tools.local_files import checked
    if d.args.get("where") not in (PHONE, COMPUTER) and (side := side_said(said)):
        d = replace(d, args={**d.args, "where": side})
    name, want = _name(d.args), wanted(d.args.get("find") or "", d.args.get("kind") or "", d.args.get("days") or 0)
    rt._begin(run, f"找文件「{name}」", d.think)
    phones = getattr(rt, "phone_files", None)
    data = phones.keep.parent.resolve() if phones is not None and hasattr(phones, "keep") else None

    def may(p: Path) -> bool:  # 这个软件自己存的缓存、截图不算用户的文件，视频和剪好的算
        own = p.relative_to(data).parts[:1] if data is not None and p.is_relative_to(data) else ("",)
        return own in ((), ("",), *((x,) for x in OWN_WORKS)) and checked(str(p))[0] is not None

    loose, inside, whole = "", [], False
    with ThreadPoolExecutor(2) as pool:
        for side, less, tried in ((s, *x) for s in _sides(d.args) for x in (("", want), *looser(want, said))):
            there = pool.submit(_on_phones, rt, tried) if side != COMPUTER else None
            here = file_search.find(tried, Path.home(), may) if side != PHONE else file_search.Found()
            phone = there.result() if there is not None else []
            if here.files or phone:
                loose = f"照你写的没有，不限{less}时" if less else ""
                if side and side != d.args.get("where"):
                    loose = f"{d.args['where']}上没有，在{side}上{loose}"
                whole = not tried.either
                break
    if data is not None and want.kind != "视频" and not _FILMED.search(f"{said} {name}"):
        # 运行录像拿任务当名字：上次问过同一份文件，录像会跟着对上
        others = [p for p in here.files if not p.is_relative_to(data / RECORDED)]
        here = replace(here, files=others) if others or phone else here
    if d.args.get("where") != PHONE and (loose or not (here.files or phone)):
        said_so = [*file_search.packed(want, Path.home(), may), *file_search.exported(want, Path.home(), may),
                   *file_search.written_inside(want, Path.home(), may)]
        inside = [p for p in said_so if p not in here.files][:INSIDE]
    elif d.args.get("where") != PHONE and len(here.files) + len(phone) <= FEW:
        guessed = want.kind and want.kind not in said.casefold()  # 种类是模型猜的，用户没说：不拿它筛
        free = replace(want, kind="") if guessed else want
        also = [*file_search.exported(free, Path.home(), may), *file_search.written_inside(free, Path.home(), may)]
        inside = [p for p in also if p not in here.files][:INSIDE]
    unnamed: list[Path] = []
    shots: list[Path] = []
    if want.kind == PICTURE and want.words and d.args.get("where") != PHONE and (
            loose or len(here.files) + len(phone) <= FEW):
        recent = _recent_pictures(want, may)  # 拍的照片名字多半是编号：认一认上面写的字
        said_on = [p for p in picture_text.saying(getattr(rt, "ocr", None), want.words, recent) if p not in here.files]
        inside = [*said_on, *(p for p in inside if p not in said_on)][:INSIDE]
        unnamed = recent[:UNNAMED]
        # 名字碰巧对上一两张，不等于就是他拍的那张：编号命名的也列出来一起认
        shots = [p for p in recent if _SHOT.fullmatch(p.stem) and p not in inside][:INSIDE] if here.files or phone else []
    # 有文件名对得上也照样列：「票」会先对上一堆发票、机票，他说的却是「出差票」那个文件夹
    folders = _folders(want, may) if want.kind and want.words and d.args.get("where") != PHONE else []
    if folders or inside or here.files or phone:
        unnamed = []
    elif not unnamed and want.words and not want.places and d.args.get("where") != PHONE:
        unnamed = _recent(want, may)
    lines = _bundled(here.files)
    lines += [(f.when, f"- {f.path}（在{f.device}上，{file_size(f.size)}，{_when(f.when)}）") for f in phone]
    locked = (f"\n{'、'.join(here.locked)}在电脑上收到的文件没有权限看。用户要的可能在那里时照实告诉他："
              f"{permissions.how_to_open(permissions.FILES, '再说一次就能找到')}" if here.locked else "")
    if want.places and d.args.get("where") != PHONE and not here.locked:
        locked = ("\n电脑上这个来源的文件夹程序已经整个翻过，" + ("收到的文件都在上面" if here.files else "没有收到的文件")
                  + "（聊天里没点开、没下载过的不会存到电脑上）：不用再自己一层层看文件夹，也不用打开那个软件找，照这个答")
    if unnamed:
        rows = "\n".join(_line(p)[1] for p in unnamed)
        return (f"找文件「{name}」：名字、里面写的字都对不上。最近的有这些，"
                f"按用户说的（哪来的、几号的、里面该有什么）认一认：\n{planner.as_data(rows)}\n"
                f"像的写 path 打开看是不是；看过两三个都不是、或者一个都不像，再告诉用户没找到，请他拖进聊天框{locked}")
    if not lines and not inside and not folders:
        return (f"找文件「{name}」：没有。时间、种类、从哪来的、几个字只对上一个，程序都放宽找过了，不用换着词再搜；"
                "知道它可能叫别的名字才再找一次，不然就用 finish 告诉用户没找到，"
                f"请他把文件拖进聊天框，在手机上的就用数据线接上手机{locked}")
    lines.sort(key=lambda x: -x[0])
    more = f"，只列最近的 {SHOWN} 个" if len(lines) > SHOWN else ""
    parts = [(f"{loose}名字对得上的有 {len(lines)} 个{more}" if whole else f"名字里只有其中一个词的有 {len(lines)} 个{more}",
              [x for _, x in lines[:SHOWN]])]
    parts.insert(1 if whole else 0, ("名字对不上、里面写着这几个字的（最像的先看）", [_line(p)[1] for p in inside]))
    parts.insert(0, ("名字对得上的文件夹（像的就用 pattern 列出来，里面的一起读）", folders))
    parts.append(("最近拍的照片，名字只是编号（用户说是拍的，更可能在这里，也打开看）", [_line(p)[1] for p in shots]))
    listed = "\n".join("\n".join([f"{head}：", *rows]) for head, rows in parts if rows)
    searched = "" if whole else "名字里几个词都对上的没有，程序已经放宽找遍了：" \
        "下面看着像的先打开看，都不是就别换词再搜，直接告诉用户没找到。"
    return (f"找文件「{name}」：{searched}\n{planner.as_data(listed)}\n"
            "对着用户说的挑（从哪来的、谁的、里面该有什么），读出来少了他说的东西就是找错了，换另一个。"
            "看得出是哪个就接着用它的完整路径（phone:// 开头的也照抄，读的时候会拷到电脑上）；好几个都像、"
            f"用户的话分不出来，就用 ask_user 让他挑，选项写文件名、在哪、什么时候的{locked}"
            + ("" if phone or folders or shots else _opened(rt, run, d, [*here.files, *inside])))


def read_phone(rt: Any, run: Any, d: Any) -> str:
    """手机上的文件：先拷到电脑再读。"""
    try:
        path = rt.phone_files.fetch(str(d.args["path"]))
    except Exception as e:  # noqa: BLE001 手机拔了、没给权限：说给模型听
        return f"read_file 失败：没从手机上拷过来（{e}）"
    return f"已经从手机拷到电脑：{path}（要发给用户、接着处理都用这个路径）\n" \
        + rt._read_local(run, replace(d, args={**d.args, "path": str(path)}))
