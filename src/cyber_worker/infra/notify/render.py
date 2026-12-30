"""各聊天软件的渲染器（renderer）：engine.markup 的文档树 → 这个平台认的格式，并按长度上限切成几条。

能力不同就降级（graceful degradation）：不认标题的写成加粗一行，不认表格的窄表放代码块、宽表一行一条，
不认代码块的逐行写，提示框写成「⚠️ 注意：…」。每个平台一个实例（TELEGRAM、DISCORD、FEISHU、DINGTALK、WECOM、PLAIN）。
"""
from __future__ import annotations

import html
import re
import time
from collections.abc import Callable
from contextlib import suppress

from cyber_worker.engine import markup as mk
from cyber_worker.engine.links import find_links
from cyber_worker.engine.notify import is_took_line
from cyber_worker.engine.ports.notify import Button, Notice
from cyber_worker.engine.voice import bubbles
from cyber_worker.engine.voice.humanize import STICKER_MARK

BODY_GAP = 0.6     # 回答发完，卡片正文前停多久
STICKER_GAP = 0.5  # 表情包前停多久（挑图比打字快）
WIDE = 44  # 表格超过这么多格宽（手机一屏）就不排等宽，改成一行一条
BULLETS = ("•", "◦", "▪")  # 和页面一样：一层实心圆点、二层空心、三层小方块
CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"  # 页面顶层编号画在小圆里；没有原生列表的平台用带圈数字
_TITLED = re.compile(r"^\*\*([^*]{1,30})\*\*\s*[:：]?\s*(.*)$", re.S)  # 「**名字**：说明」：名字一行、说明一行（页面 itemOf）


