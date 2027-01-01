"""命令注册表的外壳（registry）：各领域在 studio/commands/<领域>.py 里用 @command / @state 登记，这里绑上工作室、
统一查参数、执行、出「设置改了」卡片和撤销。助手只用「查」（app_query）和「做」（app_do）两个工具，页面按钮
（data-command）走同一条。设计见 docs/commands.md。
"""

from __future__ import annotations

import copy
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from cyber_worker.engine import fuzzy
from cyber_worker.studio import commands
from cyber_worker.studio.commands import Action
from cyber_worker.studio.commands.bridge import NoPage, PageBridge

RISK = commands.RISK


class PersonaBook:
    """人格存在 state.db（一条 JSON）。人格页和助手都改它；改了推 persona 事件，打开着的页面重新拉。"""

    def __init__(self, store, publish: Callable[[dict], None] = lambda e: None) -> None:
        self.store, self._publish = store, publish
        self._lock = threading.Lock()

    def get(self) -> dict | None:
        got = self.store.load() if self.store is not None else []
        return copy.deepcopy(got[0]) if got else None

    def put(self, persona: dict, origin: str = "") -> None:
        with self._lock:
            self.store.save([persona])
        self._publish({"type": "persona", "origin": origin})


# 改完以后聊天里那张卡片的标题：按改的是什么（动作名的前半）和是不是删除
_CARD_WHAT = {"persona": "人格", "setting": "设置", "memory": "记忆", "schedule": "定时任务", "review": "审核",
              "video": "视频", "monitor": "监控", "workflow": "工作流", "app": "应用", "audit": "运行记录",
              "doc": "文件"}


# 卡片图标和导航栏、设置里的一致：人格是面具（个性），记忆是模型服务那个脑子；删除的一律垃圾桶
_CARD_ICON = {"persona": "mask", "setting": "gear", "memory": "brain", "schedule": "clock", "review": "check",
              "video": "video", "monitor": "eye", "workflow": "workflow", "app": "layers", "audit": "audit",
              "doc": "folder"}


def card_icon(name: str, risk: str) -> str:
    return "trash" if risk == "delete" else _CARD_ICON.get(name.split(".")[0], "gear")


def card_title(name: str, risk: str) -> str:
    what = _CARD_WHAT.get(name.split(".")[0], "设置")
    if name == "audit.clear":
        return "运行记录清了"
    if risk == "delete":
        return f"{what}删了"
    return f"{what}改名了" if name.endswith(".rename") else f"{what}改了"


