"""Third cross-model review of 1.2.1 (Fable, Sonnet and Opus, 2026-12-22, round
2026-12-22-consult-v1.2.1-review/r3). Each probe was watched failing on the code before its fix."""
import json
import os
import subprocess
import sys

import pytest

import consult as C
import findings as F
from test_review_r1_20261222 import MIMO
from test_review_r2_20261222 import _round
from test_release_hardening_r5_20261210 import _cfg

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")


# ------------------------------------------------------------ no answer can hang the round
@pytest.mark.parametrize("tail", ["", " x", " dispatch\n\nfindings: 0"])
@pytest.mark.parametrize("lead", ["", "> # ", "1. ", "**", "Finding: "])
def test_a_long_run_of_one_character_never_hangs(lead, tail):
    """In its own process with a limit: a hang inside a regular expression cannot be interrupted."""
    code = ("import sys; sys.path.insert(0, %r); import findings as F\n"
            "for ch in '-*_#>`= \\t.:,;()[]1a/\\\\\"~|':\n"
            "    for unit in (ch, ch + ' ', ' ' + ch):\n"
            "        F.analyze(%r + unit * 1500 + %r, planted=['x = 1', unit * 40])\n"
            % (SCRIPTS, lead, tail))
    subprocess.run([sys.executable, "-c", code], check=True, timeout=120,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# ------------------------------------------------------------ the proof of reading, again
@pytest.mark.parametrize("text,planted,n", [
    ("## Verification\n\nTOKEN\n\n1. HIGH a.py:3 is wrong\n\n## Claims that hold\n\nAll others hold.", (), 1),
    ("## Verification\n\nT\n\nx = 1\n\n1. HIGH a.py:3 is wrong\n\n## Other claims\n\nNo issues found.", ("x = 1",), 1),
    ("## Verification\n\nT\n\nx = 1\n\n1. The guard is inverted\n\n## Other claims\n\n- Claim 2 holds.", ("x = 1",), 1),
    ("## Verification\n\nT\n\n1. `a.py` line 9: x = 1\n2. `b.py` line 4: y = 2\n\nfindings: 0", ("x = 1", "y = 2"), 0),
    ("## Verification\n\nT\n\n- Line 9 of a.py: x = 1\n\nfindings: 0", ("x = 1",), 0),
    ("## Verification\n\nT\n\n3. (a.py:9) `x = 1`\n\nfindings: 0", ("x = 1",), 0)])
def test_what_follows_the_copied_lines_is_kept(text, planted, n):
    res = F.analyze(text, planted=planted)
    assert res["total"] == n and not res["unrecognised"], res["findings"]


@pytest.mark.parametrize("text", ["Finding: 0.5 is the wrong divisor at a.py:3", "Finding: 0-based index at a.py:3",
                                  "Finding: none of the callers check it"])
def test_a_finding_that_starts_with_a_zero_is_one(text):
    assert len(F.split_findings(text)) == 1


def test_a_finding_that_ends_in_a_planted_line_is_not_a_copy():
    assert len(F.split_findings("1. HIGH: x = 1", ("x = 1",))) == 1


# ------------------------------------------------------------ a zero about the whole answer, again
@pytest.mark.parametrize("text", [
    "## Consent lock\n\nNo issues found.\n\n## Zero detection\n\nThe divisor at a.py:3 is wrong.",
    "**Consent lock**\n\nNo issues found.\n\n**Zero detection**\n\nThe divisor at a.py:3 is wrong.",
    "### Findings: HIGH\n\nNone.\n\n### Findings: MED\n\nThe divisor at a.py:3 is wrong.",
    "### High severity\n\nNo issues found.\n\n### Medium severity\n\nThe guard at a.py:3 is inverted.",
    "No issues found, but the divisor at a.py:3 is wrong.",
    "No issues found; the divisor at a.py:3 is wrong.",
    "No issues found. However, the divisor at a.py:3 is wrong.",
    "findings: 0, except that a.py:3 divides by two.",
    "The report template still says\n> No issues found.\neven when the run failed.",
    "**Claim 2 \u2014 MED:** the divisor at a.py:3 is wrong.\n\nClaim 5 (lock):\nNo issues.",
    "## Findings\n\nThe divisor at a.py:3 is wrong.\n\nNone.",
    "High: the divisor at a.py:3 is wrong.\n\nfindings: 0"])
def test_a_zero_about_one_topic_is_not_the_answers(text):
    res = F.analyze(text)
    assert res["total"] == 0 and res["unrecognised"], res


@pytest.mark.parametrize("text", [
    "## Review\n\nNo issues found.", "## Findings\n\nfindings: 0", "### 2. Findings (numbered)\n\nNone.",
    "## 1. Verification\n\nT\n\n## 2. Findings\n\nfindings: 0", "## Summary\n\nfindings: 0", "**Findings**\n\nNone.", "Findings:\nnone", "## Claims\n\nClaim 1 holds.\n\n## Findings\n\nNo findings.",
    "-" * 60 + "\n\nfindings: 0", "High: none\n\nfindings: 0"])
def test_a_zero_under_a_heading_for_the_whole_answer_counts(text):
    res = F.analyze(text)
    assert res["total"] == 0 and not res["unrecognised"], res


# ------------------------------------------------------------ steps and `Finding:` fields, again
@pytest.mark.parametrize("text,n", [
    ("1. a.py:3 is wrong\nCheck:\n\n1. run it\n2. look", 1),
    ("1. a.py:3 is wrong\nCheck: run these:\n1. run it\n2. look\n\n2. b.py:4 is wrong", 2),
    ("1. a.py:3 is wrong\nCheck:\n1. run it\n```\npython x.py\n```\n2. look\n\n2. b.py:4 is wrong", 2),
    ("2. a.py:3 is wrong\nCheck:\n1. run it\n2. look\n\n3. b.py:4 is wrong", 2),
    ("### 1. `consult.py:311` race\n**Finding:** the caller at `consult.py:294` never re-checks.", 1),
    ("### 1. `consult.py:311` race\n\n**Finding:** the caller at `consult.py:294` never re-checks.", 1),
    ("1. scripts/a.py:3 the guard is inverted\nFinding: the caller at scripts/b.py:9 relies on it", 1),
    ("1. Claim 1 holds.\n2. Claim 2 holds.\n\nFinding: a.py:3 divides by two", 3),
    ("1. a.py:3 is wrong\n\nFinding: a.py:3 divides by two", 1),
    ("Finding: a.py:3 one\nFinding: a.py:3 two\n\n1. Claim 1 holds.", 3)])
def test_steps_and_fields_belong_to_their_finding(text, n):
    assert len(F.split_findings(text)) == n, F.split_findings(text)


# ------------------------------------------------------------ the caller, the lock, the record
@pytest.mark.parametrize("caller", ["xiaomi-mimo-v2.6-flash", "xiaomi.mimo-v2.6-flash", "opencode:mimo-v2.6-flash-free"])
def test_a_makers_name_in_front_is_still_the_same_model(caller):
    cfg = _cfg()
    cfg["_caller"] = {"key": "unknown", "model": caller}
    assert C.same_model_label(cfg, "unknown", ["free"])[0].startswith("SAME-MODEL")
    C.avoid_caller_model(cfg, caller)
    assert C.model_id_key(C.seat_model(cfg["seats"]["free"])) != C.model_id_key(MIMO)


@pytest.mark.parametrize("caller", ["xiaomi-mimo-3", "Other Model 3"])
def test_a_near_or_prose_name_stays_unknown(caller):
    cfg = _cfg()
    cfg["_caller"] = {"key": "unknown", "model": caller}
    assert any("CALLER-UNKNOWN" in x for x in C.same_model_label(cfg, "unknown", ["free"]))


def test_one_late_permission_error_does_not_end_the_wait(tmp_path, monkeypatch):
    now, n, real = [1000.0], [0], os.open
    monkeypatch.setattr(C.time, "time", lambda: now[0])
    monkeypatch.setattr(C.time, "sleep", lambda s: now.__setitem__(0, now[0] + 1.0))
    monkeypatch.setattr(C._FileLock, "_stale", lambda self, p: False)

    def busy(p, *a, **k):
        if str(p).endswith(".lock"):
            n[0] += 1
            if n[0] <= 5:
                raise FileExistsError(17, "held")
            if n[0] == 6:
                raise PermissionError(13, "delete pending")
        return real(p, *a, **k)
    monkeypatch.setattr(C.os, "open", busy)
    with C._ConsentLock(str(tmp_path / "f")) as lock:
        assert lock.held


def test_a_holder_whose_lock_was_taken_over_no_longer_holds_it(tmp_path):
    path = str(tmp_path / "f")
    with C._ConsentLock(path) as lock:
        assert lock.held
        with open(path + ".lock", "wb") as fh:
            fh.write(b"another run")
        assert not lock.held


def test_a_waiter_looks_again_before_it_removes_a_stale_lock(tmp_path):
    path = str(tmp_path / "f")
    lock = C._ConsentLock(path)
    with open(path + ".lock", "w") as fh:
        fh.write("the first waiter's new lock")
    lock._remove_stale()
    assert os.path.exists(path + ".lock") and not os.path.exists(path + ".lock.takeover")


def test_a_kept_answer_keeps_its_evidence_record(tmp_path, monkeypatch):
    first = _round(tmp_path, monkeypatch, "The divisor at a.py:3 is wrong.")
    monkeypatch.setattr(C, "run_seat", lambda *a, **k: pytest.fail("the kept answer was asked again"))
    args = ["round", "--seats", "sonnet", "--effort", "high", "--brief", str(tmp_path / "brief.md"),
            "--out-dir", str(tmp_path / "o"), "--yes", "--resume"]
    if not (tmp_path / "brief.md").exists():
        args[args.index(str(tmp_path / "brief.md"))] = str(next(p for p in tmp_path.glob("*.md")))
    repo = next(p for p in tmp_path.rglob("a.py") if "o" not in p.relative_to(tmp_path).parts).parent
    C.main(args + ["--repo", str(repo)])
    again = json.loads((tmp_path / "o" / "ROUND.json").read_text(encoding="utf-8"))
    assert again["seats"][0]["resumed"] and first["seats"][0]["evidence"]["unrecognised"] is True
    assert again["seats"][0]["evidence"] == first["seats"][0]["evidence"]
