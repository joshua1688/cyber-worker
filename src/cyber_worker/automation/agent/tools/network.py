"""网络记录（抓包）：助手的网页窗口经过本机代理时，所有请求和响应都记下来了（automation/netcap）。

net_list：按网站、类型、关键字列出最近的请求；net_get：看一条的详情（头、正文、认出的一条条）；
net_save：把一条的响应正文存成文件（图片、视频、接口数据）给用户；
net_replay：把一条再发一次（能改、能起名存下来）。读评论时 read_all 自己用接口数据补全（_with_api）。"""
from __future__ import annotations

import dataclasses
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cyber_worker.automation.agent.feed_record import without_who
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.netcap import login, merge, redact, replay, resend, sites
from cyber_worker.automation.netcap.query import from_dict
from cyber_worker.automation.pagemodel import align
from cyber_worker.engine import planner
from cyber_worker.engine.units import file_size

LIST_MAX = 40         # net_list 一次最多列这么多条给模型
BODY_SHOWN = 6000     # net_get 给模型看的正文最多这么多字
ITEMS_SHOWN = 30      # net_get 列出认出的一条条最多这么多
RECENT = 1800         # read_all 补全时看最近这么多秒的接口数据
LOGIN_SAID = 3        # 接口拒绝时说的话最多列这么几种
LOGIN_ASK = ("要登录才能看更多（{why}）：先 ask_user 问用户要不要登录，选项是扫码登录 / 短信验证码 / 账号密码 / 不用了"
             "（画面上有登录二维码就写 qr: true）；登录好以后 read_all 写 more: true 从停下的地方接着读，"
             "读过的不再算；用户说不用了就照实说只读到这里")
CLICK_SHOWN = 12      # 点一下引出的请求没认出内容时，最多列这么几条
QUIET = 1.0           # 点完以后新请求停了这么久算来齐了
CONTENT_WORDS = {"comment": "评论", "post": "帖子", "video": "视频", "product": "商品", "user": "用户", "message": "消息",
                 "article": "文章"}
LINKED = ("file", "media")  # 要的就是地址：网址写全（签名去掉就下不了），正文不存
NO_CAPTURE = "这里没开抓包（设置里关了，或者代理没起来），看不到网络请求"
EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif", "video/mp4": ".mp4",
       "application/json": ".json", "text/html": ".html", "audio/mpeg": ".mp3", "image/avif": ".avif"}


def _link(row) -> str:
    """列请求时写的网址：文件、视频写完整的，别的遮掉凭证、只留开头。"""
    return row.url if row.kind in LINKED else redact.url(row.url)[:160]


