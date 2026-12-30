"""download_file 一次下好几个：每个只下一次，有一个不行也不耽误别的。"""
from types import SimpleNamespace

from cyber_worker.automation.agent.tools.web import WebTools


class Inbox:
    def __init__(self):
        self.items, self.titles = [], {}

    def title_for(self, url, title):
        self.titles[url] = title

    def since(self, at):
        return list(self.items)


class Browser:
    def __init__(self, inbox):
        self.inbox, self.asked = inbox, []

    def link_url(self, ref):
        return {"e1": "https://a.com/1.mp4", "e2": "https://a.com/2.mp4"}.get(ref, "")

    def browser_download(self, url):
        self.asked.append(url)
        self.inbox.items.append(SimpleNamespace(url=url, name=url[-5:], started=0, status="going", kind="video", error=""))


def test_all_are_started_in_one_step_and_a_bad_one_does_not_stop_the_rest():
    inbox = Inbox()
    browser = Browser(inbox)
    rt = SimpleNamespace(inbox=inbox, _begin=lambda *a: None, _check=lambda: None, _poll_files=lambda run: None,
                         _follow_files=lambda run: None, _sleep=lambda s: None)
    rt._start_download = lambda *a: WebTools._start_download(rt, *a)
    run = SimpleNamespace(sniffed=[], files=None)
    d = SimpleNamespace(think="下", args={"target": "e1", "name": "第一个视频", "more": [
        {"target": "e9"}, {"target": "e2"}, {"target": "e1"}]})
    said = WebTools._download_file(rt, run, d, browser)
    assert browser.asked == ["https://a.com/1.mp4", "https://a.com/2.mp4"]
    assert "开始下载「1.mp4」" in said and "开始下载「2.mp4」" in said and "e9 不是一个链接" in said
