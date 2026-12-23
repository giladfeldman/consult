"""Sixth cross-model review of 1.2.1 (Fable, Sonnet and Sol, 2026-12-22, round
2026-12-22-consult-v1.2.1-review/r6). Each probe was watched failing on the code before its fix."""
import time

import pytest

import consult as C
import findings as F
from test_release_hardening_r5_20261210 import _cfg

V = "## Verification\n\nTOKEN\n\n"
NUMBERED = "1. The lock is held throughout the operation that writes to the record."


# ------------------------------------- only lines known to be the proof of reading are taken out
@pytest.mark.parametrize("text,planted,heads", [
    ("- a.py line 9: x = 1\n\n- HIGH a.py:3 the guard is inverted\n\n## Claims that hold\n\nClaim 2 holds.",
     ["x = 1"], ["- HIGH a.py:3 the guard is inverted"]),
    ("x = 1\n\n1. `a.py:3`\n   Severity: HIGH\n\n2. The divisor is wrong at b.py:4", ["x = 1"],
     ["1. `a.py:3`", "2. The divisor is wrong at b.py:4"]),
    ("x = 1\n\n1. a.py:3 deadlocks.\nWhy: the lock never releases.\n\n2. b.py:4 divides wrongly.", ["x = 1"],
     ["1. a.py:3 deadlocks.", "2. b.py:4 divides wrongly."]),
    ("x = 1\n\n- **HIGH** the guard is inverted (a.py:3)\n- **MED** b.py:4 drops the row\n> x = 1", ["x = 1"],
     ["- **HIGH** the guard is inverted (a.py:3)", "- **MED** b.py:4 drops the row"]),
    (NUMBERED + " (a.md:9)\n\n## Findings\n\nfindings: 0", [NUMBERED], []),
    (NUMBERED + " (a.md:9)\n\nfindings: 0", [NUMBERED], []),
    ("- x = 1 (a.py:9)\n\nfindings: 0", ["x = 1"], []),
    ("1. `a.py` line 9:\n\n```\nx = 1\n```\n2. CONSULT-0123456789ABCDEF\n\nfindings: 0", ["x = 1"], []),
    ("- a line it did not copy well\n\n## Findings\n\n- a.py:3 is wrong", ["x = 1"], ["- a.py:3 is wrong"]),
    ("- `x = 1` is wrong (a.py:9)", ["x = 1"], ["- `x = 1` is wrong (a.py:9)"])])
def test_the_proof_goes_and_every_finding_stays(text, planted, heads):
    assert [f["head"] for f in F.analyze(V + text, planted=planted)["findings"]] == heads


# ------------------------------------- the numbers after a Check:
@pytest.mark.parametrize("text,n", [
    ("1. a.py:3 is wrong\n\n2. The lock is lost\n   Check:\n   1. start run A\n   2. start run B\n"
     "3. The zero is wrong\n\n4. d.py:6 is wrong\n\n5. e.py:7 is wrong", 5),
    ("  1. HIGH a.py:3 lost lock\n     Check: run it.\n\n  2. HIGH b.py:4 divides wrongly.", 2),
    ("1. a.py:3 is wrong\nCheck:\n1. start\n2. stop\n\n3. c.py:4 is wrong\n\n4. d.py:6 is wrong", 3)])
def test_a_step_never_takes_the_findings_after_it(text, n):
    assert len(F.split_findings(text)) == n, F.split_findings(text)


# ------------------------------------- a zero about one part
@pytest.mark.parametrize("text", [
    "findings: 0 - consent locking\n\n## Finding parser\n\nIt loses a finding.",
    "findings: 0 (consent locking)\n\n## Finding parser\n\nAt scripts/findings.py:262 a finding is lost.",
    "No issues found.\n\nA table is read as zero (HIGH).",
    "**Claim 1** - proof\nNo issues found.\n\n**Claim 2** - zero\nA table is read as zero.",
    "**Claim 1** - proof\n\nNo issues found.\n\n**Claim 2** - zero\n\nDoes not hold: a table is read as zero."])
def test_a_zero_about_one_part_is_not_the_answer(text):
    assert F.analyze(text)["unrecognised"]


@pytest.mark.parametrize("unit", ["_ ", "_ *", "_\xa0", "` _ "])
@pytest.mark.parametrize("lead", ["1. a.py:3 x\nCheck: ", "1. a.py:3 x\nNo evidence available: ", "findings: 0"])
def test_marks_mixed_with_blanks_are_cut(lead, unit):
    t = time.process_time()      # not the clock: a busy computer is no slow pattern
    F.analyze(lead + unit * 60000 + "x")
    assert time.process_time() - t < 20


# ------------------------------------- the consent record
@pytest.mark.real_consent
def test_a_consent_folder_that_cannot_be_written_is_a_clean_refusal(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    real = C.io.open

    def denied(path, mode="r", *a, **k):
        if "w" in mode and str(path).endswith(".tmp"):
            raise PermissionError(13, "read-only")
        return real(path, mode, *a, **k)
    monkeypatch.setattr(C.io, "open", denied)
    with pytest.raises(C.ConsentFileBusy):
        C.record_consent(_cfg(), ["sonnet"])


def test_a_numbered_finding_before_a_findings_heading_stays():
    res = F.analyze(V + "1. HIGH a.py:3 is wrong\n\n## Findings I could not confirm\n\nNothing more.")
    assert res["total"] == 1


def test_a_seat_that_names_no_model_reads_as_none_everywhere():
    assert C.seat_model({"argv": ["tool"]}) is None and C.seat_model(None) is None
    assert C.same_model(C.seat_model({}), "x-1") is False
