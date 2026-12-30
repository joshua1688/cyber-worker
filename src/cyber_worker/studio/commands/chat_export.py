"""导出聊天截图：跟助手说一句要留什么、不要什么（照意思挑），或者自己在聊天里勾；截成长图放进聊天，能存、能分享。"""
from __future__ import annotations

import time
import uuid

from cyber_worker.engine import chat_pick
from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.studio.chat_shot import KIND, parts_of
from cyber_worker.studio.commands import Done, command, page_command, route

SIZES = (80, 300, 1000)  # 先看最近这么多条；说的在更早的里，再多拿
ALL = 10_000  # 自己勾的、按日期选的可能很早：最多往前拿这么多条
WORDS_MAX = 3000    # 写文案时最多给模型看多少字的聊天
WORDS_FROM = 60     # 换一版时单挑一件来写：这一问一答至少这么多字
WORDS_PARTS = 60    # 最多看几块
WHAT = {"type": "string", "description": "要留什么、不要什么，照用户的原话；没说就不写 = 最近这一段聊天"}
KEYS = {"type": "array", "items": {"type": "string"}, "description": "页面上勾的，不用写"}


def _recent(ctx, limit: int) -> tuple[list[dict], bool]:
    """最近 limit 条记录，早的在前；还有没有更早的。"""
    live, drafts = ctx.st.live, getattr(ctx.st, "draft_cards", None)
    got, more = live.transcript_page("", limit)
    got = [e for e in got if e.get("kind") != "active"]
    while more and got and len(got) < limit:
        older, more = live.transcript_page(got[0]["id"], limit - len(got))
        if not older:
            break
        got = [*older, *got]
    return drafts.fill(got) if drafts is not None else got, more


def _holding(ctx, keys: list[str]) -> list[dict]:
    """有这几块的记录，早的在前：选到了更早的就多拿一些。"""
    wanted = {k.rsplit(":", 1)[0] for k in keys}
    entries: list[dict] = []
    for size in (*SIZES, ALL):
        entries, more = _recent(ctx, size)
        if not more or wanted <= {e["id"] for e in entries}:
            break
    return entries


