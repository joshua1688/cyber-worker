"""助手做过的每件事（user_data/runs/<日期>.jsonl）读出来给审计页看：一天有哪些、成没成、停在哪一步、当时的画面在哪段录像里。

标题、步骤、原因都在运行记录里，录像被清掉了照样看得到；画面优先从录像里取，没有录像就用没做成时留的那一帧。
"""
from __future__ import annotations

import json
import re
from collections import Counter
from contextlib import suppress
from datetime import date, datetime, timedelta
from pathlib import Path

from cyber_worker.automation import run_trace
from cyber_worker.engine.issue_report import FAILED, STOPPED, UNMET, crash_point, first_sentence, heading
from cyber_worker.engine.quote_marks import closed
from cyber_worker.engine.review import headline_of
from cyber_worker.engine.shown import for_user

DONE = "done"
JUDGED = "outcome_of"  # 做完以后才判出来的结果另写一行，值是那件事的编号
RECORDED = "recording_of"  # 录像存好以后另写一行它是哪个文件，值是那件事的编号
FRAMES = "frames"  # 没做成时的最后一帧，存在 runs/ 下面这个文件夹
SLACK = timedelta(seconds=1)  # 两边的记录只精确到秒
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_VARIES = re.compile(r"「[^」]*」|《[^》]*》|https?://\S+|\d+")  # 同一种错里每次不一样的部分


def drop_day(runs: Path, day: str) -> None:
    """删掉一天的运行记录和那天留的画面。"""
    (runs / f"{day}.jsonl").unlink(missing_ok=True)
    for f in (runs / FRAMES).glob(f"{day}-*.jpg"):
        f.unlink(missing_ok=True)


def _lines(path: Path) -> list[dict]:
    out = []
    with suppress(OSError):
        for raw in path.read_text(encoding="utf-8").splitlines():
            got = None
            with suppress(ValueError):
                got = json.loads(raw)
            out.append(got if isinstance(got, dict) else {})  # 坏行也占一个位置，后面的编号不变
    return out


def _status(run: dict, judged: dict[str, str]) -> str:
    got = str(run.get("status") or "")
    outcome = run.get("outcome") or judged.get(str(run.get("id") or "?"))
    return UNMET if got == DONE and outcome == "not_possible" else got if got in (DONE, FAILED) else STOPPED


def cause(reason: str) -> str:
    """同样的错认成一种：只看第一句，去掉引号里的名字、网址和数字。"""
    return _VARIES.sub("", first_sentence(reason))


def crash_cause(crash: str) -> str:
    """程序出错认类型和最里面那处代码：给用户看的话都是「出了点意外」，照它数会把不同的错算成一种。"""
    kind, where = crash_point(crash)
    return f"{kind}@{where}"


