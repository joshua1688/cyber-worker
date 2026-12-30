"""代聊：替用户跟一个人聊、慢慢推进（engine/wingman）。开始、暂停、继续、不再代聊。"""
from __future__ import annotations

import datetime
import re
from dataclasses import replace

from cyber_worker.engine import wingman, wingman_facts
from cyber_worker.studio.commands import Done, command, state
from cyber_worker.studio.commands.monitor import monitors


def book(ctx) -> wingman.WingmanBook:
    got = getattr(ctx.st, "wingman", None)
    if got is None:
        raise ValueError("这里没有接代聊")
    return got


def changed(ctx) -> None:
    ctx.st.hub.publish({"type": "wingman"})


def person(ctx, a: dict) -> wingman.Person:
    who = str(a.get("who") or "").strip()
    got = book(ctx).get(who) if who else None
    if got is None:
        names = "、".join(p.who for p in book(ctx).people()) or "还没有"
        raise ValueError(f"没在代聊「{who}」（现在代聊的：{names}）")
    return got


@state("wingman", "代聊")
def show(ctx) -> str:
    people = book(ctx).people()
    if not people:
        return "还没有在代聊谁"
    out, today = [], datetime.date.today()
    for p in people:
        last = p.last
        line = f"- {p.who}（{p.app or '聊天软件'}）：{wingman.STAGES[p.stage]}，{'代聊中' if p.on else '暂停了'}"
        if last.get("signals"):
            line += f"；对方最近：{last['signals']}"
        if p.auto:
            line += "；自动发开着（写好不用确认，只在人格作息的在线钟点发，免打扰时段用 persona.hours 改）"
        if p.stepped_aside():
            line += "；用户自己正在聊，先不插话"
        if last.get("need"):
            line += f"；最近一条要用户拿主意：{last['need']}"
        for n in [*(x for x in p.open_notes if x not in p.notes[-2:]), *p.notes[-2:]]:
            line += f"；{n['at'][:16].replace('T', ' ')} 聊完一段：{n['talked']}"
            line += f"；人：{n['about']}" if n.get("about") else ""
            if n.get("todo"):
                line += f"；{'已经办好' if n.get('done') else '还等用户办'}：{n['todo']}"
        line += f"；想聊到：{wingman.STAGES[p.until]}{'（到了）' if p.reached else ''}"
        if p.facts:
            line += "；对方说过：" + "，".join(wingman_facts.shown(f, today) for f in p.facts)
        if p.gave_up:
            line += "；补过一句对方还是没回，停下了，等对方来消息"
        if p.refused:
            line += "；对方说不想聊了，不再主动找对方"
        if p.goal:
            line += f"；用户想要：{p.goal}"
        out.append(line)
    return "\n".join(out)


WHO = {"type": "string", "description": "对方在聊天里的名字"}

UNTIL = {"type": "string", "enum": list(wingman.STAGES[1:]), "enumNames": ["先聊熟就行", "聊到有好感", "约出来见面"],
         "description": "用户想聊到哪一步。他没说就先 ask_user 问，别替他定"}


@command("wingman.start", "开始替用户跟一个人聊（代聊）：对方来消息时判断聊到哪一步、对方的反应，写好回复进审核，用户点了才发。"
         "盯着这段聊天的监控有就用，没有就照 app 自己建一个（看用户开着的窗口，不用录）。手机上的聊天直接做这一步，不用先 "
         "open 手机；报错说没开着对方的聊天时再去点开", params={"properties": {
             "who": WHO,
             "app": {"type": "string", "description":
                     "在哪个聊天软件：电脑上的写程序名（「微信」），手机、平板上的写「手机上的 Soul」"},
             "monitor": {"type": "string", "description": "已有的、盯着这段聊天的监控名字（monitors 里的）；没有不写"},
             "goal": {"type": "string", "description": "用户想要的，用他的话，比如「慢慢熟起来，想约对方出来」"},
             "until": UNTIL}, "required": ["who", "until"]})
