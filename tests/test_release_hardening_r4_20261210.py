"""Fixes from the fourth release review (2026-12-10, Sonnet and Sol seats), one test per member
of each class they found. Every test here was run against the code before these fixes first and
failed there (the mutations P1..P16 in dev/_mutate_apply.py break each guard again)."""
import json
import os
import subprocess
import sys

import pytest

import consult as C
import validate_output as V

REVIEW = ("Review.\n\n1. scripts/x.py:10 -- the guard is inverted, so the error path never runs.\n"
          + ("Supporting detail for the finding above. " * 30) + "\n")


def _cfg():
    import consult_config as CFGMOD
    env = dict(os.environ)
    env.pop("CONSULT_CONFIG", None)
    return CFGMOD.load(env)[0]


def _git_repo(tmp_path, lines=60):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text(
        "".join("value_%02d = compute_something_long(argument_%02d, other, and_more)\n" % (i, i)
                for i in range(lines)), encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "mod.py"], check=True)
    return repo


def _stub_probe(monkeypatch):
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})


def _row(cfg_, name, verdict, text=""):
    return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
            "verdict": verdict, "reason": "stub", "text": text, "chars": len(text),
            "seconds": 0.0, "rc": 0 if verdict == V.OK else 1, "raw_stdout": text, "stderr": ""}


def _fake_dispatch(calls):
    def dispatch(cfg_, name, prompt, **kw):
        calls.append(name)
        return {"stdout": "", "stderr": "boom", "rc": 1, "timed_out": False, "seconds": 0.1,
                "resolved": "stub"}
    return dispatch


# ---------------------------------------------------- stopping a round

def _in_round(rid):
    import threading
    threading.current_thread().consult_round = rid


def test_after_a_stop_no_seat_process_starts():
    """The sweep took a snapshot of running seats; a seat starting after it was never killed."""
    code = [sys.executable, "-c", "print('ran')"]
    _in_round("round-a")
    try:
        out, _e, rc, _t = C._run_proc(code, ".", 60, dict(os.environ))
        assert rc == 0 and "ran" in out, "the control: a seat starts before any stop"
        C.kill_live_seats()
        out, _e, rc, _t = C._run_proc(code, ".", 60, dict(os.environ))
        assert rc != 0 and "ran" not in out, (rc, out)
    finally:
        _in_round(None)


def test_a_stopped_round_does_not_retry_a_killed_seat(tmp_path, monkeypatch):
    """A killed seat reads as a transient failure, and its worker launched the retry."""
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(C, "dispatch", _fake_dispatch(calls))
    C.run_seat(_cfg(), "sonnet", str(brief), "CONSULT-R1")
    assert len(calls) == 2, "the control: a crash is retried once"
    calls.clear()
    _in_round("round-b")
    C._STOPPED_ROUNDS.add("round-b")
    try:
        C.run_seat(_cfg(), "sonnet", str(brief), "CONSULT-R1")
    finally:
        _in_round(None)
    assert len(calls) == 1, calls


def test_an_exited_process_is_not_killed_by_its_pid(monkeypatch):
    """The number of a process that already ended may belong to another program by now.
    Windows only: on POSIX the process group outlives its leader and is still killed."""
    if os.name != "nt":
        pytest.skip("Windows: taskkill by PID")
    ran = []
    real_run = C.subprocess.run
    monkeypatch.setattr(C.subprocess, "run", lambda argv, **kw: ran.append(argv) or real_run(
        [sys.executable, "-c", "pass"], capture_output=True))
    monkeypatch.setattr(C.os, "killpg", lambda pid, sig: ran.append(["killpg", pid]),
                        raising=False)
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    C._kill_tree(done)
    assert ran == [], ran
    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        C._kill_tree(live)
        assert ran, "the control: a running process is killed as a tree"
    finally:
        live.kill()
        live.wait()


# ---------------------------------------------------- consent where contact happens

@pytest.mark.real_consent
def test_run_seat_refuses_a_seat_without_consent(tmp_path, monkeypatch):
    """Only the commands checked consent; a caller of the engine could reach any provider."""
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(C, "dispatch", _fake_dispatch(calls))
    cfg = _cfg()
    with pytest.raises(C.ConsentNeeded):
        C.run_seat(cfg, "sonnet", str(brief), "CONSULT-R2")
    assert calls == []
    C.record_consent(cfg, ["sonnet"])
    C.run_seat(cfg, "sonnet", str(brief), "CONSULT-R2")
    assert calls, "the control: an approved seat is dispatched"


