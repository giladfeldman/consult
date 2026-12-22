"""Second cross-model review of 1.2.1 (Fable and Sonnet, 2026-12-22, round
2026-12-22-consult-v1.2.1-review/r2). Each probe was watched failing on the code before its fix."""
import json
import os
import subprocess
import sys
import threading
import time

import pytest

import consult as C
import findings as F
import validate_output as V
from test_owner_decisions_20261219 import _brief_naming, _line
from test_release_hardening_r5_20261210 import _cfg, _row, _stub_probe
from test_release_hardening_r6_20261210 import _repo_of

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIMO, DEEPSEEK = "opencode/mimo-v2.6-flash-free", "opencode/deepseek-v4.1-flash-free"


# ------------------------------------------------------------ the Verification section
@pytest.mark.parametrize("text,n", [
    ("## Verification\n\nTOKEN\n\n## Claim 3\n\n1. HIGH a.py:3 is wrong\n\n## Other findings\n\nNone.", 1),
    ("## Verification\nT\n\n### 1. Lock not held\n\n### 2. A review's zero is miscounted\n", 2),
    ("## Findings\n\n1. a.py:3 is wrong\n\n```\n# verification\npython x.py\n```\n\n2. b.py:4 too\n\n## Review\nok", 2),
    ("**Verification**\n\nT\n1. a source line\n\n**Findings**\n\n1. a.py:3 is wrong", 1)])
def test_no_finding_is_lost_with_the_verification_section(text, n):
    assert len(F.split_findings(text)) == n, F.split_findings(text)


COPIED = ["- **If you cannot ask** (no question tool, a one-shot run)", "3. A numbered source line here",
          "# a comment that looks like a heading", "```python", "Finding: a line of a fixture file"]


@pytest.mark.parametrize("line", COPIED)
@pytest.mark.parametrize("shape", ["%s", "`a.py` line 9: %s", "1. `a.py` line 9: %s", "`a.py` line 9:\n%s"])
@pytest.mark.parametrize("rest,n", [("findings: 0", 0), ("## Findings\n\nfindings: 0", 0),
                                    ("## Findings\n\n1. a.py:3 is wrong", 1),
                                    ("### 1. a.py:3 is wrong\n\n### 2. a review", 2)])
def test_a_copied_line_is_never_a_finding_nor_an_end(line, shape, rest, n):
    text = "## Verification\n\nTOKEN\n\n%s\n- a second copied line\n\n%s" % (shape % line, rest)
    res = F.analyze(text, planted=[line, "- a second copied line"])
    assert res["total"] == n and not res["unrecognised"], res["findings"]


