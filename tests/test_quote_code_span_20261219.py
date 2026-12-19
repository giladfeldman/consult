"""A quote wrapped in a Markdown code span is still the quoted text (found 2026-12-19).

The seeded-defect measurement for 1.2 showed Sonnet writing a blockquote whose whole line is a code span: a
real line, verbatim, inside a code span. The labeller compared the backticks too, struck the
quote and labelled the finding OPINION. The mechanism: Markdown decoration around a quote was
treated as part of the quote. One probe per member of that class:

- single backticks around a one-line blockquote (round findings)
- double backticks around a one-line blockquote
- stacked blockquote lines from different places, each wrapped
- a passage of consecutive lines, each wrapped
- a debate position quote wrapped in backticks (debate shares the matcher)
- control: an invented line in backticks is still struck
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import debate as D  # noqa: E402
import findings as F  # noqa: E402

SRC = (
    "def add_stock(self, name, qty):\n"
    "    self.stock[name] = self.stock.get(name, 0) + qty\n"
    "    return self.stock[name]\n"
    "\n"
    "def order(self, name, qty):\n"
    "    have = self.stock.get(name, 0)\n"
    "    if qty >= have:\n"
    "        raise ValueError('not enough')\n"
)


def _repo(tmp_path):
    (tmp_path / "ledger.py").write_text(SRC, encoding="utf-8")
    return str(tmp_path)


def _one(tmp_path, block):
    res = F.analyze(block, repo=_repo(tmp_path))
    assert res["total"] == 1, res
    return res["findings"][0]


def _statuses(f):
    return [q["status"] for q in f["quotes"] if q["kind"] == "blockquote"]


def test_single_backticks_around_a_blockquote(tmp_path):
    f = _one(tmp_path, "1. `ledger.py:2`: no check.\n"
                       "> `self.stock[name] = self.stock.get(name, 0) + qty`\n\n"
                       "   Why: nothing rejects a negative qty.\n   Wrong if: a guard exists.\n")
    assert _statuses(f) == ["verified"], f
    assert f["label"] == F.QUOTE_VERIFIED


def test_double_backticks_around_a_blockquote(tmp_path):
    f = _one(tmp_path, "1. `ledger.py:7`: wrong comparison.\n"
                       "> ``if qty >= have:``\n\n"
                       "   Why: the last unit cannot be ordered.\n   Wrong if: order of all units works.\n")
    assert _statuses(f) == ["verified"], f


def test_stacked_lines_from_different_places_each_wrapped(tmp_path):
    f = _one(tmp_path, "1. `ledger.py:2` and `ledger.py:7`: two places.\n"
                       "> `self.stock[name] = self.stock.get(name, 0) + qty`\n"
                       "> `if qty >= have:`\n\n"
                       "   Why: both are wrong.\n   Wrong if: either passes a test.\n")
    assert _statuses(f) == ["verified", "verified"], f


def test_a_passage_of_consecutive_lines_each_wrapped(tmp_path):
    f = _one(tmp_path, "1. `ledger.py:6-7`: the check.\n"
                       "> `have = self.stock.get(name, 0)`\n"
                       "> `if qty >= have:`\n\n"
                       "   Why: off by one.\n   Wrong if: the last unit can be ordered.\n")
    assert _statuses(f) and set(_statuses(f)) == {"verified"}, f


def test_a_debate_quote_wrapped_in_backticks(tmp_path):
    ev = {"E1": {"id": "E1", "name": "ledger.py", "lines": SRC.splitlines()}}
    got = D.check_quote({"evidence": "E1", "text": "`if qty >= have:`"}, ev, min_chars=8)
    assert got["status"] == "verified", got


def test_control_an_invented_line_in_backticks_is_still_struck(tmp_path):
    f = _one(tmp_path, "1. `ledger.py:2`: invented.\n"
                       "> `self.stock[name] = max(0, self.stock.get(name, 0) + qty)`\n\n"
                       "   Why: x.\n   Wrong if: y.\n")
    assert _statuses(f) == ["struck"], f
    ev = {"E1": {"id": "E1", "name": "ledger.py", "lines": SRC.splitlines()}}
    got = D.check_quote({"evidence": "E1", "text": "`if qty > have and qty < 0:`"}, ev, min_chars=8)
    assert got["status"] == "struck", got
