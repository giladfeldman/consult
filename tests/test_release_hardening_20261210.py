"""Fixes from the second release review (2026-12-10, Sonnet and Sol seats), one test per member
of each class they found. Every test here was run against the unfixed code first and failed."""
import json
import os
import tempfile

import pytest

import consult as C
import validate_output as V


def _non_ascii_dir(tmp_path):
    d = tmp_path / "José Müller"
    d.mkdir()
    return d


# ---------------------------------------------------- Windows: a non-ASCII account name

def test_a_script_shim_runs_when_the_temp_folder_is_not_ascii(tmp_path, monkeypatch):
    """A Windows account named e.g. 'Jose' with an accent has a non-ASCII %TEMP%. Every
    npm-installed CLI is a .cmd/.ps1 shim, so refusing a non-ASCII temp path refused every seat."""
    if os.name != "nt":
        pytest.skip("PowerShell launcher is Windows-only")
    home = _non_ascii_dir(tmp_path)
    real_mkdtemp = tempfile.mkdtemp
    monkeypatch.setattr(C.tempfile, "mkdtemp",
                        lambda prefix="", **k: real_mkdtemp(prefix=prefix, dir=str(home)))
    shim = home / "echoargs.cmd"
    shim.write_text('@python -c "import sys;sys.stdout.buffer.write(sys.argv[1].encode(\'utf-8\'))" %*\r\n',
                    encoding="ascii")
    out, err, rc, _to = C._run_powershell_seat([str(shim), "café"], str(home), 60, dict(os.environ),
                                              stdin_text="brief é")
    assert rc == 0, (rc, err)
    assert "café" in out, (out, err)


def test_a_shim_that_cannot_start_is_a_failure_not_exit_0(tmp_path):
    """`exit $LASTEXITCODE` after a command PowerShell could not start exits with $null, i.e. 0:
    a seat whose CLI is missing read as a clean run with empty output."""
    if os.name != "nt":
        pytest.skip("PowerShell launcher is Windows-only")
    missing = str(tmp_path / "no-such-cli.cmd")
    _out, _err, rc, _to = C._run_powershell_seat([missing, "x"], str(tmp_path), 60, dict(os.environ))
    assert rc not in (0, None), rc


# ---------------------------------------------------- proof of reading: the answer key

CH = [{"file": "x.py", "line": 1, "text": "alpha_line = compute_the_thing(argument_one, two)"},
      {"file": "x.py", "line": 2, "text": "beta_line = compute_other_thing(argument_three, 4)"}]


def _git_repo(tmp_path):
    import subprocess
    repo = tmp_path / "repo"
    repo.mkdir()
    src = repo / "mod.py"
    src.write_text("".join("value_%02d = compute_something_long(argument_%02d, other, and_more)\n" % (i, i)
                           for i in range(40)), encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "mod.py"], check=True)
    return repo


def _stub_round(monkeypatch, seen):
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})

    def fake_seat(cfg_, name, brief, nonce, repo=None, challenge=None, extra_read_dirs=None,
             **_kw):
        seen.append({"name": name, "nonce": nonce, "challenge": challenge})
        return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
                "verdict": V.CRASHED, "reason": "stub", "text": "", "chars": 0,
                "seconds": 0.0, "rc": 1, "raw_stdout": "", "stderr": ""}
    monkeypatch.setattr(C, "run_seat", fake_seat)


def _cfg():
    import consult_config as CFGMOD
    env = dict(os.environ)
    env.pop("CONSULT_CONFIG", None)
    return CFGMOD.load(env)[0]


def test_the_answer_key_never_lands_in_the_round_folder(tmp_path, monkeypatch):
    """--out-dir is usually inside --repo, where the seats can read. The nonce and the planted
    quote texts sat in ROUND-PROGRESS.json there before any seat ran."""
    repo = _git_repo(tmp_path)
    out = repo / "review"
    brief = tmp_path / "brief.md"
    brief.write_text("# brief\n\nReview mod.py please.\n", encoding="utf-8")
    seen = []
    _stub_round(monkeypatch, seen)
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"], repo=str(repo))
    assert seen and seen[0]["challenge"], "the control: a challenge was planted"
    secrets = [seen[0]["nonce"]] + [c["text"] for c in seen[0]["challenge"]]
    for f in out.rglob("*"):
        if f.is_file() and f.name != "ROUND.json":
            body = f.read_text(encoding="utf-8", errors="replace")
            for sec in secrets:
                assert sec not in body, (f.name, sec[:30])