def test_a_quote_of_a_planted_line_stays_evidence(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\ntotal = sum(values) / 2\n", encoding="utf-8")
    res = F.analyze("1. a.py:2 wrong divisor\n> total = sum(values) / 2\n", str(tmp_path),
                    planted=["total = sum(values) / 2"])
    assert res["counts"][F.QUOTE_VERIFIED] == 1


# ------------------------------------------------------------ a zero is about the whole answer
@pytest.mark.parametrize("text", [
    "Claim 2 holds: no issues found.\n\nThe divisor at a.py:3 is wrong.",
    "## Claim 2\n\nNo issues found.\n\n## Claim 3\n\nThe divisor at a.py:3 is wrong.",
    "### a.py\n\nNo issues found.\n\n### b.py\n\nThe divisor is wrong.",
    "**Claim 2:**\nNo issues.\n\nThe divisor at a.py:3 is wrong.",
    "### HIGH findings\n\nNone.\n\n### Other findings\n\nThe divisor at a.py:3 is wrong.",
    "Blocking issues: none. The divisor at a.py:3 is wrong.",
    "Findings: 0 (HIGH), 3 MED. See a.py:3.",
    "findings: 0\n\nProblem A\n**Severity:** HIGH\nThe guard is inverted.",
    "No issues found in the parser.\n\nThe guard at a.py:3 is inverted.\nWrong if: x is never None.",
    "HIGH - none of the callers at a.py:3 check it.\n\nfindings: 0"])
def test_a_remark_about_one_part_is_not_a_zero(text):
    res = F.analyze(text)
    assert res["total"] == 0 and res["unrecognised"], res


@pytest.mark.parametrize("text", [
    "findings: 0 (all eight claims hold)", "findings: 0 \u2014 every claim holds", "findings: 0 - all hold",
    "No findings \u2014 every claim holds", "HIGH: none\nMED: none\nLOW: none\n\nfindings: 0",
    "**HIGH:** 0\n**MED:** 0\n\nNo issues found.", "Finding: None found.", "Finding: none identified",
    "Finding: 0 problems", "Finding: nothing to report.", "Findings: none found.",
    "I found no issues.", "There are no findings.", "Total findings: 0"])
def test_more_real_zeros_are_zero(text):
    res = F.analyze(text)
    assert res["total"] == 0 and not res["unrecognised"], res


@pytest.mark.parametrize("text,n", [
    ("Claim 2 holds: no issues found.\n\n**F1 (MED)** a.py:3 divides by two.", 1),
    ("### Finding 1\n\n**Severity:** HIGH\na.py:3 is wrong\n\n### Finding 2\n\nb.py:4\n\nClaim 2 holds: no issues.", 2),
    ("### F1 \u2014 a.py:3 wrong\n\n### F2 \u2014 b.py:4 wrong", 2), ("**Finding 1**\na.py:3 is wrong", 1),
    ("The **F1** score is 0.8", 0), ("### F1-score\n\n0.8", 0), ("F1: 0.92 on the test set", 0)])
def test_headed_findings_without_punctuation_are_counted(text, n):
    assert len(F.split_findings(text)) == n


# ------------------------------------------------------------ `Finding:` lines among numbered items
@pytest.mark.parametrize("text,n", [
    ("1. scripts/a.py:3 the guard is inverted\n   Issue: the caller at scripts/b.py:9 relies on it\n   > x = 1", 1),
    ("1. scripts/a.py:3 the guard is inverted\n   Finding: scripts/b.py:9 relies on it", 1),
    ("1. a.py:3-5 is wrong\n\nFinding: a.py:3 divides by two", 1),
    ("1. scripts/a.py:3 is wrong\n\nFinding: a.py:3 divides by two", 1),
    ("1. a.py:3 is wrong\n\nFinding: ba.py:3 divides by two", 2),
    ("Finding: one\na.py:3\n\nFinding: two\nb.py:4\n\nFinding: three\nc.py:5\n\n1. Claim 1 holds.", 4),
    ("1. a.py:3 is wrong\n\nFinding: another\nb.py:4 divides by two", 2),
    ("Finding: a.py:3 is wrong\nCheck:\n1. run it\n2. look at the output\n\nFinding: b.py:4 too", 2),
    ("1. a.py:3 is wrong\nCheck:\n1. run it\n2. look\n\n2. b.py:4 is wrong", 2),
    ("1. a.py:3 is wrong\nCheck:\n2. b.py:4 is wrong", 2)])
def test_a_finding_line_among_numbers_is_counted_once(text, n):
    assert len(F.split_findings(text)) == n, F.split_findings(text)


# ------------------------------------------------------------ the caller's model in other spellings
@pytest.mark.parametrize("caller", ["MiMo V2.6 Flash", "MiMo V2.6 Flash Free", "mimo_v2.6_flash",
                                    "MiMo V2.6 Flash (free)", "opencode/mimo-v2.6-flash-20261201"])
def test_the_callers_model_is_known_in_any_spelling(caller):
    cfg = _cfg()
    cfg["_caller"] = {"key": "unknown", "model": caller}
    assert C.same_model_label(cfg, "unknown", ["free"])[0].startswith("SAME-MODEL")
    C.avoid_caller_model(cfg, caller)
    assert C.seat_model(cfg["seats"]["free"]) == DEEPSEEK


@pytest.mark.parametrize("caller", ["mimo-2.6-flash", "MiMo 2.6", "Xiaomi's new model 2"])
def test_a_caller_that_cannot_be_matched_stays_unknown(caller):
    cfg = _cfg()
    cfg["_caller"] = {"key": "unknown", "model": caller}
    assert any("CALLER-UNKNOWN" in x for x in C.same_model_label(cfg, "unknown", ["free"]))


# ------------------------------------------------------------ what the round writes down
def _round(tmp_path, monkeypatch, text, *extra):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", j) for j in range(12)]})
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: dict(
        _row(cfg_, name, V.OK), challenge_used=k.get("challenge"),
        text=text(k.get("challenge") or []) if callable(text) else text))
    C.main(["round", "--seats", "sonnet", "--effort", "high", "--brief",
            str(_brief_naming(tmp_path, ["a.py"])), "--out-dir", str(tmp_path / "o"),
            "--repo", str(repo), "--yes"] + list(extra))
    return json.loads((tmp_path / "o" / "ROUND.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("text,flag", [("The divisor at a.py:3 is wrong.", True), ("findings: 0", False)])
def test_the_round_record_says_when_nothing_was_counted(tmp_path, monkeypatch, text, flag):
    assert _round(tmp_path, monkeypatch, text)["seats"][0]["evidence"]["unrecognised"] is flag


def test_the_round_record_names_the_callers_model(tmp_path, monkeypatch):
    m = _round(tmp_path, monkeypatch, "findings: 0", "--caller", MIMO)
    assert (m["caller"], m["caller_model"]) == ("unknown", MIMO)


def test_the_round_hands_the_planted_lines_to_the_analysis(tmp_path, monkeypatch):
    m = _round(tmp_path, monkeypatch, lambda ch: "## Verification\n\n" + "\n".join(
        "1. %s" % c["text"] for c in ch) + "\n\nfindings: 0")
    seen = []
    real = F.analyze
    monkeypatch.setattr(F, "analyze", lambda *a, **k: seen.append(k.get("planted")) or real(*a, **k))
    C.main(["run", "--seat", "sonnet", "--effort", "high", "--brief",
            str(_brief_naming(tmp_path, ["a.py"])), "--out-dir", str(tmp_path / "o2"),
            "--repo", str(tmp_path / "repo") if (tmp_path / "repo").is_dir() else str(tmp_path), "--yes"])
    assert m["seats"][0]["evidence"]["total"] == 0 and seen and seen[0]


def test_a_skipped_substitute_is_named_in_the_round_output(tmp_path, monkeypatch, capsys):
    real = C.build_roster

    def roster(*a, **k):
        r, meta = real(*a, **k)
        meta["probes"] = list(meta.get("probes") or []) + [
            {"seat": "free", "ok": False, "verdict": "SKIPPED_EFFORT", "reason": "takes no effort level"}]
        return r, meta
    monkeypatch.setattr(C, "build_roster", roster)
    _round(tmp_path, monkeypatch, "findings: 0")
    out = capsys.readouterr().out
    assert any("free" in ln and "SKIPPED_EFFORT" in ln and "takes no effort level" in ln
               for ln in out.splitlines()), out


# ------------------------------------------------------------ the consent file's lock
@pytest.fixture
def consent_file(tmp_path, monkeypatch):
    p = tmp_path / "consent.json"
    monkeypatch.setattr(C, "CONSENT_PATH", str(p))
    return p


@pytest.mark.real_consent
def test_a_preapproval_is_not_pinned_without_the_lock(consent_file, monkeypatch):
    cfg = _cfg()
    cfg["consent"] = {"preapproved": ["sonnet"]}
    init = C._ConsentLock.__init__
    monkeypatch.setattr(C._ConsentLock, "__init__",
                        lambda self, path, timeout=0, stale=60.0: init(self, path, 0.05, stale))
    lock = str(consent_file) + ".lock"
    held = open(lock, "w")
    try:
        assert C.consented(cfg, "sonnet") is True
        assert not consent_file.exists()
    finally:
        held.close()
    os.unlink(lock)
    assert C.consented(cfg, "sonnet") is True and consent_file.exists(), "control: pinned with the lock"


def test_only_one_waiter_takes_over_a_stale_lock(tmp_path, monkeypatch):
    path = str(tmp_path / "f")
    open(path + ".lock", "w").close()
    old = time.time() - 600
    os.utime(path + ".lock", (old, old))
    real, gate = os.path.getmtime, threading.Barrier(2)
    local = threading.local()

    def both_see_it_stale(p):
        got = real(p)
        if str(p) == path + ".lock" and not getattr(local, "seen", False):
            local.seen = True
            gate.wait(5)
        return got
    monkeypatch.setattr(C.os.path, "getmtime", both_see_it_stale)
    inside, most, guard = [0], [0], threading.Lock()

    def work():
        with C._ConsentLock(path, timeout=10) as lock:
            assert lock.held
            with guard:
                inside[0] += 1
                most[0] = max(most[0], inside[0])
            time.sleep(0.3)
            with guard:
                inside[0] -= 1
    ts = [threading.Thread(target=work) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert most[0] == 1
    assert os.listdir(str(tmp_path)) == [], "no lock file is left"


def test_a_lock_that_was_taken_over_is_not_removed_by_its_old_holder(tmp_path):
    path = str(tmp_path / "f")
    lock = C._ConsentLock(path)
    with lock:
        os.close(lock.fd)
        os.unlink(path + ".lock")
        with open(path + ".lock", "w") as fh:
            fh.write("another run")
        lock.fd = os.open(os.devnull, os.O_RDONLY)
    assert os.path.exists(path + ".lock")


def test_a_lock_file_being_deleted_is_waited_for(tmp_path, monkeypatch):
    real, calls = os.open, []

    def flaky(p, *a, **k):
        if str(p).endswith(".lock") and len(calls) < 3:
            calls.append(p)
            raise PermissionError(13, "delete pending")
        return real(p, *a, **k)
    monkeypatch.setattr(C.os, "open", flaky)
    with C._ConsentLock(str(tmp_path / "f")) as lock:
        assert lock.held and len(calls) == 3


def test_a_folder_that_cannot_be_written_does_not_wait_the_whole_time(tmp_path, monkeypatch):
    def never(*a, **k):
        raise PermissionError(13, "no")
    monkeypatch.setattr(C.os, "open", never)
    t = time.time()
    with C._ConsentLock(str(tmp_path / "f")) as lock:
        assert not lock.held
    assert time.time() - t < 10


# ------------------------------------------------------------ install.ps1
@pytest.mark.skipif(sys.platform != "win32", reason="install.ps1 on Windows")
@pytest.mark.parametrize("tail", ["\u00a0 ", "\u00a0.", "\u00a0 . "])
def test_the_installer_refuses_a_space_like_end_behind_spaces_and_dots(tmp_path, tail):
    home = str(tmp_path / "h") + tail
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        os.path.join(ROOT, "install.ps1"), "-Agents", "claude", "-HomeDir", home],
                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=300)
    assert r.returncode == 2 and os.listdir(str(tmp_path)) == [], r.stderr[-300:]
