"""The public core's mechanisms: policy as config, caller-relative tiers, consent before any
brief leaves the machine, resume bound to what was asked, and the failure paths found by the
release review (validator order, process-tree kill, state files, cross-drive paths)."""
import io
import json
import os
import subprocess
import sys
import tempfile
import time

import pytest

import consult as C
import consult_config as CFGMOD
import validate_output as V

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STRICT = os.path.join(ROOT, "examples", "strict.json")


def _cfg(overlay=None):
    env = dict(os.environ)
    env.pop("CONSULT_CONFIG", None)
    if overlay:
        env["CONSULT_CONFIG"] = overlay
    cfg, _src = CFGMOD.load(env)
    return cfg


def _overlay(obj):
    d = tempfile.mkdtemp(prefix="consult-ov-")
    p = os.path.join(d, "config.json")
    with io.open(p, "w", encoding="utf-8") as fh:
        json.dump(obj, fh)
    return p


# ------------------------------------------------------------------------- config overlay

def test_overlay_merges_objects_and_replaces_lists():
    base = {"a": {"x": 1, "y": 2}, "l": [1, 2], "s": "v"}
    out = CFGMOD.merge(base, {"a": {"y": 3, "z": None}, "l": [9], "s": None})
    assert out == {"a": {"x": 1, "y": 3}, "l": [9]}, out
    assert base["a"] == {"x": 1, "y": 2}, "the base must not be mutated"


def test_unknown_top_level_key_is_an_error_not_ignored():
    with pytest.raises(CFGMOD.ConfigError):
        CFGMOD.load(dict(os.environ, CONSULT_CONFIG=_overlay({"sets": {}})))


def test_a_named_config_that_does_not_exist_is_an_error():
    with pytest.raises(CFGMOD.ConfigError):
        CFGMOD.load(dict(os.environ, CONSULT_CONFIG=os.path.join(tempfile.mkdtemp(), "no.json")))


def test_a_config_with_a_bom_reads_and_a_corrupt_one_is_named():
    d = tempfile.mkdtemp()
    good = os.path.join(d, "good.json")
    with io.open(good, "w", encoding="utf-8-sig") as fh:
        fh.write('{"named_only": ["free"]}')
    cfg, _ = CFGMOD.load(dict(os.environ, CONSULT_CONFIG=good))
    assert cfg["named_only"] == ["free"]
    bad = os.path.join(d, "bad.json")
    with io.open(bad, "w", encoding="utf-8") as fh:
        fh.write('{"named_only": [')
    with pytest.raises(CFGMOD.ConfigError) as e:
        CFGMOD.load(dict(os.environ, CONSULT_CONFIG=bad))
    assert "bad.json" in str(e.value)


def test_config_hash_changes_with_the_config():
    a = _cfg()
    b = _cfg(STRICT)
    assert a["_hash"] and b["_hash"] and a["_hash"] != b["_hash"]


# ------------------------------------------------------------------------- env allow-list

def test_env_is_an_allow_list_and_strip_wins_over_pass_env_and_set_env(monkeypatch):
    monkeypatch.setenv("SOME_SECRET_TOKEN", "leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-pass")
    shipped = _cfg()
    env = C.build_env(shipped["seats"]["sonnet"], shipped)
    assert "SOME_SECRET_TOKEN" not in env, "an unrelated variable must never reach a seat"
    assert env.get("ANTHROPIC_API_KEY") == "sk-should-not-pass", \
        "the control: the shipped default passes the user's own key to its own CLI"
    strict = _cfg(STRICT)
    seat = dict(strict["seats"]["sonnet"], set_env={"ANTHROPIC_API_KEY": "x", "OK_VAR": "1"})  # hard-rule-ok: fixture
    env = C.build_env(seat, strict)
    assert "ANTHROPIC_API_KEY" not in env, "strip must win over pass_env and set_env"
    assert env["OK_VAR"] == "1", "the control: an ordinary set_env still applies"


