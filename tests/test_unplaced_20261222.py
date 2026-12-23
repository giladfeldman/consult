"""The backstop: a finding that is lost shows, whatever the layout was. The answers are the ones six
reviews found to lose a finding in some earlier version; the test loses each finding again, by hand."""
import time

import pytest

import consult as C
import findings as F
import test_findings_layouts_20261222 as LAY
import test_review_r1_20261222 as R1
import test_review_r2_20261222 as R2
import test_review_r3_20261222 as R3
import test_review_r4_20261222 as R4
import test_review_r5_20261222 as R5
import test_review_r6_20261222 as R6


def _answers():
    """Every answer text the review tests are run on."""
    out = {}
    for mod in (LAY, R1, R2, R3, R4, R5, R6):
        for fn in vars(mod).values():
            for mark in getattr(fn, "pytestmark", []):
                if mark.name != "parametrize" or "text" not in str(mark.args[0]):
                    continue
                for v in mark.args[1]:
                    v = v if isinstance(v, tuple) else (v,)
                    if isinstance(v[0], str):
                        out[v[0]] = next((tuple(x) for x in v[1:] if isinstance(x, (list, tuple))
                                          and "planted" in str(mark.args[0])), ())
    return sorted(out.items())


def test_any_finding_left_out_of_the_count_is_flagged():
    silent, tried = [], 0
    for text, planted in _answers():
        if planted and "## Verification" not in text:
            text = R6.V + text      # as its own test does: a copied line is no finding there
        blocks = F.split_findings(text, planted)
        for i, b in enumerate(blocks):
            if not any(F._claims(ln) for ln in b.splitlines()):
                continue            # a bullet with no place, severity or number: nothing to see
            tried += 1
            if not F.unplaced(text, blocks[:i] + blocks[i + 1:], planted):
                silent.append((text, b))
    assert tried > 100
    assert not silent, silent[:3]


@pytest.mark.parametrize("text", [
    "1. Claim 1 holds.\n2. Claim 2 holds.\n\nFinding: a.py:3 divides by two",
    "Finding: one\na.py:3\n\nFinding: two\nb.py:4", "Finding: a.py:3 is wrong.\nFinding: No guard at b.py:4.",
    "1. The lock is lost\n   Check:\n   1. start run A\n2. The zero is wrong",
    "1. a.py:3 is wrong\n\nHIGH: b.py:4 divides by two", "  1. HIGH a.py:3 lost lock\n\n  4. HIGH b.py:4 divides"])
def test_a_finding_merged_into_another_is_flagged(text):
    assert F.unplaced(text, [text])


@pytest.mark.parametrize("text", [
    "1. HIGH a.py:3 is wrong\n   Severity: HIGH\n   Finding: the guard is inverted\n   Check:\n   1. run it\n   2. read it\n\n"
    "2. b.py:4 is wrong\n> y = 2\nWhy: it divides", "findings: 0\n\nAll claims hold.", "No findings.",
    "## Verification\n\nTOKEN\n\n`a.py` line 9:\n```\nx = 1  # see b.py:4\n```\n\n## Findings\n\n1. a.py:3 is wrong"])
def test_a_clean_answer_is_not_flagged(text):
    res = F.analyze(text, planted=["x = 1  # see b.py:4"])
    assert res["unplaced"] == [] and "not in the counted ones" not in F.summary_line(res)


def test_the_flag_changes_no_count_and_is_in_the_summary():
    res = F.analyze("1. a.py:3 is wrong\n\n## Notes\n\nb.py:4 is wrong too")
    assert res["total"] == 1 and res["unplaced"] == ["b.py:4 is wrong too"] and not res["unrecognised"]
    assert C._evidence_row(res)["unplaced"] == 1
    assert "1 line(s) that look like part of a finding are not in the counted ones" in F.summary_line(res)


def test_a_declared_zero_with_a_cited_claim_is_a_plain_zero():
    res = F.analyze("findings: 0\n\nClaim 1 holds (a.py:3).")
    assert res["total"] == 0 and res["unplaced"] and "read the answer" not in F.summary_line(res), "it gave its count"


