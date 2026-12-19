"""Fixes from the third release review (2026-12-10, Sonnet and Sol seats), one test per member
of each class they found. Every test here was run against the code before these fixes first and
failed there."""
import json
import os
import subprocess
import sys
import time

import pytest

import consult as C
import validate_output as V

CH2 = [{"file": "x.py", "line": 1, "text": "alpha_line = compute_the_thing(argument_one, two)"},
       {"file": "x.py", "line": 2, "text": "beta_line = compute_other_thing(argument_three, 4)"}]
CH3 = CH2 + [{"file": "x.py", "line": 3,
              "text": "gamma_line = compute_third_thing(argument_five, six, seven)"}]
REVIEW = ("Review.\n\n1. scripts/x.py:10 -- the guard is inverted, so the error path never runs.\n"
          + ("Supporting detail for the finding above. " * 30) + "\n")


def _cfg():
    import consult_config as CFGMOD
    env = dict(os.environ)
    env.pop("CONSULT_CONFIG", None)
    return CFGMOD.load(env)[0]


def _git_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text(
        "".join("value_%02d = compute_something_long(argument_%02d, other, and_more)\n" % (i, i)
                for i in range(60)), encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "mod.py"], check=True)
    return repo


def _stub_probe(monkeypatch):
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})


# ---------------------------------------------------- the answer key: per seat, never on disk

def test_each_seat_gets_its_own_quotes(tmp_path, monkeypatch):
    """One challenge for the whole round put the same quotes in every seat's answer file, so a
    slow seat could pass by reading a fast seat's answer."""
    repo = _git_repo(tmp_path)
    brief = tmp_path / "brief.md"
    brief.write_text("# brief\n\nReview mod.py please.\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    seen = {}

    def seat(cfg_, name, brief_, nonce, repo=None, challenge=None, extra_read_dirs=None,
             **_kw):
        seen[name] = challenge
        return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
                "verdict": V.CRASHED, "reason": "stub", "text": "", "chars": 0,
                "seconds": 0.0, "rc": 1, "raw_stdout": "", "stderr": ""}
    monkeypatch.setattr(C, "run_seat", seat)
    C.run_round(_cfg(), str(brief), str(repo / "out"), requested=["sonnet", "opus"],
                repo=str(repo))
    assert seen.get("sonnet") and seen.get("opus"), "the control: both seats got quotes"
    a = {(c["file"], c["line"]) for c in seen["sonnet"]}
    b = {(c["file"], c["line"]) for c in seen["opus"]}
    assert not (a & b), "a line was planted for both seats"


def test_no_token_of_the_round_is_written_where_seats_can_read(tmp_path, monkeypatch):
    """ROUND.json carried the round token, and every seat's token was that token plus a suffix."""
    repo = _git_repo(tmp_path)
    brief = tmp_path / "brief.md"
    brief.write_text("# brief\n\nReview mod.py please.\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: {
        "seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
        "verdict": V.CRASHED, "reason": "stub", "text": "", "chars": 0, "seconds": 0.0,
        "rc": 1, "raw_stdout": "", "stderr": ""})
    out = repo / "out"
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"], repo=str(repo),
                nonce="CONSULT-ROUNDKEY77")
    assert (out / "ROUND.json").is_file(), "the control: the round wrote its manifest"
    for f in out.rglob("*"):
        if f.is_file():
            assert "ROUNDKEY77" not in f.read_text(encoding="utf-8", errors="replace"), f.name


def test_a_missing_token_is_not_spelled_out_in_the_reason():
    """The NONCE_MISSING reason quoted the expected token, and the reason is written to the
    seat's REFUSAL file and to ROUND.json -- where the same seat, run again, can read it."""
    r = V.classify({}, REVIEW, nonce="CONSULT-SEATKEY55")
    assert r["verdict"] == V.NONCE_MISSING, "the control: the token really was missing"
    assert "SEATKEY55" not in r["reason"], r["reason"]


# ---------------------------------------------------- the validator: what an OK proves

