"""控制类工具：交差、做不了、问用户、交给审核。"""

from __future__ import annotations

from cyber_worker.engine import choice, cite
from cyber_worker.engine.voice.occasions import WRITTEN
from cyber_worker.flow.agent.base import LiveError
from cyber_worker.flow.agent.guards.finish import before_finish, drop_pointers
from cyber_worker.flow.agent.registry import Turn, tool
from cyber_worker.flow.agent.tools import attach, post
from cyber_worker.flow.agent.tools.flows import just_moves, uses
from cyber_worker.flow.agent.tools.qr_login import NOT_FOUND, QrLogin

NO_ANSWER_NOTE = "等了一阵没等到你回答，这件事先停在这儿；想接着做再跟我说"


MAX_QUESTIONS = 3  # 一件事最多问用户几次


@tool("finish")
def _do_finish(rt, c: Turn) -> None:
    """交差：先等在下的文件、过一遍交差前核对；新建的流程做成了顺手存下。"""
    run, a, st = c.run, c.args, c.task
    # 还有在下的：等下完再交差，结果有变就让它照新的说
    if run.files is not None and st.first("files") and (changed := rt._await_files(run)):
        st.done.append(changed)
        return
    files = [str(x) for x in a.get("files") or []]  # 要发给用户的本机文件
    if files and (bad := attach.problems(files)):
        st.done.append(bad)
        return
    marked = str(a.get("result", ""))  # 带出处编号的原样：核对出处、配引用原文用
    answer = cite.strip(marked)
    if note := before_finish(rt, c, marked, answer):
        st.done.append(note)
        return
    if a.get("attach") == "found" and run.found:  # 找到的原文由程序附上：不让模型一个字一个字抄（又慢又可能抄错）
        answer = f"{answer.rstrip()}\n\n" + "\n".join(run.found)
    goal = "；".join([run.text, *st.steers])  # 用户中途改了主意，按改过的算
    rec = st.rec
    building_done = st.building and rec.steps and not rec.mixed and not rec.unreplayable and not just_moves(rec.steps)
    outcome = rt._judge(goal, answer) if rt._judge and (building_done or st.saved_flow) else "done"
    if outcome not in ("done", "unknown"):  # 只从办成的里学
        if st.saved_flow:
            rt._library.discard(st.saved_flow)
        st.saved_flow, building_done = "", False
    if building_done:  # 省一次问模型：做完了直接存
        kept = rt._worth_keeping(run, rec, st.variables, goal, st.done)
        try:
            if kept:
                st.saved_flow = rt._library.save_built(
                    st.building, rec.app, rec.geo, rec.reference, rec.anchor(st.driver), kept,
                    variables=tuple(v for v in st.variables if uses(kept, v)), description=st.description)
        except (LiveError, ValueError, OSError):
            st.saved_flow = ""  # 没存上不影响回答
    if files:
        attach.attach(rt, run, files)
    if run.cards:
        answer = drop_pointers(answer)
    rt._suggest(run, str(a.get("suggest") or ""))
    with rt._lock:
        run.cites = cite.cites(marked, run.sources)
    judged = {"outcome": outcome} if rt._judge and (building_done or st.saved_flow) else {}  # 判过了：给修为时不用再判
    c.end({"result": answer, "note": answer or "做完了。", "flow_id": st.saved_flow or st.used_flow, **judged})


@tool("fail")
def _do_fail(rt, c: Turn) -> None:
    if back := c.task.ignored_pick(len(c.run.steps)):
        c.task.done.append(back)
        return
    raise LiveError(str(c.args.get("reason", "做不了")))


@tool("ask_user")
def _do_ask_user(rt, c: Turn) -> None:
    """问用户：等回答（选项 / 几道题一起问），回答当成用户补充的话；同一个问题不追着问。"""
    run, a, st = c.run, c.args, c.task
    question = str(a.get("question", "")) or "需要你说清楚一点。"
    options = list(a.get("options") or [])
    questions = list(a.get("questions") or [])
    if not options and not questions:  # 选项写在一句话里（「1）……2）……」）：拆开，页面一项一行
        question, options = choice.options_in(question)
    if question in st.asked or len(st.asked) >= MAX_QUESTIONS:  # 问过了还问：不再追着问，这件事到这里
        c.end({"note": f"这件事先放下了，还差：{question}"})
        return
    scan = None
    login = any(o.get("takeover") or o.get("secrets") for o in options)
    if (a.get("qr") or login) and c.driver is not None:
        # 问登录时程序自己在屏幕上找码（模型常常没写 qr）：有码就截下来放在问题下面给你扫，等的时候盯着登录页
        scan = QrLogin(rt, run, c.driver)
        if scan.start():
            # 扫码就是推荐的办法：下面的是扫不了时的备选，先填账号密码、再我来操作、再别的
            options = sorted(({k: v for k, v in o.items() if k != "recommend"} for o in options),
                             key=lambda o: 0 if o.get("secrets") else 1 if o.get("takeover") else 2)
        else:
            scan = None
            if not login:  # 说了有码、屏幕上却找不到：告诉模型，不问
                c.done.append(NOT_FOUND)
                return
    st.asked.append(question)
    reply = rt._wait_answer(run, question, options, questions, qr=scan)
    if reply is None:  # 等太久没等到：问题已经在聊天里了，收尾不再照抄一遍
        c.end({"note": NO_ANSWER_NOTE})
        return
    if questions:
        reply = rt._picked_many(run, question, questions, reply,
                                choice.situation_of(run.text) or str(a.get("about") or ""))
    elif options:  # 程序认得出的情况（只发来链接 / 文件）用程序的固定名字记，模型每次的说法都不一样
        reply = rt._picked(run, question, options, reply,
                           choice.situation_of(run.text) or str(a.get("about") or ""))
    st.steers.append(reply)
    st.done.append(f"问了用户「{question}」，用户回答：{reply}")
    first = str(options[0].get("title", "")) if options and isinstance(options[0], dict) else ""
    st.pick = (first, len(run.steps)) if first and reply.strip() == first.strip() else None


@tool("to_review")
def _do_to_review(rt, c: Turn) -> None:
    """模型自己写的话不直接发：放进审核，用户点了才发。"""
    a, done = c.args, c.task.done
    if a.get("occasion") in WRITTEN and rt._review:  # 评论、发帖、朋友圈：写作模块写成稿，预览 + 问现在发还是定时
        post.handle(rt, c)
        return
    to, text = str(a.get("to", "")), str(a.get("text", ""))
    if not rt._review:
        c.end({"note": f"拟好了，发给 {to}：{text}（这里没有审核，这次不会发）"})
        return
    opened = [x[3:] for x in done if x.startswith("打开 ") and "失败" not in x]
    item_id = rt._review(app=opened[-1] if opened else "", to=to, draft=text,
                         said=str(a.get("said", "")), why=str(a.get("why", "")), flow=str(a.get("flow", "")))
    c.end({"note": f"拟好了，放进了审核（第 {item_id} 条）：发给 {to}「{text}」。你在审核页点了才会发"})
