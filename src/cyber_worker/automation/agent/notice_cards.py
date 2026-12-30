"""助手的卡片 → 聊天软件能发的样子：一段 Markdown（各平台的渲染器再转成自己的格式）+ 图片 + 视频（本地路径）。

页面上的卡片（积木、拼图、列表、表格、视频分析、找到的片段、自动剪辑、改了的设置、挑选、写好的帖子、下载的文件）
在聊天软件里画不出来：字写成标题、列表、引用、表格，图片单独发（视频分析发网格图，序号和清单对得上），
视频发成片（平台放不下由渠道发封面加说明）。点开看大图、撤销这类只有页面上能做的，写一句「在电脑上的助手里看」。
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from cyber_worker.automation.media import library
from cyber_worker.engine.units import file_size

Snap = Callable[[dict], "str | None"]  # 卡片 → 照助手窗口画好的截图（路径）；画不了回 None

MAX_IMAGES = 20   # 一条结果最多带几张图（相册一组 10 张，两组）
LIST_MAX = 30     # 列表、分镜清单最多写几条，多的写「还有 N 条」
BAR = 8           # 条形图满格几块（绿色方块表情，手机上一行放得下）
BAR_CELL = "🟩"   # 和页面条形图同一个绿色；「▇」在聊天软件里是黑块
ON_PC = "在电脑上的助手里看"
ATTACH_MAX = 10   # 一条结果最多把几个文件本身发过去
UNDO_WORD = "撤销"  # 聊天软件里回「撤销 #编号」= 点卡片上的撤销（engine/notify 认这句）


class Media:
    """收集一条结果里的图和视频（去重、限量）。"""

    def __init__(self, video_dir: Path | None, capture_dir: Path | None):
        self.video_dir = Path(video_dir or "user_data/videos")
        self.capture_dir = Path(capture_dir or "user_data/captures")
        self.images: list[str] = []
        self.videos: list[str] = []
        self.attached: list[str] = []  # 要把文件本身发给用户的（下好的、交差时附上的）：只回到派活的那个会话
        self.dropped = 0
        self.left = 0  # 文件太多没发过去的个数
        self.pending: list[str] = []  # 收了还没在正文里放位置的图

    def flush(self) -> list[str]:
        """刚收的图在正文里占一段（![](<路径>) 一行一张）：推送时图出现在它在卡片上的位置。"""
        lines, self.pending = [f"![](<{p}>)" for p in self.pending], []
        return ["\n".join(lines)] if lines else []

    def add(self, path: Path | str | None) -> None:
        if not path:
            return
        p = str(path)
        if p in self.images:
            return
        if not Path(p).is_file():
            return
        if len(self.images) >= MAX_IMAGES:
            self.dropped += 1
            return
        self.images.append(p)
        self.pending.append(p)

    def video_image(self, rel: str) -> None:
        if rel:
            self.add(self.video_dir / rel)

    def pic(self, pics: list[dict], ref: object) -> None:
        """积木里的图引用 {pic: 序号} → 卡片 pics 里的那张。"""
        if not isinstance(ref, dict) or not isinstance(ref.get("pic"), int) or not 0 <= ref["pic"] < len(pics):
            return
        p = pics[ref["pic"]]
        root = self.capture_dir if p.get("store") == "captures" else self.video_dir
        self.add(root / str(p.get("image") or ""))


# 聊天软件画不出来的图形积木：有它们的卡片截成图发（和助手窗口一模一样），卡片里的字跟在图下面
GRAPHIC = {"stat", "bars", "table", "timeline", "kv", "columns"}


def _graphic(blocks: list) -> bool:
    return any(isinstance(b, dict) and (b.get("type") in GRAPHIC or _graphic(b.get("blocks") or []))
               for b in blocks)


SNAPPED_KINDS = ("settings", "post", "pick")  # 这几种卡片整张截图（字里画不出的样子：旧 → 新、帖子预览、挑视频的缩略图）


def needs_snap(c: dict) -> bool:
    """这张卡片要不要截图发：积木里有图形块、表格卡片、排成表格或大图卡片的列表；设置、帖子、找到的片段。"""
    kind, view = c.get("kind", "show"), c.get("view")
    if kind in SNAPPED_KINDS or (kind == "moments" and c.get("hits")):
        return True
    return kind == "show" and (view == "table" or (view == "blocks" and _graphic(c.get("blocks") or []))
                               or (view == "list" and c.get("layout") in ("table", "cards")))


def buttons_of(cards: list[dict]) -> list[dict]:
    """卡片上能在聊天软件里点的：「设置改了」的撤销（点了等于回「撤销 #编号」）。"""
    return [{"label": "撤销", "reply": f"{UNDO_WORD} #{c['id']}"} for c in cards
            if c.get("kind") == "settings" and c.get("undo") and not c.get("undone") and c.get("id")]


