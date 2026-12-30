"""每日小任务：去做、换一批。"""
from __future__ import annotations

from urllib.parse import quote

from cyber_worker.engine.daily import BY_ID, DOING, DONE, TODO
from cyber_worker.studio.commands import Done, command, state
from cyber_worker.studio.routes.desktop import phone

PHONE = {  # 要手机、平板的，还差哪一步
    "kit": "还差一个连接组件：在 设置 › 功能组件 里下载「移动设备」",
    "bad": "连接组件没下成：到 设置 › 功能组件 里再下一次「移动设备」",
    "go": "连接组件正在下载，下好再来", "none": "先用数据线把安卓手机或平板接到电脑上，打开「USB 调试」",
    "allow": "在手机或平板上点一下「允许 USB 调试」"}
STATUS = {TODO: "还没做", DOING: "正在做", DONE: "做完了"}


def _daily(ctx):
    if ctx.st.daily is None:
        raise ValueError("这里没有接每日小任务")
    return ctx.st.daily


@state("daily", "今日小任务")
def show(ctx) -> str:
    return "\n".join(f"- 第 {i} 个「{x['title']}」：{STATUS[x['status']]}" + (f"，给了 {x['xp']} 修为" if x["xp"] else "")
                     for i, x in enumerate(_daily(ctx).items(), 1)) or "今天没有小任务"


@command("daily.do", "做今日小任务里的一个（先查 daily）：自己能做的另派一个帮手去做；要用户给链接、名字的会说要什么",
         params={"properties": {"index": {"type": "integer", "description": "第几个，1 到 3"}}, "required": ["index"]})
def do(ctx, a: dict) -> Done:
    daily = _daily(ctx)
    items, i = daily.items(), int(a["index"]) - 1
    if not 0 <= i < len(items):
        raise ValueError(f"今天只有 {len(items)} 个小任务")
    x = items[i]
    if x["status"] == DOING:
        raise ValueError(f"「{x['title']}」正在做")
    if x["status"] == DONE:
        raise ValueError(f"「{x['title']}」今天做过了")
    if x.get("device") and (why := PHONE.get(phone(ctx.st)["state"])):
        raise ValueError(why)
    if x.get("missing"):
        raise ValueError(f"「{x['title']}」还做不了：{x['hint']}")
    if x["ask"]:
        daily.begin(i)
        return Done([], f"「{x['title']}」要用户先给东西：{x['say']}", data={"open": f"/persona?draft={quote(x['say'])}"})
    from cyber_worker.automation.live import LiveError
    try:
        run = ctx.st.live.dispatch(x["say"], BY_ID[x["id"]].workflow if x["id"] in BY_ID else "")
    except LiveError as e:
        raise ValueError(str(e)) from e
    daily.begin(i, run)
    return Done([], f"「{x['title']}」另派了一个帮手去做，做完它自己会说结果", data={"run": run})


@command("daily.swap", "今日小任务换一批：正在做的留着，其余都换（做完的也换走）")
def swap(ctx, a: dict) -> Done:
    daily = _daily(ctx)
    if not daily.swap():
        raise ValueError("这几个都正在做，没有能换的")
    return Done([], "换好了：" + "、".join(f"「{x['title']}」" for x in daily.items() if x["status"] == TODO))