class TaskLog:
    def __init__(self, user_data: Path) -> None:
        self.runs, self.recordings = user_data / "runs", user_data / "recordings"

    def _file(self, day: str) -> Path:
        return self.runs / f"{day}.jsonl"

    def days(self) -> list[dict]:
        out = []
        for f in sorted(self.runs.glob("*.jsonl"), reverse=True):
            if _DAY.fullmatch(f.stem) and (rows := self.day(f.stem)):
                out.append({"day": f.stem, "runs": len(rows), "bad": sum(r["status"] in (FAILED, UNMET) for r in rows)})
        return out

    def day(self, day: str) -> list[dict]:
        """这一天的任务，新的在前。"""
        lines = _lines(self._file(day))
        judged = {str(x[JUDGED]): str(x.get("outcome")) for x in lines if x.get(JUDGED)}
        rows = [self._row(day, i, x, _status(x, judged)) for i, x in enumerate(lines) if x.get("text") and x.get("status")]
        same = Counter(r["cause"] for r in rows if r["status"] in (FAILED, UNMET))
        for r in rows:
            r["times"] = same.get(r["cause"], 1) if r["status"] in (FAILED, UNMET) else 1
        return rows[::-1]

    @staticmethod
    def _row(day: str, i: int, run: dict, status: str) -> dict:
        text, answer = str(run["text"]), for_user(str(run.get("answer") or ""), strict=False)
        text = headline_of(text) or text
        same = crash_cause(str(run["crash"])) if run.get("crash") else cause(answer)
        return {"id": f"{day}-{i}", "at": str(run.get("at") or ""), "text": text, "status": status,
                "title": closed(for_user(str(run.get("title") or ""))) or heading(text),
                "sec": run.get("sec"), "reason": answer if status != DONE else "", "hint": str(run.get("hint") or ""),
                "cause": f"{status}:{same}" if status in (FAILED, UNMET) else ""}

    def detail(self, tid: str) -> dict:
        """一件事：列表上那几样，加上最后的回答、每一步、停在哪一步、有没有当时的画面。"""
        day, _, n = tid.rpartition("-")
        lines = _lines(self._file(day)) if _DAY.fullmatch(day) and n.isdigit() else []
        row = next((r for r in self.day(day) if r["id"] == tid), None) if lines else None
        if row is None:
            raise KeyError(tid)
        run = lines[int(n)]
        video = self._video(run, lines)
        steps = [{"did": s["did"], "ok": bool(s["ok"]), "sec": round((s["think_s"] or 0) + (s["act_s"] or 0)), "t": s["t"],
                  "window": s["window"]}
                 for s in run_trace.steps_of(run.get("asks") or [], run.get("recorded") if video else None)]
        at = len(steps) - 1
        if row["status"] == FAILED:  # 最后一步多半是「停下来说了原因」：停在它前面没成的那一步
            at = next((i for i in range(len(steps) - 1, -1, -1)
                       if not steps[i]["ok"] and steps[i]["did"] != run_trace.GAVE_UP), at)
        frame = self._frame(run)
        for i, s in enumerate(steps):  # 留下的那一帧是结束时的：只算停下的那一步的画面
            s["pic"] = s["t"] is not None or (frame is not None and i == at)
            if s["t"] is None and i == at:
                s["window"] = run.get("window")
        return {**row, "answer": for_user(str(run.get("answer") or ""), strict=False), "steps": steps, "stop": at,
                "video": video.relative_to(self.recordings.resolve()).as_posix() if video else "",
                "frame": frame.name if frame else "", "crash": str(run.get("crash") or ""),
                "goal": str(run.get("title") or ""), "device": str(run.get("device") or ""), "model": str(run.get("model") or "")}

    def ids(self, *days: str) -> set[str]:
        """做过的事的编号（run.id）；不写哪几天就是全部。"""
        files = [self._file(d) for d in days] if days else self.runs.glob("*.jsonl")
        return {str(x["id"]) for f in files for x in _lines(f) if x.get("id") and x.get("text") and x.get("status")}

    def span(self, tid: str) -> tuple[str, datetime, datetime, list[float | None]]:
        """一件事的编号、开始和结束的时刻，每一步在第几秒。"""
        day, _, n = tid.rpartition("-")
        return self._span(_lines(self._file(day))[int(n)])

    @staticmethod
    def _span(run: dict) -> tuple[str, datetime, datetime, list[float | None]]:
        end = datetime.fromisoformat(str(run["at"]))
        return (str(run.get("id") or ""), end - timedelta(seconds=float(run.get("sec") or 0)), end,
                [a.get("at") for a in run.get("asks") or []])

    def running_at(self, at: datetime) -> list[str]:
        """这个时刻正在做的事（编号）。跨过半夜做完的记在第二天。"""
        out = []
        for day in (at.date(), at.date() + timedelta(days=1)):
            for x in _lines(self._file(day.isoformat())):
                if x.get("id") and x.get("at") and x.get("text"):
                    rid, start, end, _ = self._span(x)
                    if start - SLACK <= at <= end + SLACK:
                        out.append(rid)
        return out

    def _video(self, run: dict, lines: list[dict]) -> Path | None:
        """这件事的录像；没录、已经清掉了是 None。"""
        rel = run.get("video") or next((x.get("video") for x in reversed(lines)
                                        if run.get("id") and x.get(RECORDED) == run["id"]), "")
        path = (self.recordings / str(rel)).resolve()
        return path if rel and path.is_file() and path.is_relative_to(self.recordings.resolve()) else None

    def _frame(self, run: dict) -> Path | None:
        name = Path(str(run.get("shot") or "")).name
        path = self.runs / FRAMES / name
        return path if name and path.is_file() else None

    def delete_day(self, day: date) -> int:
        """清掉这一天的任务记录和留下的画面（录像不动，在视频页管）。"""
        n = len(self.day(day.isoformat()))
        drop_day(self.runs, day.isoformat())
        return n
