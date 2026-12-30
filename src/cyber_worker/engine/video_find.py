"""在分析过的视频里找片段（video moment retrieval）：用户随口描述一段（记不清也行），从视频分析的结果里找出来。

用户的问法千变万化（第一次出现在哪、前两处、全部找出来、出现了几次、他头发什么颜色、好像是吵完架她在雨里说了句……），
都拆成同一个结构化查询（Query，模型按用户的话填）：
  找什么（what）+ 几条可选线索（大概说了什么 said、画面什么样 looks、在哪件事之后 / 之前 after / before、视频的哪一段 span）
  + 怎么挑（order：最像的 match / 按时间 time，from_end 从后往前）+ 要几个（count，全部 = -1；tally 只要个数）
  + 找到以后还要对着画面回答的问题（ask）。
程序照着查（排序、截取、数数都是代码做，不让模型数）：
  1. 召回：台词按时间分批给模型挑对得上的；要按时间挑、要全部、要个数，或者描述的是画面时，再一张张看网格图挑画面对得上的；
  2. 核对：候选的台词和分镜图给模型确认是不是。最像的：按分数核对前几个；按时间：从头（或从尾）一个个核对，够数就停；
     全部 / 个数：画面向量挑的和网格图里看到的合在一起，都核对（向量按长相找，「在发生什么」要看图才知道）；
  3. 有 ask：挑出来的镜头带图交给模型回答。
不重新分析视频，只用分析时留下的东西（brief.json 里的镜头、网格图、分镜图）。都不像就是空的（不硬凑）。
读图片的函数由调用方给（这层不碰文件）。
"""
from __future__ import annotations

import io
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

PROMPT = Path(__file__).parent / "prompts" / "video_find.md"
BATCH_CHARS = 16000  # 台词一次给模型看这么多字（按字数切批：一个长镜头的话可能就有几千字）
LINE_MAX = 160      # 列结果时一个镜头的台词给这么多字
PIECE, OVERLAP = 300, 40  # 长台词切成一块块（chunking），前后块重叠这么多字，句子不会正好被切断
VERIFY_TEXT = 3000  # 核对、回答时一个镜头的台词最多给这么多字（一镜到底的讲话，要找的那句可能在很后面）
VERIFY_MAX = 6      # 找最像的：最多核对几个候选
VERIFY_SHEET = 6    # 只按画面核对时，一次给模型看这么多个镜头（一张张分开给，分别回答）
EVERY_SHOT = 90     # 要画面里的每一处、镜头不超过这么多：不先挑候选，每个镜头都核对（挑候选会漏，漏多漏少还看描述怎么写）
VERIFY_ALL = 40     # 按时间：最多核对几个候选
FOUND_RULE = 4      # 找全的结果是按第几版做法找的：做法改了就加 1，以前存的不再沿用
KEEP = 3            # 找最像的：默认给几个
ALL_MAX = 100       # 要全部 / 个数：最多列几个
CUT_GAP = 1.0       # 剪成一条时：两个镜头隔不到这么多秒才连着剪，中间没找到的不带上
SPAN_GAP = 15.0     # 前后两个找到的镜头隔不到这么多秒，算同一段（一次出场）
ASK_SHOTS = 4       # 回答 ask 时最多看几个镜头
PASS = 0.5          # 核对后分数到这么高才算找到
CANDIDATES = 24     # 画面向量挑出前这么多个，拼一张网格给大模型看一次
EXPAND_ROUNDS = 4   # 要全部 / 个数：拿确认过的画面再找像的，最多再看几轮
ASK_SECONDS = 180
DOING_SPANS = 8     # 要知道每处在干嘛：最多看这么多段（一段看一次）
DOING_SHOTS = 4     # 看一段时最多给这么多张分镜图（均匀挑）