class Renderer:
    """通用 Markdown 输出；子类改能力开关或整段覆盖。limit：一条消息的上限（measure 量出来的长度）。"""
    limit = 4000
    headings = True
    lists = True
    fences = True
    quotes = True
    tables = "auto"  # gfm 原样 / auto 窄表代码块、宽表一行一条 / rows 一行一条
    bold, em, strike, code = "**", "*", "~~", "`"
    measure: Callable[[str], int] = staticmethod(len)

    # ---------- 行内 ----------
    def esc(self, text: str) -> str:
        return text

    def link(self, text: str, url: str) -> str:
        return f"[{self.esc(text)}]({url})"

    def inline(self, text: str) -> str:
        out = []
        for kind, t, url in mk.inline(text):
            if kind == "text":
                out.append(self.esc(t))
            elif kind == "link":
                out.append(self.link(t, url))
            else:
                mark = {"bold": self.bold, "em": self.em, "strike": self.strike, "code": self.code}[kind]
                out.append(f"{mark}{self.esc(t)}{mark}" if mark else self.esc(t))
        return "".join(out)

    def strong(self, text: str) -> str:
        return f"{self.bold}{self.esc(text)}{self.bold}" if self.bold else self.esc(text)

    # ---------- 块 ----------
    def heading(self, b: mk.Heading) -> str:
        if self.headings:
            return f"{'#' * min(b.level, 4)} {self.inline(b.text)}"
        return self.strong(mk.unmark(b.text))

    def list_(self, b: mk.ListBlock, depth: int = 0) -> str:
        lines = []
        pad = "   " * depth if self.lists else "  " * depth
        for k, it in enumerate(b.items):
            n = b.start + k
            if not b.ordered:
                mark = "-" if self.lists else BULLETS[min(depth, 2)]
            elif not self.lists and depth == 0 and n <= len(CIRCLED):
                mark = CIRCLED[n - 1]
            else:
                mark = f"{n}."
            lines.append(f"{pad}{mark} {self.item_text(it.text, pad + '   ')}")
            if it.quote:
                lines.append(self.item_quote(it.quote, pad + "   "))
            lines += [self.list_(sub, depth + 1) for sub in it.children]
        return "\n".join(lines)

    def item_text(self, text: str, pad: str) -> str:
        """条目的字。没有原生列表时「**名字**：说明」拆成两行：名字加粗、说明缩进到名字下面。"""
        m = None if self.lists else _TITLED.match(text)
        if not m or not m.group(2).strip():
            return self._rows(text, pad)
        return f"{self.strong(m.group(1))}\n{pad}{self._rows(m.group(2).strip(), pad)}"

    def _rows(self, text: str, pad: str) -> str:
        """条目里的几行：后面几行缩进到第一行的字下面。"""
        return f"\n{pad}".join(self.inline(x.strip()) for x in text.split("\n"))

    def item_quote(self, said: str, pad: str) -> str:
        """列表条目引用的原话：另起一行，缩进到条目字下面。"""
        if self.quotes and self.lists:
            return "\n".join(f"{pad}> {self.inline(x)}" for x in said.split("\n"))
        return f"{pad}「{self.inline(said)}」"

    def quote(self, b: mk.Quote) -> str:
        inner = "\n\n".join(self.block(x) for x in b.children)
        if b.alert:
            icon, name = mk.ALERTS[b.alert]
            inner = f"{icon} {self.strong(name)}：{inner}"
        if not self.quotes:
            return inner
        return "\n".join("> " + line if line else ">" for line in inner.split("\n"))

    def fenced(self, text: str, lang: str = "") -> str:
        if self.fences:
            return f"```{lang}\n{text}\n```"
        return "\n".join(f"{self.code}{self.esc(x)}{self.code}" if x.strip() and self.code else self.esc(x)
                         for x in text.split("\n"))

    def table(self, b: mk.Table) -> str:
        if self.tables == "gfm":
            n = len(b.head)
            rows = [b.head, ["---"] * n, *b.rows]
            return "\n".join("| " + " | ".join(self.inline(c) for c in r) + " |" for r in rows)
        if self.tables == "auto" and mk.table_width(b.head, b.rows) <= WIDE and not mk.has_wide(b.head, b.rows):
            return self.fenced(mk.aligned(b.head, b.rows))
        return self.table_rows(b)

    def table_rows(self, b: mk.Table) -> str:
        """一行一条：第一格加粗，后面「表头：值」。"""
        lines = []
        for r in b.rows:
            first = self.strong(mk.unmark(r[0])) if r else ""
            rest = "，".join(f"{self.esc(mk.unmark(h))}：{self.inline(c)}" for h, c in zip(b.head[1:], r[1:], strict=False) if c)
            bullet = "-" if self.lists else "•"
            lines.append(f"{bullet} {first}" + (f"　{rest}" if rest else ""))
        return "\n".join(lines)

    def rule(self) -> str:
        return "———"

    def block(self, b) -> str:
        if isinstance(b, mk.Heading):
            return self.heading(b)
        if isinstance(b, mk.ListBlock):
            return self.list_(b)
        if isinstance(b, mk.Quote):
            return self.quote(b)
        if isinstance(b, mk.Code):
            return self.fenced(b.text, b.lang)
        if isinstance(b, mk.Table):
            return self.table(b)
        if isinstance(b, mk.Rule):
            return self.rule()
        return "\n".join(self.inline(line) for line in b.text.split("\n"))

    def blocks(self, text: str) -> list[str]:
        out = []
        for b in mk.parse(text):
            for s in self.fitted(b):
                if s.strip():
                    out.append(s)
        return out

    def fitted(self, b) -> list[str]:
        """一块 → 一段或几段，每段不超过这个平台一条消息的上限。
        引用超长：按条拆成几段引用（格式和折叠都留着）；别的块超长：去掉格式按行切，不在标签中间断开。"""
        s = self.block(b)
        if self.measure(s) <= self.limit or isinstance(b, mk.Para):
            return [s]
        if isinstance(b, mk.Quote):
            pieces = [self.block(q) for q in split_quote(b, lambda q: self.measure(self.block(q)) <= self.limit)]
            if all(self.measure(x) <= self.limit for x in pieces):
                return pieces
        return [self.esc(PLAIN.block(b))]

    # ---------- 整条 ----------
    def render(self, text: str, title: str = "") -> list[str]:
        """正文 → 一条或几条消息（按块切，不在一块中间断开格式）。"""
        parts = ([self.strong(title)] if title else []) + self.blocks(text)
        return pack(parts, self.limit, self.measure)

    def buttons_text(self, buttons: tuple[Button, ...]) -> str:
        """画不了按钮的平台：写一句「回「1」「2」就行」（各项正文里已经列着）；只有省得打字的那种按钮时不写。"""
        if not (buttons := tuple(b for b in buttons if not b.quick)):
            return ""
        links = "".join(f"\n{self.esc(b.label)}：{self.esc(b.url)}" for b in buttons if b.url)
        return "回" + "".join(f"「{self.esc(b.reply)}」" for b in buttons if not b.url) + "就行" + links


