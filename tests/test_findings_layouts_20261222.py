"""Findings are recognised in the layouts free models really use, and an unknown layout is never
reported as "0 findings" (2026-12-22: deepseek-v4.1-flash wrote two correct findings in bold)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import findings as F  # noqa: E402

LINE = "mean = total / 2   # the mean of the three values"


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.py").write_text("values = [2, 4, 9]\ntotal = sum(values)\n%s\n" % LINE,
                                           encoding="utf-8")
    return str(tmp_path)


HEADS = ["1. `sub/a.py:3` wrong divisor", "1) `sub/a.py:3` wrong divisor",
         "### 1. `sub/a.py:3` wrong divisor", "**1. `sub/a.py:3` - wrong divisor.**",
         "**1.** `sub/a.py:3` wrong divisor", "### **1.** `sub/a.py:3` wrong divisor",
         "__1. `sub/a.py:3` wrong divisor__", "Finding 1: `sub/a.py:3` wrong divisor",
         "**Finding 1:** `sub/a.py:3` wrong divisor", "**Finding 1** - `sub/a.py:3` wrong divisor",
         "## Issue #1: `sub/a.py:3` wrong divisor", "Finding: `sub/a.py:3` wrong divisor",
         "**Finding:** `sub/a.py:3` wrong divisor"]


@pytest.mark.parametrize("head", HEADS)
def test_each_layout_is_one_quoted_finding(repo, head):
    res = F.analyze("## Verification\n\nTOKEN\n\n---\n\n## Findings\n\n%s\n\n> %s\n\n**Why:** three values, "
                    "so the divisor is three and not two.\n" % (head, LINE), repo)
    assert res["total"] == 1 and res["counts"][F.QUOTE_VERIFIED] == 1, res["counts"]
    assert not res["unrecognised"]


def test_two_bold_findings_stay_two(repo):
    text = "**1. `sub/a.py:3` - one.**\n\n> %s\n\n---\n\n**2. `sub/a.py:3` - two.**\n\n> %s\n" % (LINE, LINE)
    assert F.analyze(text, repo)["total"] == 2


@pytest.mark.parametrize("text", ["findings: 0", "**Findings:** none", "I read sub/a.py:3; findings: 0.",
                                  "No findings. sub/a.py:3 is right.", "Finding: none"])
def test_a_real_zero_stays_zero(repo, text):
    res = F.analyze(text, repo)
    assert res["total"] == 0 and not res["unrecognised"]
    assert F.summary_line(res).startswith("0 finding(s)")


def test_an_unknown_layout_is_never_summed_up_as_zero(repo):
    res = F.analyze("The divisor at sub/a.py:3 is wrong.\n> %s\n" % LINE, repo)
    assert res["total"] == 0 and res["unrecognised"]
    line = F.summary_line(res)
    assert "NOT COUNTED" in line and not line.startswith("0 finding")


@pytest.mark.parametrize("text", ["**12 rows** differ", "*3* values", "2026 was fine", "3: a label"])
def test_bold_numbers_in_prose_are_not_items(text):
    assert F.split_findings(text) == []
