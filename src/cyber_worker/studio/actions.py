"""软件操作清单（command / action registry）：助手能在软件里做的每一件事登记一条，助手只用「查」和「做」两个工具。

每条写清：叫什么、要什么参数、风险档（change 能撤销的改动 / delete 删了找不回，先问你 / send 往外发）、怎么撤销。
做完返回一张「设置改了」卡片的内容（哪一项 旧 → 新）和撤销用的编号；删除档的由模型先问过你才会到这里。
以后加页面、加功能，往 CATALOG 里登记一条，助手就会用。
"""

from __future__ import annotations

import copy
import datetime
import json
import re
import shutil
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from cyber_worker.engine.schedule import RULE_KEYS
from cyber_worker.engine.schedule import describe as describe_rule
from cyber_worker.flow.media import library

# 个性七条：键 → 名字、五档的两个字（和人格页 persona.js STAT_TIERS 一样）
STATS = {
    "talk": ("话量", ["寡言", "话少", "正常", "话多", "话痨"]),
    "lively": ("活泼", ["冷淡", "平淡", "正常", "活泼", "闹腾"]),
    "emoji": ("表情", ["不用", "偶尔", "有时", "常用", "狂用"]),
    "humor": ("幽默", ["正经", "少逗", "正常", "风趣", "逗比"]),
    "reach": ("主动", ["高冷", "被动", "正常", "主动", "黏人"]),
    "grit": ("勤奋", ["躺平", "偷懒", "正常", "勤快", "死磕"]),
    "temper": ("脾气", ["温顺", "温和", "正常", "急躁", "暴躁"]),
}
LISTS = {"quirks": "口头禅", "likes": "兴趣", "noTopics": "雷区", "noPeople": "不理的人"}
# 设置里能改的（routes/settings.FIELDS 的名字）→ 名字、怎么显示
SETTINGS = {
    "theme": ("主题", {"dark": "深色", "light": "浅色", "system": "跟随系统"}),
    "play_sounds": ("操作音效", None), "assistant_sounds": ("助手音效", None), "show_effects": ("显示操作效果", None),
    "record_chime": ("录制提示音", None), "run_chime": ("执行提示音", None),
    "keep_virtual_display": ("任务结束后保留虚拟显示器", None), "debug_mode": ("调试模式", None),
    "recording_enabled": ("自动录像", None),
    "recording_max_gb": ("录像最多占用（GB）", None), "audit_keep_days": ("审计记录保留天数", None),
    "pause_on_user_input": ("你动鼠标键盘时暂停", None), "record_append": ("重新录制时接在后面", None),
    "record_delays": ("录制延迟", None),
}
RISK = ("change", "delete", "send")


def stat_label(key: str, v: int) -> str:
    return STATS[key][1][(max(1, min(10, int(v))) - 1) // 2]


def shown(value) -> str:
    if isinstance(value, bool):
        return "开" if value else "关"
    return str(value)


@dataclass
class Done:
    """做完一件：给卡片的几行（哪一项、旧、新），给模型看的一句，撤销怎么做。"""

    rows: list[dict]
    say: str
    undo: Callable[[], None] | None = None


@dataclass
class Action:
    name: str
    title: str  # 给模型看的说明（参数写在里面）
    risk: str
    run: Callable[[dict], Done]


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
              "video": "视频", "monitor": "监控", "flow": "流程", "app": "应用", "audit": "运行记录"}