def test_one_quote_of_two_is_not_proof_of_reading():
    """More than half, not half: with two quotes, one passed the ordinary path."""
    one = REVIEW + "CONSULT-N1\n> " + CH2[0]["text"] + "\n"
    two = one + "> " + CH2[1]["text"] + "\n"
    assert V.classify({}, two, nonce="CONSULT-N1", challenge=CH2)["verdict"] == V.OK, "control"
    assert V.classify({}, one, nonce="CONSULT-N1", challenge=CH2)["verdict"] == V.CHALLENGE_MISSED


def test_two_quotes_of_three_still_pass():
    """One misquote must not discard a real review: the reason three are planted."""
    two = REVIEW + "CONSULT-N2\n> " + CH3[0]["text"] + "\n> " + CH3[2]["text"] + "\n"
    one = REVIEW + "CONSULT-N2\n> " + CH3[0]["text"] + "\n"
    assert V.classify({}, two, nonce="CONSULT-N2", challenge=CH3)["verdict"] == V.OK
    assert V.classify({}, one, nonce="CONSULT-N2", challenge=CH3)["verdict"] != V.OK, "control"


def test_every_ok_says_what_it_rests_on():
    """An OK with no challenge planted proved only that the brief was opened, and nothing in the
    record said so."""
    quoted = REVIEW + "CONSULT-N3\n> " + CH2[0]["text"] + "\n> " + CH2[1]["text"] + "\n"
    r = V.classify({}, quoted, nonce="CONSULT-N3", challenge=CH2)
    assert r["verdict"] == V.OK and "2 of 2" in r.get("proof", ""), r.get("proof")
    r = V.classify({}, REVIEW + "CONSULT-N3\n", nonce="CONSULT-N3")
    assert r["verdict"] == V.OK and "brief token only" in r.get("proof", ""), r.get("proof")


def test_an_unknown_exit_status_is_not_a_clean_exit():
    body = REVIEW + "CONSULT-N4\n"
    assert V.classify({}, body, returncode=0, nonce="CONSULT-N4")["verdict"] == V.OK, "control"
    assert V.classify({}, body, returncode=None, nonce="CONSULT-N4")["verdict"] != V.OK


def test_an_echo_of_short_or_reindented_lines_is_caught():
    brief = "\n".join("Check item %d of the list." % i for i in range(30))
    echoed = "\n".join("    " + ln.replace(" ", "  ") for ln in brief.splitlines())
    assert V.echo_ratio(echoed, brief) > V.ECHO_MAX_RATIO
    assert V.echo_ratio(REVIEW, brief) < V.ECHO_MAX_RATIO, "control: a real answer is not an echo"


def test_a_result_event_in_a_stream_is_read():
    answer = "The final answer, with findings. " * 5
    stream = "\n".join(json.dumps(e) for e in [
        {"type": "step_start"}, {"type": "result", "result": answer}])
    text, _m = V.extract_payload({"output_format": "json-stream"}, stream)
    assert text == answer, text[:80]


def test_late_stream_errors_reach_the_result():
    stream = "\n".join(json.dumps(e) for e in [
        {"type": "text", "part": {"type": "text", "text": REVIEW + "CONSULT-N5"}},
        {"type": "error", "error": {"message": "overloaded"}}])
    r = V.classify({"output_format": "json-stream"}, stream, nonce="CONSULT-N5")
    assert r.get("stream_errors") == ["overloaded"], r.get("stream_errors")


def test_the_manifest_keeps_proof_and_warnings(tmp_path, monkeypatch):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: {
        "seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
        "verdict": V.OK, "reason": "", "text": "x", "chars": 1, "seconds": 0.0, "rc": 1,
        "raw_stdout": "", "stderr": "", "proof": "brief token only", "exit_warning": "exit 1",
        "stream_errors": ["late 503"]})
    m, _ = C.run_round(_cfg(), str(brief), str(tmp_path / "o"), requested=["sonnet"])
    row = json.loads((tmp_path / "o" / "ROUND.json").read_text(encoding="utf-8"))["seats"][0]
    for k in ("proof", "exit_warning", "stream_errors"):
        assert row.get(k), (k, row)
    ck = json.loads((tmp_path / "o" / C.CHECKPOINT).read_text(encoding="utf-8"))["seats"]["sonnet"]
    for k in ("proof", "exit_warning", "stream_errors"):
        assert ck.get(k), (k, ck)