@dataclass(frozen=True)
class Query:
    """结构化查询：用户随口一问，模型按这个格式填（Query.of 把模型给的参数整理干净）。"""
    what: str                              # 找什么：人、东西、事，或者一段大概的描述
    said: str = ""                         # 大概说了什么（大意，不要求原话）
    looks: str = ""                        # 画面什么样
    after: str = ""                        # 在哪件事之后
    before: str = ""                       # 在哪件事之前
    span: tuple[float, float] = (0.0, 1.0)  # 视频的哪一段：0 = 开头，1 = 结尾（「后半段」= 0.5–1）
    time: tuple[float, float] | None = None  # 只在这几秒到几秒之间找（「0:00 到 0:10」）；和它沾边的镜头都算
    order: str = "match"                   # match 最像的在前 / time 按时间
    from_end: bool = False                 # 按时间时从后往前数（最后一次、倒数第二次）
    count: int = 0                         # 要几个：0 = 默认（最像的 KEEP 个、按时间 1 个），-1 = 全部
    tally: bool = False                    # 只要出现了几次
    ask: str = ""                          # 找到以后对着画面还要回答的问题（「他头发什么颜色」）
    look_in: str = ""                      # 去哪找：picture 画面（长相、出现、穿着、动作）/ words 台词 / both；空 = 按线索定
    en: str = ""                           # 要找的画面用英文写一句（本机画面搜索只认英文）：a man with green hair
    doing: bool = False                    # 用户要知道找到的每一处在干嘛、发生了什么（逐段看画面写一句）

    @classmethod
    def of(cls, args: dict) -> Query:
        def text(k: str) -> str:
            return str(args.get(k) or "").strip()[:200]

        def num(v, default: float) -> float:
            try:
                return min(1.0, max(0.0, float(v)))
            except (TypeError, ValueError):
                return default
        span = args.get("span") if isinstance(args.get("span"), list | tuple) else []
        lo, hi = (num(span[0], 0.0), num(span[1], 1.0)) if len(span) == 2 else (0.0, 1.0)
        time = args.get("time")
        raw = args.get("count", 0)
        count = -1 if str(raw).strip().lower() in ("all", "全部") or _signed(raw) < 0 else _int(raw)
        return cls(what=text("what") or text("query"), said=text("said"), looks=text("looks"), after=text("after"),
                   before=text("before"), span=(min(lo, hi), max(lo, hi)),
                   time=(float(time[0]), float(time[1])) if isinstance(time, list | tuple) and len(time) == 2 else None,
                   order="time" if text("order") == "time" else "match", from_end=bool(args.get("from_end")),
                   count=count, tally=bool(args.get("tally")), ask=text("ask"),
                   look_in=text("look_in") if text("look_in") in ("picture", "words", "both") else "", en=text("en"),
                   doing=bool(args.get("doing")))

    def in_words(self) -> bool:
        """台词总是看：一次就看完、便宜，找到的还要核对；画面上的东西（截图、字幕、招牌）主播也常念出来，
        只看画面会漏掉（「更早的截图里写的是多少小时」：画面里的，也是说出来的）。"""
        return True

    def in_pictures(self) -> bool:
        """一上来就要看画面：只在画面里（picture），或者描述了画面长什么样。「都找」（both）先查台词，
        台词找不到再看网格图（便宜的先来：一张张网格图都要给模型看，实测多花四十来秒，答案常常台词里就有）。"""
        return self.look_in == "picture" or bool(self.looks)

    def in_pictures_too(self) -> bool:
        """分镜里没找到时，值不值得把整个视频的画面再看一遍：只在台词里的就不用。"""
        return self.look_in != "words" and not (self.said and not self.looks)

    def want(self) -> int:
        if self.count:
            return ALL_MAX if self.count < 0 else min(self.count, ALL_MAX)
        return 1 if self.order == "time" else KEEP

    def needs_all(self) -> bool:
        """要把能找的都找出来（召回优先）：按时间挑、要全部、要个数。"""
        return self.order == "time" or self.count < 0 or self.tally

    def describe(self) -> str:
        parts = [f"要找的：{self.what}"]
        parts += [f"{k}：{v}" for k, v in (("大概说了", self.said), ("画面", self.looks), ("在这之后", self.after),
                                          ("在这之前", self.before)) if v]
        return "；".join(parts)


