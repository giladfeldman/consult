"""Cross-model review of 1.2.1 (Sonnet and Sol, 2026-12-22, round 2026-12-22-consult-v1.2.1-review/r1).
Each probe was watched failing on the code before its fix."""
import copy
import json
import os
import threading

import pytest

import consult as C
import findings as F
import validate_output as V
from test_owner_decisions_20261219 import _brief_naming, _line
from test_release_hardening_r5_20261210 import _cfg, _row, _stub_probe
from test_release_hardening_r6_20261210 import _repo_of

MIMO, DEEPSEEK = "opencode/mimo-v2.6-flash-free", "opencode/deepseek-v4.1-flash-free"


# ------------------------------------------------------------ findings: a zero is only a said zero
@pytest.mark.parametrize("text", [
    "The divisor in sub/a.py, line 3, is wrong.",
    "Claim 5 holds: no findings.\n\nHIGH - a.py:3 divides wrongly.",
    "Findings: 0 HIGH, 2 MED. See a.py:3 and b.py:4.",
    "No findings of HIGH severity. The check at scripts/consult.py:2489 is wrong.",
    "The check at a.py:3 is wrong.\n\n```\nfindings: 0\n```\n",
    "**HIGH**\n\nThe error path never runs, because the guard is inverted."])
def test_an_answer_that_does_not_plainly_say_zero_is_not_counted(text):
    res = F.analyze(text)
    assert res["total"] == 0 and res["unrecognised"], res
    assert "NOT COUNTED" in F.summary_line(res)


@pytest.mark.parametrize("text", [
    "0 findings. a.py is right.", "No issues found. I read scripts/consult.py.",
    "## Findings\n\nNone.\n\nI read a.py.", "Findings: **0**", "findings: 0",
    "## Verification\n\nTOKEN\n\n- `a.py:3`\n3. `b.py` line 4:\n\n## Findings\n\nfindings: 0"])
def test_a_plain_zero_is_zero(text):
    res = F.analyze(text)
    assert res["total"] == 0 and not res["unrecognised"], res


@pytest.mark.parametrize("text,n", [
    ("Finding: a.py:3 is wrong.\nFinding: No guard at b.py:4.", 2),
    ("Finding: none of the callers at a.py:3 check it.", 1),
    ("Finding 1: a.py:3 is wrong.\n**Finding 2 (HIGH):** b.py:4 is wrong.", 2),
    ("1. scripts/a.py:3 first\n\nFinding: scripts/b.py:4 second", 2),
    ("1. a.py:3 is wrong\nFinding: a.py:3 divides by two", 1),
    ("1. The guard\nFinding: a.py:3 divides by two", 1),
    ("## Verification\n\nT\n- a bullet\n\n## Findings\n\n1. a.py:3 is wrong", 1)])
def test_every_worded_finding_is_counted_once(text, n):
    assert len(F.split_findings(text)) == n, F.split_findings(text)


# ---------------------------------------------------------------- the caller's model
def test_the_free_seat_never_switches_to_a_forbidden_model():
    cfg = _cfg()
    cfg["forbidden"] = dict(cfg.get("forbidden") or {}, nodeep={"via": ["opencode"], "match": ["deepseek"]})
    C.avoid_caller_model(cfg, MIMO)
    assert C.forbidden_seat_reason(cfg, "free") == ""
    assert C.seat_model(cfg["seats"]["free"]) not in (MIMO, DEEPSEEK)


def test_with_no_allowed_alternative_the_seat_stays_and_is_labelled():
    cfg = _cfg()
    cfg["seats"]["free"]["free_models"] = [MIMO, DEEPSEEK]
    cfg["forbidden"] = dict(cfg.get("forbidden") or {}, nodeep={"via": ["opencode"], "match": ["deepseek"]})
    cfg["_caller"] = {"key": "unknown", "model": MIMO}
    before = copy.deepcopy(cfg["seats"]["free"])
    C.avoid_caller_model(cfg, MIMO)
    assert cfg["seats"]["free"] == before
    assert C.same_model_label(cfg, "unknown", ["free"])[0].startswith("SAME-MODEL")


