from cyber_worker.engine.tui import menu

APPROVE = """• Running rm a.txt

  Would you like to run the following command?

  $ rm a.txt

› 1. Yes, proceed (y)
  2. Yes, and don't ask again (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""

DESCRIBED = """────────────────
 ☐ Fix

 Which fix do you want?

   1. Clamp (Recommended)
      Smallest change
 ❯ 2. Raise
      Callers must handle it
   3. Type something.
────────────────
   4. Chat about this

 Enter to select
"""


def test_a_numbered_menu():
    m = menu(APPROVE)
    assert m and len(m.options) == 3 and m.at == 0 and "$ rm a.txt" in m.ask
    assert m.find("3") == 2 and m.declines(2) and not m.declines(0) and m.find("yes") is None and m.find("9") is None


def test_options_with_a_line_of_explanation():
    m = menu(DESCRIBED)
    assert m and m.at == 1 and m.options[:3] == ("Clamp (Recommended)", "Raise", "Type something.")
    assert "Which fix do you want?" in m.ask
    assert m.find("raise") == 1


def test_a_menu_without_numbers_and_in_a_box():
    m = menu("│ Pick a theme   │\n│   Dark         │\n│ > Light        │\n│   Auto         │")
    assert m and m.options[-2:] == ("Light", "Auto") and m.options[m.at] == "Light"


def test_what_is_not_a_menu():
    for text in ("1. first\n2. second\n\n› Ask Codex to do anything\n\n  GPT default", "~ % ls\na\nb",
                 "❯ \n────\n  ? for shortcuts", ""):
        assert menu(text) is None