def test_a_named_folder_binds_its_files(tmp_path):
    brief = tmp_path / "b.md"
    brief.write_text("q\n", encoding="utf-8")
    d = tmp_path / "pkg"
    d.mkdir()
    (d / "a.py").write_text("one\n", encoding="utf-8")
    cfg = _cfg()
    b1 = C.round_binding(cfg, str(brief), repo=str(tmp_path), named=[str(d)])
    assert b1 == C.round_binding(cfg, str(brief), repo=str(tmp_path), named=[str(d)]), "control"
    (d / "a.py").write_text("two\n", encoding="utf-8")
    assert b1 != C.round_binding(cfg, str(brief), repo=str(tmp_path), named=[str(d)])


# ---------------------------------------------------- complete: counted per request

def test_a_named_seat_with_no_row_still_counts_as_unanswered(tmp_path, monkeypatch):
    """A named seat whose whole ladder failed never became a row, so rows-answered equalled
    rows and the round read complete."""
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    real = C.build_roster

    def only_sonnet(cfg_, requested, **kw):
        roster, meta = real(cfg_, ["sonnet"], probe_seats=False)
        return roster, meta
    monkeypatch.setattr(C, "build_roster", only_sonnet)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: {
        "seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
        "verdict": V.OK, "reason": "", "text": "x", "chars": 1, "seconds": 0.0, "rc": 0,
        "raw_stdout": "", "stderr": ""})
    m, _ = C.run_round(_cfg(), str(brief), str(tmp_path / "o1"), requested=["sonnet"])
    assert m["complete"], "the control: one asked, one answered"
    m, _ = C.run_round(_cfg(), str(brief), str(tmp_path / "o2"), requested=["sonnet", "sol"])
    assert not m["complete"], m.get("label")


# ---------------------------------------------------- consent: every command that contacts a seat