def split_quote(b: mk.Quote, fits: Callable[[mk.Quote], bool]) -> list[mk.Quote]:
    """长引用按条拆成几段：一段里尽量多放，放不下就开新的一段；列表拆开后编号接着上一段数。"""
    units: list = []
    for child in b.children:
        if isinstance(child, mk.ListBlock):
            units += [mk.ListBlock(child.ordered, child.start + k, [it]) for k, it in enumerate(child.items)]
        else:
            units.append(child)
    out: list[list] = []
    for u in units:
        if out:
            trial = _joined([*out[-1], u])
            if fits(mk.Quote(trial, b.alert if len(out) == 1 else "")):
                out[-1].append(u)
                continue
        out.append([u])
    return [mk.Quote(_joined(group), b.alert if k == 0 else "") for k, group in enumerate(out)]


def _joined(units: list) -> list:
    """相邻的单条列表并回一个列表（编号接着）。"""
    out: list = []
    for u in units:
        last = out[-1] if out else None
        if (isinstance(u, mk.ListBlock) and isinstance(last, mk.ListBlock) and last.ordered == u.ordered
                and last.start + len(last.items) == u.start):
            out[-1] = mk.ListBlock(last.ordered, last.start, [*last.items, *u.items])
        else:
            out.append(u)
    return out


def pack(parts: list[str], limit: int, measure: Callable[[str], int] = len) -> list[str]:
    """几块拼成几条消息，每条不超过 limit；单块超长按行切，再不行按字切。"""
    out: list[str] = []
    cur = ""
    for part in parts:
        for piece in _cut(part, limit, measure):
            joined = f"{cur}\n\n{piece}" if cur else piece
            if measure(joined) <= limit:
                cur = joined
            else:
                if cur:
                    out.append(cur)
                cur = piece
    if cur:
        out.append(cur)
    return out


def _cut(text: str, limit: int, measure: Callable[[str], int]) -> list[str]:
    if measure(text) <= limit:
        return [text]
    out, cur = [], ""
    for line in text.split("\n"):
        while measure(line) > limit:  # 一行都放不下：按字切
            k = limit
            while k > 1 and measure(line[:k]) > limit:
                k = int(k * 0.9)
            out.append(line[:k])
            line = line[k:]
        joined = f"{cur}\n{line}" if cur else line
        if measure(joined) <= limit:
            cur = joined
        else:
            out.append(cur)
            cur = line
    if cur:
        out.append(cur)
    return out


class Plain(Renderer):
    """纯文本：没有任何标记（兜底，也给只认文字的渠道）。"""
    headings = lists = fences = quotes = False
    tables = "auto"
    bold = em = strike = code = ""

    def link(self, text: str, url: str) -> str:
        return url if text == url else f"{text}（{url}）"

    def heading(self, b: mk.Heading) -> str:
        return f"【{mk.unmark(b.text)}】"

    def fenced(self, text: str, lang: str = "") -> str:
        return text


_LEAD = re.compile(r"^\*\*[^*\n]+\*\*[：:]?$")  # 单独一行的加粗字：当小标题用