# Seventh review, of this flag alone (round 2026-12-22-consult-v1.2.1-review/r8): each was silent.
ONE = "1. a.py:3 loses the lock.\nCheck: run test_lock\nWhy: a second worker can take the lock first."


@pytest.mark.parametrize("rest", [
    "## Minor\n\n- [LOW] The message has a typo.", "## Minor\n\nLOW: the docstring is stale.", "## Other\n\n**HIGH** the lock is never released",
    "## Other\n\nFile: `b.py:4`\n> if not ok:", "### scripts/b.py:40\nThe divisor can be zero.", "## Division by zero\nb.py:4: 1/0",
    "## Also\n\nThe lock is never released.\nNo evidence available: I could not run it.",
    "## Other\n- Makefile:12 deletes the wrong directory.", "## Other\n- Finding 2: worker leaks memory.",
    "```python\nrun_test()\n\n2. HIGH b.py:4 leaks memory.", "````\n```\nx = 1\n````\n\n## Other\n\nHIGH: b.py:4 leaks memory",
    "- Severity: HIGH - b.py:4 leaks memory.", "Other problems:\n\n- b.py:4 divides by two\n- c.py:5 never closes the file",
    "**b.py:4 divides by two**\nWhy: it does."])
def test_every_mark_of_a_lost_finding_is_seen(rest):
    res = F.analyze(ONE + "\n\n" + rest)
    assert res["unplaced"] or res["total"] > 1, res


def test_a_planted_line_cited_again_is_still_seen():
    text = "## Verification\n\nb.py:4\n\n## Findings\n" + ONE + "\n\n## Other findings\n- b.py:4 leaks memory."
    assert F.analyze(text, planted=["b.py:4"])["unplaced"] == ["- b.py:4 leaks memory."]


@pytest.mark.parametrize("unit", ["b.py:4 ", "HIGH ", "a: ", "1. ", "> ", "Finding: ", "L9 ", "a/", "- a "])
def test_the_flag_is_quick_on_a_long_line(unit):
    t = time.process_time()      # not the clock: a busy computer is no slow pattern
    F.analyze(ONE + "\n\n## Other findings\n" + unit * 16000, planted=["b.py:4"])
    F.analyze("## Verification\n\n" + unit * 16000 + "\n\n" + ONE, planted=["b.py:4"])
    assert time.process_time() - t < 20


def test_a_quoted_sample_with_its_own_fence_is_no_finding():
    res = F.analyze(ONE + "\n````\n```\n2. HIGH b.py:4 is a sample\n```\n````\n\nEnd.")
    assert res["total"] == 1


# Eighth review (r9): a stray fence before a closed one, tables, a severity in small letters.
B = "`" * 3


@pytest.mark.parametrize("rest", [
    B + "\npytest\n\n2. HIGH b.py:4 divides by zero.\nCheck:\n" + B + "\npytest\n" + B,
    B + "python\nlock.release()\n\n2. b.py:4 divides by zero.\n" + B + "python\ny = 1 / n\n" + B,
    "````\npytest\n" + B + "\n\n2. HIGH b.py:4 divides by zero.",
    "| Severity | Place | Problem |\n|---|---|---|\n| HIGH | b.py:4 | divides |", "| Low | the text is stale |",
    "File: b.py:4\nSeverity: HIGH\nProblem: divides by zero", "## Minor\n\n- [Low] The message has a typo.",
    "## Minor\n\n- The lock is never released (medium).", "## Minor\n\n**Low severity:** the docstring is stale."])
def test_no_fence_table_or_small_letter_hides_a_finding(rest):
    res = F.analyze(ONE + "\n\n" + rest)
    assert res["unplaced"] or res["total"] > 1, res


def test_the_flag_is_quick_on_many_places():
    t = time.process_time()      # not the clock: a busy computer is no slow pattern
    F.analyze("1. a.py:1 x\n" + "\n".join("b.py:%d" % i for i in range(2, 40002)))
    assert time.process_time() - t < 20


