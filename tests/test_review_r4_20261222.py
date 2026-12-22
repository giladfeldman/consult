"""Fourth cross-model review of 1.2.1 (Fable and Sonnet, 2026-12-22, round
2026-12-22-consult-v1.2.1-review/r4). Each probe was watched failing on the code before its fix."""
import json
import subprocess
import sys

import pytest

import consult as C
import findings as F
import validate_output as V
from test_owner_decisions_20261219 import _brief_naming, _line
from test_release_hardening_r5_20261210 import _row, _stub_probe
from test_release_hardening_r6_20261210 import _repo_of
from test_review_r3_20261222 import SCRIPTS

T = "```"


@pytest.mark.parametrize("text,planted,heads", [
    ("%s\nx = 1\n%s\n\n## Findings\n\n1. HIGH a.py:3 is wrong" % (T, T), ["x = 1"], ["1. HIGH a.py:3 is wrong"]),
    ("%s\nx = 1\n%s\n\n1. HIGH a.py:3 is wrong" % (T, T), ["x = 1"], ["1. HIGH a.py:3 is wrong"]),
    ("`a.py` line 9:\n%spython\nx = 1\n%s\n`b.py` line 4:\n%spython\ny = 2\n%s\n\nfindings: 0" % (T, T, T, T),
     ["x = 1", "y = 2"], []),
    ("%s\nx = 1\n\n## Findings\n\n1. HIGH a.py:3 is wrong" % T, ["x = 1"], ["1. HIGH a.py:3 is wrong"]),   # never closed
    ("- `a.py` line 9:\n> x = 1\n- `b.py` line 4:\n> y = 2\n\nfindings: 0", ["x = 1", "y = 2"], []),
    ("> x = 1\n\n1. The guard is inverted\n\n## Other claims\n\n- Claim 2 holds.", ["x = 1"],
     ["1. The guard is inverted"]),
    ("1. `a.py:9`\n> x = 1\n\n## Findings\n\n1. a.py:3 is wrong", ["x = 1"], ["1. a.py:3 is wrong"]),
    ("x = 5\n\n1. HIGH a.py:9 is wrong\n> x = 1\n\n2. HIGH b.py:4 is wrong", ["x = 1"],
     ["1. HIGH a.py:9 is wrong", "2. HIGH b.py:4 is wrong"])])
def test_the_proof_of_reading_in_every_wrapping(text, planted, heads):
    res = F.analyze("## Verification\n\nTOKEN\n\n" + text, planted=planted)
    assert [f["head"] for f in res["findings"]] == heads
    if not heads:
        assert res["unrecognised"] is ("findings: 0" not in text)


@pytest.mark.parametrize("text", [
    "## Consent lock\n\n### Verdict\n\nNo issues found.\n\n## Zero detection\n\n### Verdict\n\nThe divisor at a.py:3 is wrong.",
    "## Consent lock\n\n**Verdict**\n\nNo issues found.\n\n## Zero detection\n\nThe divisor at a.py:3 is wrong.",
    "### Findings (HIGH)\n\nNone.\n\n### Findings (MED)\n\nThe divisor at a.py:3 is wrong.",
    "## Findings (consult.py)\n\nNone.\n\n## Findings (findings.py)\n\nThe divisor at a.py:3 is wrong.",
    "## Findings\n\nNo issues found.\n\n## Consent lock\n\nThe divisor at a.py:3 is wrong.",
    "The template says\n> Result. Findings: none.\nwhen the run failed."])
def test_a_topics_verdict_is_not_the_answers(text):
    res = F.analyze(text)
    assert res["total"] == 0 and res["unrecognised"], res


@pytest.mark.parametrize("text", ["# Review\n\n## Findings\n\nNone.", "## Claim 1\n\nHolds.\n\n## Findings\n\nNone.",
                                  "## Findings\n\nfindings: 0\n\n## Claims\n\nClaim 1 holds."])
