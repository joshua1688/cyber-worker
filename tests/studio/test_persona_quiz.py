"""人格测试：每道题都说清它决定什么；有没有孩子不直接问，从题里看出来。"""
import re
from pathlib import Path

STATIC = Path(__file__).parents[2] / "src/cyber_worker/studio/static"
WIZARD = (STATIC / "persona/wizard.js").read_text(encoding="utf-8")
QUIZ = (STATIC / "quips.js").read_text(encoding="utf-8").split("  quiz: {\n", 1)[1].split("\n  },\n", 1)[0]


def test_every_question_says_what_it_decides():
    listed = " ".join(re.findall(r"\.\.\.\[(.*?)\]\.map", WIZARD))
    asked = set(re.findall(r'"(\w+)"', listed)) | set(re.findall(r'id: "(\w+)"', WIZARD))
    told = dict(re.findall(r'^    (\w+): \{ group: "[^"]+", q: "[^"]+", why: "([^"]+)"', QUIZ, re.M))
    assert len(asked) == 13 and set(told) == asked


def test_children_are_not_asked_directly():
    assert "有没有孩子</h4>" not in WIZARD
    assert QUIZ.count('kids: "有"') == 1 and "kids: \"没有\"" not in QUIZ


def test_pasting_again_after_going_back_reopens_the_box():
    branch = re.search(r'else if \("wizPaste" in d\) \{(.*?)\}', WIZARD)[1]
    assert "w.pasted = false" in branch and 'w.paste = ""' not in branch  # 上次贴的也留着


def test_pasted_words_go_straight_to_the_result():
    assert '"wizDone" in d) { finishPaste(w); return; }' in WIZARD
    body = WIZARD.split("async function finishPaste(w) {", 1)[1].split("\n}\n", 1)[0]
    assert 'w.view = "profile"' in body and "fillFromWords(w, read)" in body and "w.step" not in body


def test_unanswered_questions_get_the_most_common_choice():
    scoring = (STATIC / "persona/scoring.js").read_text(encoding="utf-8")
    common = set(re.findall(r"(\w+): \d", re.search(r"const COMMON = \{(.*?)\}", scoring)[1]))
    doing = set(re.findall(r'"(\w+)"', re.findall(r"\.\.\.\[(.*?)\]\.map", WIZARD)[1]))
    assert common >= doing | {"sleep", "wake"}
    assert 'if (w.auto) return kids || "没有"' in scoring  # 贴几句话就出结果的：没提孩子就是没有