# 卡片图标和导航栏、设置里的一致：人格是面具（个性），记忆是模型服务那个脑子；删除的一律垃圾桶
_CARD_ICON = {"persona": "mask", "setting": "gear", "memory": "brain", "schedule": "clock", "review": "check",
              "video": "video", "monitor": "eye", "flow": "flow", "app": "layers", "audit": "audit"}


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
    changes: dict[str, Callable[[], None]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for a in (
            Action("persona.stat", "个性的一条往上或往下调：field（talk 话量 / lively 活泼 / emoji 表情 / humor 幽默 / "
                   "reach 主动 / grit 勤奋 / temper 脾气），delta（往上几格，往下写负数，一档两格）或 value（1–10）",
                   "change", self._stat),
            Action("persona.add", "加一项：field（quirks 口头禅 / likes 兴趣 / noTopics 雷区 / noPeople 不理的人），value",
                   "change", self._add),
            Action("persona.remove", "删一项：field 同上，value", "change", self._remove),
            Action("persona.name", "改角色的名字：value", "change", self._name),
            Action("setting.set", "改设置：key（" + "、".join(f"{k} {v[0]}" for k, v in SETTINGS.items()) + "），value",
                   "change", self._setting),
            Action("memory.add", "记住一件关于用户的事：value（一句话）", "change", self._remember),
            Action("memory.forget", "忘掉一件记着的事：value（记着的那句，或其中几个字）", "change", self._forget),
            Action("schedule.add", "新建定时任务：name、say（到点对你自己说的那句话）和时间，几种写法："
                   "every_minutes（每隔几分钟，最短 5；可加 between「09:00-18:00」只在这段时间里）；"
                   "at（HH:MM，每天几点）；at + days（一周里哪几天：[1,3,5]、「工作日」「周末」）；"
                   "at + monthday（每月几号）；once（只跑一次：「2026-11-19 15:00」，照「现在」那一行算日期）",
                   "change", self._sched_add),
            Action("schedule.change", "改定时任务：id，加要改的那几项（时间的写法同 schedule.add）或 name / say",
                   "change", self._sched_change),
            Action("schedule.pause", "暂停定时任务：id", "change", lambda a: self._sched_on(a, False)),
            Action("schedule.resume", "恢复定时任务：id", "change", lambda a: self._sched_on(a, True)),
            Action("schedule.delete", "删掉定时任务：id（删除档：先问用户）", "delete", self._sched_delete),
            Action("review.send", "把审核里的一条发出去：id（先查 review），可选 text（用户改过的字）。"
                   "只发用户点了名的那条（说了编号或对方名字）；说「都发了」这类笼统的，先 ask_user 把要发的列出来", "send",
                   self._review_send),
            Action("review.skip", "审核里的一条不回：id，可选 reason（不该回 / 不像我 / 跳过，默认跳过）", "change",
                   self._review_skip),
            Action("video.pick", "网页里找到好几个视频、正在等用户挑时，照用户说的挑：which（要第几个的列表，从 1 数，"
                   "如 [1, 3]；都要写 \"all\"）", "change", self._video_pick),
            Action("video.rename", "给下载的视频改名：name（现在的视频名，先查 videos）、title（新名字）", "change",
                   self._video_rename),
            Action("video.series", "整理剧集：把几个下载的视频放进一部剧的文件夹（视频页上叠成一张卡片，点开是各集）："
                   "names（视频名的列表，先查 videos）、series（剧名，不带「第几集」；写空 = 拿出来单放）。"
                   "集数顺序要改就再用 video.rename 改成「剧名 第01集」这样", "change", self._video_series),
            Action("video.delete", "删掉一个下载的视频（连同分镜、文字稿）：name（视频名，先查 videos）。"
                   + ("删了是挪进废纸篓，删错了能从废纸篓找回来，确认时照这样说" if library.to_trash()
                      else "删了就找不回来，确认时照这样说"), "delete", self._video_delete),
            Action("monitor.on", "打开一个监控的自动运行：name（先查 monitors）", "change", lambda a: self._monitor(a, True)),
            Action("monitor.off", "关掉一个监控的自动运行：name", "change", lambda a: self._monitor(a, False)),
            Action("flow.rename", "给流程改名：name（现在的流程名，先查 apps；几个应用里都有同名的加 app）、title（新名字）",
                   "change", self._flow_rename),
            Action("flow.describe", "改流程的说明（应用页卡片上那一句）：name（流程名，可加 app）、text（新说明，空 = 去掉）",
                   "change", self._flow_describe),
            Action("flow.delete", "删掉一个流程：name（流程名，可加 app）。挪进回收站，能撤销", "delete", self._flow_delete),
            Action("app.delete", "删掉整个应用和它的全部流程：app（应用名，先查 apps）。挪进回收站，能撤销", "delete",
                   self._app_delete),
            Action("audit.clear", "清空某一天的运行记录和截图：day（YYYY-MM-DD，今天、昨天也行）。清了找不回来", "delete",
                   self._audit_clear),
        ):
            self.actions[a.name] = a

    # ---------- 查 / 做 / 撤销 ----------
    def catalog(self) -> str:
        """给模型看的清单：每条一行。"""
        risk = {"change": "", "delete": "（删除：先问用户）", "send": "（往外发）"}
        return "\n".join(f"- {a.name}：{a.title}{risk[a.risk]}" for a in self.actions.values())

    def query(self, what: str) -> str:
        """现在是什么样：persona / settings / memory / schedule。"""
        if what == "persona":
            p = self.persona.get()
            if not p:
                return "还没有人格设定（用户没做人格测试）"
            stats = "、".join(f"{name} {stat_label(k, p.get(k, 5))}（{p.get(k, 5)}/10）" for k, (name, _) in STATS.items())
            lists = "；".join(f"{name}：{'、'.join(p.get(k) or []) or '无'}" for k, name in LISTS.items())
            return f"名字：{p.get('name') or '没起'}；个性：{stats}；{lists}"
        if what == "settings":
            cfg = self.st.app.config
            from cyber_worker.studio.routes.settings import FIELDS
            parts = []
            for k, (name, labels) in SETTINGS.items():
                sec, key = FIELDS[k]
                v = getattr(getattr(cfg, sec), key)
                parts.append(f"{k}（{name}）= {labels.get(v, v) if labels else shown(v)}")
            return "；".join(parts)
        if what == "memory":
            items = self._memory().load()
            return "\n".join(f"- {x['content']}" for x in items) or "还没记住什么"
        if what == "schedule":
            sched = self._sched()
            jobs = sched.store.all()
            return "\n".join(f"- #{j.id}「{j.name}」{describe_rule(j)}{'' if j.on else '（暂停中）'}：{j.say}" for j in jobs) \
                or "还没有定时任务"
        if what == "review":
            review = self._review()
            items = review.queue.items(("pending",))
            return "\n".join(f"- #{i.id} 给「{i.to}」：{i.draft}" + (f"（对方说「{i.said}」）" if i.said else "")
                             for i in items) or "没有等审核的"
        if what == "videos":
            lines = [f"- {v.stem}（{round(v.stat().st_size / 1048576)} MB" + _length_of(v.parent)
                     + (f"，做过视频分析（{_shots_of(v.parent)} 个分镜）：video_find 的 video 写这个名字就行"
                        if (v.parent / "brief.json").exists() else "")
                     + ("，还没有总结：问讲了什么就用 video_brief，它只补写总结（十几秒），不重新分析"
                        if (v.parent / "brief.json").exists() and not (v.parent / "summary.json").exists() else "")
                     + ("，名字是下载时自动起的、不是真标题（知道讲什么就可以提议改名）" if library.auto_named(v.stem) else "")
                     + (f"，在剧集「{library.series_title(s)}」里" if (s := library.series_of(v)) else "")
                     + f"）文件：{v}" + _summary_of(v.parent) for v in self._videos()]
            return "\n".join(lines) or "还没有下载的视频"
        if what == "monitors":
            lines = [f"- {name}：{'开着' if on else '关着'}" for name, on, _ in self._monitors()]
            return "\n".join(lines) or "还没有开过自动运行的监控"
        if what == "apps":
            lines = []
            for a in self.st.apps(date.today()):
                flows = "；".join(f"「{f['name']}」（flow={f['stem']}）{f['steps']} 步" + ("，会往外发" if f["sends"] else "")
                                 + (f"，说明：{f['description']}" if f["description"] else "")
                                 + f"，最近一次：{_last_run(f['last'])}" for f in a["flows"])
                lines.append(f"- 应用「{a['title']}」（{a['platform']}）：{flows or '没有流程'}")
            return "\n".join(lines) or "还没有应用"
        if what == "audit":
            return self._audit_lines()
        raise ValueError("能查的是 persona（人格）、settings（设置）、memory（记忆）、schedule（定时任务）、"
                         "review（审核）、videos（下载的视频）、monitors（监控）、apps（应用和流程）、audit（最近的运行记录）")

    def run(self, name: str, args: dict, said: str = "") -> dict:
        """做一件：返回 {"say": 给模型的一句, "card": 卡片（rows + id）或 None}。出错抛 ValueError（说人话）。
        said：用户这件事里说过的话（往外发的要核对用户点了名）。"""
        action = self.actions.get(name)
        if action is None:
            raise ValueError(f"没有「{name}」这一项，能做的见清单")
        self._said = said
        done = action.run(args or {})
        card = None
        if done.rows:
            cid = uuid.uuid4().hex[:12]
            if done.undo is not None:
                self.changes[cid] = done.undo
            card = {"kind": "settings", "id": cid, "rows": done.rows, "undo": done.undo is not None, "undone": False,
                    "title": card_title(name, action.risk), "icon": card_icon(name, action.risk)}
        return {"say": done.say, "card": card}

    def merge(self, first: str, then: str) -> None:
        """同一次回答里接着改的：并进前一张卡片，撤销时一起撤（后改的先撤）。"""
        a, b = self.changes.pop(first, None), self.changes.pop(then, None)
        steps = [f for f in (b, a) if f is not None]
        if steps:
            self.changes[first] = lambda: [f() for f in steps]

    def undo(self, cid: str) -> bool:
        fn = self.changes.pop(cid, None)
        if fn is None:
            return False
        fn()
        return True

    # ---------- 人格 ----------
    def _persona_or_fail(self) -> dict:
        p = self.persona.get()
        if not p:
            raise ValueError("还没有人格设定：先去人格页做一下人格测试")
        return p

    def _save_persona(self, p: dict, before: dict, what: str, note: str) -> Callable[[], None]:
        """存人格 + 人格页修炼记录写一句；返回撤销（把改的那几项放回去，不动这期间别的改动）。"""
        line = {"kind": "talk", "what": what, "note": note, "plus": 0, "at": int(datetime.datetime.now().timestamp() * 1000)}
        p["log"] = [line, *(p.get("log") or [])][:20]
        self.persona.put(p, "assistant")
        keys = [k for k in set(before) | set(p) if k != "log" and before.get(k) != p.get(k)]

        def undo() -> None:
            now = self.persona.get() or {}
            for k in keys:
                if k in before:
                    now[k] = before[k]
                else:
                    now.pop(k, None)
            now["log"] = [x for x in now.get("log") or [] if x.get("at") != line["at"]]
            self.persona.put(now, "assistant")
        return undo

    def _stat(self, a: dict) -> Done:
        key = str(a.get("field") or "")
        if key not in STATS:
            raise ValueError("field 只能是 " + " / ".join(f"{k}（{v[0]}）" for k, v in STATS.items()))
        p = self._persona_or_fail()
        before = copy.deepcopy(p)
        old = int(p.get(key, 5))
        if a.get("value") not in (None, ""):
            new = int(a["value"])
        elif a.get("delta") not in (None, ""):
            new = old + int(a["delta"])
        else:
            raise ValueError("写 delta（往上几格，往下写负数）或 value（1–10）")
        new = max(1, min(10, new))
        name = STATS[key][0]
        if new == old:
            return Done([], f"{name}已经是 {stat_label(key, old)}（{old}/10），没改")
        p[key] = new
        diff = new - old
        undo = self._save_persona(p, before, f"你说要改{name}", f"{name} {'+' if diff > 0 else ''}{diff}")
        row = {"label": name, "before": stat_label(key, old), "after": stat_label(key, new)}
        if row["before"] == row["after"]:  # 同一档里挪了一格：写数字
            row["before"], row["after"] = f"{stat_label(key, old)} {old}", f"{stat_label(key, new)} {new}"
        return Done([row], f"{name}：{row['before']} → {row['after']}", undo)

    def _list_field(self, a: dict) -> tuple[str, str]:
        key, value = str(a.get("field") or ""), str(a.get("value") or "").strip()
        if key not in LISTS:
            raise ValueError("field 只能是 " + " / ".join(f"{k}（{v}）" for k, v in LISTS.items()))
        if not value:
            raise ValueError("value 写要加或要删的那一项")
        return key, value[:20]

    def _add(self, a: dict) -> Done:
        key, value = self._list_field(a)
        p = self._persona_or_fail()
        before = copy.deepcopy(p)
        items = list(p.get(key) or [])
        if value in items:
            return Done([], f"{LISTS[key]}里已经有「{value}」")
        p[key] = [*items, value]
        undo = self._save_persona(p, before, f"你说加上{LISTS[key]}「{value}」", f"{LISTS[key]} +「{value}」")
        return Done([{"label": LISTS[key], "before": "", "after": f"+ {value}"}], f"{LISTS[key]}加上了「{value}」", undo)

    def _remove(self, a: dict) -> Done:
        key, value = self._list_field(a)
        p = self._persona_or_fail()
        before = copy.deepcopy(p)
        items = list(p.get(key) or [])
        hit = next((x for x in items if x == value), None) or next((x for x in items if value in x), None)
        if hit is None:
            return Done([], f"{LISTS[key]}里没有「{value}」，现在有：{'、'.join(items) or '无'}")
        p[key] = [x for x in items if x != hit]
        undo = self._save_persona(p, before, f"你说去掉{LISTS[key]}「{hit}」", f"{LISTS[key]} −「{hit}」")
        return Done([{"label": LISTS[key], "before": "", "after": f"− {hit}"}], f"{LISTS[key]}去掉了「{hit}」", undo)

    def _name(self, a: dict) -> Done:
        value = str(a.get("value") or "").strip()[:12]
        if not value:
            raise ValueError("value 写新名字")
        p = self._persona_or_fail()
        before = copy.deepcopy(p)
        old = p.get("name") or ""
        if old == value:
            return Done([], f"已经叫「{value}」了")
        p["name"] = value
        undo = self._save_persona(p, before, f"你给它改名叫「{value}」", f"名字 {old} → {value}")
        return Done([{"label": "名字", "before": old, "after": value}], f"名字改成了「{value}」", undo)

    # ---------- 设置 ----------
    def _setting(self, a: dict) -> Done:
        from cyber_worker.studio.routes.settings import FIELDS, SettingsPatch, apply
        key = str(a.get("key") or "")
        if key not in SETTINGS:
            raise ValueError("key 只能是 " + "、".join(SETTINGS))
        name, labels = SETTINGS[key]
        value = a.get("value")
        if labels and value in labels.values():  # 「浅色」也认
            value = next(k for k, v in labels.items() if v == value)
        if isinstance(value, str) and value in ("开", "关", "true", "false", "on", "off"):
            value = value in ("开", "true", "on")
        try:
            checked = SettingsPatch(**{key: value}).model_dump(exclude_none=True)
        except Exception as e:  # pydantic 的校验错误：说清楚能填什么
            raise ValueError(f"{name}不能设成「{value}」") from e
        if key not in checked:
            raise ValueError(f"{name}要写一个值")
        sec, attr = FIELDS[key]
        old = getattr(getattr(self.st.app.config, sec), attr)
        new = checked[key]
        show = (lambda v: labels.get(v, v)) if labels else shown
        if old == new:
            return Done([], f"{name}已经是{show(old)}，没改")
        apply(self.st, {key: new})
        return Done([{"label": name, "before": show(old), "after": show(new)}], f"{name}：{show(old)} → {show(new)}",
                    lambda: apply(self.st, {key: old}))

    # ---------- 记忆 ----------
    def _memory(self):
        store = self.st.app.memory_store
        if store is None:
            raise ValueError("这里没有接记忆")
        return store

    def _remember(self, a: dict) -> Done:
        text = str(a.get("value") or "").strip()[:200]
        if not text:
            raise ValueError("value 写要记住的那句话")
        store = self._memory()
        items = store.load()
        if any(x.get("content") == text for x in items):
            return Done([], f"已经记着「{text}」了")
        store.save([*items, {"kind": "fact", "content": text, "quote": text, "at": datetime.date.today().isoformat()}])
        return Done([{"label": "记住", "before": "", "after": text}], f"记住了：{text}",
                    lambda: store.save([x for x in store.load() if x.get("content") != text]))

    def _forget(self, a: dict) -> Done:
        text = str(a.get("value") or "").strip()
        store = self._memory()
        items = store.load()
        hit = next((x for x in items if x.get("content") == text), None) or \
            next((x for x in items if text and text in x.get("content", "")), None)
        if hit is None:
            return Done([], f"没记着「{text}」这件事")
        store.save([x for x in items if x is not hit])
        return Done([{"label": "忘掉", "before": hit["content"], "after": ""}], f"忘掉了：{hit['content']}",
                    lambda: store.save([*store.load(), hit]))

    # ---------- 定时 ----------
    def _sched(self):
        sched = getattr(self.st, "scheduler", None)
        if sched is None:
            raise ValueError("这里没有接定时任务")
        return sched

    @staticmethod
    def _rule(a: dict) -> dict:
        from cyber_worker.engine.planner import SCHEDULE_RULE
        return {mine: a[src] for src, mine in SCHEDULE_RULE.items() if a.get(src) not in (None, "", [])}

    def _job_id(self, a: dict) -> int:
        try:
            return int(a.get("id"))
        except (TypeError, ValueError) as e:
            raise ValueError("写定时任务的编号 id（先查 schedule）") from e

    def _sched_add(self, a: dict) -> Done:
        sched = self._sched()
        job = sched.add(str(a.get("name") or ""), str(a.get("say") or ""), **self._rule(a))
        when = job.next_at[5:16].replace("T", " ")
        return Done([{"label": "新定时", "before": "", "after": f"{job.name} · {describe_rule(job)}"}],
                    f"新建了定时任务 #{job.id}「{job.name}」：{describe_rule(job)}，下次 {when}",
                    lambda: sched.delete(job.id) if sched.store.get(job.id) else None)

    def _sched_change(self, a: dict) -> Done:
        sched = self._sched()
        job_id = self._job_id(a)
        old = sched.store.get(job_id)
        if old is None:
            raise ValueError("没有这个编号的定时任务")
        rule = self._rule(a)
        extra = {k: a[k] for k in ("name", "say") if str(a.get(k) or "").strip()}
        if not rule and not extra:
            raise ValueError("写要改成什么：every_minutes / at / weekday / name / say")
        new = sched.change(job_id, **rule, **extra)
        rows = []
        if describe_rule(old) != describe_rule(new):
            rows.append({"label": old.name, "before": describe_rule(old), "after": describe_rule(new)})
        if old.name != new.name:
            rows.append({"label": "定时名字", "before": old.name, "after": new.name})
        if old.say != new.say:
            rows.append({"label": f"{new.name}要做的", "before": old.say, "after": new.say})
        back = {k: getattr(old, k) for k in ("every", "at", "weekday", "days", "monthday", "once", "between", "name", "say")}
        return Done(rows, f"改好了定时任务 #{new.id}「{new.name}」：{describe_rule(new)}",
                    lambda: sched.change(job_id, **back) if sched.store.get(job_id) else None)

    def _sched_on(self, a: dict, on: bool) -> Done:
        sched = self._sched()
        job_id = self._job_id(a)
        old = sched.store.get(job_id)
        if old is None:
            raise ValueError("没有这个编号的定时任务")
        if old.on == on:
            return Done([], f"「{old.name}」已经{'开着' if on else '暂停'}了")
        sched.change(job_id, on=on)
        return Done([{"label": old.name, "before": "开着" if old.on else "暂停", "after": "开着" if on else "暂停"}],
                    f"{'恢复' if on else '暂停'}了定时任务 #{job_id}「{old.name}」",
                    lambda: sched.change(job_id, on=old.on) if sched.store.get(job_id) else None)

    def _sched_delete(self, a: dict) -> Done:
        sched = self._sched()
        job_id = self._job_id(a)
        old = sched.store.get(job_id)
        if old is None:
            raise ValueError("没有这个编号的定时任务")
        sched.delete(job_id)
        return Done([{"label": "删掉定时", "before": old.name, "after": ""}], f"删掉了定时任务 #{job_id}「{old.name}」",
                    lambda: sched.add(old.name, old.say, old.on, **{k: getattr(old, k) for k in RULE_KEYS}))

    # ---------- 审核 ----------
    def _review(self):
        review = getattr(self.st, "review", None)
        if review is None:
            raise ValueError("这里没有接审核")
        return review

    def _pending(self, a: dict):
        review = self._review()
        try:
            item = review.queue.get(int(a.get("id")))
        except (TypeError, ValueError) as e:
            raise ValueError("写审核那条的编号 id（先查 review）") from e
        if item is None:
            raise ValueError("审核里没有这一条")
        if item.status != "pending":
            raise ValueError("这一条已经处理过了")
        return review, item

    def _review_send(self, a: dict) -> Done:
        review, item = self._pending(a)
        said = getattr(self, "_said", "")
        who = item.to.split(" · ")[-1].strip()
        named = (re.search(rf"(?:#|第|^|\D){item.id}(?:条|号|\D|$)", said) or (who and who in said) or item.to in said)
        if not named:  # 用户没点名这一条：是你自己挑的，不能替他发
            raise ValueError(f"用户没说要发第 {item.id} 条（给「{item.to}」）：先用 ask_user 把要发的列出来，用户点了再发")
        text = str(a.get("text") or "").strip() or item.draft
        review.approve(item.id, text)
        return Done([{"label": "发出去", "before": "", "after": f"给「{item.to}」：{text}"}],
                    f"第 {item.id} 条已确认发送（给「{item.to}」：{text}），后台马上交给助手去发")

    def _review_skip(self, a: dict) -> Done:
        review, item = self._pending(a)
        reason = str(a.get("reason") or "跳过")
        review.reject(item.id, reason)
        return Done([{"label": "不回", "before": "", "after": f"给「{item.to}」的那条（{reason}）"}],
                    f"第 {item.id} 条不回了（{reason}）",
                    lambda: review.queue.update(item.id, status="pending", reason="", decided_at=""))

    # ---------- 视频 ----------
    def _videos(self) -> list:
        from cyber_worker.flow.media import library
        return library.videos(self.st.user_data / "videos")

    def _video_named(self, a: dict):
        name = str(a.get("name") or "").strip()
        videos = self._videos()
        hits = [v for v in videos if v.stem == name] or [v for v in videos if name and name in v.stem]
        if not hits:
            raise ValueError(f"没有叫「{name}」的视频（先查 videos）")
        if len(hits) > 1:
            raise ValueError("有好几个对得上：" + "、".join(f"「{v.stem}」" for v in hits[:5]) + "，先 ask_user 问是哪一个")
        return hits[0]

    def _video_pick(self, a: dict) -> Done:
        from cyber_worker.studio.routes.videos import queue_for
        q = queue_for(self.st)
        item = next((i for i in q.items if i.status == "choose"), None)
        if item is None:
            raise ValueError("现在没有在等挑的视频")
        which = a.get("which")
        if which == "all" or which == ["all"]:
            picked = list(item.choices)
        else:
            nums = which if isinstance(which, list) else [which]
            try:
                picked = [item.choices[int(n) - 1] for n in nums if 1 <= int(n) <= len(item.choices)]
            except (TypeError, ValueError):
                picked = []
        if not picked:
            raise ValueError(f"which 要写第几个（1 到 {len(item.choices)}），或者 \"all\"")
        q.pick(item.id, [c["url"] for c in picked])
        return Done([], f"开始下载挑中的 {len(picked)} 个视频")

    def _video_rename(self, a: dict) -> Done:
        from cyber_worker.studio.routes.videos import rename_video
        video, root = self._video_named(a), self.st.user_data / "videos"
        try:
            old = json.loads((video.parent / "info.json").read_text(encoding="utf-8")).get("title") or video.stem
        except (OSError, ValueError, AttributeError):
            old = video.stem
        new = rename_video(root, video, str(a.get("title") or ""))
        title = " ".join(str(a.get("title") or "").split())[:200]
        self.st.hub.publish({"type": "video_queue"})

        def undo() -> None:
            rename_video(root, new, old)
            self.st.hub.publish({"type": "video_queue"})
        return Done([{"label": "视频名", "before": old, "after": title}], f"视频「{old}」改名叫「{title}」了", undo)

    def _video_series(self, a: dict) -> Done:
        root = self.st.user_data / "videos"
        names = a.get("names") if isinstance(a.get("names"), list) else [a.get("names") or a.get("name")]
        videos = list(dict.fromkeys(self._video_named({"name": n}) for n in names if str(n or "").strip()))
        if not videos:
            raise ValueError("names 写要整理的视频名（先查 videos）")
        title = library.series_name(" ".join(str(a.get("series") or "").split())[:60])
        target = library.make_series(root, library.safe_name(title), title) if title else root
        before = [(v, v.parent.parent, library.series_title(v.parent.parent) if library.series_of(v) else "") for v in videos]
        moved = [library.move_to(v, target) for v in videos]
        self.st.hub.publish({"type": "video_queue"})

        def undo() -> None:  # 挪回原来的地方（原来的剧集文件夹挪空删了就再建）
            for new, (_, parent, old_title) in zip(moved, before, strict=True):
                home = library.make_series(root, parent.name, old_title) if old_title else root
                library.move_to(new, home)
            self.st.hub.publish({"type": "video_queue"})
        where = f"放进了剧集「{title}」" if title else "拿出来单放了"
        return Done([{"label": "剧集", "before": "", "after": f"{v.stem} → {title or '单放'}"} for v in videos],
                    f"{len(videos)} 个视频{where}", undo)

    def _video_delete(self, a: dict) -> Done:
        from cyber_worker.studio.routes.videos import remove_video
        video = self._video_named(a)
        folder = video.parent
        binned = remove_video(video)
        self.st.hub.publish({"type": "video_queue"})  # 视频页跟着少一张

        def undo() -> None:  # 从废纸篓挪回视频库
            library.untrash(binned, folder)
            self.st.hub.publish({"type": "video_queue"})
        where = "挪进了废纸篓（卡片上能撤销）" if binned else "删掉了"
        return Done([{"label": "删掉视频", "before": video.stem, "after": ""}], f"视频「{video.stem}」{where}",
                    undo if binned else None)

    # ---------- 监控 ----------
    def _monitors(self) -> list[tuple[str, bool, object]]:
        """开过自动运行的监控：（名字, 开着没有, 流程文件）。"""
        from cyber_worker.flow.schema import Flow
        out = []
        for d in sorted(p for p in self.st.root.glob("*") if p.is_dir()):
            for path in sorted((d / "flows").glob("*.yaml")):
                if path.name.endswith(".pages.yaml"):
                    continue
                try:
                    flow = Flow.load(path)
                except Exception:  # noqa: BLE001, S112 —— 一个读不出来，别的照样列
                    continue
                if flow.auto is not None:
                    out.append((flow.name, bool(flow.auto.on), path))
        return out

    def _monitor(self, a: dict, on: bool) -> Done:
        from cyber_worker.flow.schema import Flow
        name = str(a.get("name") or "").strip()
        found = self._monitors()
        hits = [m for m in found if m[0] == name] or [m for m in found if name and name in m[0]]
        if len(hits) != 1:
            raise ValueError(f"没找到叫「{name}」的监控（先查 monitors）" if not hits
                             else "有好几个对得上，先 ask_user 问是哪一个")
        flow_name, was, path = hits[0]
        if was == on:
            return Done([], f"「{flow_name}」已经{'开着' if on else '关着'}了")

        def flip(value: bool) -> None:
            flow = Flow.load(path)
            flow.auto.on = value
            if value:
                self.st.forget_auto(path, flow)  # 重新打开：关着那阵的内容不算新的
            flow.dump(path)
            self.st.hub.publish({"type": "monitor_state", "key": "", "state": None})
        flip(on)
        return Done([{"label": f"监控「{flow_name}」", "before": "开" if was else "关", "after": "开" if on else "关"}],
                    f"{'打开' if on else '关掉'}了监控「{flow_name}」的自动运行", lambda: flip(was))


    # ---------- 应用、流程、运行记录 ----------
    def _flow_named(self, a: dict) -> tuple[str, dict, dict]:
        """按名字找流程（可加应用名）：(流程 id, 流程, 所在应用)。对不上或有好几个就说清楚。"""
        name, app = str(a.get("name") or "").strip(), str(a.get("app") or "").strip()
        stem = str(a.get("flow") or "").strip()
        apps = [x for x in self.st.apps(date.today()) if not app or app in (x["title"], x["platform"])]
        found = [(f["id"], f, x) for x in apps for f in x["flows"] if stem and f["stem"] == stem] \
            or [(f["id"], f, x) for x in apps for f in x["flows"] if f["name"] == name] \
            or [(f["id"], f, x) for x in apps for f in x["flows"] if name and name in f["name"]]
        if len(found) != 1:
            if not found:
                raise ValueError(f"没找到叫「{name}」的流程（先查 apps）")
            # 名字一样分不出来：列出各自的区别，用户的话能分就带上 flow，分不了就拿这些区别做选项问用户
            raise ValueError("有好几个对得上：" + "；".join(
                f"flow={f['stem']}：{x['title']} 的「{f['name']}」，{f['steps']} 步"
                + (f"，{f['description']}" if f["description"] else "") + f"，最近一次{_last_run(f['last'])}"
                for _, f, x in found[:4]) + "。用户的话分得出是哪个就带上 flow 再做；分不出就 ask_user，"
                "选项写各自的区别（几步、说明、最近跑得怎么样），不要写 flow")
        return found[0]

    def _flow_rename(self, a: dict) -> Done:
        fid, f, app = self._flow_named(a)
        title = " ".join(str(a.get("title") or "").split())[:80]
        if not title:
            raise ValueError("新名字是空的：title 写新名字")
        got = self.st.update_meta(fid, name=title)
        self._apps_changed()

        def undo() -> None:
            self.st.update_meta(fid, name=f["name"])
            self._apps_changed()
        return Done([{"label": f"{app['title']} 的流程", "before": f["name"], "after": got["name"]}],
                    f"流程「{f['name']}」改名叫「{got['name']}」了", undo)

    def _flow_describe(self, a: dict) -> Done:
        fid, f, _ = self._flow_named(a)
        text = " ".join(str(a.get("text") or "").split())[:200]
        self.st.update_meta(fid, description=text)
        self._apps_changed()

        def undo() -> None:
            self.st.update_meta(fid, description=f["description"])
            self._apps_changed()
        return Done([{"label": f"「{f['name']}」的说明", "before": f["description"], "after": text}],
                    f"流程「{f['name']}」的说明" + (f"改成「{text}」了" if text else "去掉了"), undo)

    def _flow_delete(self, a: dict) -> Done:
        from cyber_worker.studio.state import relocate_flow
        fid, f, app = self._flow_named(a)
        if self.st.recording and self.st.recording.flow_id == fid:
            raise ValueError("正在录制这个流程，先停止录制")
        path = self.st.flow_path(fid)
        trash = self.st.trash / f"flow-{app['platform']}-{datetime.datetime.now():%Y%m%d-%H%M%S}"
        moved = relocate_flow(path, trash, path.stem)  # 挪进回收站（连同参考图、锚点），过几天自动清掉
        self.st.latest.pop(fid, None)
        self._apps_changed()

        def undo() -> None:
            stem = self.st.unique_stem(app["platform"], path.stem)
            relocate_flow(moved, self.st.root / app["platform"] / "flows", stem)
            shutil.rmtree(trash, ignore_errors=True)
            self._apps_changed()
        return Done([{"label": f"删掉 {app['title']} 的流程", "before": f["name"], "after": ""}],
                    f"流程「{f['name']}」挪进了回收站（几天内能撤销）", undo)

    def _app_delete(self, a: dict) -> Done:
        name = str(a.get("app") or a.get("name") or "").strip()
        apps = self.st.apps(date.today())
        hits = [x for x in apps if name in (x["title"], x["platform"])] or [x for x in apps if name and name in x["title"]]
        if len(hits) != 1:
            raise ValueError(f"没找到叫「{name}」的应用（先查 apps）" if not hits
                             else "有好几个对得上（" + "、".join(x["title"] for x in hits[:4]) + "），先 ask_user 问是哪一个")
        app = hits[0]
        try:
            got = self.st.delete_app(app["platform"])
        except Exception as e:  # 录制中、执行中（HTTPException）：照原因说
            raise ValueError(getattr(e, "detail", None) or str(e)) from e
        self._apps_changed()

        def undo() -> None:
            self.st.restore_app(got["trash"])
            self._apps_changed()
        return Done([{"label": "删掉应用", "before": f"{app['title']}（{got['flows']} 个流程）", "after": ""}],
                    f"应用「{app['title']}」和它的 {got['flows']} 个流程挪进了回收站（几天内能撤销）", undo)

    def _audit_clear(self, a: dict) -> Done:
        raw = str(a.get("day") or "").strip()
        day = {"今天": date.today(), "昨天": date.today() - timedelta(days=1)}.get(raw)
        if day is None:
            try:
                day = date.fromisoformat(raw)
            except ValueError as e:
                raise ValueError("day 写日期（YYYY-MM-DD），或者今天、昨天") from e
        app = self.st.app
        n = app.audit.delete_day(day)
        app.storage.remove_day(day)
        self._apps_changed()
        return Done([{"label": "清空运行记录", "before": f"{day:%m-%d} 的 {n} 条", "after": ""}],
                    f"{day:%m-%d} 的运行记录清掉了（{n} 条）" if n else f"{day:%m-%d} 本来就没有运行记录")

    def _audit_lines(self, days: int = 3, most: int = 30) -> str:
        """最近几天的运行，新的在前：什么时候、哪个应用的哪个流程、结果（出问题的带上第几步和原因）。"""
        titles, _, owners = self.st.audit_apps()
        since = (date.today() - timedelta(days=days - 1)).isoformat()
        runs = [r for r in self.st.app.audit.runs() if r["at"][:10] >= since][::-1][:most]
        lines = []
        for r in runs:
            platform = r.get("platform") or owners.get(r["flow"])
            when = r["at"][5:16].replace("T", " ")
            lines.append(f"- {when} {titles.get(platform, platform or '')}「{r['flow']}」：{_last_run(r)}")
        return "\n".join(lines) or f"最近 {days} 天没有运行记录"

    def _apps_changed(self) -> None:
        self.st.hub.publish({"type": "apps"})  # 应用页、审计页跟着刷新


def _last_run(r: dict | None) -> str:
    if not r:
        return "没跑过"
    if r.get("bad"):
        return f"出问题（第 {r.get('step_id') or '?'} 步：{str(r.get('detail') or '')[:80]}）"
    if r.get("stopped"):
        return "中途停下了"
    return "空跑成功" if r.get("dry_run") else "成功"


def _shots_of(folder) -> int:
    """分析出来几个分镜（切回去的不算）：问「几个镜头」直接答，不用再去视频里找。"""
    try:
        shots = json.loads((folder / "brief.json").read_text(encoding="utf-8")).get("shots") or []
    except (OSError, ValueError, AttributeError):
        return 0
    return len([r for r in shots if not r.get("repeat")])


def _length_of(folder) -> str:
    """视频多长（下载时记下的；没记就空）：问「最长的」「多长」时用。"""
    try:
        sec = float(json.loads((folder / "info.json").read_text(encoding="utf-8")).get("seconds") or 0)
    except (OSError, ValueError, AttributeError):
        return ""
    if not sec:
        return ""
    h, m, s = int(sec // 3600), int(sec % 3600 // 60), int(sec % 60)
    return f"，时长 {h}:{m:02d}:{s:02d}" if h else f"，时长 {m}:{s:02d}"


SUMMARY_MAX = 200  # 每个视频的总结给模型看多少字：够回答「讲了什么」，几十个视频也不撑爆


def _summary_of(folder) -> str:
    """视频分析时写的总结（视频文件夹里的 summary.json）：有就接在这一行后面。"""
    try:
        overall = str(json.loads((folder / "summary.json").read_text(encoding="utf-8")).get("overall") or "").strip()
    except (OSError, ValueError, AttributeError):
        return ""
    return f"\n  总结：{overall[:SUMMARY_MAX]}" if overall else ""