def test_evidence_and_fields_of_a_finding_are_not_another_finding():
    res = F.analyze(ONE + "\n\n`b.py:4`\n> if not ok:\n\n- Check: b.py:4 again\n\nWhy: c.py:9 calls it.")
    assert res["total"] == 1 and res["unplaced"] == []


# Ninth review (r10): the answer's own count settles it, whatever the layout.
@pytest.mark.parametrize("tail,n", [("findings: 2", 2), ("**Findings:** 2 (1 HIGH, 1 LOW)", 2), ("Total findings: 2.", 2), ("findings: 2, both HIGH", 2), ("findings: 2; 1 HIGH, 1 LOW", 2), ("findings: 2 (1 HIGH (a.py), 1 LOW)", 2), ("findings: 0", 0),
                                    ("findings: 0 HIGH, 2 MED", None), ("> findings: 2", None), ("", None), (B + "\nx\n\nfindings: 2", 2)])
def test_the_count_an_answer_gives(tail, n):
    assert F.declared_count(ONE + "\n\n" + tail) == n


@pytest.mark.parametrize("lost", ["The divisor can be zero, which is wrong.", "- the divisor can be zero", "**Unchecked divisor**\nIt can be zero."])
def test_a_lost_finding_with_no_mark_at_all_shows_as_a_mismatch(lost):
    res = F.analyze(ONE + "\n\n" + lost + "\n\nfindings: 2")
    assert res["total"] == 1 and res["declared"] == 2 and C._evidence_row(res)["declared"] == 2
    assert "COUNT MISMATCH: the answer says it has 2 finding(s)" in F.summary_line(res)


def test_a_count_that_agrees_is_silent_and_one_that_was_not_counted_is_named():
    ok = F.summary_line(F.analyze(ONE + "\n\n## Notes\n\nb.py:4 is fine.\n\nfindings: 1"))
    assert "MISMATCH" not in ok and "read the answer" not in ok
    assert "NOT COUNTED (the answer says it has 2)" in F.summary_line(F.analyze("The lock is lost.\n\nfindings: 2"))


def test_every_seat_is_asked_for_its_count():
    assert "findings: <how many it reports, numbered or not>" in F.EVIDENCE_CLAUSE


@pytest.mark.parametrize("rest", [
    "Other problems:\n- b.py:4 divides by two\n- c.py:5 never closes the file", "## Other\n\n- scripts/b.py#L40 divides by zero.",
    "## Other\n\n- b.py:L40 divides.", "## Minor\n\n- Minor: the docstring is stale.", "## Other\n\n**Blocker:** the lock is never released.",
    "**Unchecked divisor (Medium)**\nb.py:4\nIt can be zero.", "- [Low] The error message has a typo."])
def test_more_ordinary_layouts_are_seen(rest):
    assert F.analyze(ONE + "\n\n" + rest)["unplaced"]


def test_the_count_line_is_no_part_of_the_last_finding():
    text = "1. a.py:3 loses the lock when two workers start at once on one queue."
    with_count = F.analyze(text + "\n\nfindings: 1")
    assert with_count["flags"] == F.analyze(text)["flags"] and with_count["flags"]["no_reasoning"] == 1


# Tenth review (r12).
def test_numbered_checks_do_not_stand_in_for_lost_findings():
    text = ("## Findings\n\n- [HIGH] a.py:3 loses the lock.\n- [LOW] b.py:4 divides by zero.\n\n"
            "## Checks passed\n\n1. Unit tests pass.\n2. Build passes.\n\nfindings: 2")
    assert "2 of the counted item(s) stand outside" in F.summary_line(F.analyze(text))
    text = "1. a.py:9 is wrong.\n\n## Notes\n\n- [HIGH] b.py:4 loses the lock.\n\nfindings: 1"
    assert "1 line(s) that look like part of a finding" in F.summary_line(F.analyze(text))