# ------------------------------------------------------------------------- forbidden rules

def test_a_forbidden_rule_without_via_applies_to_every_cli():
    cfg = _cfg()
    cfg["forbidden"] = {"t": {"match": ["sonnet"], "why": "test"}}
    assert C.forbidden_seat_reason(cfg, "sonnet")
    assert not C.forbidden_seat_reason(cfg, "sol"), "the control"


def test_a_forbidden_rule_sees_every_argv_token_not_only_the_first():
    cfg = _cfg()
    seat = dict(cfg["seats"]["free"])
    seat["argv"] = ["env", "X=1", "opencode", "run", "--model", "anthropic/claude-x"]
    cfg["seats"]["sneaky"] = seat
    assert C.forbidden_seat_reason(cfg, "sneaky"), "a wrapper must not hide the real CLI"


# ------------------------------------------------------------------------- caller and tiers

def test_tier_2_picks_a_seat_that_is_not_the_caller():
    cfg = _cfg()
    every = lambda n: True
    for caller in ("opus", "sonnet", "sol", "luna", "fable", "haiku"):
        seat = C.roster_for_tier(cfg, 2, caller, installed=every)
        assert seat and seat[0] != caller, (caller, seat)
        assert len(C.roster_for_tier(cfg, 3, caller, installed=every)) == 2, caller


def test_an_unknown_caller_is_labelled_never_silently_assumed():
    cfg = _cfg()
    labels = C.same_model_label(cfg, "unknown", ["sonnet"])
    assert labels and labels[0].startswith("CALLER-UNKNOWN")
    assert C.same_model_label(cfg, "opus", ["sol"]) == [], "the control: a different family"
    assert any(l.startswith("SAME-MODEL") for l in C.same_model_label(cfg, "sonnet", ["sonnet"]))
    assert any(l.startswith("SAME-FAMILY") for l in C.same_model_label(cfg, "opus", ["sonnet"]))


def test_detect_caller_explicit_first_then_markers_then_unknown():
    assert C.detect_caller("opus", {})[0] == "opus"
    assert C.detect_caller(None, {"CONSULT_CALLER": "gpt-6.2-sol"})[0] == "sol"
    assert C.detect_caller(None, {"CLAUDECODE": "1"})[0] == "claude"
    assert C.detect_caller(None, {})[0] == "unknown"


def test_a_named_only_seat_is_never_a_fallback_or_a_default():
    cfg = _cfg()
    for key in cfg["substitution"]:
        assert "free" not in C.ladder(cfg, key)[0], key
    assert "free" not in C.roster_for_tier(cfg, 3, "opus", installed=lambda n: True)


def test_a_fixed_ladder_is_never_reordered_by_health():
    cfg = _cfg(STRICT)
    fallbacks, fixed = C.ladder(cfg, "sol")
    assert fixed and fallbacks == ["fable", "luna", "opus"], (fallbacks, fixed)
    plain = _cfg()
    assert C.ladder(plain, "sol")[1] is False, "the control: a plain list may be reordered"


# ------------------------------------------------------------------------- auth policy

def _auth_probe(cfg, payload):
    real = C._run_bash_seat
    try:
        C._run_bash_seat = lambda argv, cwd, timeout, env, stdin_text=None: (payload, "", 0, False)
        return C.probe(cfg, "sonnet")
    finally:
        C._run_bash_seat = real


def test_auth_policy_any_accepts_an_api_key_login_and_subscription_refuses_it():
    payload = '{"loggedIn": true, "authMethod": "apiKey"}'
    r = _auth_probe(_cfg(), payload)
    assert r["ok"] and r.get("auth_checked_only"), r
    assert not _auth_probe(_cfg(STRICT), payload)["ok"]
    assert not _auth_probe(_cfg(), '{"loggedIn": false}')["ok"], "the control: no login"


# ------------------------------------------------------------------------- consent