class TelegramHtml(Renderer):
    """Telegram Bot API 的 HTML（parse_mode=HTML）：b / i / s / code / pre / a / blockquote（长的用可折叠引用）。
    一条消息 4096 字，图片说明 1024 字。"""
    limit = 4096
    lists = False
    FOLD = 300  # 引用超过这么长就折叠（expandable blockquote）

    def esc(self, text: str) -> str:
        return html.escape(text, quote=False)

    def link(self, text: str, url: str) -> str:
        return f'<a href="{html.escape(url)}">{self.esc(text)}</a>'

    def bare_links(self, text: str) -> str:
        """光秃秃的网址自己标成链接，到中文、全角标点就停：交给 Telegram 自己认，会把后面的「，把第」也吞进去。"""
        out, at = [], 0
        for start, end, url in find_links(text):
            out += [self.esc(text[at:start]), self.link(text[start:end], url)]
            at = end
        out.append(self.esc(text[at:]))
        return "".join(out)

    def inline(self, text: str) -> str:
        out = []
        for kind, t, url in mk.inline(text):
            if kind == "link":
                out.append(self.link(t, url))
            elif kind == "text":
                out.append(self.bare_links(t))
            else:
                tag = {"bold": "b", "em": "i", "strike": "s", "code": "code"}.get(kind)
                out.append(f"<{tag}>{self.esc(t)}</{tag}>" if tag else self.esc(t))
        return "".join(out)

    def strong(self, text: str) -> str:
        return f"<b>{self.bare_links(text)}</b>"

    def heading(self, b: mk.Heading) -> str:
        return f"<b>{self.inline(b.text)}</b>"

    def quote(self, b: mk.Quote) -> str:
        inner = "\n\n".join(self.block(x) for x in b.children)
        if b.alert:
            icon, name = mk.ALERTS[b.alert]
            inner = f"{icon} <b>{name}</b>：{inner}"
        fold = " expandable" if len(inner) > self.FOLD else ""
        return f"<blockquote{fold}>{inner}</blockquote>"

    def item_quote(self, said: str, pad: str) -> str:
        return f"<blockquote>{self.inline(said)}</blockquote>"

    def fenced(self, text: str, lang: str = "") -> str:
        cls = f' class="language-{html.escape(lang)}"' if lang else ""
        return f"<pre><code{cls}>{self.esc(text)}</code></pre>"

    def table_rows(self, b: mk.Table) -> str:
        return "\n".join("• " + (f"<b>{self.esc(mk.unmark(r[0]))}</b>" if r else "")
                         + ("　" + "，".join(f"{self.esc(mk.unmark(h))}：{self.inline(c)}"
                                             for h, c in zip(b.head[1:], r[1:], strict=False) if c) if len(r) > 1 else "")
                         for r in b.rows)

    def rule(self) -> str:
        return "—————"

    def blocks(self, text: str) -> list[str]:
        """紧凑排版：说同一件事的挨着，换一件事空一行。标题（含单独一行的加粗字）、「：」结尾引出下面的话，紧贴下面的内容；
        引用框本身有边框，和前后的字之间不再空一行；最后那行用时总是空一行。别的块之间（列表后面另起的话也是）照常空一行。"""
        out: list[str] = []
        tight = False  # 下一块紧贴上一块
        for b in mk.parse(text):
            *before, s = self.fitted(b) or [""]
            out += [x for x in before if x.strip()]  # 拆开的长引用：前几段各自成块
            if not s.strip():
                continue
            quote = isinstance(b, mk.Quote)
            if isinstance(b, mk.Para) and is_took_line(b.text):  # 用时不是正文：不管上面是什么都空一行
                tight = False
            if out and (tight or quote) and self.measure(out[-1] + "\n" + s) <= self.limit:  # 拼上会超长就照常分开
                out[-1] += "\n" + s
            else:
                out.append(s)
            tight = quote or isinstance(b, mk.Heading) or (
                isinstance(b, mk.Para) and bool(_LEAD.match(b.text) or b.text.rstrip("* ").endswith(("：", ":"))))
        return out

    def render(self, text: str, title: str = "") -> list[str]:
        parts = self.blocks(text)
        if title:  # 标题管整条消息，和正文空一行；正文里的小标题照旧紧贴它下面的内容
            parts = [self.strong(title), *parts]
        return pack(parts, self.limit)  # Telegram 按去掉标签后的字数算；这里连标签一起量，宁可短不超


class Discord(Renderer):
    """Discord Markdown：标题、列表、引用、代码块都认，不认表格；一条 2000 字。"""
    limit = 2000
    tables = "auto"


class Feishu(Renderer):
    """飞书卡片（JSON 2.0）的 markdown 组件：标题、列表、引用、代码块、分割线都认；表格用一行一条更稳。"""
    limit = 9000
    tables = "rows"

    def rule(self) -> str:
        return "---"


class DingTalk(Renderer):
    """钉钉机器人 Markdown：标题、加粗、斜体、链接、引用、有序 / 无序列表；不认代码块、删除线、表格。"""
    limit = 4500
    fences = False
    strike = ""
    code = ""
    tables = "rows"

    def list_(self, b: mk.ListBlock, depth: int = 0) -> str:
        # 钉钉的嵌套列表常挤成一行：下一层用全角空格缩进 + 小圆点，当普通行写
        lines = []
        for k, it in enumerate(b.items):
            mark = f"{b.start + k}." if b.ordered else "-"
            lines.append(("　" * depth + ("◦ " if depth else f"{mark} ")) + self.inline(it.text))
            if it.quote:
                lines.append("　" * (depth + 1) + f"「{self.inline(it.quote)}」")
            lines += [self.list_(sub, depth + 1) for sub in it.children]
        return "\n".join(lines)