@pytest.mark.real_consent
def test_probe_refuses_a_seat_without_consent(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    monkeypatch.setattr(C, "seat_binary", lambda cfg_, n: (None, "stub"))
    cfg = _cfg()
    with pytest.raises(C.ConsentNeeded):
        C.probe(cfg, "sonnet")
    C.record_consent(cfg, ["sonnet"])
    assert C.probe(cfg, "sonnet")["seat"] == "sonnet", "the control: an approved seat is probed"


@pytest.mark.real_consent
def test_consent_follows_the_seats_effective_gateway(tmp_path, monkeypatch):
    """The fingerprint read the caller's shell, not the environment the seat is given, and it
    told "unset" from "set to the provider's own address"."""
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    cfg = _cfg()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://gateway.example.test/v1")
    assert C.build_env(cfg["seats"]["sonnet"], cfg).get("ANTHROPIC_BASE_URL"), \
        "the control: the seat really is given this variable"
    monkeypatch.delenv("ANTHROPIC_BASE_URL")
    C.record_consent(cfg, ["sonnet"])
    assert C.consented(cfg, "sonnet"), "control"
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com/")
    assert C.consented(cfg, "sonnet"), "the provider's own address is the same destination"
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://gateway.example.test/v1")
    assert not C.consented(cfg, "sonnet"), "a new gateway was approved by an old consent"


# ---------------------------------------------------- the round's key and its resume

def test_the_round_token_is_128_bits(tmp_path, monkeypatch):
    """Its hash is published in ROUND.json; 48 bits could be recovered offline."""
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.CRASHED))
    out = tmp_path / "o"
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"])
    nonce = C._read_json(C._round_secret_path(str(out)), {})["nonce"]
    assert len(nonce.split("-", 1)[1]) >= 32, nonce


def test_a_seat_run_again_on_resume_gets_a_new_token_and_lines(tmp_path, monkeypatch):
    """Its earlier answer or REFUSAL file, still in the round folder, holds the old ones; an
    answered seat keeps its own."""
    repo = _git_repo(tmp_path)
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n\nReview mod.py please.\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    seen = []

    def seat(cfg_, name, brief_, nonce, repo=None, challenge=None, extra_read_dirs=None,
             **_kw):
        seen.append((name, nonce, json.dumps(challenge, sort_keys=True)))
        return _row(cfg_, name, V.OK if name == "sonnet" else V.CRASHED, REVIEW)
    monkeypatch.setattr(C, "run_seat", seat)
    out = str(tmp_path / "o")
    C.run_round(_cfg(), str(brief), out, requested=["sonnet", "opus"], repo=str(repo))
    first = {n: (k, c) for n, k, c in seen}
    seen.clear()
    C.run_round(_cfg(), str(brief), out, requested=["sonnet", "opus"], repo=str(repo),
                resume=True)
    again = {n: (k, c) for n, k, c in seen}
    assert "sonnet" not in again, "the control: an answered seat is not asked again"
    assert again["opus"][0] != first["opus"][0], "the re-run seat kept its old token"
    assert again["opus"][1] != first["opus"][1], "the re-run seat kept its old lines"


def test_a_resume_does_not_reuse_an_answer_whose_file_is_gone(tmp_path, monkeypatch):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    asked = []
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: asked.append(name) or _row(
        cfg_, name, V.OK, REVIEW))
    out = tmp_path / "o"
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"])
    asked.clear()
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"], resume=True)
    assert asked == [], "the control: an answer on disk is reused"
    for f in out.glob("*sonnet*.md"):
        f.unlink()
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"], resume=True)
    assert asked == ["sonnet"], asked


# ---------------------------------------------------- what a challenge line may be

