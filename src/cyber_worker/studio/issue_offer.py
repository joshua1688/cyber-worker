"""反馈问题放进聊天：抹好隐私的报告 → 输出积木卡片、要填的几项、填好的 GitHub 页面。审计页的预览在 static/audit/feedback.js。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cyber_worker.automation.agent.offer import WebForm
from cyber_worker.automation.agent.tools import show_blocks
from cyber_worker.automation.media import captures
from cyber_worker.engine import issue_report
from cyber_worker.studio import feedback
from cyber_worker.studio.activity import Activity
from cyber_worker.studio.updates import REPO

PICTURE, NOTE = "带上截图", "补充"
SUBMIT = ("Create", "Submit new issue")  # GitHub 提交按钮上的字：新旧两种页面
ATTACH = ("Paste, drop, or click to add files",)
UNCHECKED = "这次没法细查，你的原话先整段抹掉了。"


@dataclass(frozen=True)
class Prepared:
    title: str
    parts: dict[str, str]
    card: dict
    fields: list[dict]
    file: str = ""

    def form(self, values: dict[str, Any]) -> WebForm:
        picture = bool(self.file) and bool(values.get(PICTURE))
        url = feedback.github_link(self.title, {**self.parts, "note": str(values.get(NOTE) or "")}, picture)
        return WebForm(url, SUBMIT, rf"github\.com/{REPO}/issues/\d+", "GitHub", self.file if picture else "", ATTACH,
                       "user-attachments", "Uploading")


def _text(pieces: list[dict]) -> str:
    return "".join(f"[{p['mask']}]" if p.get("mask") else p["text"] for p in pieces).strip()


def _picture(st, tid: str) -> str:
    """停下那一步打好码的画面，存进图片库；没有、打不了码是空的。"""
    d = Activity(st).detail(tid)
    step = d["stop"]
    try:
        if step < 0 or not d["steps"][step]["pic"] or (jpg := feedback.frame(st, tid, step)) is None:
            return ""
        png, _whole = feedback.masked(st, jpg, d["steps"][step]["window"])
    except (ValueError, RuntimeError):
        return ""
    return captures.save(Path(st.user_data) / "captures", png, ".png", "capture")


def prepare(st, tid: str, note: str = "") -> Prepared:
    from cyber_worker.studio.routes.settings import version_now  # 路由要用到命令：放在这里免得互相导入
    got = feedback.report(st, tid, version_now())
    parts = {f["id"]: _text(f["pieces"]) for f in got["fields"]}
    masked = sum(bool(p.get("mask")) for f in got["fields"] for p in f["pieces"])
    steps = [s.strip() for s in parts.get("steps", "").split(issue_report.ARROW) if s.strip()]
    told = f"隐私已自动抹掉 {masked} 处。" if masked else "没发现隐私信息。"
    blocks: list[dict] = [
        {"type": "text", "text": f"**{_text(got['title'])}**"},
        {"type": "kv", "pairs": [[f["label"], parts[f["id"]]] for f in got["fields"] if f["id"] not in ("steps", "log")]}]
    if steps:
        blocks += [{"type": "text", "text": "**做到哪一步**"}, {"type": "list", "ordered": True, "items": steps}]
    if parts.get("log"):
        blocks.append({"type": "code", "text": parts["log"], "lang": "出错记录"})
    rel = _picture(st, tid)
    root = Path(st.user_data) / "captures"
    if rel:
        blocks.append({"type": "images", "layout": "grid", "cols": 1, "ratio": "auto", "images": [{"pic": 0}]})
    blocks.append({"type": "callout", "tone": "note", "text": told + ("" if got["checked"] else UNCHECKED)})
    fields: list[dict] = [*([{"type": "toggle", "label": PICTURE, "value": True}] if rel else []),
              {"type": "text", "label": NOTE, "value": note, "hint": "可以不写"}]
    card = {"kind": "show", "view": "blocks", "heading": "反馈预览", "blocks": blocks,
            "pics": [show_blocks.capture_pic(root, rel)] if rel else []}
    return Prepared(_text(got["title"]), parts, card, fields, str(captures.resolve(root, rel).resolve()) if rel else "")