@pytest.mark.parametrize("how", ["flag", "env"])
def test_a_single_run_knows_its_caller(tmp_path, monkeypatch, capsys, how):
    seen = {}
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: (
        seen.update(m=C.seat_model(cfg_["seats"][name])) or _row(cfg_, name, V.OK)))
    monkeypatch.setattr(C, "cli_version", lambda cfg_, n: "2.6.6")
    brief = tmp_path / "b.md"
    brief.write_text("Review this.", encoding="utf-8")
    if how == "env":
        monkeypatch.setenv("CONSULT_CALLER", MIMO)
    C.main(["run", "--seat", "free", "--brief", str(brief), "--out-dir", str(tmp_path / "o"),
            "--effort", "default", "--yes"] + (["--caller", MIMO] if how == "flag" else []))
    assert seen["m"] == DEEPSEEK
    assert "tool version 2.6.6" in capsys.readouterr().out


def test_without_a_repo_the_free_seat_is_told_the_starting_folder(tmp_path, monkeypatch):
    got = []
    monkeypatch.setattr(C, "name_project_folder", lambda planted, repo: got.append(repo))

    def stop(*a, **k):
        raise RuntimeError("stop before sending")
    monkeypatch.setattr(C, "dispatch", stop)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "b.md").write_text("x", encoding="utf-8")
    with pytest.raises(RuntimeError):
        C.run_seat(_cfg(), "free", str(tmp_path / "b.md"), "N")
    assert [os.path.realpath(g) for g in got] == [os.path.realpath(str(tmp_path))]


def test_a_resume_asks_again_when_the_seats_model_changed(tmp_path, monkeypatch, capsys):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", j) for j in range(12)]})
    _stub_probe(monkeypatch)
    ran = []

    def seat(cfg_, name, *a, **k):
        ran.append(C.seat_model(cfg_["seats"][name]))
        return dict(_row(cfg_, name, V.OK), challenge_used=k.get("challenge"), model=ran[-1])
    monkeypatch.setattr(C, "run_seat", seat)
    args = ["round", "--seats", "free", "--effort", "default", "--brief",
            str(_brief_naming(tmp_path, ["a.py"])), "--out-dir", str(tmp_path / "o"),
            "--repo", str(repo), "--yes"]
    C.main(args)
    C.main(args + ["--resume"])
    assert ran == [MIMO], "control: the same model's answer is kept"
    C.main(args + ["--resume", "--caller", MIMO])
    assert ran == [MIMO, DEEPSEEK], ran
    assert "asked again" in capsys.readouterr().out


# ---------------------------------------------------------------- the consent file
@pytest.fixture
def consent_file(tmp_path, monkeypatch):
    p = tmp_path / "consent.json"
    monkeypatch.setattr(C, "CONSENT_PATH", str(p))
    return p


@pytest.mark.real_consent
def test_a_version_is_never_written_into_another_destinations_record(consent_file, monkeypatch):
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    data = json.loads(consent_file.read_text(encoding="utf-8"))
    data["approved"]["sonnet"].update(cli="other", fingerprint="another place", cli_version="7.0.0")
    consent_file.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(C, "cli_version", lambda c, n: "2.6.6")
    C.note_cli_versions(cfg, ["sonnet"])
    assert json.loads(consent_file.read_text(encoding="utf-8")) == data


@pytest.mark.real_consent
def test_the_consent_file_is_never_written_without_its_lock(consent_file, monkeypatch, capsys):
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    before = consent_file.read_bytes()
    init = C._ConsentLock.__init__
    monkeypatch.setattr(C._ConsentLock, "__init__",
                        lambda self, path, timeout=0, stale=60.0: init(self, path, 0.05, stale))
    held = open(str(consent_file) + ".lock", "w")
    try:
        with pytest.raises(C.ConsentFileBusy):
            C.record_consent(cfg, ["opus"])
        monkeypatch.setattr(C, "cli_version", lambda c, n: "9.9.9")
        assert C.note_cli_versions(cfg, ["sonnet"]) == {"sonnet": "9.9.9"}
        brief = consent_file.parent / "b.md"
        brief.write_text("x", encoding="utf-8")
        assert C.main(["run", "--seat", "opus", "--brief", str(brief), "--out-dir",
                       str(consent_file.parent / "o"), "--effort", "high", "--yes"]) == 3
        assert "NOT STARTED" in capsys.readouterr().out
    finally:
        held.close()
    assert consent_file.read_bytes() == before