@pytest.mark.real_consent
def test_a_round_never_dispatches_to_a_seat_without_consent(monkeypatch):
    cfg = _cfg()
    d = tempfile.mkdtemp(prefix="consult-consent-")
    brief = os.path.join(d, "brief.md")
    with io.open(brief, "w", encoding="utf-8") as fh:
        fh.write("# brief\n\nreview the thing.\n")
    ran = []
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})
    monkeypatch.setattr(C, "run_seat", lambda *a, **k: ran.append(a[1]))
    with pytest.raises(C.ConsentNeeded) as e:
        C.run_round(cfg, brief, os.path.join(d, "out"), requested=["sonnet"])
    assert e.value.names == ["sonnet"] and ran == []
    C.record_consent(cfg, ["sonnet"])
    assert C.consented(cfg, "sonnet"), "consent is remembered per seat"
    assert not C.consented(cfg, "sol"), "the control: consent is per destination"


# ------------------------------------------------------------------------- resume binding

def test_resume_reuses_answers_only_for_the_same_brief_and_config(capsys):
    cfg = _cfg()
    d = tempfile.mkdtemp(prefix="consult-bind-")
    brief = os.path.join(d, "b.md")
    with io.open(brief, "w", encoding="utf-8") as fh:
        fh.write("question one\n")
    bind = C.round_binding(cfg, brief)
    with io.open(os.path.join(d, C.CHECKPOINT), "w", encoding="utf-8") as fh:
        json.dump({"seats": {"sonnet": {"verdict": "OK"}}, "binding": bind}, fh)
    assert C.load_checkpoint(d, bind), "the control: same brief, same config"
    with io.open(brief, "w", encoding="utf-8") as fh:
        fh.write("question two\n")
    assert C.load_checkpoint(d, C.round_binding(cfg, brief)) == {}
    assert "brief_sha256" in capsys.readouterr().out
    assert C.load_checkpoint(d, dict(bind, config_hash="other")) == {}


def test_a_corrupt_checkpoint_is_reported_not_read_as_empty():
    d = tempfile.mkdtemp(prefix="consult-corrupt-")
    with io.open(os.path.join(d, C.CHECKPOINT), "w", encoding="utf-8") as fh:
        fh.write("{not json")
    with pytest.raises(C.StateFileCorrupt):
        C.load_checkpoint(d)


# ------------------------------------------------------------------------- validator order

def _review(nonce, quotes):
    return ("Review. Token %s.\n\n" % nonce) + "\n".join('> %s' % q for q in quotes) + \
        "\n\n1. scripts/x.py:10 -- finding\n2. scripts/x.py:20 -- finding\n"


def test_quotes_do_not_outrank_a_nonzero_exit_or_a_cli_error():
    ch = [{"file": "x.py", "line": 1, "text": "alpha_line = compute_the_thing(argument_one, two)"},
          {"file": "x.py", "line": 2, "text": "beta_line = compute_other_thing(argument_three, 4)"}]
    text = _review("CONSULT-N1", [c["text"] for c in ch])
    ok = V.classify({}, text, returncode=0, nonce="CONSULT-N1", challenge=ch, min_chars=10)
    assert ok["verdict"] == V.OK, "the control: exit 0 with proof is a review"
    bad = V.classify({}, text, returncode=9, nonce="CONSULT-N1", challenge=ch, min_chars=10)
    assert bad["verdict"] != V.OK, bad
    js = json.dumps({"is_error": True, "result": text})
    bad2 = V.classify({"output_format": "json"}, js, returncode=0, nonce="CONSULT-N1",
                      challenge=ch, min_chars=10)
    assert bad2["verdict"] != V.OK, bad2