def test_a_count_heading_still_ends_the_finding_above_it():
    res = F.analyze("1. a.py:3 loses the lock.\n\n## Findings: 1\nCheck: pytest")
    assert res["findings"][0]["label"] == F.OPINION


def test_a_large_count_is_read_whole_or_not_at_all():
    assert F.declared_count("findings: 1000") == 1000 and F.declared_count("findings: 1,000") is None


def test_long_blanks_inside_many_lines_are_quick():
    t = time.process_time()      # not the clock: a busy computer is no slow pattern
    F.analyze(ONE + "\n\n## Appendix\n" + ("HIGH" + " " * 200 + "none" + " " * 200 + "x\n") * 100)
    F.analyze(ONE + "\n" + ("HIGH" + " " * 200 + "none" + " " * 200 + "x\n") * 100)
    assert time.process_time() - t < 20


# Checks of the r13 fix: where the counted items stand decides, not how a severity is written.
CHECKS = "\n\n## Checks passed\n\n1. Unit tests pass.\n\nfindings: 1"


@pytest.mark.parametrize("lead", [
    "- **High** - ", "- **High** \u2014 ", "- High - ", "- [high] ", "- (low) ", "- **low** - ", "- **Low severity:** ",
    "- Severity: HIGH - ", "- Severity: Major - ", "- Minor: ", "**Blocker:** ", "- **Major** ", "- High (new): ",
    "- `medium` ", "- \U0001f534 High: ", "| medium | ", "- __High__: ", "- **High.** ", "### High\n\n- ", "- ", "* ",
    "**High**\n\n- ", "## High\n\n- "])
@pytest.mark.parametrize("place", ["a.py:3 ", "", "`Makefile:12` "])
def test_a_lost_finding_shows_in_every_spelling_of_its_severity(lead, place):
    for head in ("## Findings\n\n", "**Findings**\n\n", "# Review\n\n## Main issues\n\n"):
        assert "read the answer" in F.summary_line(F.analyze(head + lead + place + "loses the lock." + CHECKS))


@pytest.mark.parametrize("text", [
    "**Blocker:** none.\n\nfindings: 0",
    "### 1. The lock is lost\n- File: a.py:3\n- Severity: High\n- Check: pytest\n\nfindings: 1",
    "## Findings\n\n### 1. The lock is lost\n- **File:** `a.py:3`\n- **Severity:** High\n- Check: pytest\n\nfindings: 1",
    "**High severity**\n\n1. a.py:3 loses the lock.\nCheck: pytest\n\nfindings: 1",
    "## Findings\n1. [High] a.py:3 loses the lock.\nCheck: pytest\n\n## Summary\n- **High severity:** 1\n"
    "- **Medium severity:** 0\n\nfindings: 1",
    "## Findings\n\nTwo, worst first.\n\n## High\n\n1. a.py:3 is wrong.\n\n## Low\n\n2. b.py:4 is slow.\n\nfindings: 2",
    "## Findings\n\n## 1. a.py:3 is wrong\n- Why: it is.\n\n## 2. b.py:4 is slow\n- Why: it is.\n\nfindings: 2",
    "## Findings\n\n1. a.py:3 is wrong.\n\n## Other issues\n\n2. b.py:4 is slow.\n\n## Notes\n\n- c.py:5 is fine.\n\nfindings: 2",
    "## Findings\n\n### Question 1\n\n1. a.py:3 is wrong.\n\n**High**\n\n2. b.py:4 is slow.\n\n## Pushback\n\n"
    "3. The brief is wrong.\n\nfindings: 3",
    "## Findings\n\n---\n\n1. a.py:3 is wrong.\n\n## Pushback\n\n2. The brief is wrong.\n\nfindings: 2",
    "1. a.py:3 loses the lock.\nCheck: pytest\n\n## Non-issues\n\n- b.py:4 is guarded.\n\nfindings: 1",
    "1. a.py:3 loses the lock.\n\n## Summary of findings\n\n- Blocking: 1\n- Non-blocking: 0\n\nfindings: 1",
    "### 1. The lock is lost\n\n**Issue**\na.py:3 releases it early.\n\n**Evidence**\n> lock.release()\n\nfindings: 1",
    "### Finding: a.py:3 loses the lock\nCheck: pytest\n\n### Finding: b.py:4 is slow\nCheck: pytest\n\nfindings: 2",
    "**Findings**\n\n**High priority**\n\n1. a.py:3 is wrong.\n\n**Pushback**\n\n- the brief is wrong\n\nfindings: 1",
    "## Findings\n\nOne, in the parser.\n\n## The lock\n\n1. a.py:3 is wrong.\n\nfindings: 1",
    "### 1. Issues with the lock\n- File: a.py:3\n- Check: pytest\n\nfindings: 1",
    "**1. Issues with the lock**\n- Why: it is.\n\nfindings: 1",
    "## Findings\n\n### 1. Issues with retries in a.py:3\nCheck: pytest\n\nfindings: 1",
    "## Findings\n\n### Blockers\n- None.\n\n### Non-blocking\n1. a.py:3 drops a row.\n\nfindings: 1",
    "1. a.py:3 drops a row.\n\n## Blockers\n\n- None.\n\nfindings: 1",
    "## Blockers\n- None found.\n\n## Non-blocking findings\n1. a.py:3 logs it.\nCheck: pytest\n\nfindings: 1",
    "I read a.py:3 first.\n\n## Details\n\n1. a.py:3 is wrong.\n\nfindings: 1",
    "**Findings**\n\n**1. a.py:3 is wrong**\n- Why: it is.\n\n**Notes**\n\n- High-level design in b.py:4 is fine.\n\nfindings: 1"])