@pytest.mark.real_consent
def test_the_fingerprint_covers_every_field_that_moves_the_brief(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    assert C.consented(cfg, "sonnet"), "control"
    for field, value in (("set_env", {"OPENCODE_CONFIG_CONTENT": "{}"}),
                         ("probe_argv", ["claude", "--other"]),
                         ("path_hint", "C:/elsewhere"), ("pass_env", ["SOME_KEY"])):
        moved = json.loads(json.dumps(cfg))
        moved["seats"]["sonnet"][field] = value
        assert not C.consented(moved, "sonnet"), field


@pytest.mark.real_consent
@pytest.mark.parametrize("cmd", [["probe", "--seats", "sonnet"], ["roster", "--seats", "sonnet"]])
def test_probe_and_roster_ask_before_contacting_a_seat(tmp_path, monkeypatch, cmd):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    probed = []
    monkeypatch.setattr(C, "probe", lambda cfg_, n: probed.append(n) or {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})
    assert C.main(cmd) == 5
    assert probed == []
    assert C.main(cmd + ["--allow-seat", "sonnet"]) in (0, 1, 4)
    assert probed == ["sonnet"], "the control: an approved seat is probed"


@pytest.mark.real_consent
def test_the_drift_probe_skips_a_seat_without_consent(tmp_path, monkeypatch):
    import model_drift as MD
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    ran = []
    monkeypatch.setattr(C, "seat_binary", lambda cfg_, n: ("codex", "python-which"))
    monkeypatch.setattr(C, "launch_seat", lambda argv, *a, **k: ran.append(argv) or (
        "", "model not supported", 1, False))
    probs, _l = MD.probe_next(_cfg())
    assert ran == [] and any("consent" in p for p in probs), probs


def test_the_drift_probe_gives_each_seat_its_own_environment(monkeypatch):
    import model_drift as MD
    cfg = _cfg()
    codex = [n for n, s in cfg["seats"].items() if s.get("cli") == "codex"]
    assert codex, "the control: the default config has a codex seat"
    twin = json.loads(json.dumps(cfg["seats"][codex[0]]))
    twin["set_env"] = dict(twin.get("set_env") or {}, CONSULT_TWIN_MARK="two")
    cfg["seats"]["zz-twin"] = twin
    envs = []

    def fake_launch(argv, cwd, timeout, env, stdin_text=None):
        envs.append(env or {})
        return "", "model not supported", 1, False
    monkeypatch.setattr(C, "seat_binary", lambda cfg_, n: ("codex", "python-which"))
    monkeypatch.setattr(C, "launch_seat", fake_launch)
    MD.probe_next(cfg)
    marks = [e.get("CONSULT_TWIN_MARK") for e in envs]
    assert "two" in marks, "the twin seat never ran in its own environment"
    assert None in marks, "the first seat ran in the twin's environment"


# ---------------------------------------------------- launchers

def test_ctrl_c_during_a_parallel_round_stops_every_seat(tmp_path, monkeypatch):
    """Seats run in worker threads; Ctrl-C reached only the main thread, sitting in join(), and
    the workers' CLIs kept running."""
    import threading
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    monkeypatch.delenv("CONSULT_SERIAL", raising=False)
    killed = []
    real_kill = C._kill_tree
    monkeypatch.setattr(C, "_kill_tree", lambda proc: (killed.append(proc.pid), real_kill(proc)))

    def seat(cfg_, name, *a, **k):
        C._run_proc([sys.executable, "-c", "import time; time.sleep(60)"], ".", 120,
                    dict(os.environ))
        return {"seat": name, "provider": "x", "display": name, "verdict": V.CRASHED,
                "reason": "stub", "text": "", "chars": 0, "seconds": 0.0, "rc": 1,
                "raw_stdout": "", "stderr": ""}
    monkeypatch.setattr(C, "run_seat", seat)
    real_join = threading.Thread.join
    fired = []

    def join(self, timeout=None):
        # Only the round's own first join is interrupted; every other join (subprocess
        # internals, the kill itself) runs as normal.
        if fired or threading.current_thread() is not threading.main_thread():
            return real_join(self, timeout)
        fired.append(1)
        t0 = time.time()
        while len(C._LIVE_PROCS) < 2 and time.time() - t0 < 30:
            time.sleep(0.1)
        raise KeyboardInterrupt
    monkeypatch.setattr(threading.Thread, "join", join)
    try:
        with pytest.raises(KeyboardInterrupt):
            C.run_round(_cfg(), str(brief), str(tmp_path / "o"), requested=["sonnet", "opus"])
        # Counted BEFORE the test's own cleanup below, which would otherwise do the killing.
        killed_by_round = list(killed)
    finally:
        monkeypatch.setattr(threading.Thread, "join", real_join)
        C.kill_live_seats()
    assert len(killed_by_round) >= 2, killed_by_round


def test_a_script_shim_that_sets_no_exit_code_is_a_success(tmp_path):
    """A .ps1 that finishes without running a native command leaves $LASTEXITCODE unset; it was
    reported exit 127, as if the CLI could not start."""
    if os.name != "nt":
        pytest.skip("PowerShell launcher is Windows-only")
    shim = tmp_path / "quiet.ps1"
    shim.write_text("Write-Output 'answer-from-shim'\n", encoding="utf-8")
    out, err, rc, _to = C._run_powershell_seat([str(shim)], str(tmp_path), 60, dict(os.environ))
    assert rc == 0 and "answer-from-shim" in out, (rc, out, err)
    missing = str(tmp_path / "no-such.ps1")
    _o, _e, rc2, _t = C._run_powershell_seat([missing], str(tmp_path), 60, dict(os.environ))
    assert rc2 == 127, "the control: a missing command is still 127"