TONE_ICONS = {"note": "ℹ️", "tip": "💡", "important": "❗", "warning": "⚠️", "caution": "⛔"}


def _short(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _clock(t: float) -> str:
    h, rest = divmod(int(t or 0), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _more(n: int, shown: int, what: str = "条") -> list[str]:
    return ["", f"……还有 {n - shown} {what}，{ON_PC}"] if n > shown else []  # 空一行：不粘进列表最后一条


def _quote(text: str) -> str:
    return "\n".join("> " + x if x else ">" for x in str(text).split("\n"))


# ---------- 积木 ----------
def _items(items: list, ordered: bool, depth: int = 0) -> list[str]:
    out = []
    pad = "   " * depth
    for k, it in enumerate(items[:LIST_MAX], 1):
        mark = f"{k}." if ordered else "-"
        if isinstance(it, dict):
            head = " ".join(x for x in (f"**{it['title']}**" if it.get("title") else "", str(it.get("text") or "")) if x)
            out.append(f"{pad}{mark} {head}")
            if it.get("quote"):
                out.append(f"{pad}   > {it['quote']}")
            if it.get("items") and depth < 2:
                out += _items(it["items"], bool(it.get("ordered")), depth + 1)
        else:
            out.append(f"{pad}{mark} {it}")
    return out + ([pad + m for m in _more(len(items), LIST_MAX)] if depth == 0 else [])


def _cell(c: object, pics: list[dict], media: Media) -> str:
    if isinstance(c, dict):
        media.pic(pics, c)
        return "（图）"
    return str(c).replace("|", "｜").replace("\n", " ")


def blocks_md(blocks: list[dict], pics: list[dict], media: Media) -> list[str]:
    """积木 → Markdown 段落的列表。"""
    out: list[str] = []
    for b in blocks:
        t = b.get("type")
        if t in ("section", "columns"):
            if b.get("title"):
                out.append(f"#### {b['title']}")
            if b.get("note"):
                out.append(str(b["note"]))
            out += media.flush() + blocks_md(b.get("blocks") or [], pics, media)
        elif t == "heading":
            out.append(f"### {b.get('text', '')}")
        elif t == "text":
            out.append(str(b.get("text") or ""))
        elif t == "list":
            out.append("\n".join(_items(b.get("items") or [], bool(b.get("ordered")))))
        elif t == "callout":
            if b.get("title"):  # 有标题就用标题当标签，不再叠一个「小贴士」
                out.append(_quote(f"{TONE_ICONS.get(str(b.get('tone')), 'ℹ️')} **{b['title']}**：{b.get('text', '')}"))
            else:
                out.append(f"> [!{str(b.get('tone') or 'note').upper()}]\n" + _quote(str(b.get("text") or "")))
        elif t == "code":
            out.append(f"```{b.get('lang', '')}\n{b.get('text', '')}\n```")
        elif t == "quote":
            out.append(_quote(str(b.get("text") or "")) + (f"\n> —— {b['who']}" if b.get("who") else ""))
        elif t == "kv":
            out.append("\n".join(f"- **{k}**：{v}" for k, v in b.get("pairs") or []))
        elif t == "images":
            refs = b.get("images") or []
            for ref in refs:
                media.pic(pics, ref)
            caps = [f"- 图 {i}：{r['caption']}" for i, r in enumerate(refs, 1) if isinstance(r, dict) and r.get("caption")]
            out += media.flush()  # 标题和说明写在图后面：能带图片说明的平台（Telegram）就和图合成一条
            words = ([f"**{b['title']}**"] if b.get("title") else []) + caps
            if words:
                out.append("\n".join(words))
        elif t == "message":
            meta = [b.get("time"), b.get("likes") and f"👍 {b['likes']}", b.get("replies") and f"💬 {b['replies']}"]
            who = ("↳ " if b.get("reply") else "") + f"**{b.get('who', '')}**" + "".join(f" · {m}" for m in meta if m)
            text = (f"回复 @{b['to']}：" if b.get("to") else "") + str(b.get("text", ""))
            # 回复别人：引用在上、回的话在下（聊天软件里回复的样子）
            line = (f"{who}\n{_quote(str(b['quote']))}\n\n{text}" if b.get("quote")
                    else f"{who}\n{text}")  # 名字一行、话一行：和带引用的同一个样子
            for ref in b.get("images") or []:
                media.pic(pics, ref)
            out.append(line)
        elif t == "table":
            rows = b.get("rows") or []
            titles = [_cell(c, pics, media) for c in b.get("columns") or []] or [""] * max(len(r) for r in rows)
            cells = [[_cell(c, pics, media) for c in r] for r in rows]
            n = len(titles)
            lines = ["| " + " | ".join(titles) + " |", "|" + " --- |" * n]
            lines += ["| " + " | ".join((r + [""] * n)[:n]) + " |" for r in cells]
            out.append("\n".join(lines))
        elif t == "timeline":
            lines = []
            for s in b.get("steps") or []:
                if isinstance(s.get("image"), dict):
                    media.pic(pics, s["image"])
                head = " · ".join(x for x in (s.get("time"), f"**{s['title']}**" if s.get("title") else "") if x)
                lines.append(f"- {head}" + (f"：{s['text']}" if s.get("text") else ""))
            out.append("\n".join(lines))
        elif t == "stat":
            line = f"**{b.get('value', '')}**" + (f" {b['title']}" if b.get("title") else "")
            line += (f"（{b['delta']}）" if b.get("delta") else "") + (f"\n{b['note']}" if b.get("note") else "")
            out.append(line)
        elif t == "bars":
            bars = b.get("bars") or []
            top = max((x["value"] for x in bars), default=0) or 1
            lines = [f"**{b['title']}**"] if b.get("title") else []
            lines += [f"- {x['label']}　{BAR_CELL * max(1, round(x['value'] / top * BAR))} {x.get('text') or _num(x['value'])}"
                      for x in bars]
            out.append("\n".join(lines))
        elif t == "link":
            out.append(f"[{b.get('title') or b.get('url')}]({b.get('url', '')})")
        out += media.flush()  # 这一块里的图（消息配图、表格里的图）跟在它后面
    return [x for x in out if x.strip()]


def _num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


# ---------- 各种卡片 ----------
def _show(c: dict, media: Media) -> list[str]:
    view = c.get("view")
    head = [f"### {c['heading']}"] if c.get("heading") else []
    if view == "blocks":
        return head + blocks_md(c.get("blocks") or [], c.get("pics") or [], media)
    if view == "table":
        cols, cells = c.get("columns") or [], c.get("cells") or []
        n = max([len(cols), *(len(r) for r in cells)])
        cols = (cols + [""] * n)[:n]
        lines = ["| " + " | ".join(cols) + " |", "|" + " --- |" * n]
        lines += ["| " + " | ".join(str(x).replace("|", "｜") for x in (r + [""] * n)[:n]) + " |" for r in cells]
        return [*head, "\n".join(lines)]
    if view == "grid":
        lines = []
        for g in c.get("groups") or []:
            for it in g.get("items") or []:
                media.video_image(it.get("image", ""))
            shots = "、".join(str(it.get("n")) for it in g.get("items") or [])
            lines.append(f"- **{g.get('title', '')}**" + (f" {g['note']}" if g.get("note") else "")
                         + (f"（镜头 {shots}）" if shots else ""))
        return (head + ([f"**{c['title']}**"] if c.get("title") and not c.get("heading") else []) + media.flush()
                + ["\n".join(lines)])
    if view == "image":
        for im in c.get("images") or []:
            media.video_image(im.get("image", ""))
        caps = [f"- {im['caption']}" for im in c.get("images") or [] if im.get("caption")]
        return head + media.flush() + (["\n".join(caps)] if caps else [])
    rows = c.get("rows") or []  # list
    lines = []
    for r in rows[:LIST_MAX]:
        media.video_image(r.get("image", ""))
        if r.get("cover"):  # 视频编号（相对视频库的 文件夹/文件）：封面在同一个文件夹
            media.add(media.video_dir / Path(str(r["cover"])).parent / "cover.jpg")
        title = r.get("title") or ""
        if r.get("url"):
            title = f"[{title or r['url']}]({r['url']})"
        bits = [x for x in (r.get("time"), f"**{title}**" if title and not r.get("url") else title, r.get("text")) if x]
        lines.append("- " + " · ".join(bits) + (f"\n   {r['small']}" if r.get("small") else ""))
    return [*head, *media.flush(), "\n".join(lines + _more(len(rows), LIST_MAX))]


def _video(c: dict, media: Media) -> list[str]:
    """视频分析：网格图（格子上有序号和时间）+ 总结 + 分镜清单，序号和网格图对得上。"""
    shots = [s for s in c.get("shots") or [] if not s.get("repeat")]
    out = [f"### 分镜和文字稿：{c.get('title', '')}",
           f"{len(shots)} 个分镜 · {_clock(c.get('seconds') or 0)}"]
    for g in c.get("grids") or []:
        media.video_image(g)
    out += media.flush()
    summary = c.get("summary") or {}
    if summary.get("overall"):
        out.append(str(summary["overall"]))
    parts = summary.get("parts") or []
    if parts:
        out.append("\n".join(f"- **{_clock(p.get('start', 0))}–{_clock(p.get('end', 0))}** {p.get('text', '')}"
                             if "start" in p else f"- {p.get('text', '')}" for p in parts))
    lines = [f"{k}. `{_clock(s.get('start', 0))}` "
             + str(" / ".join(s.get("quotes") or []) or s.get("text")
                   or ("接上一段" if s.get("continued") else "没有说话")).replace("\n", " ")
             for k, s in enumerate(shots, 1)]
    # 分镜清单全写，收进引用（Telegram 里是可折叠引用，默认只露几行）；超过平台一条的上限由渲染按条拆成几段引用
    return [*out, "**分镜清单**", _quote("\n".join(lines))]


def _moments(c: dict, media: Media) -> list[str]:
    hits = c.get("hits") or []
    out = [f"### 在「{c.get('title', '')}」里找「{c.get('query', '')}」"]
    lines = []
    for h in hits:
        media.video_image(h.get("image", ""))
        line = f"- **{_clock(h.get('start', 0))}–{_clock(h.get('end', 0))}** {h.get('what', '')}"
        if h.get("said"):
            line += f"\n   > {h['said']}"
        lines.append(line)
    total = c.get("total")
    if total is not None and total > len(hits):
        return [*out, *media.flush(), "\n".join(lines), f"一共 {total} 处，这里是其中 {len(hits)} 处"]
    return [*out, *media.flush(), "\n".join(lines)]


def _edit(c: dict, media: Media) -> list[str]:
    folder = library.edits_root(media.video_dir) / str(c.get("id") or "")
    video = next(iter(sorted(folder.glob("*.mp4"))), None) if folder.is_dir() else None
    if video is not None:
        media.videos.append(str(video))
    before, after = c.get("duration") or 0, c.get("kept") or 0
    line = f"### 剪好了：{c.get('title', '')}\n{_clock(before)} → **{_clock(after)}**"
    counts = c.get("counts") or {}
    if counts:
        line += "\n" + "，".join(f"{k} {v} 处" for k, v in counts.items())
    return [line + f"\n剪了哪些地方{ON_PC}（核对剪了哪里）"]


def _settings(c: dict) -> list[str]:
    rows = []
    for r in c.get("rows") or []:
        change = (f"~~{r['before']}~~ → {r['after']}" if r.get("before") and r.get("after")
                  else r.get("after") or f"~~{r.get('before', '')}~~（去掉了）")
        rows.append(f"- **{r.get('label', '')}**：{change}")
    tail = "已撤销" if c.get("undone") else ""  # 能撤销的：消息下面有「撤销」按钮（buttons_of）
    return [f"**{c.get('title') or '设置改了'}**\n" + "\n".join(rows), *([tail] if tail else [])]


RES_TIERS = (144, 240, 360, 480, 720, 1080, 1440, 2160, 4320)  # 清晰度档位：和窗口里挑选卡片的 resLabel 一样
PICK_HINT = "回序号就行，可以挑几个，比如「1 3」"


def _res(w: int, h: int) -> str:
    line = max(min(w or h, h or w), max(w, h) * 9 / 16)
    return f"{min(RES_TIERS, key=lambda t: abs(t - line))}p" if line else ""


def pick_label(it: dict) -> str:
    """一个视频的小字：清晰度 · 时长 · 大小（同窗口的 PickList.label）。"""
    size = int(it.get("bytes") or 0)
    return " · ".join(x for x in (_res(int(it.get("width") or 0), int(it.get("height") or 0)),
                                   _clock(float(it["seconds"])) if it.get("seconds") else "",
                                   file_size(size) if size else "") if x)


def _pick(c: dict) -> list[str]:
    """网页里找到好几个视频：和窗口里的挑选卡片一样，视频 1、视频 2… 各带清晰度、时长、大小。"""
    items = c.get("items") or []
    where = f"在「{c['title']}」里" if c.get("title") else "在这个网页里"
    lines = [f"{k}. 视频 {k}" + (f"：{pick_label(it)}" if pick_label(it) else "") for k, it in enumerate(items, 1)]
    return [f"**{where}找到 {len(items)} 个视频**", "\n".join(lines), PICK_HINT]


def _post(c: dict) -> list[str]:
    out = [f"### 写好了，等你确认（审核第 {c.get('id')} 条）"]
    if c.get("title"):
        out.append(f"**{c['title']}**")
    if c.get("text"):
        out.append(_quote(c["text"]))
    if c.get("tags"):
        out.append(" ".join(f"#{t}" for t in c["tags"]))
    if c.get("media"):
        out.append(f"配了 {len(c['media'])} 个图片 / 视频，{ON_PC}")
    return out


# 卡片标题按内容：全是视频 / 全是图片就照直说，混在一起才叫文件
KIND_NAMES = {"video": "视频", "image": "图片", "audio": "音频"}


def kind_name(items: list[dict]) -> str:
    kinds = {it.get("kind") for it in items}
    return KIND_NAMES.get(str(next(iter(kinds))), "文件") if len(kinds) == 1 else "文件"


def _files(c: dict, media: Media, sent: bool) -> list[str]:
    """sent：这份正文回到派活的会话，文件本身跟着发过去，发过去的就不再列一遍。"""
    items, lines = c.get("items") or [], []
    for it in items:
        size = it.get("size") or 0
        path = str(it.get("path") or "")
        attach = it.get("status") == "done" and path and Path(path).is_file() and path not in media.attached
        if attach and len(media.attached) < ATTACH_MAX:
            media.attached.append(path)
            if sent:
                continue
        elif attach:
            media.left += 1
        lines.append(f"- {it.get('name', '')}" + (f"（{file_size(size)}）" if size >= 1 << 20 else ""))
    return [f"**{kind_name(items)}**", "\n".join(lines)] if lines else []


def body_of(answer: str, cards: list[dict], video_dir: Path | None = None,
            capture_dir: Path | None = None, sent: bool = False,
            snap: Snap | None = None) -> tuple[str, list[str], list[str], list[str]]:
    """回答 + 这次的卡片 → (Markdown 正文, 图片路径, 视频路径, 要把文件本身发过去的路径)。
    sent：给派活的那个会话的正文（文件本身会发过去，卡片上不再列）。
    snap：有图形积木的卡片截成图（和助手窗口一模一样），字跟在图下面；不给或画不了就全写成字。"""
    media = Media(video_dir, capture_dir)
    parts = [answer.strip()] if answer.strip() else []
    for c in cards:
        try:
            got = _snapped(c, media, snap, sent) if snap is not None and needs_snap(c) else None
            if got is None:
                got = _card(c, media, sent)
        except (KeyError, TypeError, ValueError, OSError):  # 一张卡片转不了不影响回答和别的卡片
            got = []
        parts += got + media.flush()  # 卡片里没单独放位置的图跟在这张卡片后面
    if media.dropped:
        parts.append(f"还有 {media.dropped} 张图，{ON_PC}")
    if media.left:
        parts.append(f"还有 {media.left} 个文件只在电脑上，{ON_PC}")
    return "\n\n".join(p for p in parts if p.strip()), media.images, media.videos, media.attached


def _snapped(c: dict, media: Media, snap: Snap, sent: bool) -> list[str] | None:
    """照助手窗口画好的截图 + 卡片里的字（不带图：图已经在截图里）。截不出来回 None。"""
    shot = snap(c)
    if not shot:
        return None
    media.add(shot)
    if c.get("kind") == "pick":  # 截图里已经有每个视频：下面只说怎么挑
        return [*media.flush(), PICK_HINT]
    words = Media(media.video_dir, media.capture_dir)
    return media.flush() + [x for x in _card(c, words, sent) if not x.startswith("![")]


def _card(c: dict, media: Media, sent: bool) -> list[str]:
    """一张卡片写成字（Markdown，图按位置写 ![](路径)）。"""
    kind = c.get("kind")
    if kind == "show":
        got = _show(c, media)
    elif kind == "video":
        got = _video(c, media)
    elif kind == "moments" and c.get("hits"):
        got = _moments(c, media)
    elif kind == "edit":
        got = _edit(c, media)
    elif kind == "settings":
        got = _settings(c)
    elif kind == "chat_shot":
        for k in range(len(c.get("pics") or [])):
            media.pic(c["pics"], {"pic": k})
        got = media.flush()
    elif kind == "pick":
        got = _pick(c)
    elif kind == "post":
        got = _post(c)
    elif kind == "files":
        got = _files(c, media, sent)
    else:
        got = []
    return got