def test_a_tool_event_carrying_the_brief_is_not_the_answer():
    stream = "\n".join([
        json.dumps({"type": "tool_use", "part": {"type": "tool", "text": "BRIEF CONSULT-N2 ..." * 30}}),
        json.dumps({"type": "text", "part": {"type": "text", "text": "ok"}}),
    ])
    text, _meta = V.extract_payload({"output_format": "json-stream"}, stream)
    assert "CONSULT-N2" not in text and text == "ok", text


# ------------------------------------------------------------------------- process tree

def test_a_timeout_kills_the_grandchild_too():
    d = tempfile.mkdtemp(prefix="consult-kill-")
    pidf = os.path.join(d, "pid")
    child = ("import subprocess,sys,time;"
             "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
             "open(%r,'w').write(str(p.pid));print('partial',flush=True);time.sleep(60)" % pidf)
    t0 = time.time()
    out, _err, rc, timed_out = C._run_proc([sys.executable, "-c", child], d, 3, dict(os.environ))
    # 12 s for a 3 s timeout (v1.1, d-4cbf3f). The taskkill /T path alone took 13-14 s here,
    # so a 3 s timeout returned after 25-36 s and the old 40 s bound hid it.
    assert timed_out and rc == 124 and time.time() - t0 < 12, time.time() - t0
    assert "partial" in out, "bytes written before the timeout are kept"
    pid = int(open(pidf).read())
    time.sleep(1)
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid], capture_output=True, text=True,
                           creationflags=0x08000000)
        assert str(pid) not in r.stdout, "the grandchild survived the timeout"
    else:
        with pytest.raises(OSError):
            os.kill(pid, 0)


def test_a_non_ascii_argument_reaches_a_script_shim_intact():
    if os.name != "nt":
        pytest.skip("PowerShell launcher is Windows-only")
    d = tempfile.mkdtemp(prefix="consult-ps-arg-")
    shim = os.path.join(d, "echoargs.cmd")
    with io.open(shim, "w", encoding="ascii") as fh:
        fh.write('@python -c "import sys;sys.stdout.buffer.write(sys.argv[1].encode(\'utf-8\'))" %*\r\n')
    out, err, rc, _to = C._run_powershell_seat([shim, "gr\u00f8k caf\u00e9"], d, 60, dict(os.environ))
    assert rc == 0, (rc, err)
    assert "gr\u00f8k caf\u00e9" in out, (out, err)


def test_powershell_is_chosen_by_how_the_binary_resolved():
    assert C.needs_powershell("C:/x/opencode.ps1") == (os.name == "nt")
    assert C.needs_powershell("C:/x/opencode.CMD") == (os.name == "nt")
    assert not C.needs_powershell("C:/x/codex.exe")


# ------------------------------------------------------------------------- small state fixes

def test_secure_brief_handles_a_brief_on_another_drive():
    d = tempfile.mkdtemp()
    brief = os.path.join(d, "b.md")
    with io.open(brief, "w", encoding="utf-8") as fh:
        fh.write("x\n")
    real = os.path.commonpath
    try:
        def cross(paths):
            raise ValueError("Paths don't have the same drive")
        os.path.commonpath = cross
        safe, inside = C.secure_brief(brief, d)
    finally:
        os.path.commonpath = real
    assert inside is False and os.path.isfile(safe)


def test_temp_brief_copies_are_removed_at_exit():
    d = C._mkdtemp("consult-test-cleanup-")
    assert os.path.isdir(d)
    C._cleanup_temp_dirs()
    assert not os.path.exists(d)


def test_events_are_logged_to_the_state_folder():
    C.log_event("test", value=1)
    with io.open(C.EVENTS_PATH, encoding="utf-8") as fh:
        last = json.loads(fh.read().strip().splitlines()[-1])
    assert last["kind"] == "test" and last["value"] == 1 and last["version"] == C.__version__


def test_an_empty_roster_is_never_complete():
    cfg = _cfg()
    roster, meta = C.build_roster(cfg, ["no-such-seat"], probe_seats=False)
    assert roster == [] and not meta.get("complete"), meta
