"""对话的节奏（turn-taking）：什么时候算开口了、停顿了、说完了，插进来的一声算不算打断。只做判断，不碰声音和模型。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

ON, OFF = 0.5, 0.35      # 说话的可能性：到 ON 算在说，低于 OFF 才算停（中间的照旧，不来回跳）
START = 0.09             # 秒：连着这么久有声音才算开口，咳一声、碰一下不算
PAUSE = 0.2              # 秒：停这么久就先认字、先想怎么答，还不出声
SURE = 0.5               # 秒：停这么久算说完
DOUBT = 1.6              # 秒：字面像说完了，语气却没落下来，多等一会儿
UNSURE = 2.0             # 秒：话停在半截，等得最久。回话本来就要一秒多才备好，这几档比它长才有用
FINISHED = 0.5           # 听语气说完了的可能性，到这个数算说完
CUT_IN = 0.5             # 秒：它在说时你连着说了这么久还没停：不等停顿，先认一遍看要不要让你说

# 话停在这些字上多半还没说完：连词、介词、助词、口头的「嗯那个」
_HANGING = re.compile(
    r"(然后|而且|但是|可是|不过|因为|所以|如果|要是|或者|还有|以及|就是|比如|另外|首先|接着|虽然|假如|除了|关于|"
    r"那个|这个|那种|这种|什么的话|的话|的时候|之后|以后|之前|"
    r"和|跟|与|把|被|给|对|向|从|到|在|往|让|用|是|有|要|想|会|能|可以|应该|需要|帮我|我想|我要|你把|你帮我|"
    r"一个|几个|嗯|呃|额|啊这|and|but|or|the|to|a|of|if|because|so)$", re.I)
_BACKCHANNEL = re.compile(
    r"(嗯|恩|啊|哦|噢|喔|诶|哎|对|好|好的|好吧|是|是的|是吧|行|行吧|哈|呵|嘿|知道了|明白|明白了|ok|okay|yeah|uh|um|mm|hmm)+",
    re.I)
_MARKS = re.compile(r"[\W_]+")


def bare(text: str) -> str:
    return _MARKS.sub("", text).casefold()


def hold_for(text: str, finished: float) -> float:
    """说到这里停下来，再等多久没下文就算说完。finished：听语气说完了的可能性（0–1）。"""
    words = bare(text)
    if not words:
        return DOUBT
    done = re.search(r"[？?！!]\s*$", text)
    if not done and _HANGING.search(re.sub(r"[\W_]+$", "", text)):
        return UNSURE
    return SURE if finished >= FINISHED else DOUBT


def backchannel(text: str) -> bool:
    """只是在应一声（嗯、对、好），不是要插话。"""
    return bool(_BACKCHANNEL.fullmatch(bare(text)))


def echo_of(heard: str, spoken: str) -> bool:
    """听到的是它自己刚说的话（喇叭里的声音又进了麦克风）。识别会错几个字，所以看大部分对不对得上。"""
    a, b = bare(heard), bare(spoken)
    if len(a) < 4 or not b:  # 两三个字多半是在答它刚念的选项（「蓝的」），当回声就答不上话了
        return False
    if a in b:
        return True
    same = sum(m.size for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks() if m.size > 1)
    return same / len(a) >= 0.7


@dataclass
class TurnTaker:
    """一帧一帧地听，说出发生了什么：start 开口了、long 说了一阵还没停、pause 停顿了、
    resume 又接着说、end 说完了。
    hold：停多久算说完，认出字以后按 hold_for 改。"""
    hold: float = SURE
    talking: bool = False
    _loud: float = 0.0
    _quiet: float = 0.0
    _spoken: float = 0.0
    _paused: bool = False
    _long: bool = False
    _on: bool = False

    def feed(self, prob: float, seconds: float) -> str:
        self._on = prob >= (OFF if self._on else ON)
        if not self.talking:
            self._loud = self._loud + seconds if self._on else 0.0
            if self._loud < START:
                return ""
            self.talking, self._spoken, self._quiet = True, self._loud, 0.0
            self._paused = self._long = False
            self.hold = SURE
            return "start"
        if self._on:
            self._spoken += seconds
            self._quiet = 0.0
            if self._paused:
                self._paused, self.hold = False, SURE
                return "resume"
            if not self._long and self._spoken >= CUT_IN:
                self._long = True
                return "long"
            return ""
        self._quiet += seconds
        if not self._paused and self._quiet >= PAUSE:
            self._paused = True
            return "pause"
        if self._paused and self._quiet >= self.hold:
            self.reset()
            return "end"
        return ""

    @property
    def quiet(self) -> float:
        return self._quiet

    def reset(self) -> None:
        self.talking = self._paused = self._long = self._on = False
        self._loud = self._quiet = self._spoken = 0.0