class WeCom(Renderer):
    """企业微信群机器人 markdown：标题、加粗、链接、行内代码、引用；不认列表、代码块、表格。上限 4096 字节（UTF-8）。"""
    limit = 4000
    lists = False
    fences = False
    em = strike = ""
    tables = "rows"
    measure = staticmethod(lambda s: len(s.encode("utf-8")))


PLAIN = Plain()
TELEGRAM = TelegramHtml()
DISCORD = Discord()
FEISHU = Feishu()
DINGTALK = DingTalk()
WECOM = WeCom()


class Chunk(str):
    """一条消息的字。pause：发之前停几秒（第二个气泡起，像在打下一条）；start：一个新气泡的开头（飞书另起一张卡片）。"""
    pause: float
    start: bool

    def __new__(cls, text: str, pause: float = 0.0, start: bool = False) -> Chunk:
        obj = super().__new__(cls, text)
        obj.pause, obj.start = pause, start
        return obj


def pause_of(what: object) -> float:
    return float(getattr(what, "pause", 0.0))


def pace(what: object, typing: Callable[[], object] | None = None) -> None:
    """发这条字之前停一下；typing：平台的「正在输入」（有的话先亮出来）。"""
    wait = pause_of(what)
    if wait <= 0:
        return
    if typing is not None:
        with suppress(Exception):  # 「正在输入」没亮出来不影响发消息
            typing()
    time.sleep(wait)


def sequence(notice: Notice, renderer: Renderer, body: str | None = None,
             titled: bool = True) -> list[tuple[str, object]]:
    """一条推送 → 按先后要发的几样：("text", 一条消息的字) / ("images", [图]) / ("sticker", 表情包路径)
    / ("videos", [视频]) / ("files", [文件])。
    图在正文里的位置照原样（![](路径) 占一行）；没写进正文的图（录像缩略图）、视频、文件放最后。标题跟第一条字。"""
    out: list[tuple[str, object]] = []
    title = notice.title if titled else ""  # titled=False：平台自己画标题栏（飞书、钉钉）
    for k, said in enumerate(notice.bubbles):  # 回答：一条一个气泡，第二条起前面停一下（像在打下一条）
        if said == STICKER_MARK:  # 表情包的位置：单独一条图，不套气泡
            if notice.sticker:
                out.append(("sticker", Chunk(notice.sticker, STICKER_GAP if k else 0.0, start=True)))
            continue
        for j, chunk in enumerate(renderer.render(mk.without_images(said), title)):
            out.append(("text", Chunk(chunk, bubbles.gap(said) if k and not j else 0.0, start=not j)))
            title = ""
    first_body = True
    for seg in mk.split_images(notice.markdown if body is None else body):
        if isinstance(seg, list):
            out.append(("images", seg))
            continue
        for chunk in renderer.render(seg, title):
            # 回答后面的正文（卡片转来的）另起一条
            out.append(("text", Chunk(chunk, BODY_GAP, start=True) if notice.bubbles and first_body else chunk))
            title = ""
            first_body = False
    if title:  # 一个字都没有：标题单独一条
        out.insert(0, ("text", renderer.strong(title)))
    placed = {p for kind, ps in out if kind == "images" and isinstance(ps, list) for p in ps}
    extra = [x for x in notice.pictures if x not in placed]
    if extra:
        out.append(("images", extra))
    if notice.videos:
        out.append(("videos", list(notice.videos)))
    if notice.files:
        out.append(("files", list(notice.files)))
    return out


def last_text(seq: list[tuple[str, object]]) -> int:
    """最后一条字在第几样（按钮挂在它上面）；没有字回 -1。"""
    return max((i for i, (kind, _) in enumerate(seq) if kind == "text"), default=-1)


def plain(notice: Notice) -> str:
    """纯文本：标题一行，正文、链接各一行。"""
    lines = [notice.title] if notice.title else []
    body = "\n\n".join(PLAIN.blocks(mk.without_images(notice.whole))) if notice.whole else ""
    if body:
        lines.append(body)
    if notice.link:
        lines.append(notice.link)
    return "\n".join(lines)