@dataclass
class Registry:
    """st：工作室（设置、定时、记忆、人格都从它拿）。changes：撤销编号 → 撤销。"""

    st: object
    persona: PersonaBook
    actions: dict[str, Action] = field(default_factory=dict)
    changes: dict[str, Callable[[], None]] = field(default_factory=dict)  # 按先后，最近改的在最后
    changed: dict[str, str] = field(default_factory=dict)  # 撤销编号 → 改了什么（撤销时说清楚撤的是哪一处）

    said: str = ""  # 这次用户说过的话（往外发的要核对用户点了名）
    clicked: bool = False  # 这次是页面上点的按钮：点了就是确认

    def __post_init__(self) -> None:
        for spec in commands.load().values():  # 各领域模块用 @command 登记的
            self.actions[spec.id] = commands.bind(spec, self)
        self.bridge = PageBridge(lambda e: self.st.hub.publish(e))

    @property
    def request(self) -> commands.Shim:
        return commands.Shim(self.st)

    def page(self, cid: str, args: dict) -> str:
        """页面命令：发给打开着的页面，等它做完回执。指定了哪一页的由用户正看着的标签页做，不在那一页就跳过去再做；
        stay 的（管着那一页现在的样子）只给开着它的标签页，不跳。"""
        from cyber_worker.studio.commands.nav import PAGES
        action = self.actions.get(cid)
        home, stay = (action.page, action.stay) if action else ("", "")
        if home in PAGES and not stay:
            return self.bridge.send(cid, args, home=home)
        try:
            return self.bridge.send(cid, args)
        except NoPage:
            if home == "editor":
                raise ValueError("这个要在工作流编辑器里做：先用 workflow.open 打开那个工作流再做") from None
            if stay:
                raise ValueError(stay) from None
            raise

    # ---------- 查 / 做 / 撤销 ----------
    def catalog(self) -> str:
        """给模型看的清单：每条一行。"""
        risk = {"change": "", "delete": "（删除：先问用户）", "send": "（往外发）", "public": "（公开出去：用户明说才做）"}
        return "\n".join(f"- {a.name}：{a.title}{risk[a.risk]}" for a in self.actions.values() if a.agent)

    def query(self, what: str, name: str = "") -> str:
        """现在是什么样：各领域用 @state 登记的。name：只留下带这些字的条目（视频库上百个时不用整份翻）。"""
        got = commands.STATES.get(what)
        if got is None:
            raise ValueError("能查的是 " + "、".join(f"{k}（{t}）" for k, (t, _) in commands.STATES.items()))
        text = got[1](self)
        return only_named(text, name) if name.strip() else text

    def run(self, name: str, args: dict, said: str = "", clicked: bool = False) -> dict:
        """做一件：返回 {"say": 给模型的一句, "card": 卡片（rows + id）或 None}。出错抛 ValueError（说人话）。
        said：用户这件事里说过的话（往外发的要核对用户点了名）；clicked：页面上点的按钮。"""
        action = self.actions.get(name)
        if action is None:
            raise ValueError(f"没有「{name}」这一项，能做的见清单")
        self.said, self.clicked = said, clicked
        if action.when is not None and (why := action.when()):
            raise ValueError(why)
        if action.params:
            args = commands.check_args(action.params, args or {})
        done = action.run(args or {})
        card = done.card
        if done.rows:
            cid = uuid.uuid4().hex[:12]
            if done.undo is not None:
                self.remember(cid, "；".join(map(_undone, done.rows)), done.undo)
            card = {"kind": "settings", "id": cid, "rows": done.rows, "undo": done.undo is not None, "undone": False,
                    "title": card_title(name, action.risk), "icon": card_icon(name, action.risk)}
        return {"say": done.say, "card": card, "data": done.data, "offer": done.offer}

    def remember(self, cid: str, what: str, undo: Callable[[], object]) -> None:
        """记一处能撤销的改动（cid 已经有的换成新的，排到最后）。"""
        self.changes.pop(cid, None)
        self.changes[cid], self.changed[cid] = undo, what

    def latest(self) -> tuple[str, str]:
        """最近一处还能撤销的：（编号, 改了什么）；没有是两个空字符串。"""
        cid = next(reversed(self.changes), "")
        return cid, self.changed.get(cid, "")

    def merge(self, first: str, then: str) -> None:
        """同一次回答里接着改的：并进前一张卡片，撤销时一起撤（后改的先撤）。"""
        a, b = self.changes.pop(first, None), self.changes.pop(then, None)
        steps = [f for f in (b, a) if f is not None]
        if steps:
            what = "；".join(dict.fromkeys(x for x in (self.changed.get(first), self.changed.pop(then, "")) if x))
            self.remember(first, what, lambda: [f() for f in steps])

    def undo(self, cid: str) -> bool:
        fn = self.changes.pop(cid, None)
        if fn is None:
            return False
        self.changed.pop(cid, None)
        fn()
        return True


def _undone(row: dict) -> str:
    """撤销以后这一处是什么样：「操作音效现在是开」；加减一项的说那一项「兴趣里的「露营」去掉了」。"""
    label, before, after = (str(row.get(k) or "").strip() for k in ("label", "before", "after"))
    if before:
        return f"{label}现在是「{before}」"
    if after.startswith("+ "):
        return f"{label}里的「{after[2:]}」去掉了"
    if after.startswith("− "):
        return f"{label}里的「{after[2:]}」加回来了"
    return label


def only_named(text: str, name: str) -> str:
    """清单里只留下带 name 的条目：一条从「- 」开头，到下一个「- 」之前（接着的缩进行算它的）；不分大小写。"""
    head: list[str] = []
    items: list[list[str]] = []
    for line in text.splitlines():
        if line.startswith("- "):
            items.append([line])
        elif items:
            items[-1].append(line)
        else:
            head.append(line)
    if not items:
        return text
    want = name.strip().casefold()
    kept = ["\n".join(it) for it in items if want in "\n".join(it).casefold()]
    if not kept:  # 一个字都没对上：按读音、字形、首字母找接近的条目
        heads = {_head(it[0]): it for it in items}
        near = fuzzy.rank(name.strip(), heads, limit=5)
        if not near:
            return f"没有带「{name.strip()}」的（一共 {len(items)} 条；换个说法或不写 name 看全部）"
        return "\n".join([f"没有带「{name.strip()}」的；{fuzzy.hint(name.strip(), near)}：",
                          *("\n".join(heads[m.name]) for m in near)])
    return "\n".join([*head, f"带「{name.strip()}」的 {len(kept)} 条（一共 {len(items)} 条）：", *kept])


def _head(line: str) -> str:
    """清单一条的名字：「- 」后面到第一个「（」之前。"""
    return line.removeprefix("- ").split("（", 1)[0].strip()