def _signed(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _int(v) -> int:
    try:
        return max(0, int(float(v)))
    except (TypeError, ValueError):
        return 0


@dataclass
class Hit:
    shot: int          # 镜头号（和网格图、查看器里的编号一样）
    start: float
    end: float
    what: str          # 画面里发生了什么（核对时模型写的）
    said: str          # 这段说的话
    image: str         # 分镜图路径（brief.json 里记的）
    score: float


@dataclass
class Result:
    hits: list[Hit] = field(default_factory=list)  # 按用户要的顺序（按时间的就按时间）
    total: int | None = None                       # 一共出现几次（都核对了才知道）
    answer: str = ""                               # ask 的回答
    notes: list[str] = field(default_factory=list)  # 线索没用上的原因（「吵架那段没找到，整部视频里找了」）
    described: int = 0                             # 这次看画面补写了「在干嘛」的段数（找全的结果要再存一次）

    def spans(self) -> list[tuple[float, float, list[Hit]]]:
        """按时间把找到的镜头连成一段段（前后隔不到 SPAN_GAP 秒算一段，就是「一次出场」）：[(开始, 结束, 这段的镜头)]。"""
        return self._joined(SPAN_GAP)

    def pieces(self) -> list[tuple[float, float]]:
        """剪成一条要用的几段：只有找到的镜头，挨着的才连起来。"""
        return [(a, b) for a, b, _ in self._joined(CUT_GAP)]

    def _joined(self, gap: float) -> list[tuple[float, float, list[Hit]]]:
        out: list[tuple[float, float, list[Hit]]] = []
        for h in sorted(self.hits, key=lambda h: h.start):
            if out and h.start - out[-1][1] <= gap:
                start, end, group = out[-1]
                out[-1] = (start, max(end, h.end), [*group, h])
            else:
                out.append((h.start, h.end, [h]))
        return out


def _clock(seconds: float) -> str:
    h, rest = divmod(int(seconds or 0), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _scores(raw, valid: set[int]) -> dict[int, float]:
    """{"hits": [{"shot": N, "score": x}]} → {N: x}，只认存在的镜头号。"""
    out: dict[int, float] = {}
    for h in (raw or {}).get("hits") or [] if isinstance(raw, dict) else []:
        try:
            n, s = int(h.get("shot")), float(h.get("score", 0.5))
        except (AttributeError, TypeError, ValueError):
            continue
        if n in valid and s > 0:
            out[n] = max(out.get(n, 0.0), min(1.0, s))
    return out


def embed_shots(shots: list[dict], read: Callable[[str], bytes | None], embed) -> dict[int, np.ndarray]:
    """每个镜头（不算切回来的）的分镜图算一个画面向量：{镜头号: 向量}。embed：ImageTextEmbedder。"""
    numbers, pics = [], []
    for r in shots:
        if r.get("repeat") or r.get("index") is None or int(r["index"]) in numbers:
            continue
        if img := read(r.get("image") or ""):
            numbers.append(int(r["index"]))
            pics.append(img)
    return dict(zip(numbers, embed.images(pics), strict=True)) if pics else {}


def find(llm: LLM, query: Query | str, shots: list[dict], grids: list[str], read: Callable[[str], bytes | None],
         progress: Callable[[float, str], None] = lambda pct, stage: None,
         stop: Callable[[], bool] = lambda: False, vectors: dict[int, np.ndarray] | None = None, embed=None,
         found: dict | None = None, context: str = "", compose: Callable[..., Image.Image] | None = None) -> Result:
    """shots：brief.json 的 shots（按时间，画面切回来的行 repeat）；grids：网格图路径；read(路径) → 图片字节。
    vectors + embed：每个镜头的画面向量和图文向量模型（有就先用它挑候选，大模型只看候选拼的一张网格；没有就一张张看网格图）。
    found：这个视频里找全过的 {找什么: 全部镜头}（调用方留着）：接着问同一个（第一次在哪、列个表、给我看看）直接从里面挑，
    不重找，几秒就答、前后一致；这次找全了也存进去。
    compose：把几张镜头图拼成一张带镜头号的网格图（automation/vision/grid_image.compose，接线时给）；用 embed 挑候选时要有。"""
    if embed is not None and compose is None:
        raise ValueError("用 embed 挑候选要给 compose（拼候选网格图）")
    q = Query(what=query) if isinstance(query, str) else query
    system = Message("system", PROMPT.read_text(encoding="utf-8"))
    rows = merge_cutbacks(shots)
    if not rows or not q.what:
        return Result()
    out = Result()
    total = max(float(r.get("end") or r.get("start") or 0) for r in rows.values()) or 1.0
    valid = {n for n, r in rows.items() if q.span[0] * total <= float(r.get("start") or 0) <= q.span[1] * total}
    if q.time is not None:
        lo, hi = q.time
        valid = {n for n in valid if float(rows[n].get("start") or 0) < hi
                 and float(rows[n].get("end") or rows[n].get("start") or 0) > lo}

    # 「在哪件事之后 / 之前」：先找到那件事（最像的一处），只在它后面 / 前面找
    for anchor, after in ((q.after, True), (q.before, False)):
        if not anchor or stop():
            continue
        got = _locate(llm, system, Query(what=anchor), rows, valid, grids, read, lambda p, s: None, stop)  # 没有英文：看网格图
        if not got:
            out.notes.append(f"没找到「{anchor}」那段，没按它前后限定")
            continue
        edge = got[0].end if after else got[0].start
        valid = {n for n in valid if (float(rows[n].get("start") or 0) >= edge if after
                                      else float(rows[n].get("start") or 0) < edge)}
    if not valid:
        progress(1.0, "")
        return out

    key = (q.en or q.what).strip().lower()
    known = found.get(key) if found is not None and not (q.after or q.before) else None
    if known is not None:  # 找全过：直接挑，按这次要的顺序
        hits = [h for h in known if h.shot in valid]
        hits = (sorted(hits, key=lambda h: h.start, reverse=q.from_end) if q.order == "time"
                else sorted(hits, key=lambda h: (-h.score, h.start)))
        progress(0.9, "")
    else:
        hits = _locate(llm, system, q, rows, valid, grids, read, progress, stop, vectors, embed, compose)
        if stop():
            return Result()
        if found is not None and (q.tally or q.count < 0) and not (q.after or q.before) and q.span == (0.0, 1.0) \
                and q.time is None:
            found[key] = hits
    if q.tally or q.count < 0:  # 要个数 / 全部：都列出来（按时间）
        out.total = len(hits)
        out.hits = sorted(hits, key=lambda h: h.start)[:ALL_MAX]
    else:
        out.hits = hits[:q.want()]
    if q.doing and out.hits and not stop():
        progress(0.92, "看每段在干嘛")
        out.described = _describe(llm, system, q, out, read, stop)
    if q.ask and out.hits and not stop():
        progress(0.95, "看画面回答")
        out.answer = _answer(llm, system, q, rows, out.hits[:ASK_SHOTS], read, context)
    progress(1.0, "")  # 做完了：进度条满，不再写「正在……」
    return out


def _locate(llm: LLM, system: Message, q: Query, rows: dict[int, dict], valid: set[int], grids: list[str],
            read: Callable[[str], bytes | None], progress: Callable[[float, str], None],
            stop: Callable[[], bool], vectors: dict[int, np.ndarray] | None = None, embed=None,
            compose: Callable[..., Image.Image] | None = None) -> list[Hit]:
    """召回 + 核对，按 q 要的顺序排好（不截取）。"""
    found: dict[int, float] = {}

    def keep(more: dict[int, float]) -> None:
        for n, s in more.items():
            found[n] = max(found.get(n, 0.0), s)

    want = q.describe()
    heard: set[int] = set()  # 台词里对上的镜头：核对时按说的话核对，画面不像也不丢（画面上的东西常被念出来）
    every = q.tally or q.count < 0  # 要全部 / 个数
    seen_only = every and q.look_in == "picture"  # 要的是画面里的每一处：只在话里提到、画面认不出的不算
    each = seen_only and len(valid) <= EVERY_SHOT  # 每个镜头都按画面核对：不用先从台词、网格图里挑
    # 1. 台词
    spoken = [n for n in sorted(valid) if (rows[n].get("text") or "").strip()] if q.in_words() and not each else []
    batches = _batches([(n, rows[n]) for n in spoken])
    for k, batch in enumerate(batches):
        if stop():
            return []
        lines = "\n".join(batch)
        ask = f"{want}\n\n下面是一部分镜头里说的话。哪些镜头的台词对得上（意思对上就算，不要求原话）？" \
              f'回答 {{"hits": [{{"shot": 镜头号, "score": 0到1}}]}}，没有就 {{"hits": []}}。\n\n{lines}'
        got = _scores(ask_json(llm, [system, Message("user", ask)], max_seconds=ASK_SECONDS), valid)
        heard.update(got)
        keep(got)
        progress(0.2 * (k + 1) / len(batches), "看台词")

    def grids_pass(base: float) -> None:
        for k, path in enumerate(grids):
            if stop():
                return
            img = read(path)
            if img:
                ask = (f"{want}\n\n这是视频的一张网格图，每格是一个镜头，左上角是镜头号、右下角是开始时间。"
                       f'哪些格子的画面对得上？回答 {{"hits": [{{"shot": 镜头号, "score": 0到1}}]}}，没有就 {{"hits": []}}。')
                keep(_scores(ask_json(llm, [system, Message("user", ask, (img,))], max_seconds=ASK_SECONDS), valid))
            progress(base + 0.4 * (k + 1) / len(grids), f"看网格图 {k + 1} / {len(grids)}")

    looked: set[int] = set()   # 拼进候选网格给大模型看过的
    confirmed: set[int] = set()  # 候选网格里大模型说对得上的

    def ask_grid(numbers: list[int]) -> set[int]:
        """这几个镜头拼一张网格（角标 = 镜头号），大模型看一次：对得上的。"""
        looked.update(numbers)
        pics = [Image.open(io.BytesIO(b)) for n in numbers if (b := read(rows[n].get("image") or ""))]
        if not pics:
            return set()
        shown = [n for n in numbers if read(rows[n].get("image") or "")]
        sheet = compose(pics, shown, times=[float(rows[n].get("start") or 0) for n in shown])
        buf = io.BytesIO()
        sheet.save(buf, "JPEG", quality=85)
        ask = (f"{want}\n\n这是从视频里挑出来的几个镜头拼成的网格图，每格左上角是镜头号、右下角是开始时间。"
               f'哪些格子的画面对得上？回答 {{"hits": [{{"shot": 镜头号, "score": 0到1}}]}}，没有就 {{"hits": []}}。')
        got = _scores(ask_json(llm, [system, Message("user", ask, (buf.getvalue(),))], max_seconds=ASK_SECONDS),
                      set(shown))
        got = {n: s for n, s in got.items() if s >= PASS}
        keep(got)
        confirmed.update(got)
        return set(got)

    def picture_pass(base: float) -> None:
        """按文字找图：画面向量挑出最像的几个，拼一张网格给大模型看一次；要全部 / 个数时，拿确认过的画面再找像的，
        直到一轮里没有新的。"""
        pool = [n for n in valid if n in vectors]
        sims = np.stack([vectors[n] for n in pool]) @ embed.text(q.en)
        order = [pool[i] for i in np.argsort(-sims)]
        new = ask_grid(order[:CANDIDATES])
        progress(base + 0.15, "看挑出来的镜头")
        for k in range(EXPAND_ROUNDS if q.needs_all() else 0):
            if not new or stop():
                break
            seeds = np.stack([vectors[n] for n in confirmed])
            rest = [n for n in pool if n not in looked]
            if not rest:
                break
            like = (np.stack([vectors[n] for n in rest]) @ seeds.T).max(axis=1)
            new = ask_grid([rest[i] for i in np.argsort(-like)[:CANDIDATES]])
            progress(base + 0.15 + 0.25 * (k + 1) / EXPAND_ROUNDS, "找长得像的镜头")

    def look(base: float) -> None:
        by_vector = bool(vectors) and embed is not None and bool(q.en)
        if by_vector:
            picture_pass(base)
        if every or not by_vector:
            grids_pass(base)

    checked: set[int] = set()

    def verify(base: float) -> list[Hit]:
        """核对还没核对过的候选：最像的按分数核对前几个；按时间的从头（或从尾）一个个核对，够数就停；全部 / 个数都核对。"""
        todo = [n for n in found if n not in checked]
        if q.needs_all():
            if every:  # 太多就留最像的
                todo = sorted(todo, key=lambda n: (-found[n], n))[:ALL_MAX]
            picked = sorted(todo, key=lambda n: float(rows[n].get("start") or 0), reverse=q.from_end)
            picked, enough = (picked, None) if every else (picked[:VERIFY_ALL], q.want())
        else:
            picked, enough = sorted(todo, key=lambda n: (-found[n], n))[:VERIFY_MAX], None
        out: list[Hit] = []
        if seen_only:
            for k in range(0, len(picked), VERIFY_SHEET):
                if stop():
                    return []
                some = picked[k:k + VERIFY_SHEET]
                checked.update(some)
                out += _verify_seen(llm, system, want, [(n, rows[n]) for n in some], read)
                progress(base + (0.95 - base) * min(1.0, (k + VERIFY_SHEET) / len(picked)), "核对找到的镜头")
            return out
        for k, n in enumerate(picked):
            if stop():
                return []
            checked.add(n)
            hit = _verify(llm, system, want, n, rows[n], found[n], read, by_words=n in heard)
            progress(base + (0.95 - base) * (k + 1) / max(1, len(picked)), "核对找到的镜头")
            if hit is not None:
                out.append(hit)
                if enough is not None and len(out) >= enough:
                    break
        return out

    # 2. 要找全的、描述画面的、台词里一个都没有：先把网格图也看了再核对；
    #    否则先核对台词挑出来的，一个都不对再看网格图（便宜的先做）
    if q.needs_all() or q.in_pictures() or not found:
        if each:
            keep(dict.fromkeys(valid, PASS))
        else:
            look(0.2)
        hits = verify(0.6)
    else:
        hits = verify(0.2)
        if not hits and not stop():
            look(0.4)
            hits = verify(0.8)
    if stop():
        return []
    if q.order == "time":
        return sorted(hits, key=lambda h: h.start, reverse=q.from_end)
    return sorted(hits, key=lambda h: (-h.score, h.start))  # 最像的在前


def pieces(text: str) -> list[str]:
    """长台词切成一块块（每块 PIECE 字，前后重叠 OVERLAP 字）；短的就一块。"""
    text = text.strip()
    if len(text) <= PIECE:
        return [text] if text else []
    step = PIECE - OVERLAP
    return [text[i:i + PIECE] for i in range(0, len(text) - OVERLAP, step)]


def _batches(spoken: list[tuple[int, dict]]) -> list[list[str]]:
    """每个镜头的台词按块列成行（一个长镜头可能好几行，都写这个镜头号），按字数切成几批交给模型。"""
    out: list[list[str]] = [[]]
    size = 0
    for n, r in spoken:
        parts = pieces(str(r.get("text") or ""))
        for k, part in enumerate(parts, 1):
            label = f"镜头 {n}（{_clock(r.get('start') or 0)}）" + (f"第 {k} 块" if len(parts) > 1 else "")
            line = f"{label}：{part}"
            if size + len(line) > BATCH_CHARS and out[-1]:
                out.append([])
                size = 0
            out[-1].append(line)
            size += len(line)
    return [b for b in out if b]


def merge_cutbacks(shots: list[dict]) -> dict[int, dict]:
    """每个镜头一行：画面切回之前的镜头（repeat）时说的话并进那个镜头一起找，各段带着自己的时间（spans）。
    口播、访谈这类画面来回切的视频，大部分话都在「切回去」的段落里：只看第一次出现会漏掉。"""
    rows: dict[int, dict] = {}
    for r in shots:
        if r.get("index") is None:
            continue
        n, said = int(r["index"]), (r.get("text") or "").strip()
        span = (float(r.get("start") or 0), float(r.get("end") or r.get("start") or 0), said)
        if n not in rows:
            rows[n] = {**r, "spans": [span]}
            continue
        base = rows[n]
        base["spans"] = [*base["spans"], span]
        if said:
            base["text"] = f"{(base.get('text') or '').strip()}\n（{_clock(span[0])} 画面回到这个镜头）{said}".strip()
    return rows


def _when(r: dict, quote: str) -> tuple[float, float]:
    """这句话是哪一段说的：带着原话的那段的时间；对不上就用镜头第一次出现的时间。"""
    quote = quote.strip()
    for start, end, said in r.get("spans") or ():
        if quote and quote[:12] in said:
            return start, end
    return float(r.get("start") or 0), float(r.get("end") or 0)


def _said_at(r: dict, start: float) -> str:
    """这一段（从 start 开始）说的话：卡片上只放命中的那一段。合并了切回段落的全文只给检索和核对用，
    放进卡片会把几分钟的台词全摊出来。"""
    for at, _end, said in r.get("spans") or ():
        if at == start:
            return said
    return (r.get("text") or "").strip()


def _verify(llm: LLM, system: Message, want: str, n: int, r: dict, guess: float,
            read: Callable[[str], bytes | None], by_words: bool = False) -> Hit | None:
    """候选的台词 + 分镜图给模型核对：是 → Hit，不是 / 不确定 → None。"""
    img = read(r.get("image") or "")
    said = (r.get("text") or "").strip()
    rule = ("这个镜头是从说的话里找到的：先看说的话里有没有讲到要找的，讲到了就算，画面上没出现也算（画面上的东西常被念出来）。"
            if by_words else "画面和说的话有一样对得上就算。")
    ask = (f"{want}\n\n这是镜头 {n}（{_clock(r.get('start') or 0)}–{_clock(r.get('end') or 0)}）"
           + ("的画面" if img else "") + (f"，这段说的话：{said[:VERIFY_TEXT]}" if said else "，这段没有说话")
           + f"。它是不是要找的？{rule}"
           + '回答 {"match": true或false, "score": 0到1, "what": "一句话写画面里发生了什么", '
             '"quote": "台词里对得上的那一两句原话（没有就空）"}。')
    raw = ask_json(llm, [system, Message("user", ask, (img,) if img else ())], max_seconds=ASK_SECONDS)
    if not isinstance(raw, dict) or not raw.get("match"):
        return None
    try:
        score = float(raw.get("score", guess))
    except (TypeError, ValueError):
        score = guess
    if score < PASS:
        return None
    quote = str(raw.get("quote") or "").strip()[:200]  # 一镜到底的讲话：对得上的那句可能在几千字里，单独拎出来
    what = str(raw.get("what") or "")[:120] + (f"；对得上的话：{quote}" if quote and quote in said else "")
    start, end = _when(r, quote)  # 画面切回来时说的：给那一段真正的时间
    return Hit(n, start, end, what, _said_at(r, start), str(r.get("image") or ""), score)


def _verify_seen(llm: LLM, system: Message, want: str, shots: list[tuple[int, dict]],
                 read: Callable[[str], bytes | None]) -> list[Hit]:
    """只按画面核对几个镜头（一次问完，每个镜头一张图、单独回答）：认不出的不算，没有图的不算。"""
    shown = {n: (r, img) for n, r in shots if (img := read(r.get("image") or ""))}
    if not shown:
        return []
    order = "、".join(f"第 {i} 张是镜头 {n}" for i, n in enumerate(shown, 1))
    ask = (f"{want}\n\n这是 {len(shown)} 个镜头的画面，一个镜头一张，互相没有关系：{order}。逐张判断是不是要找的。"
           "只看这一张画面里真的看得到的：描述里的每个特征（长相、头发、衣着、动作）都要对得上；"
           "有一样对不上，或者太远、太糊、只有背影认不出来，match 写 false。别的张里有，不算这一张有。"
           '回答 {"shots": [{"shot": 镜头号, "what": "一句话写这张画面里是什么", "match": true或false, "score": 0到1}]}，'
           "每个镜头都要写。")
    raw = ask_json(llm, [system, Message("user", ask, tuple(img for _, img in shown.values()))], max_seconds=ASK_SECONDS)
    out: list[Hit] = []
    for one in (raw.get("shots") if isinstance(raw, dict) else None) or []:
        try:
            n, score = int(one["shot"]), float(one.get("score", PASS))
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
        if n not in shown or not one.get("match") or score < PASS or any(h.shot == n for h in out):
            continue
        r, start = shown[n][0], float(shown[n][0].get("start") or 0)
        out.append(Hit(n, start, float(r.get("end") or 0), str(one.get("what") or "")[:120], _said_at(r, start),
                       str(r.get("image") or ""), score))
    return out


def _describe(llm: LLM, system: Message, q: Query, out: Result, read: Callable[[str], bytes | None],
              stop: Callable[[], bool]) -> int:
    """每段（一次出场）还没写「在干嘛」的：那段的几张分镜图 + 台词给模型看一次，写一句，填进这段每个镜头。
    写过的不再看（找全的结果存着，下次问同一段直接用）。返回补写了几段。"""
    done = 0
    for _, _, group in out.spans()[:DOING_SPANS]:
        blank = [h for h in group if not h.what]
        if not blank or stop():
            continue
        picks = group if len(group) <= DOING_SHOTS else [group[round(i * (len(group) - 1) / (DOING_SHOTS - 1))]
                                                          for i in range(DOING_SHOTS)]
        images = tuple(img for h in picks if (img := read(h.image)))
        said = " ".join(h.said for h in group if h.said)[:VERIFY_TEXT]
        when = f"{_clock(group[0].start)}–{_clock(group[-1].end)}"
        ask = (f"{q.describe()}\n\n这是同一段里的 {len(images)} 张分镜图（{when}，按时间）"
               + (f"，这段说的话：{said}" if said else "，这段没有说话")
               + '。用一句话写要找的在这段里在干嘛、发生了什么，照画面写，看不出来就写看不出来。回答 {"doing": "一句话"}。')
        raw = ask_json(llm, [system, Message("user", ask, images)], max_seconds=ASK_SECONDS)
        doing = str(raw.get("doing") or "").strip()[:120] if isinstance(raw, dict) else ""
        if doing:
            for h in blank:
                h.what = doing
            done += 1
    return done


def _answer(llm: LLM, system: Message, q: Query, rows: dict[int, dict], hits: list[Hit],
            read: Callable[[str], bytes | None], context: str = "") -> str:
    """找到的镜头带图交给模型，回答用户还想知道的（看不出来就说看不出来）。"""
    images = tuple(img for h in hits if (img := read(h.image)))
    lines = "\n".join(f"镜头 {h.shot}（{_clock(h.start)}）：{h.what}" + (f"；说的话：{h.said[:VERIFY_TEXT]}" if h.said else "")
                      for h in hits)
    whole = f"\n\n整个视频的总结（名字、身份常在别的段落说过，这几张图里看不出来时可以从这里认）：{context}" if context else ""
    ask = (f"{q.describe()}\n\n找到的镜头（图片按这个顺序）：\n{lines}{whole}\n\n用户想知道：{q.ask}\n"
           '只根据这些画面、台词和总结回答，都看不出来就说看不出来，不要凭印象补。回答 {"answer": "一两句话"}。')
    raw = ask_json(llm, [system, Message("user", ask, images)], max_seconds=ASK_SECONDS)
    return str(raw.get("answer") or "").strip()[:300] if isinstance(raw, dict) else ""