def start(ctx, a: dict) -> Done:
    who, name, app = str(a["who"]).strip(), str(a.get("monitor") or "").strip(), str(a.get("app") or "").strip()
    have = monitors(ctx)
    found = ([m for m in have if m[0] == name] or [m for m in have if name in m[0]]) if name else \
        [m for m in have if who in m[0]]
    if len(found) > 1:
        raise ValueError("有好几个监控对得上，先 ask_user 问是哪一个")
    made = None
    place = app
    if found:
        monitor, on = found[0][0], found[0][1]
    elif not app:
        raise ValueError(f"没有盯着和「{who}」聊天的监控，要知道在哪个聊天软件才能建：先 ask_user 问是哪个软件")
    else:
        made = make_monitor(ctx, app, who)
        place = made[4]
        monitor, on = made[0], True
    before = book(ctx).get(who)
    p = book(ctx).start(who, app=place, monitor=monitor, goal=str(a.get("goal") or ""),
                        until=wingman.STAGES.index(a["until"]))
    read_afresh(ctx, monitor)
    changed(ctx)
    paused = ctx.st.app.monitor is not None and ctx.st.app.monitor.paused
    warn = ""
    if paused:
        warn = "（监控现在是「全部暂停」，读不到对方的新消息：点页面顶上的「已暂停」接着盯）"
    elif not on:
        warn = f"（监控「{monitor}」的自动运行关着，要打开才读得到新消息）"
    how = ""
    if made:
        how = (f"。建了一个监控「{monitor}」盯着{place}里和对方的聊天：手机接着电脑、停在这个聊天上就能读。"
               "手机自己熄了屏，对方来消息时会点亮看一眼；按电源键锁了就不看"
               if made[5] else f"。建了一个监控「{monitor}」盯着和对方单独开着的那个聊天窗口，你用电脑时也照读" if made[2] else
               f"。建了一个监控「{monitor}」：你没动电脑时我去点开和对方的聊天看一眼；把和对方的聊天单独拖出来成一个窗口，"
               "就不用动你的鼠标了")
        if not made[3]:
            how += "（建的时候屏幕上不是和对方的聊天，框的位置是估的：第一次读完到监控里看一眼框得对不对）"

    def undo() -> None:
        if before is None:
            book(ctx).remove(who)
        else:
            book(ctx).restore(before)
        if made:
            ctx.st.delete(made[1])
            ctx.st.hub.publish({"type": "monitor_state", "key": "", "state": None})
        changed(ctx)
    return Done([{"label": "代聊", "before": "", "after": f"{p.who}（聊到{wingman.STAGES[p.until]}）"}],
                f"开始代聊「{p.who}」：对方来消息时我先判断聊到哪一步，写好的回复放进审核，你点了才发。"
                f"聊到「{wingman.STAGES[p.until]}」我告诉你{how}{warn}", undo)


def read_afresh(ctx, monitor: str) -> None:
    """忘掉这个监控读到哪了：下次读整屏重新看，她还没得到回复的话也会写草稿。"""
    if ctx.st.app.monitor is None:
        return
    for m in ctx.st.app.monitor.watch.monitors():
        if m.name == monitor:
            ctx.st.app.monitor.read_afresh(m.key)
            if drafter := getattr(ctx.st, "drafter", None):
                drafter.forget(m.key)