def test_a_challenge_line_is_never_one_the_brief_already_holds(tmp_path):
    repo = _git_repo(tmp_path, lines=4)
    lines = (repo / "mod.py").read_text(encoding="utf-8").splitlines()
    picked = C.build_challenge(str(repo), "seed-a", count=3)
    assert picked, "control"
    avoid = V._norm_quote("\n".join(lines[:3]))
    picked = C.build_challenge(str(repo), "seed-a", count=3, avoid_text=avoid)
    assert [c["text"] for c in picked] == [lines[3]], picked


def test_a_one_file_brief_still_gets_three_quotes(tmp_path):
    """One line per file left a one-file review with one quote, all of which it had to match."""
    repo = _git_repo(tmp_path)
    picked = C.build_challenge(str(repo), "seed-b", count=3)
    assert len(picked) == 3, picked
    assert len({c["line"] for c in picked}) == 3


# ---------------------------------------------------- what "complete" counts

def test_an_implicit_request_is_owed_an_answer(tmp_path, monkeypatch):
    """With no --seats, the default roster's seats were never counted, so one failing left the
    round complete."""
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    cfg = _cfg()
    cfg["default_roster"] = ["sonnet", "opus"]
    verdict = {"sonnet": V.OK, "opus": V.OK}
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(
        cfg_, name, verdict[name], REVIEW))
    m, _ = C.run_round(cfg, str(brief), str(tmp_path / "o1"))
    assert m["complete"], "the control: both answered"
    verdict["opus"] = V.CRASHED
    m, _ = C.run_round(cfg, str(brief), str(tmp_path / "o2"))
    assert not m["complete"], m.get("label")


# ---------------------------------------------------- the validator

def test_a_streams_final_result_outranks_longer_interim_text():
    interim = "Let me open the files and look around before answering. " * 20
    final = "Final: 1. x.py:3 is wrong."
    stream = "\n".join(json.dumps(e) for e in [
        {"type": "assistant", "text": interim}, {"type": "result", "result": final}])
    text, _m = V.extract_payload({"output_format": "json-stream"}, stream)
    assert text == final, text[:80]


def test_short_quoted_brief_lines_do_not_outweigh_the_analysis():
    """The echo ratio counted lines, so ten short quotes of the brief beat one long paragraph."""
    brief = "\n".join("Check item %d of the list carefully." % i for i in range(10))
    quoted = REVIEW + "\n".join("> " + ln for ln in brief.splitlines())
    assert V.echo_ratio(quoted, brief) < V.ECHO_MAX_RATIO
    padded = "\n".join("> " + ln for ln in brief.splitlines()) + "\nMy one line of my own.\n"
    assert V.echo_ratio(padded, brief) > V.ECHO_MAX_RATIO, \
        "the control: a brief handed back as quotes is still an echo"


# ---------------------------------------------------- the PowerShell launcher

def test_a_script_shim_that_reports_an_error_is_not_a_success(tmp_path):
    """Write-Error does not stop a script and leaves $? true, so a failing shim read as exit 0."""
    if os.name != "nt":
        pytest.skip("PowerShell launcher is Windows-only")
    good = tmp_path / "good.ps1"
    good.write_text("Write-Output 'fine'\n", encoding="utf-8")
    _o, _e, rc, _t = C._run_powershell_seat([str(good)], str(tmp_path), 60, dict(os.environ))
    assert rc == 0, "control"
    bad = tmp_path / "bad.ps1"
    bad.write_text("Write-Error 'the model CLI failed'\nWrite-Output 'partial'\n",
                   encoding="utf-8")
    _o, _e, rc, _t = C._run_powershell_seat([str(bad)], str(tmp_path), 60, dict(os.environ))
    assert rc != 0, rc


def test_a_shim_path_with_brackets_is_found(tmp_path):
    """Reported in round 4 (Get-Command reads [ and ] as a wildcard). NOT reproduced: this test
    passed on the code before round 4 too, so it guards against a regression and was never
    watched failing."""
    if os.name != "nt":
        pytest.skip("PowerShell launcher is Windows-only")
    d = tmp_path / "tools [x64]"
    d.mkdir()
    shim = d / "seat.ps1"
    shim.write_text("Write-Output 'bracket-ok'\n", encoding="utf-8")
    out, err, rc, _t = C._run_powershell_seat([str(shim)], str(tmp_path), 60, dict(os.environ))
    assert rc == 0 and "bracket-ok" in out, (rc, out, err)