def test_a_plain_zero_section_still_counts(text):
    res = F.analyze(text)
    assert res["total"] == 0 and not res["unrecognised"], res


@pytest.mark.parametrize("text,n", [
    ("1. Lock can be lost\n\nFinding: a.py:3 is wrong\n\n2. Zero can hide\n\nFinding: b.py:4 is wrong", 2),
    ("**1. Stale takeover**\n\n**Finding:** `a.py:294` never re-checks.\n\n**2. Zero**\n\n**Finding:** `b.py:60` too.", 2),
    ("1. a.py:3 is wrong\nCheck:\n1. run it\n2. b.py:4 is wrong\n3. c.py:5 is wrong", 3),
    ("1. a.py:3 is wrong\nCheck:\n1. open a.py:3\n2. look", 1)])
def test_titles_and_tight_lists(text, n):
    assert len(F.split_findings(text)) == n, F.split_findings(text)


def test_no_pattern_is_slow_on_a_run_of_blanks():
    code = ("import sys; sys.path.insert(0, %r); import findings as F\n"
            "for lead in ('HIGH', '**High**', 'Severity', 'Searched: \"x = 1\" in a', '1. a.py:3 x\\nCheck:',\n"
            "             '## Findings', 'Claim 1', 'findings:', 'No issues', '1. a.py:3 x\\nWhy:', 'wrong if'):\n"
            "    for ch in ' \\t*_`':\n"
            "        for text in (lead + ch * 4000 + 'x', '1. a.py:3 y\\n' + lead + ch * 4000 + 'b'):\n"
            "            F.analyze(text)\n" % SCRIPTS)
    subprocess.run([sys.executable, "-c", code], check=True, timeout=120,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


@pytest.mark.parametrize("how", ["interrupted", "older file", "other place"])
def test_a_kept_answer_is_read_again_for_its_record(tmp_path, monkeypatch, how):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", j) for j in range(12)]})
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: dict(
        _row(cfg_, name, V.OK), challenge_used=k.get("challenge"), text="1. a.py:3 is wrong\nCheck: run it"))
    brief, out = str(_brief_naming(tmp_path, ["a.py"])), tmp_path / "o"
    base = ["round", "--effort", "high", "--brief", brief, "--out-dir", str(out), "--repo", str(repo), "--yes"]
    C.main(base + ["--seats", "sonnet,opus"])
    old = next(out.glob("*-opus.findings.json"))
    if how == "interrupted":
        old.unlink()
    elif how == "older file":
        old.write_text('{"counts": {"SUPPORTED": 7}}', encoding="utf-8")
    monkeypatch.setattr(C, "run_seat", lambda *a, **k: pytest.fail("a kept answer was asked again"))
    C.main(base + ["--resume", "--seats", "opus" if how == "other place" else "sonnet,opus"])
    rows = {s["seat"]: s for s in json.loads((out / "ROUND.json").read_text(encoding="utf-8"))["seats"]}
    assert rows["opus"]["evidence"]["total"] == 1 and rows["opus"]["evidence"]["unrecognised"] is False
    assert json.loads(old.read_text(encoding="utf-8"))["total"] == 1


def test_a_second_denial_gets_its_own_two_seconds(tmp_path, monkeypatch):
    now, n, real = [1000.0], [0], C.os.open
    monkeypatch.setattr(C.time, "time", lambda: now[0])
    monkeypatch.setattr(C.time, "sleep", lambda s: now.__setitem__(0, now[0] + 1.0))
    monkeypatch.setattr(C._FileLock, "_stale", lambda self, p: False)

    def busy(p, *a, **k):
        if str(p).endswith(".lock"):
            n[0] += 1
            if n[0] in (1, 6):
                raise PermissionError(13, "delete pending")
            if n[0] < 6:
                raise FileExistsError(17, "held")
        return real(p, *a, **k)
    monkeypatch.setattr(C.os, "open", busy)
    with C._ConsentLock(str(tmp_path / "f")) as lock:
        assert lock.held