def make_monitor(ctx, app: str, who: str) -> tuple[str, str, bool, bool, str, bool]:
    """照用户开着的窗口建一个监控（engine 不碰文件，这里存）。
    返回（监控名, 工作流编号, 是不是单独的聊天窗口, 建的时候开着的是不是她, 在哪个软件, 是不是手机上的）。"""
    from cyber_worker.automation.anchors import save_reference
    from cyber_worker.automation.io.android import screen
    from cyber_worker.automation.io.android.adb import ASK_WHICH, AdbError, SeveralDevices
    from cyber_worker.automation.io.android.device import DeviceActionError
    from cyber_worker.automation.io.base import CalibrationError
    from cyber_worker.automation.monitor_setup import SetupError, build, build_on_device, windows_of
    from cyber_worker.automation.vision.ocr import OcrUnavailable
    from cyber_worker.studio.state import platform_slug
    ocr = getattr(ctx.st.app.runner, "ocr", None)
    if ocr is None:
        raise ValueError("认字用不了，建不了监控：跟用户说在编辑器里录一个盯着这段聊天的监控")
    io = ctx.st.app.io
    try:
        # 说了手机，或者电脑上没开这个程序：到接着的设备上找
        phone, said_phone = None, bool(screen.DEVICE_WORDS.search(app))
        if said_phone or not windows_of(io, app):
            try:
                phone = screen.find_app(app)
            except DeviceActionError:
                if said_phone:
                    raise
        if phone is None and said_phone:
            raise ValueError("电脑上没接手机或平板：请用户用数据线接上，在设备上允许 USB 调试，再说一次")
        if phone and (left := screen.unlock(phone.serial)):  # 用户让现在就开始：自己熄了屏的先点亮
            raise ValueError(left)
        got = (build_on_device(io.locate_window, io.capture, ocr.read, phone, who, f"和{who}的聊天") if phone
               else build(io, ocr.read, app, who, f"和{who}的聊天"))
    except SeveralDevices as e:
        raise ValueError(f"{e}。{ASK_WHICH}") from e
    except (SetupError, OcrUnavailable, AdbError, DeviceActionError, CalibrationError) as e:
        raise ValueError(str(e)) from e
    except Exception as e:
        raise ValueError(f"看不到「{app}」的窗口（{e}）：让用户把它打开、别最小化，再说一次") from e
    platform = platform_slug(got.workflow.window.app)
    stem = ctx.st.unique_stem(platform, f"和{who}的聊天")
    path = ctx.st.root / platform / "workflows" / f"{stem}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    workflow = got.workflow.model_copy(update={"name": stem})
    save_reference(path, workflow, None, got.shot)
    workflow.dump(path)
    ctx.st.hub.publish({"type": "monitor_state", "key": "", "state": None})
    ctx.st.hub.publish({"type": "apps"})
    place = f"{phone.kind}上的 {phone.name}" if phone else app
    return stem, ctx.st.workflow_id(path), got.own_window, got.saw_her, place, phone is not None


def switch(ctx, a: dict, on: bool) -> Done:
    p = person(ctx, a)
    if p.on == on:
        return Done([], f"「{p.who}」已经{'在代聊' if on else '暂停了'}")
    book(ctx).update(p.who, on=on, **({"refused": False} if on else {}))
    if on:
        read_afresh(ctx, p.monitor)
    else:
        withdraw_auto(ctx, p.who)
    changed(ctx)

    def undo() -> None:
        book(ctx).update(p.who, on=not on)
        changed(ctx)
    return Done([{"label": f"代聊「{p.who}」", "before": "代聊中" if not on else "暂停", "after": "代聊中" if on else "暂停"}],
                f"「{p.who}」{'接着代聊' if on else '先暂停了：对方的消息照常读，不再替你写'}", undo)


@command("wingman.pause", "暂停代聊一个人（对方的消息照读，不再替用户写）",
         params={"properties": {"who": WHO}, "required": ["who"]})
def pause(ctx, a: dict) -> Done:
    return switch(ctx, a, False)


@command("wingman.resume", "接着代聊一个暂停了的人", params={"properties": {"who": WHO}, "required": ["who"]})
def resume(ctx, a: dict) -> Done:
    return switch(ctx, a, True)


def withdraw_auto(ctx, who: str) -> None:
    review = getattr(ctx.st, "review", None)
    if review is not None:
        review.withdraw_auto(who)


AUTO_SAID = re.compile(r"自动|确认|直接发|审")  # 开自动发：用户的话里要提到这回事