def test_a_mismatched_resume_does_not_carry_old_answers_forward(tmp_path, monkeypatch):
    """--resume with a changed brief started fresh for THIS run but kept the old seats in the
    progress file under the new binding, so the next --resume reused them."""
    out = tmp_path / "out"
    out.mkdir()
    brief = tmp_path / "brief.md"
    brief.write_text("question two\n", encoding="utf-8")
    C.O.put_json(str(out), C.CHECKPOINT,
                 {"seats": {"sol": {"verdict": "OK", "provider": "openai"}}, "binding": {"brief_sha256": "old"}})
    seen = []
    _stub_round(monkeypatch, seen)
    cfg = _cfg()
    C.run_round(cfg, str(brief), str(out), requested=["sonnet"], resume=True)
    data = json.loads((out / C.CHECKPOINT).read_text(encoding="utf-8"))
    assert "sol" not in data.get("seats", {}), data


def test_the_binding_covers_the_repo_and_the_named_files(tmp_path):
    brief = tmp_path / "b.md"
    brief.write_text("q\n", encoding="utf-8")
    f = tmp_path / "a.py"
    f.write_text("one\n", encoding="utf-8")
    cfg = _cfg()
    b1 = C.round_binding(cfg, str(brief), repo=str(tmp_path), named=[str(f)])
    assert b1 == C.round_binding(cfg, str(brief), repo=str(tmp_path), named=[str(f)]), "control"
    assert b1 != C.round_binding(cfg, str(brief), repo=str(tmp_path / "x"), named=[str(f)])
    f.write_text("two\n", encoding="utf-8")
    assert b1 != C.round_binding(cfg, str(brief), repo=str(tmp_path), named=[str(f)])


# ---------------------------------------------------- the validator: what counts as an answer

def test_a_failed_process_needs_every_quote_not_length(tmp_path):
    """A nonzero exit with >= 480 chars used to reach OK on the ordinary path: length plus the
    nonce, which a crash dump that echoes the brief also carries."""
    body = "Review. Token CONSULT-N9.\n\n1. scripts/x.py:10 -- finding\n" + ("detail line. " * 60)
    assert V.classify({}, body, returncode=0, nonce="CONSULT-N9")["verdict"] == V.OK, "control"
    assert V.classify({}, body, returncode=1, nonce="CONSULT-N9")["verdict"] != V.OK
    full = body + "\n> " + CH[0]["text"] + "\n> " + CH[1]["text"] + "\n"
    r = V.classify({}, full, returncode=1, nonce="CONSULT-N9", challenge=CH)
    assert r["verdict"] == V.OK and r.get("exit_warning"), r


def test_one_quote_of_two_does_not_skip_the_review_gates():
    """The bypass skips the length, narration and refusal gates; one quote plus the token and
    no review at all came back OK."""
    text = "CONSULT-N8\n> " + CH[0]["text"]
    both = text + "\n> " + CH[1]["text"] + "\nBoth are right."
    assert V.classify({}, both, nonce="CONSULT-N8", challenge=CH)["verdict"] == V.OK, "control"
    assert V.classify({}, text, nonce="CONSULT-N8", challenge=CH)["verdict"] != V.OK
    # With words of answer too: without them another gate refuses it, whatever this one does.
    assert V.classify({}, text + "\nBoth are right.", nonce="CONSULT-N8", challenge=CH)["verdict"] != V.OK


@pytest.mark.parametrize("events", [
    [{"type": "tool_use", "part": {"type": "tool", "text": "BRIEF CONSULT-N7 " * 40}}],
    [{"type": "reasoning", "part": {"type": "reasoning", "text": "BRIEF CONSULT-N7 " * 40}}],
    [{"type": "step_start", "brief": "BRIEF CONSULT-N7 " * 40}],
])
def test_a_stream_with_no_model_text_is_not_graded_on_its_raw_json(events):
    stream = "\n".join(json.dumps(e) for e in events)
    text, _m = V.extract_payload({"output_format": "json-stream"}, stream)
    assert "CONSULT-N7" not in text, text[:80]


def test_a_json_answer_without_its_result_field_is_no_answer():
    raw = json.dumps({"session_id": "s", "prompt": "BRIEF CONSULT-N6 " * 40})
    text, _m = V.extract_payload({"output_format": "json"}, raw)
    assert "CONSULT-N6" not in text, text[:80]
    ok, _m = V.extract_payload({"output_format": "json"}, json.dumps({"result": "the answer"}))
    assert ok == "the answer", "control"


# ---------------------------------------------------- consent: per destination, before any contact