@pytest.mark.real_consent
def test_two_writers_both_keep_their_consent(consent_file):
    cfg = _cfg()
    ts = [threading.Thread(target=C.record_consent, args=(cfg, [n])) for n in ("sonnet", "opus", "sol")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert set(json.loads(consent_file.read_text(encoding="utf-8"))["approved"]) == {"sonnet", "opus", "sol"}


@pytest.mark.real_consent
def test_the_consent_message_names_what_yes_would_add(consent_file, capsys):
    cfg = _cfg()
    C._print_consent_needed(cfg, ["sonnet"], "out")
    out = capsys.readouterr().out
    line = next(ln for ln in out.splitlines() if "--yes would also approve" in ln)
    assert C.ladder(cfg, "sonnet")[0][0] in line and "only if the user agreed to those too" in line
    assert "--yes" not in out.replace(line, "")


# ---------------------------------------------------------------- rows, warnings, reports
def test_a_one_seat_round_and_a_crashed_seat_keep_the_tool_version(tmp_path, monkeypatch):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", j) for j in range(12)]})
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "cli_version", lambda c, n: "2.1.354")

    def crash(*a, **k):
        raise RuntimeError("boom")
    for i, (seats, fn) in enumerate([("sonnet", None), ("sonnet", crash), ("sonnet,sol", crash)]):
        monkeypatch.setattr(C, "run_seat", fn or (lambda cfg_, name, *a, **k: dict(
            _row(cfg_, name, V.OK), challenge_used=k.get("challenge"))))
        C.main(["round", "--seats", seats, "--effort", "high", "--brief",
                str(_brief_naming(tmp_path, ["a.py"])), "--out-dir", str(tmp_path / ("o%d" % i)),
                "--repo", str(repo), "--yes"])
        m = json.loads((tmp_path / ("o%d" % i) / "ROUND.json").read_text(encoding="utf-8"))
        assert {s.get("cli_version") for s in m["seats"]} == {"2.1.354"}, (seats, m["seats"])


def test_no_warning_names_the_twin_of_a_checked_file(tmp_path, monkeypatch, capsys):
    same = [_line("a", 0)]
    repo = _repo_of(tmp_path, {"a.py": same, "b.py": same})
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: dict(
        _row(cfg_, name, V.OK), challenge_used=k.get("challenge")))
    rc = C.main(["round", "--seats", "sonnet", "--effort", "high", "--brief",
                 str(_brief_naming(tmp_path, ["a.py", "b.py"])), "--out-dir", str(tmp_path / "o"),
                 "--repo", str(repo), "--yes"])
    assert rc == 0 and "gets no quote from" not in capsys.readouterr().out


def test_a_seat_skipped_for_its_effort_is_not_a_failed_probe(tmp_path):
    rows = [{"seat": "free", "ok": False, "verdict": "SKIPPED_EFFORT", "reason": "r"},
            {"seat": "sonnet", "ok": False, "verdict": V.CRASHED, "reason": "r"}]
    assert C.write_probe_refusals(str(tmp_path), rows) == ["sonnet"]


@pytest.mark.real_cli_version
def test_a_version_from_a_timed_out_tool_is_not_used(monkeypatch):
    monkeypatch.setattr(C, "seat_binary", lambda *a: ("/x/late-tool", "t"))
    monkeypatch.setattr(C, "launch_seat", lambda *a, **k: ("2.0.0", "", 0, True))
    assert C.cli_version(_cfg(), "sonnet") is None


def test_a_severity_between_the_number_and_the_colon():
    res = F.analyze("Finding 1 (HIGH): the lock is lost\nFinding 2 [LOW] - the text is stale")
    assert [f["head"][:9] for f in res["findings"]] == ["Finding 1", "Finding 2"]
