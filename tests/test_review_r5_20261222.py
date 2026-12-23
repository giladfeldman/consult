"""Fifth cross-model review of 1.2.1 (Fable, Sonnet and Sol, 2026-12-22, round
2026-12-22-consult-v1.2.1-review/r5). Each probe was watched failing on the code before its fix."""
import json
import subprocess
import sys

import pytest

import consult as C
import findings as F
from test_release_hardening_r5_20261210 import _cfg
from test_review_r3_20261222 import SCRIPTS


# ---------------------------------------------------- a zero in prose is a zero only when nothing is cited
@pytest.mark.parametrize("text", [
    "The report currently says: findings: 0. This hides the division error in a.py:3.",
    "No issues found (consent locking).\n\nThe parser divides wrongly at a.py:3.",
    "**`says_zero`**\n\nNo issues found.\n\n**`_remove_stale`**\n\nThe gate at a.py:3 can be deleted by a second waiter.",
    "**Findings**\n\nNo issues found.\n\n**Consent lock**\n\nThe divisor is wrong.",
    "Finding: None (the default) is returned by `_mine`, so the lock looks lost.",
    "**Claim 1** - proof\nNo issues found.\n\n**Claim 2** - zero\nDoes not hold (HIGH): a table is read as zero.",
    "No findings. sub/a.py:3 is right."])
def test_a_zero_in_prose_is_not_trusted(text):
    res = F.analyze(text)
    assert res["unrecognised"] or res["total"] == 1, res


@pytest.mark.parametrize("text", ["findings: 0\n\nClaim 1 holds (a.py:3). Claim 2 holds: b.py:9 checks it.",
                                  "I read a.py:3 and b.py:9.\n\n**findings: 0**", "findings: 0 (all claims hold; a.py:3)"])
def test_the_asked_for_line_is_trusted(text):
    res = F.analyze(text)
    assert res["total"] == 0 and not res["unrecognised"], res


# ---------------------------------------------------- the proof of reading: keep rather than lose
P = ["x = 1", "y = 2"]


@pytest.mark.parametrize("text,planted,heads", [
    ("1. The guard is inverted\n   Severity: High, a.py:3\n\n2. HIGH b.py:4 is wrong\n\n## Claims that hold\n\nClaim 3 holds.",
     [], ["1. The guard is inverted", "2. HIGH b.py:4 is wrong"]),
    ("- a.py line 9 reads: x = 1\n- b.py line 4 reads: y = 2\n\nfindings: 0", P, []),
    ("1. [scripts/a.py:9](scripts/a.py#L9)\n> x = 1\n\n## Findings\n\nfindings: 0", P, []),
    ("> x = 1 (a.py:9)\n\n1. The guard is inverted\n   Severity: High\n   a.py:3\n\n## Other claims\n\nThey hold.", P,
     ["1. The guard is inverted"]),
    ("> x = 1\n\n1. The guard is inverted\n```\nx = 1\n```\n\n2. The divisor is wrong", P,
     ["1. The guard is inverted", "2. The divisor is wrong"])])
def test_no_finding_is_cut_and_no_copy_is_counted(text, planted, heads):
    res = F.analyze("## Verification\n\nTOKEN\n\n" + text, planted=planted)
    assert [f["head"] for f in res["findings"]] == heads


@pytest.mark.parametrize("text,n", [
    ("1. HIGH a.py:3 is wrong\n   Check:\n   1. open a.py:3\n   2. edit b.py:4\n\n   3. run it\n\n2. b.py:4 is wrong", 2),
    ("1. HIGH a.py:3 lost lock\nCheck: Run the following commands.\n   1. Open a.py.\n   2. Run the check.", 1),
    ("1. HIGH a.py:3 lost lock\nCheck: Run the following commands.\n1. Open a.py.\n2. Run the check.", 1),
    ("Finding: a.py:3 is wrong\nCheck: run it.\n\n1. b.py:4 is wrong", 2)])
def test_steps_in_every_indentation(text, n):
    assert len(F.split_findings(text)) == n, F.split_findings(text)


