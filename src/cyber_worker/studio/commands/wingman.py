"""代聊：替用户跟一个人聊、慢慢推进（engine/wingman）。开始、暂停、继续、不再代聊。"""
from __future__ import annotations

from dataclasses import replace

from cyber_worker.engine import wingman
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
    out = []
    for p in people:
        last = p.last
        line = f"- {p.who}（{p.app or '聊天软件'}）：{wingman.STAGES[p.stage]}，{'代聊中' if p.on else '暂停了'}"
        if last.get("signals"):
            line += f"；她最近：{last['signals']}"
        if p.goal:
            line += f"；用户想要：{p.goal}"
        out.append(line)
    return "\n".join(out)


WHO = {"type": "string", "description": "对方在聊天里的名字"}


@command("wingman.start", "开始替用户跟一个人聊（代聊）：对方来消息时判断聊到哪一步、她的反应，写好回复进审核，用户点了才发。"
         "盯着这段聊天的监控有就用，没有就照 app 自己建一个（看用户开着的窗口，不用录）", params={"properties": {
             "who": WHO,
             "app": {"type": "string", "description": "在哪个聊天软件（用户开着的程序名，比如「微信」）"},
             "monitor": {"type": "string", "description": "已有的、盯着这段聊天的监控名字（monitors 里的）；没有不写"},
             "goal": {"type": "string", "description": "用户想要的，用他的话，比如「慢慢熟起来，想约她出来」"}},
             "required": ["who"]})
def start(ctx, a: dict) -> Done:
    who, name, app = str(a["who"]).strip(), str(a.get("monitor") or "").strip(), str(a.get("app") or "").strip()
    have = monitors(ctx)
    found = ([m for m in have if m[0] == name] or [m for m in have if name in m[0]]) if name else \
        [m for m in have if who in m[0]]
    if len(found) > 1:
        raise ValueError("有好几个监控对得上，先 ask_user 问是哪一个")
    made = None
    if found:
        monitor, on = found[0][0], found[0][1]
    elif not app:
        raise ValueError(f"没有盯着和「{who}」聊天的监控，要知道在哪个聊天软件才能建：先 ask_user 问是哪个软件")
    else:
        made = make_monitor(ctx, app, who)
        monitor, on = made[0], True
    before = book(ctx).get(who)
    p = book(ctx).start(who, app=app, monitor=monitor, goal=str(a.get("goal") or ""))
    changed(ctx)
    warn = "" if on else f"（监控「{monitor}」的自动运行关着，要打开才读得到新消息）"
    how = ""
    if made:
        how = (f"。建了一个监控「{monitor}」盯着和她单独开着的那个聊天窗口，你用电脑时也照读" if made[2] else
               f"。建了一个监控「{monitor}」：你没动电脑时我去点开和她的聊天看一眼；把和她的聊天单独拖出来成一个窗口，"
               "就不用动你的鼠标了")
        if not made[3]:
            how += "（建的时候屏幕上不是和她的聊天，框的位置是估的：第一次读完到监控里看一眼框得对不对）"

    def undo() -> None:
        if before is None:
            book(ctx).remove(who)
        else:
            book(ctx).restore(before)
        if made:
            ctx.st.delete(made[1])
            ctx.st.hub.publish({"type": "monitor_state", "key": "", "state": None})
        changed(ctx)
    return Done([{"label": "代聊", "before": "", "after": f"{p.who}（{p.goal or '慢慢熟起来'}）"}],
                f"开始代聊「{p.who}」：她来消息时我先判断聊到哪一步，写好的回复放进审核，你点了才发{how}{warn}", undo)


def make_monitor(ctx, app: str, who: str) -> tuple[str, str, bool, bool]:
    """照用户开着的窗口建一个监控（engine 不碰文件，这里存）。返回（监控名, 流程编号, 是不是单独的聊天窗口）。"""
    from cyber_worker.flow.anchors import save_reference
    from cyber_worker.flow.monitor_setup import SetupError, build
    from cyber_worker.flow.vision.ocr import OcrUnavailable
    from cyber_worker.studio.state import platform_slug
    ocr = getattr(ctx.st.app.runner, "ocr", None)
    if ocr is None:
        raise ValueError("认字用不了，建不了监控：跟用户说在编辑器里录一个盯着这段聊天的监控")
    try:
        got = build(ctx.st.app.io, ocr.read, app, who, f"和{who}的聊天")
    except (SetupError, OcrUnavailable) as e:
        raise ValueError(str(e)) from e
    except Exception as e:
        raise ValueError(f"看不到「{app}」的窗口（{e}）：让用户把它打开、别最小化，再说一次") from e
    platform = platform_slug(got.flow.window.app)
    stem = ctx.st.unique_stem(platform, f"和{who}的聊天")
    path = ctx.st.root / platform / "flows" / f"{stem}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    flow = got.flow.model_copy(update={"name": stem})
    save_reference(path, flow, None, got.shot)
    flow.dump(path)
    ctx.st.hub.publish({"type": "monitor_state", "key": "", "state": None})
    ctx.st.hub.publish({"type": "apps"})
    return stem, ctx.st.flow_id(path), got.own_window, got.saw_her


def switch(ctx, a: dict, on: bool) -> Done:
    p = person(ctx, a)
    if p.on == on:
        return Done([], f"「{p.who}」已经{'在代聊' if on else '暂停了'}")
    book(ctx).update(p.who, on=on)
    changed(ctx)

    def undo() -> None:
        book(ctx).update(p.who, on=not on)
        changed(ctx)
    return Done([{"label": f"代聊「{p.who}」", "before": "代聊中" if not on else "暂停", "after": "代聊中" if on else "暂停"}],
                f"「{p.who}」{'接着代聊' if on else '先暂停了：她的消息照常读，不再替你写'}", undo)


@command("wingman.pause", "暂停代聊一个人（她的消息照读，不再替用户写）",
         params={"properties": {"who": WHO}, "required": ["who"]})
def pause(ctx, a: dict) -> Done:
    return switch(ctx, a, False)


@command("wingman.resume", "接着代聊一个暂停了的人", params={"properties": {"who": WHO}, "required": ["who"]})
def resume(ctx, a: dict) -> Done:
    return switch(ctx, a, True)


@command("wingman.stop", "不再代聊一个人（从代聊名单里拿掉，判断记录一起丢掉）",
         params={"properties": {"who": WHO}, "required": ["who"]})
def stop(ctx, a: dict) -> Done:
    p = person(ctx, a)
    book(ctx).remove(p.who)
    changed(ctx)
    kept = replace(p)

    def undo() -> None:
        book(ctx).restore(kept)
        changed(ctx)
    return Done([{"label": "代聊", "before": p.who, "after": ""}], f"不再代聊「{p.who}」了", undo)