def test_an_ordinary_answer_that_was_counted_in_full_is_silent(text):
    line = F.summary_line(F.analyze(text))
    assert "read the answer" not in line, line


def test_a_lost_heading_or_one_of_several_bullets_shows():
    for lost in ("### The lock is lost\n\nIt is never released.", "The divisor in b.py:4 is zero.",
                 "1. a.py:3 is wrong.\n\n### Low\n\n- the divisor is zero"):
        text = "## Findings\n\n%s%s" % (lost, CHECKS.replace(": 1", ": %d" % (1 + lost.startswith("1."))))
        assert "stand outside" in F.summary_line(F.analyze(text)), text


def test_a_bold_findings_label_ends_at_the_next_bold_one():
    text = "**Findings**\n\n- the lock is lost\n\n**Checks passed**\n\n1. Unit tests pass.\n\nfindings: 1"
    assert "stand outside" in F.summary_line(F.analyze(text))


PROOF = "## Verification\n\nCONSULT-765F8164000CB005\n\n"


@pytest.mark.parametrize("lost", [
    "## Blockers\n\n- The lock is never released.", PROOF + "## Blockers\n\n- High - a.py:3 loses the lock.",
    PROOF + "**Main issues**\n\n- a.py:3 loses the lock.", "# Review\n\n## Findings: 1\n\n- a.py:3 loses the lock.",
    "**Findings**\n\n**High priority**\n\n- a.py:3 loses the lock.", "## 2. Findings\n\n- the lock is lost",
    "## Findings\n\n## Blocker\n\n- a.py:3 loses the lock.",
    "## Findings\n\n### Blockers\n\n### Non-blocking\n- a.py:3 drops a row.",
    "**Findings**\n\n**a.py:3 loses the lock.**\nWhy: two workers can take it."])
@pytest.mark.parametrize("head", ["## Checks passed", "## Not blockers", "**Checks passed**"])
def test_the_findings_section_is_found_under_its_usual_names(lost, head):
    if lost.startswith("#") and head.startswith("*") and "**" not in lost:
        head = "## Notes"
    text = "%s\n\n%s\n\n1. Unit tests pass.\n\nfindings: 1" % (lost, head)
    assert "stand outside" in F.summary_line(F.analyze(text))


def test_every_seat_is_told_to_number_only_its_findings():
    assert "Number nothing else" in F.EVIDENCE_CLAUSE
