"""规则本：谁定的说了算（你改的 > 游戏的真实反应 > 游戏模块 / 模型），牌的规则来回换不丢东西。"""

from cyber_worker.engine.cards.rules import BUILT_IN
from cyber_worker.engine.cards.rules.book import apply, entries_of
from cyber_worker.engine.memory import InMemoryStore
from cyber_worker.engine.rulebook import RuleBook, rule, value_of


def test_precedence_user_over_seen_over_model():
    book = RuleBook(InMemoryStore())
    book.offer("g", [rule("n", "几个连成一线", "number", 5, unit="个")])
    book.set_value("g", "n", 4, by="seen")
    book.offer("g", [rule("n", "几个连成一线", "number", 5, unit="个")])  # 模型再说 5：不动
    assert value_of(book.entries("g"), "n") == 4
    book.set_value("g", "n", 6)  # 你改的
    book.set_value("g", "n", 3, by="seen")
    assert value_of(book.entries("g"), "n") == 6


def test_card_rules_round_trip_and_refusals_stick():
    rules = BUILT_IN["跑得快"]
    rows = entries_of(rules)
    assert "王炸" not in value_of(rows, "kinds")  # 没有王的牌就没有王炸
    assert apply(rules, rows) == rules
    book = RuleBook(InMemoryStore())
    book.offer("跑得快", rows)
    book.set_option("跑得快", "kinds", "连对", False, by="seen")
    book.offer("跑得快", entries_of(rules))  # 下次开局游戏模块又给一份：拒过的还是关着
    assert "pair_chain" not in apply(rules, book.entries("跑得快")).kinds
