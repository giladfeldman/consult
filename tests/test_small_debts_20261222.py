"""consult 1.2.1, the small debts (2026-12-22). Each probe was watched failing on the code before
its fix.

1. The version of each command-line tool is documented: in the consent record (with a history) and
   in every seat row. An update never asks for consent again; a changed destination still does.
2. A substitute whose tool cannot run at the stated effort is skipped by name, before it is
   contacted, and the next one is tried.
3. A named file that is byte for byte the same as a checked one counts as checked.
4. install.ps1 refuses a home folder whose name ends in a space-like character PowerShell drops.
"""
import copy
import json
import os
import subprocess
import sys

import pytest

import consult as C
import validate_output as V
from test_install import ROOT, _powershell
from test_owner_decisions_20261219 import _brief_naming, _line
from test_release_hardening_r5_20261210 import _cfg, _row, _stub_probe
from test_release_hardening_r6_20261210 import _repo_of


@pytest.fixture
def consent_file(tmp_path, monkeypatch):
    p = tmp_path / "consent.json"
    monkeypatch.setattr(C, "CONSENT_PATH", str(p))
    return p


def _tool(monkeypatch, version):
    monkeypatch.setattr(C, "cli_version", lambda cfg, name: version)


# ================================================================ 1. tool versions, documented
@pytest.mark.real_consent
def test_a_tool_update_is_recorded_and_consent_carries_over(consent_file, monkeypatch, capsys):
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    _tool(monkeypatch, "2.1.348")
    assert C.note_cli_versions(cfg, ["sonnet"]) == {"sonnet": "2.1.348"}
    assert "carried over" not in capsys.readouterr().out, "the first version is no change"
    _tool(monkeypatch, "2.1.354")
    C.note_cli_versions(cfg, ["sonnet"])
    assert "claude 2.1.348 -> 2.1.354, consent carried over" in capsys.readouterr().out
    rec = json.loads(consent_file.read_text(encoding="utf-8"))["approved"]["sonnet"]
    assert rec["cli_version"] == "2.1.354"
    assert [(h["from"], h["to"]) for h in rec["cli_history"]] == [("2.1.348", "2.1.354")]
    assert C.consented(cfg, "sonnet"), "an update must not ask again"
    C.note_cli_versions(cfg, ["sonnet"])
    assert "carried over" not in capsys.readouterr().out, "said once, not in every round"


@pytest.mark.real_consent
def test_control_a_changed_destination_still_asks_after_an_update(consent_file, monkeypatch):
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    _tool(monkeypatch, "2.1.354")
    moved = copy.deepcopy(cfg)
    moved["seats"]["sonnet"]["argv"] = list(moved["seats"]["sonnet"]["argv"]) + ["--other"]
    C.note_cli_versions(moved, ["sonnet"])
    assert not C.consented(moved, "sonnet")


@pytest.mark.real_consent
def test_an_unknown_version_changes_nothing_and_never_grants_consent(consent_file, monkeypatch):
    cfg = _cfg()
    _tool(monkeypatch, "2.1.354")
    C.note_cli_versions(cfg, ["sonnet"])
    assert not C.consented(cfg, "sonnet") and not consent_file.exists()
    C.record_consent(cfg, ["sonnet"])
    C.note_cli_versions(cfg, ["sonnet"])
    before = consent_file.read_bytes()
    _tool(monkeypatch, None)
    assert C.note_cli_versions(cfg, ["sonnet"]) == {"sonnet": None}
    assert consent_file.read_bytes() == before


@pytest.mark.real_consent
def test_agreeing_again_keeps_the_history(consent_file, monkeypatch):
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    for v in ("1.0.0", "1.0.1"):
        _tool(monkeypatch, v)
        C.note_cli_versions(cfg, ["sonnet"])
    C.record_consent(cfg, ["sonnet"])
    rec = json.loads(consent_file.read_text(encoding="utf-8"))["approved"]["sonnet"]
    assert rec["cli_version"] == "1.0.1" and len(rec["cli_history"]) == 1


@pytest.mark.real_cli_version
@pytest.mark.parametrize("out,want", [("2.1.354 (Claude Code)", "2.1.354"),
                                      ("codex-cli 0.179.0\n", "0.179.0"),
                                      ("opencode v2.6.6", "2.6.6"),
                                      ("1.3.0-beta.2", "1.3.0-beta.2"), ("no idea", None)])
def test_the_version_is_read_from_each_tools_own_words(monkeypatch, out, want):
    calls = []

    def launch(argv, cwd, timeout, env, stdin_text=None):
        calls.append(argv)
        return out, "", 0, False
    monkeypatch.setattr(C, "seat_binary", lambda *a: ("/no/such/tool-%s" % abs(hash(out)), "test"))
    monkeypatch.setattr(C, "launch_seat", launch)
    assert C.cli_version(_cfg(), "sonnet") == want
    C.cli_version(_cfg(), "sonnet")
    assert len(calls) == 1 and calls[0][1:] == ["--version"], calls


@pytest.mark.real_cli_version
@pytest.mark.parametrize("how", ["raises", "fails", "missing"])
def test_a_tool_that_cannot_say_its_version_never_stops_a_round(monkeypatch, how):
    def launch(*a, **k):
        if how == "raises":
            raise OSError("cannot start")
        return "2.0.0", "", 1, False
    monkeypatch.setattr(C, "seat_binary", lambda *a: (None if how == "missing" else "/x/" + how, "t"))
    monkeypatch.setattr(C, "launch_seat", launch)
    assert C.cli_version(_cfg(), "sonnet") is None