@command("wingman.auto", "给代聊的一个人开 / 关自动发：开了以后写好的回复不用用户确认，等一会儿自己发出去（聊得来时很快就发）。"
         "用户明说要自动发才开",
         params={"properties": {"who": WHO, "value": {"type": "boolean", "description": "true 开，false 关"}},
                 "required": ["who", "value"]})
def auto(ctx, a: dict) -> Done:
    p, on = person(ctx, a), bool(a["value"])
    if p.auto == on:
        return Done([], f"「{p.who}」的自动发本来就{'开着' if on else '关着'}")
    if on and not ctx.clicked and not AUTO_SAID.search(ctx.said):
        raise ValueError(f"用户没明说给「{p.who}」自动发：先 ask_user 问，选项写「以后自动发」和「还是先给我看」")

    def put(value: bool) -> None:
        book(ctx).update(p.who, auto=value)
        if not value:
            withdraw_auto(ctx, p.who)
        changed(ctx)
    put(on)
    return Done([{"label": f"自动发「{p.who}」", "before": "关" if on else "开", "after": "开" if on else "关"}],
                f"「{p.who}」的回复写好了会自己发，发之前都能拦下。只在作息的在线钟点发，别的时候等上线再发；"
                "要你拿主意的事还是先问你" if on
                else f"「{p.who}」的回复写好了先给你看，你点了才发",
                lambda: put(not on))


@command("wingman.goal", "改代聊的一个人想聊到哪一步（目标）",
         params={"properties": {"who": WHO, "until": UNTIL}, "required": ["who", "until"]})
def goal(ctx, a: dict) -> Done:
    p, until = person(ctx, a), wingman.STAGES.index(a["until"])
    if p.until == until:
        return Done([], f"「{p.who}」本来就是聊到「{a['until']}」")

    def put(value: int, reached: str) -> None:
        book(ctx).update(p.who, until=value, reached=reached)
        changed(ctx)
    before, reached = p.until, p.reached
    put(until, "")
    return Done([{"label": f"和「{p.who}」聊到", "before": wingman.STAGES[before], "after": a["until"]}],
                f"和「{p.who}」就照「{a['until']}」来聊，到了告诉你", lambda: put(before, reached))


@command("wingman.done", "代聊小结里要用户办的事办好了，收走那一条。用户说办好了、不用办了时用",
         params={"properties": {"who": WHO, "at": {"type": "string", "description": "哪一段的：聊完的时间，照 wingman 里写的；"
                                                   "只有一件没办的不用写"}}, "required": ["who"]})
def done(ctx, a: dict) -> Done:
    p, at = person(ctx, a), str(a.get("at") or "").strip().replace(" ", "T")
    waiting = [n for n in p.open_notes if n["at"].startswith(at)]
    if not waiting:
        raise ValueError(f"「{p.who}」那边没有等你办的事")
    if len(waiting) > 1:
        which = "；".join(f"{n['at'][:16].replace('T', ' ')} {n['todo']}" for n in waiting)
        raise ValueError(f"有好几件没办的，写清 at 是哪一件：{which}")
    note = waiting[0]

    def put(value: bool) -> None:
        book(ctx).settled(p.who, note["at"], value)
        changed(ctx)
    put(True)
    return Done([{"label": f"「{p.who}」要办的事", "before": note["todo"], "after": "办好了"}], "收走了", lambda: put(False))


@command("wingman.stop", "不再代聊一个人（从代聊名单里拿掉，判断记录一起丢掉）",
         params={"properties": {"who": WHO}, "required": ["who"]})
def stop(ctx, a: dict) -> Done:
    p = person(ctx, a)
    book(ctx).remove(p.who)
    withdraw_auto(ctx, p.who)
    changed(ctx)
    kept = replace(p)

    def undo() -> None:
        book(ctx).restore(kept)
        changed(ctx)
    return Done([{"label": "代聊", "before": p.who, "after": ""}], f"不再代聊「{p.who}」了", undo)