class NetworkTools:
    """LiveRunner 的一部分：netcap 由工作室接上（automation/netcap/service.CaptureService）。"""
    netcap: Any = None
    capture_dir: Path | None = None
    _begin: Callable[..., Any]
    _act: Callable[..., Any]

    def _net_list(self, run, d) -> str:
        if self.netcap is None or not self.netcap.running:
            return NO_CAPTURE
        args = dict(d.args)
        if "minutes" in args:
            args["since"] = time.time() - float(args.pop("minutes") or 10) * 60
        q = from_dict(args)
        q.limit = min(q.limit, LIST_MAX)
        self._begin(run, "看网络记录", d.think)
        rows = self.netcap.rows(q)
        if not rows:
            return "网络记录里没有符合的请求（只记助手自己的网页窗口和接着的手机 / 平板里的）"
        lines = []
        for r in rows:
            tag = r.kind + (f"·{r.content}×{r.items}" if r.items else "")
            err = f" 出错：{r.error}" if r.error else ""
            lines.append(f"{r.id} {time.strftime('%H:%M:%S', time.localtime(r.started))} {r.method} {r.status} [{tag}] "
                         f"{file_size(r.size)} {_link(r)}{err}")
        return f"最近的网络请求（新的在前，{len(rows)} 条；看一条用 net_get 写编号）：\n" + planner.as_data("\n".join(lines))

    def _net_get(self, run, d) -> str:
        if self.netcap is None:
            return NO_CAPTURE
        ex_id = str(d.args.get("id") or "")
        store = self.netcap.store
        got = store.detail(ex_id)
        if got is None:
            return f"net_get 失败：没有编号 {ex_id} 的请求，先用 net_list 找"
        self._begin(run, "看一条网络请求", d.think)
        head = (f"{got['method']} {redact.url(got['url'])}\n状态 {got['status']} {got['reason']}，类型 {got['kind']}，"
                f"网站 {got['site']}（{got['site_kind']}），{file_size(got['size'])}"
                + ("，太大只存了前面" if got["truncated"] else "") + (f"\n出错：{got['error']}" if got["error"] else ""))
        want = str(d.args.get("part") or "body")
        if want == "headers":
            text = "请求头：\n" + "\n".join(f"{k}: {v}" for k, v in redact.headers(got["req_headers"])) + \
                   "\n\n响应头：\n" + "\n".join(f"{k}: {v}" for k, v in redact.headers(got["resp_headers"]))
            return head + "\n" + planner.as_data(text)
        if want == "items" or (want == "body" and got["items"]):
            items = store.items(exchange_id=ex_id, limit=ITEMS_SHOWN)
            if items:
                rows = [json.dumps({k: v for k, v in it.items() if k != "exchange"}, ensure_ascii=False) for it in items]
                more = f"\n（一共认出 {got['items']} 条，只列了前 {len(items)} 条）" if got["items"] > len(items) else ""
                return f"{head}\n认出的{got['content'] or '内容'}：\n" + planner.as_data("\n".join(rows)) + more
        if want == "request":
            body = store.request_body(ex_id)
            return head + "\n请求正文：\n" + planner.as_data((body or b"").decode("utf-8", "replace")[:BODY_SHOWN] or "（没有）")
        body = store.body(ex_id)
        if body is None:
            return head + "\n响应正文没存（图片、视频这类只记大小；要文件用 net_save）"
        if got["kind"] in ("image", "media", "font"):
            return head + "\n这是二进制文件，要给用户用 net_save 存下来"
        text = body.decode("utf-8", "replace")
        cut = f"\n（正文 {len(text)} 字，只给了前 {BODY_SHOWN} 字）" if len(text) > BODY_SHOWN else ""
        return head + "\n响应正文：\n" + planner.as_data(text[:BODY_SHOWN]) + cut

    def _net_save(self, run, d) -> str:
        if self.netcap is None:
            return NO_CAPTURE
        ex_id = str(d.args.get("id") or "")
        got = self.netcap.store.detail(ex_id)
        body = self.netcap.store.body(ex_id) if got else None
        if got is None or body is None:
            if got and got["kind"] in LINKED:
                return f"net_save 失败：这种只记了地址，没存正文。用 download_file 下这个地址：{got['url']}"
            return f"net_save 失败：编号 {ex_id} 没有存下来的响应正文"
        self._begin(run, "存下网络里的文件", d.think)
        folder = Path(self.capture_dir or "user_data/captures").parent / "netcap" / "saved"
        folder.mkdir(parents=True, exist_ok=True)
        name = Path(got["url"].split("?")[0]).name or ex_id
        if not Path(name).suffix:
            name += EXT.get(got["mime"], ".bin")
        path = folder / f"{ex_id}-{name[-80:]}"
        path.write_bytes(body)
        cut = "（太大只存了前面一部分）" if got["truncated"] else ""
        return f"存好了：{path}（{file_size(len(body))}）{cut}。要发给用户用 finish 的 files"

    def _site_of(self, driver) -> tuple[str, str]:
        url = getattr(driver, "page_url", lambda: "")() if driver is not None else ""
        return url, (sites.site_of(sites.host_of(url)) if url else "")

    def _feeds(self, rows) -> list[str]:
        """认出了一条条的请求：一行说是什么、几条、还有没有下一页。"""
        lines = []
        for r in rows:
            if not r.items:
                continue
            p = self.netcap.paging_of(r)
            more = f"；{p.words()}，要更多用 net_more 写这个编号" if p and p.more else (f"；{p.words()}" if p else "")
            lines.append(f"{r.id} [{CONTENT_WORDS.get(r.content, r.content)}×{r.items}] {redact.url(r.url)[:100]}{more}")
        return lines

    def _shown_items(self, items: list[dict]) -> str:
        out = []
        for it in items[:ITEMS_SHOWN]:
            meta = "，".join(x for x in (it.get("at", "")[:16], f"{it['likes']} 赞" if it.get("likes") else "",
                                        "回复" if it.get("parent") else "") if x)
            out.append(f"{it.get('who') or '（没名字）'}：{str(it.get('text') or it.get('title') or '')[:200]}"
                       + (f"（{meta}）" if meta else ""))
        more = f"\n……还有 {len(items) - ITEMS_SHOWN} 条（show 的 page 积木会全放上）" if len(items) > ITEMS_SHOWN else ""
        return planner.as_data("\n".join(out) + more)

    def _refresh_page(self, run, url: str, site: str) -> None:
        """抓到的数据重新和画面上读到的对一遍：show 的 page 积木用（接口里有、屏上没读到的排在后面）。"""
        items = self.netcap.page_items(site, time.time() - RECENT)
        if items:
            run.page = align.build(run.feed, items, url=url, site=site)

    def _click_capture(self, c: Turn) -> str:
        if self.netcap is None or not self.netcap.running:
            c.done.append(NO_CAPTURE + "，只点一下")
        url, site = self._site_of(c.driver)
        touch = getattr(c.driver, "pointer_type", lambda: "")() == "touch"  # 点的是手机 / 平板：只看那台设备发的
        t0 = time.time()
        click = dataclasses.replace(c.d, tool="click", args={"target": c.args["target"]})
        st = c.task
        self._act(c.run, click, st.driver, st.screen, st.variables, c.done, dict(c.seen), st.rec if st.building else None)
        if self.netcap is None or not self.netcap.running:
            return ""
        rows = self._wait_new(t0, site, float(c.args.get("wait") or 4), "device" if touch else "")
        if not rows:
            wait = float(c.args.get("wait") or 4)
            if touch:
                return (f"点了以后 {wait:.0f} 秒里没抓到这台设备的新请求：可能没发请求（条件没到、只弹了提示），"
                        "也可能这个 App 的请求抓不到（不认我们的证书、不走代理）。做没做成看画面")
            return f"点了以后 {wait:.0f} 秒里网页没发新的数据请求：数据可能早就在画面上，用 read_all 读"
        lines = self._feeds(rows)
        files = [f"{r.id} [{'文件' if r.kind == 'file' else '视频音频'}] {file_size(r.size)} {r.url}"
                 for r in rows if r.kind in LINKED and r.status < 400][:CLICK_SHOWN]
        got_files = ("\n引出的文件 / 视频地址（完整的，可以直接交给 download_file、install_app）：\n"
                     + planner.as_data("\n".join(files))
                     if files else "")
        # 改东西的请求（领取、提交）多是 POST：排前面，要重放的就在这里面
        acts = [f"{r.id} {r.method} {r.status} {redact.url(r.url)[:160]}"
                for r in sorted(rows, key=lambda r: r.method.upper() == "GET")
                if not r.items and r.kind not in LINKED][:CLICK_SHOWN]
        if not lines:
            return (f"点了以后来了 {len(rows)} 个请求" + (got_files or "，没认出一条条的内容")
                    + ("\n别的请求：\n" + planner.as_data("\n".join(acts)) if acts else ""))
        items = [i for r in rows if r.items for i in self.netcap.store.items(exchange_id=r.id, limit=2000)]
        self._refresh_page(c.run, url, site)
        return ("点了这一下引出的数据请求：\n" + "\n".join(lines) + "\n认出的内容（按接口给的顺序）：\n"
                + self._shown_items(items) + got_files + ("\n另外的请求：\n" + planner.as_data("\n".join(acts)) if acts else ""))

    def _wait_new(self, t0: float, site: str, wait: float, client: str = "") -> list:
        """client 空 = 自己的网页窗口，device = 接着的手机 / 平板。
        等这一下引出的请求：来了之后再静 QUIET 秒算齐；一个都没来最多等 wait 秒。"""
        end, last, seen = time.monotonic() + wait, time.monotonic(), 0
        rows: list = []
        while time.monotonic() < end:
            self.netcap.flush(0.5)
            rows = [r for r in self.netcap.since(t0, site)
                    if r.client == client and r.kind in ("api", "document", "file", "media", "other") and r.method != "CONNECT"]
            if len(rows) != seen:
                seen, last = len(rows), time.monotonic()
            elif rows and time.monotonic() - last >= QUIET:
                break
            time.sleep(0.2)
        return rows

    def _net_more(self, run, d) -> str:
        if self.netcap is None or not self.netcap.running:
            return NO_CAPTURE
        self._begin(run, "直接要接口的后面几页", d.think)
        items, pages, why = self.netcap.fetch_more(d.args["id"], int(d.args.get("pages") or 5),
                                                   int(d.args.get("limit") or 100))
        if not items:
            return f"没要到新的（{why}）"
        detail = self.netcap.store.detail(d.args["id"]) or {}
        url = detail.get("url", "")
        self._refresh_page(run, url, sites.site_of(sites.host_of(url)) if url else "")
        return f"接口又要了 {pages} 页，新拿到 {len(items)} 条（停下：{why}）：\n" + self._shown_items(items)

    def _net_replay(self, run, d) -> str:
        """照抓到的请求（或存过的）再发一次，把响应原样交给模型判断成没成。"""
        if self.netcap is None:
            return NO_CAPTURE
        a = d.args
        which, save_as, send = a.get("name") or a.get("id") or "", a.get("save_as") or "", a.get("send", True)
        self._begin(run, "重放请求" if send else "把请求存下来", d.think)
        change = resend.Edit(method=a.get("method") or "", url=a.get("url") or "", headers=a.get("headers") or {},
                             body=a.get("body"), fields=a.get("fields") or {})
        got = self.netcap.resend(which, change, send=send, save_as=save_as)
        kept = f"存成「{got.saved}」了，以后写 name 就能重放" if got.saved else ""
        if got.why:
            names = self.netcap.saved.names()
            return f"net_replay 失败：{got.why}" + (f"。存过的请求：{'、'.join(names)}" if names else "")
        if got.sent is None:
            return f"{kept}（这次没发）"
        ex, body = got.sent.exchange, got.sent.body
        head = f"重放了：{ex.method} {redact.url(ex.url)[:200]}（这次的编号 {ex.id}" + \
               ("，登录凭证换成了最近的" if got.renewed else "") + "）"
        if kept:
            head += f"。{kept}"
        if ex.error:
            unsure = "。对方可能已经照做了：先查一下现在的状态，别直接再发一次" if ex.error.startswith(replay.NO_REPLY) else ""
            return f"{head}\n出错：{ex.error}{unsure}"
        said, code = login.outcome_of(body)
        lines = [head, f"HTTP 状态 {ex.status} {ex.reason}（这只说明对方收到了，成没成看下面的内容）"]
        if said or code:
            lines.append("接口自己说：" + planner.as_data("，".join(x for x in (said, f"业务码 {code}" if code else "") if x)))
        if login.refusal(ex.url, ex.status, body):
            lines.append("登录过期了：让用户重新登录这个网站以后再重放")
        text = (body or b"").decode("utf-8", "replace")
        if not text:
            lines.append("响应正文是空的")
        elif "\x00" in text[:2000] or text[:2000].count("\ufffd") > 20:
            lines.append(f"响应正文是二进制（{got.sent.mime or '没写类型'}，{file_size(len(body or b''))}），看不出文字")
        else:
            cut = f"\n（正文 {len(text)} 字，只给了前 {BODY_SHOWN} 字）" if len(text) > BODY_SHOWN else ""
            lines.append("响应正文：\n" + planner.as_data(text[:BODY_SHOWN]) + cut)
        return "\n".join(lines)

    def _login_note(self, run, driver, wall: bool) -> str:
        """读完一页：画面上有登录墙，或抓包里这个网站的接口说要登录 → 告诉模型先问用户登录、登完接着读。
        这件事里已经问过登录（用户可能说了不用）就只让照实说。"""
        why: list[str] = ["画面上写着要登录才能往下看"] if wall else []
        asked = any("登录" in str(t.get("q") or "") for t in run.talk)
        # 问过以后只看提醒之后的拒绝：登录前被拒的那些不能再算
        since = getattr(run, "login_noted", 0.0) if asked else time.time() - RECENT
        if self.netcap is not None and self.netcap.running and (url := getattr(driver, "page_url", lambda: "")()):
            self.netcap.flush()
            got = self.netcap.refusals(sites.site_of(sites.host_of(url)), max(since, time.time() - RECENT))
            said = list(dict.fromkeys(r.said for r in got))[:LOGIN_SAID]
            if got:
                why.append(f"网站有 {len(got)} 个请求没给数据，说要登录（{'、'.join(said)}）")
        if not why:
            return ""
        if asked:
            return f"还是要登录才能看全（{'；'.join(why)}）：已经问过用户了，照实说只读到这里"
        run.login_noted = time.time()
        return LOGIN_ASK.format(why="；".join(why))

    def _with_api(self, run, driver) -> str:
        """read_all 读完后：用这个网站接口返回的数据补全屏上读到的（名字、完整正文、时间、赞数、头像）。"""
        if self.netcap is None or not self.netcap.running or not run.feed:
            return ""
        url = getattr(driver, "page_url", lambda: "")()
        if not url:
            return ""
        self.netcap.flush()
        items = self.netcap.page_items(sites.site_of(sites.host_of(url)), time.time() - RECENT)
        if not items:
            return ""
        run.page = align.build(run.feed, items, url=url, site=sites.site_of(sites.host_of(url)))
        run.feed, left = merge.with_api(run.feed, items)
        for f in run.feed:
            f["text"] = without_who(f.get("who"), str(f.get("text") or ""))
        filled = sum(1 for f in run.feed if f.get("api"))
        if not filled:
            return ""
        rows = [r for r in self.netcap.since(time.time() - RECENT, sites.site_of(sites.host_of(url))) if r.items]
        more = next((f"；接口 {r.id} {p.words()}：要更多不用再滚，net_more 写这个编号直接要后面几页"
                     for r in reversed(rows) if (p := self.netcap.paging_of(r)) and p.more and p.param), "")
        return f"网站接口的数据对上了 {filled} 条（名字、完整正文、准确时间、赞数已补上）" + \
               (f"；接口里还有 {left} 条屏上没读到，show 的 page 积木会放上" if left else "") + more


@tool("net_list")
def _do_net_list(rt, c: Turn) -> None:
    c.done.append(rt._net_list(c.run, c.d))


@tool("net_get")
def _do_net_get(rt, c: Turn) -> None:
    c.done.append(rt._net_get(c.run, c.d))


@tool("net_more")
def _do_net_more(rt, c: Turn) -> None:
    c.done.append(rt._net_more(c.run, c.d))


@tool("net_replay")
def _do_net_replay(rt, c: Turn) -> None:
    c.done.append(rt._net_replay(c.run, c.d))


@tool("click_capture", window=True)
def _do_click_capture(rt, c: Turn) -> None:
    if said := rt._click_capture(c):
        c.done.append(said)


@tool("net_save")
def _do_net_save(rt, c: Turn) -> None:
    c.done.append(rt._net_save(c.run, c.d))