def test_every_seat_row_and_the_checkpoint_name_the_tool_version(tmp_path, monkeypatch):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", j) for j in range(12)]})
    _stub_probe(monkeypatch)
    _tool(monkeypatch, "2.1.354")
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: dict(
        _row(cfg_, name, V.OK), challenge_used=k.get("challenge")))
    C.main(["round", "--seats", "sonnet,sol", "--effort", "high", "--brief",
            str(_brief_naming(tmp_path, ["a.py"])), "--out-dir", str(tmp_path / "o"),
            "--repo", str(repo), "--yes"])
    m = json.loads((tmp_path / "o" / "ROUND.json").read_text(encoding="utf-8"))
    assert [s.get("cli_version") for s in m["seats"]] == ["2.1.354"] * 2, m["seats"]
    ck = json.loads((tmp_path / "o" / C.CHECKPOINT).read_text(encoding="utf-8"))
    assert {s.get("cli_version") for s in ck["seats"].values()} == {"2.1.354"}


# ====================================================== 2. a substitute that has no such effort
def _with_free_fallback(monkeypatch, fallbacks):
    cfg = _cfg()
    cfg["_effort_spec"] = "high"
    contacted = []

    def probe(cfg_, n):
        contacted.append(n)
        ok = n != "sonnet"
        return {"seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "ok": ok,
                "verdict": V.OK if ok else V.CRASHED, "seconds": 0.1, "reason": "stub"}
    monkeypatch.setattr(C, "probe", probe)
    monkeypatch.setattr(C, "ladder", lambda cfg_, key: (list(fallbacks), True))
    return cfg, contacted


def test_a_substitute_without_that_effort_is_skipped_by_name(monkeypatch):
    cfg, contacted = _with_free_fallback(monkeypatch, ["free", "opus"])
    asked = []
    roster, meta = C.build_roster(cfg, ["sonnet"], may_contact=lambda n: asked.append(n) or True)
    assert [r["seat"] for r in roster] == ["opus"], roster
    assert "free" not in contacted and "free" not in asked, "not contacted, not asked about"
    row = [p for p in meta["probes"] if p.get("seat") == "free"]
    assert row and row[0]["verdict"] == "SKIPPED_EFFORT" and "'high'" in row[0]["reason"], row


def test_with_no_other_substitute_the_seat_is_reported_dead_not_crashed(monkeypatch):
    cfg, _ = _with_free_fallback(monkeypatch, ["free"])
    roster, meta = C.build_roster(cfg, ["sonnet"])
    assert roster == []
    assert any(p.get("status") == "NO_LIVE_SEAT" for p in meta["probes"])


@pytest.mark.parametrize("spec", ["default", "sonnet=high,free=default", None])
def test_control_a_substitute_that_can_run_is_used(monkeypatch, spec):
    cfg, _ = _with_free_fallback(monkeypatch, ["free", "opus"])
    cfg["_effort_spec"] = spec
    roster, _m = C.build_roster(cfg, ["sonnet"])
    assert [r["seat"] for r in roster] == ["free"], roster


# ============================================================ 3. two named files, one content
def test_an_identical_twin_of_a_checked_file_is_checked(tmp_path):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", 0)], "b.py": [_line("a", 0)],
                               "c.py": [_line("c", 0)]})
    named = [str(repo / n) for n in ("a.py", "b.py", "c.py")]
    drawn = [{"file": "a.py", "line": 1, "text": "x"}]
    assert C.named_not_checked(named, str(repo), drawn) == ["c.py"]
    outside = tmp_path / "copy.py"
    outside.write_bytes((repo / "a.py").read_bytes())
    assert C.named_not_checked(named + [str(outside)], str(repo), drawn) == ["c.py"]


def test_control_twins_that_were_never_checked_are_both_listed(tmp_path):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", 0)], "b.py": [_line("a", 0)],
                               "c.py": [_line("c", 0)]})
    named = [str(repo / n) for n in ("a.py", "b.py", "c.py")]
    assert C.named_not_checked(named, str(repo), [{"file": "c.py", "line": 1, "text": "x"}]) \
        == ["a.py", "b.py"]


# ==================================================================== 4. install.ps1's home
@pytest.mark.skipif(sys.platform != "win32", reason="install.ps1 on Windows")
@pytest.mark.parametrize("ending", ["\u00a0", "\u2003", "\u00a0\\"])
def test_a_home_powershell_would_misread_is_refused_before_anything_is_written(tmp_path, ending):
    home = str(tmp_path / "home") + ending
    proc = subprocess.run([_powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                           str(ROOT / "install.ps1"), "-Agents", "claude", "-HomeDir", home],
                          capture_output=True, timeout=600, check=False,
                          env=dict(os.environ, APPDATA=str(tmp_path / "appdata")))
    out = (proc.stdout + proc.stderr).decode("utf-8", "replace")
    assert proc.returncode == 2 and "ends in a space-like character" in out, out
    assert os.listdir(str(tmp_path)) == [], os.listdir(str(tmp_path))