def words_of(ctx, keys: list[str], version: int = 0) -> str:
    """这几块聊天的原文（打过码），给写文案的模型看；太长的每块只留开头和结尾。
    version：换到第几版。第一版看全部，往后每版轮着只看其中一件，写出来才不一样。"""
    wanted = set(keys)
    parts = [p for p in parts_of(_holding(ctx, keys)) if p.key in wanted]
    told = [g for g in chat_pick.groups(parts) if sum(len(p.text) for p in g) >= WORDS_FROM]
    if version and len(told) > 1:
        parts = told[-1 - (version - 1) % len(told)]  # 从最近的一件往前轮
    if len(parts) > WORDS_PARTS:  # 太多：隔着取，前后都有
        parts = [parts[i * len(parts) // WORDS_PARTS] for i in range(WORDS_PARTS)]
    each = WORDS_MAX // max(len(parts), 1)

    def clip(text: str) -> str:
        text = " ".join(text.split())
        return text if len(text) <= each else f"{text[:each * 2 // 3]}……{text[-(each // 3):]}"
    return "\n".join(f"{'我' if p.mine else '助手'}：{clip(p.text)}" for p in parts)


def _picked(ctx, what: str, last: list[str]) -> chat_pick.Pick:
    llm = getattr(ctx.st.app, "llm", None)
    if llm is None or not getattr(llm, "model", ""):
        raise ValueError("还没接模型，听不懂要留哪些：点 ⋯ › 导出聊天截图自己勾，或者到 ⚙ 设置 › 模型服务接一个")

    def load(n: int):
        entries, more = _recent(ctx, n)
        return parts_of(entries), more
    try:
        got = chat_pick.search(llm, what, load, SIZES, last)
    except (LLMUnavailable, LLMError, LLMTooLong) as e:
        raise ValueError("模型这会儿没答上来：过一会儿再试，或者自己勾") from e
    if got is None:
        raise ValueError("没听懂要留哪些：换个说法，或者自己勾")
    return got


@command("chat.export", "和用户的聊天记录截图、导出、分享：整个聊天窗接成一张长图，直接放在聊天里。"
         "不要去截屏幕。把他的话原样写进 what，说得模糊也照写，这里会照意思挑；接着改上一张（再去掉哪段）也用它。"
         "要接着发给谁、发到哪，用回话里的截图编号", instant=True, params={"properties": {"what": WHAT, "keys": KEYS}})
def export(ctx, a: dict) -> Done:
    keys, what = list(a.get("keys") or []), str(a.get("what") or "").strip()
    if not keys and what:
        got = _picked(ctx, what, _last_keys(ctx))
        if got.question:
            choices = f"，选项：{' / '.join(t for t, _ in got.options)}" if got.options else ""
            return Done([], f"还没导出，分不清要哪些。用 ask_user 问用户：「{got.question}」{choices}。"
                            "他选了以后，把选的写进 what 再导一次")
        keys = list(got.keep)
    if not keys:
        keys = [p.key for p in parts_of(_recent(ctx, SIZES[0])[0][-20:])]
    if not keys:
        raise ValueError("聊天里还没有能导出的")
    first, entries = keys[0].rsplit(":", 1)[0], _holding(ctx, keys)
    if first not in {e["id"] for e in entries}:
        raise ValueError("选的那几条已经不在聊天里了：重新挑一次")
    pics = ctx.st.chat_shot.shoot(entries, keys)
    card = {"kind": KIND, "id": uuid.uuid4().hex[:12], "pics": [{"image": p, "store": "captures"} for p in pics],
            "keys": keys, "count": len(keys)}
    if ctx.clicked:  # 自己点的：图作为一条新的放进聊天，电脑和手机都看得到
        ctx.st.live.keep_entry({"kind": KIND, "card": card})
    ids = "、".join(f'{{"capture": "{p}"}}' for p in pics)
    return Done([], f"导出好了，{len(keys)} 条{f'，分成 {len(pics)} 张' if len(pics) > 1 else ''}，图已经放在聊天里，"
                    f"不要再 show。截图编号：{ids}", card=card, data={"card": card})


@command("chat.shot_save", "把导出的聊天截图存到「下载」文件夹（用户要存到电脑上时）", params={"properties": {
    "files": {"type": "array", "items": {"type": "string"}, "description": "截图编号；不写 = 最近导出的那次"}}})
def shot_save(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import images
    files = a.get("files") or _last(ctx)
    name = f"聊天截图 {time.strftime('%Y-%m-%d %H.%M')}"
    items = [images.SaveItem(file=f, name=name if len(files) == 1 else f"{name} {i}") for i, f in enumerate(files, 1)]
    route(images.save_copy, ctx.request, images.SaveBody(items=items))
    return Done([], f"{len(files)} 张都存到「下载」文件夹了" if len(files) > 1 else "存到「下载」文件夹了")


@command("chat.shot_copy", "把导出的聊天截图复制到电脑的剪贴板，几张一起（用户要自己去粘贴时）", params={"properties": {
    "files": {"type": "array", "items": {"type": "string"}, "description": "截图编号；不写 = 最近导出的那次"}}})
def shot_copy(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import images
    files = a.get("files") or _last(ctx)
    live = ctx.st.live
    if live.clipboard_files is None:
        raise ValueError("这台电脑上还不能几张一起复制：点「保存」，再从「下载」文件夹里拿")
    paths = [route(images.image, ctx.request, f) for f in files]
    if len(paths) == 1 and live.clipboard_image is not None:  # 一张：放图本身，文档里也能粘贴
        live.clipboard_image(paths[0].read_bytes())
    else:
        live.clipboard_files(paths)
    return Done([], f"{len(paths)} 张都复制了，去粘贴就行" if len(paths) > 1 else "图片已复制")


def _last_card(ctx) -> dict:
    """最近那张聊天截图；没截过是空的。"""
    for e in reversed(_recent(ctx, SIZES[0])[0]):
        for c in [e.get("card") or {}, *((e.get("run") or {}).get("cards") or [])]:
            if c.get("kind") == KIND:
                return c
    return {}


def _last_keys(ctx) -> list[str]:
    return list(_last_card(ctx).get("keys") or [])


def _last(ctx) -> list[str]:
    if card := _last_card(ctx):
        return [p["image"] for p in card["pics"]]
    raise ValueError("还没截过聊天截图")


page_command("chat.select", "打开聊天截图的挑选界面，自己勾（助手不用它，直接 chat.export）", instant=True, agent=False,
             params={"properties": {"keys": KEYS}}, done="打开了，勾好点「导出」")
