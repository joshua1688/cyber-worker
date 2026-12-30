"""LiveRunner 的一部分：视频的工具拿到一个说法，先认出是哪个视频；对上好几个就停下来问用户。"""
from __future__ import annotations

import re
from pathlib import Path

from cyber_worker.automation.agent.state import Run
from cyber_worker.automation.media import library, which_video
from cyber_worker.automation.media.which_video import Known

_ALL = re.compile(r"全部|所有|每个|每一|每集|都|这几|那几|几集|几个视频")  # 说的是好几个视频


_QUOTED = re.compile(r"[「《『“]([^」》』”]{2,120})[」》』”]")


def answers(run: Run) -> int:
    """这件事里问过用户、得到回答的次数。"""
    return len(run.choices) + sum(1 for t in run.talk if t.get("answer"))


class WhichVideoTools:
    """LiveRunner 的一部分（mixin）。"""
    video_dir: Path | None
    _chosen_video: Path | None = None  # 这段对话里用户点名挑过的视频

    def _which_video(self, run: Run, tool: str, said: str, analysed: bool = False,
                     what: str = "") -> tuple[Known | None, str]:
        """说的是哪个视频 → (视频, 要告诉模型的一句)；认不出、对上好几个 → (None, 该怎么办)。
        analysed：只要分析过的；认出来的那个还没分析过，就说先分析。"""
        said = said.strip().strip("'\"")
        path = Path(said).expanduser()
        if self.video_dir is None:
            if path.is_file():
                return Known(path.stem, path, path.parent, which_video.DOWNLOADED), ""
            return None, f"{tool} 失败：找不到「{said}」"
        every = which_video.known(Path(self.video_dir))
        if not analysed:
            every = [k for k in every if k.path.is_file()]
        exact = next((k for k in every if path.is_absolute() and path in (k.path, k.folder)), None)
        if exact is None and path.is_file():  # 视频库外面的文件：就是它
            return Known(path.stem, path, library.brief_dir(Path(self.video_dir), path), which_video.DOWNLOADED), ""
        got = which_video.Match(one=exact, why="一样") if exact else which_video.match(said, every)
        if got.several:
            return None, self._ask_which(run, tool, said, got.several)
        if got.one is None:
            return None, f"{tool} 失败：{which_video.none_like(said, every)}"
        one = got.one
        if asked := self._must_ask(run, tool, one, every, what):
            return None, asked
        if analysed and not one.analysed:
            return None, (f"{tool} 失败：「{said}」是「{one.name}」，它还没做过视频分析。先用 video_brief（path 写 {one.path}），"
                          "分析好再来")
        return one, "" if got.why == "一样" else which_video.taken_as(said, one)

    def _named_video(self, run: Run) -> str:
        """用户的话里用「」《》引号写着的视频名（模型没填 video 时用它，不去猜刚才那个）：只认正好对上一个的。"""
        if self.video_dir is None:
            return ""
        every = which_video.known(Path(self.video_dir))
        for name in reversed(_QUOTED.findall(" ".join([run.text, *run.said]))):  # 后说的优先
            got = which_video.match(name, every)
            if got.one is not None and got.why in ("一样", "包含"):
                return name
        return ""

    @staticmethod
    def _ask_which(run: Run, tool: str, said: str, several: list[Known]) -> str:
        run.which = {str(k.path): k.name for k in several}
        run.which_answers = answers(run)
        run.candidates = (said, [k.folder.name for k in several])  # 挑了其中一个时说还有哪些
        return f"{tool} 还没开始：{which_video.ask_which(said, several)}"

    def _must_ask(self, run: Run, tool: str, one: Known, every: list[Known], what: str = "") -> str:
        """认出的这个，用户的原话是不是只对得上它：模型自己填了全名、没写名字也核对。还对得上别的就要先问（问过、
        这段对话里挑过它就不再问）；分析过的内容里只有它提到了要找的东西，也算分得出。空 = 不用问。"""
        words = " ".join(run.said or [run.text])
        if self._chosen_video == one.path or _ALL.search(words):  # 说的是全部：一个一个来，不用挑
            return ""
        if answers(run) > run.which_answers and run.which:  # 刚问过：记住挑的是哪个，接着聊不再问
            self._chosen_video = one.path
            return ""
        alike = ([k for k in every if str(k.path) in run.which] if run.which
                 else which_video.alike(words, one, every))
        if len(alike) < 2 or (what and which_video.only_one_mentions(what, alike) == one):
            return ""
        return self._ask_which(run, tool, words[-60:], alike)