def test_long_lines_are_analysed_in_time():
    code = ("import sys; sys.path.insert(0, %r); import findings as F\n"
            "for lead in ('1. Check the value: ', 'findings: 0', 'Finding: none', '1. a.py:3 x\\n', 'HIGH',\n"
            "             '1. a.py:3 x\\nSearched: \"x = 1\" in a', '## Findings', '1. a.py:3 x\\nCheck:', 'No issues', 'None'):\n"
            "    for unit in ('a', '.', '_', '*', '`', ' ', '\\xa0', '* ', '_*', 'a.', '-', '1', '/'):\n"
            "        F.analyze(lead + unit * 60000 + 'x')\n"
            "import time; assert time.process_time() < 180\n" % SCRIPTS)
    subprocess.run([sys.executable, "-c", code], check=True, timeout=1200,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# ---------------------------------------------------- who the caller is
@pytest.mark.parametrize("caller", ["local/reviewer-v1", "unknown-model-2", "mimov2.6-flash", "unknown", "opencode/other-3-free"])
def test_an_id_consult_does_not_list_proves_nothing(caller):
    cfg = _cfg()
    cfg["_caller"] = {"key": "unknown", "model": caller}
    assert any("CALLER-UNKNOWN" in x for x in C.same_model_label(cfg, "unknown", ["free"])), caller


def test_a_listed_other_model_needs_no_label():
    cfg = _cfg()
    cfg["_caller"] = {"key": "unknown", "model": "DeepSeek V4.1 Flash"}
    assert C.same_model_label(cfg, "unknown", ["free"]) == []


# ---------------------------------------------------- the consent record
@pytest.fixture
def consent_file(tmp_path, monkeypatch):
    p = tmp_path / "consent.json"
    monkeypatch.setattr(C, "CONSENT_PATH", str(p))
    return p


@pytest.mark.real_consent
@pytest.mark.parametrize("how", ["record", "version"])
def test_a_run_whose_lock_was_taken_over_writes_nothing(consent_file, monkeypatch, capsys, how):
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    before, real = consent_file.read_bytes(), C.consent_fingerprint

    def slow(*a, **k):
        with open(str(consent_file) + ".lock", "wb") as fh:
            fh.write(b"another run")
        return real(*a, **k)
    monkeypatch.setattr(C, "consent_fingerprint", slow)
    if how == "record":
        with pytest.raises(C.ConsentFileBusy):
            C.record_consent(cfg, ["opus"])
    else:
        monkeypatch.setattr(C, "cli_version", lambda c, n: "9.9.9")
        assert C.note_cli_versions(cfg, ["sonnet"]) == {"sonnet": "9.9.9"}
        assert "could not be recorded" in capsys.readouterr().out
    assert consent_file.read_bytes() == before


@pytest.mark.real_consent
def test_a_consent_that_was_not_written_is_not_reported_as_recorded(consent_file, monkeypatch):
    def denied(*a, **k):
        raise PermissionError(13, "held")
    monkeypatch.setattr(C.os, "replace", denied)
    monkeypatch.setattr(C.time, "sleep", lambda s: None)
    with pytest.raises(C.ConsentFileBusy):
        C.record_consent(_cfg(), ["sonnet"])
    assert not consent_file.exists()
    assert C._write_json(str(consent_file), json.loads("{}")) is False


def test_the_label_says_why_the_caller_is_unknown():
    cfg = _cfg()
    cfg["_caller"] = {"key": "unknown", "model": "local/reviewer-v1"}
    assert "local/reviewer-v1" in C.same_model_label(cfg, "unknown", ["free"])[0]
    cfg["_caller"] = {"key": "unknown", "model": ""}
    assert "pass --caller" in C.same_model_label(cfg, "unknown", ["free"])[0]


def test_a_seat_with_no_known_model_keeps_the_label():
    cfg = _cfg()
    cfg["_caller"] = {"key": "unknown", "model": "DeepSeek V4.1 Flash"}
    cfg["seats"]["mystery"] = {"family": "other"}
    assert C.same_model_label(cfg, "unknown", ["free", "mystery"])


def test_a_zero_with_an_unclosed_bracket_is_not_one():
    assert F.analyze("No issues found (consent locking.\n\nThe parser divides wrongly.")["unrecognised"]
