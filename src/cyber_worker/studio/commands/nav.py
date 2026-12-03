"""打开应用里的某个页面。"""
from __future__ import annotations

from cyber_worker.studio.commands import Done, command, page_command

PAGES = {"persona": "人格", "apps": "应用", "review": "审核", "schedule": "定时", "videos": "视频", "audit": "审计",
         "settings": "设置"}


@command("page.open", "打开应用里的某个页面（设置是弹出的设置窗口）", scope="page", instant=True, params={
    "properties": {"page": {"type": "string", "enum": list(PAGES), "enumNames": list(PAGES.values())}},
    "required": ["page"]})
def open_page(ctx, a: dict) -> Done:
    return Done([], ctx.page("page.open", a) or f"打开了{PAGES[a['page']]}")


page_command("page.tour", "在这一页放新手引导（一步步指着讲这一页怎么用）", instant=True, done="开始新手引导了")