@pytest.mark.real_consent
def test_consent_is_for_a_destination_not_a_name(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    assert C.consented(cfg, "sonnet"), "the control: the same destination stays approved"
    moved = json.loads(json.dumps(cfg))
    moved["seats"]["sonnet"]["provider"] = "somewhere-else"
    assert not C.consented(moved, "sonnet")
    moved = json.loads(json.dumps(cfg))
    moved["seats"]["sonnet"]["argv"] = list(moved["seats"]["sonnet"].get("argv") or []) + ["--x"]
    assert not C.consented(moved, "sonnet")


@pytest.mark.real_consent
def test_no_connection_test_reaches_a_seat_without_consent(tmp_path, monkeypatch):
    """The live probe ran before the consent check, so an unapproved provider was contacted
    and the message then said nothing had been sent."""
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    probed = []
    monkeypatch.setattr(C, "probe", lambda cfg_, n: probed.append(n) or {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    with pytest.raises(C.ConsentNeeded):
        C.run_round(_cfg(), str(brief), str(tmp_path / "out"), requested=["sonnet"])
    assert probed == []
    C.record_consent(_cfg(), ["sonnet"])
    monkeypatch.setattr(C, "run_seat", lambda *a, **k: {
        "seat": "sonnet", "provider": "anthropic", "display": "s", "verdict": V.CRASHED,
        "reason": "stub", "text": "", "chars": 0, "seconds": 0.0, "rc": 1,
        "raw_stdout": "", "stderr": ""})
    C.run_round(_cfg(), str(brief), str(tmp_path / "out2"), requested=["sonnet"])
    assert probed == ["sonnet"], "the control: an approved seat is probed"


# ---------------------------------------------------- complete means every named seat answered

def test_a_round_that_named_two_seats_is_not_complete_with_one(tmp_path, monkeypatch):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})

    def seat(cfg_, name, *a, **k):
        ok = name == "sonnet"
        return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
                "verdict": V.OK if ok else V.CRASHED, "reason": "stub",
                "text": "x" if ok else "", "chars": 1 if ok else 0, "seconds": 0.0,
                "rc": 0 if ok else 1, "raw_stdout": "", "stderr": ""}
    monkeypatch.setattr(C, "run_seat", seat)
    monkeypatch.setenv("CONSULT_SERIAL", "1")
    m, _ = C.run_round(_cfg(), str(brief), str(tmp_path / "o1"), requested=["sonnet"])
    assert m["complete"], "the control: one seat asked, one answered"
    m, _ = C.run_round(_cfg(), str(brief), str(tmp_path / "o2"), requested=["sonnet", "opus"])
    assert not m["complete"], m.get("label")


# ---------------------------------------------------- environment: every child, not only the seats

def test_helper_commands_honour_the_users_strip_list(monkeypatch):
    """The PowerShell lookup, git ls-files, the token lookup and taskkill built their
    environment with no config, so a name the user stripped still reached them."""
    monkeypatch.setenv("CONSULT_SECRET_PROBE", "x")
    cfg = _cfg()
    cfg["env"] = {"allow": ["CONSULT_SECRET_PROBE"], "strip": []}
    monkeypatch.setitem(C._ACTIVE, "cfg", cfg)
    assert "CONSULT_SECRET_PROBE" in C.build_env({}), "the control: allowed and not stripped"
    cfg["env"] = {"allow": ["CONSULT_SECRET_PROBE"], "strip": ["CONSULT_SECRET_PROBE"]}
    assert "CONSULT_SECRET_PROBE" not in C.build_env({})


def test_a_stripped_pwd_is_not_put_back_for_a_pwd_seat(monkeypatch):
    cfg = _cfg()
    cfg["env"] = {"allow": [], "strip": ["PWD"]}
    monkeypatch.setitem(C._ACTIVE, "cfg", cfg)
    assert "PWD" not in C.env_for_cwd({"pwd_from_cwd": True}, {}, ".")
    cfg["env"] = {"allow": [], "strip": []}
    assert "PWD" in C.env_for_cwd({"pwd_from_cwd": True}, {}, "."), "control"


def test_the_drift_probe_runs_codex_in_the_seats_clean_environment(monkeypatch):
    import model_drift as MD
    monkeypatch.setenv("CONSULT_UNRELATED_SECRET", "should-not-pass")
    seen = {}

    def fake_launch(argv, cwd, timeout, env, stdin_text=None):
        seen["env"] = env
        return "", "model not supported", 1, False
    # The drift probe starts codex through consult's own launcher (1.2): stub both the
    # resolver and the launcher, so no real CLI can ever start from this test.
    monkeypatch.setattr(C, "seat_binary", lambda cfg_, n: ("codex", "python-which"))
    monkeypatch.setattr(C, "launch_seat", fake_launch)
    cfg = _cfg()
    MD.probe_next(cfg)
    assert seen.get("env") is not None, "codex ran with this process's whole environment"
    assert "CONSULT_UNRELATED_SECRET" not in seen["env"]


def test_an_interrupted_wait_stops_the_seat_tool(monkeypatch):
    """Ctrl-C while a seat ran left the seat's CLI running after consult exited."""
    import subprocess
    killed = []
    monkeypatch.setattr(C, "_kill_tree", lambda proc: (killed.append(proc.pid), proc.kill()))

    def boom(self, *a, **k):
        raise KeyboardInterrupt
    # 1.2: the wait is Popen.wait plus reader threads (communicate kept nothing on a timeout)
    monkeypatch.setattr(subprocess.Popen, "wait", boom)
    import sys
    with pytest.raises(KeyboardInterrupt):
        C._run_proc([sys.executable, "-c", "import time; time.sleep(30)"], ".", 60, dict(os.environ))
    assert len(killed) == 1
