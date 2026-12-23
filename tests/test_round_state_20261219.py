"""Consent, resume, round state and the project-settings guard (1.2 debt batch C, 2026-12-19).
One probe per member of each defect class; a test that also passed on the code before the fix
is a control, and says so. Mutations RS1..RS22 in dev/_mutate_apply.py break each guard."""
import importlib.util
import io
import json
import os
import subprocess
import sys
import threading
import time

import pytest

import consult as C
import validate_output as V
from test_release_hardening_r5_20261210 import REVIEW, _cfg, _row, _stub_probe


def _brief(tmp_path, text="# brief\n"):
    b = tmp_path / "b.md"
    b.write_text(text, encoding="utf-8")
    return str(b)


def _probe_ok(monkeypatch, up):
    """Probes answer OK only for the seats in `up` (a set the test may change between passes)."""
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n,
        "verdict": V.OK if n in up else V.CRASHED, "ok": n in up, "seconds": 0.1,
        "reason": "stub"})


def _row_of(m, seat):
    return [s for s in m["seats"] if s["seat"] == seat][0]


# ============================================== d-3cddab answers staged until the run ends

def test_a_finished_answer_is_not_in_out_dir_while_a_peer_runs_serial(tmp_path, monkeypatch):
    monkeypatch.setenv("CONSULT_SERIAL", "1")
    _stub_probe(monkeypatch)
    out = tmp_path / "o"
    seen = []

    def seat(cfg_, name, *a, **k):
        if name == "opus":
            seen.append(sorted(p.name for p in out.glob("01-*")))
        return _row(cfg_, name, V.OK)
    monkeypatch.setattr(C, "run_seat", seat)
    C.run_round(_cfg(), _brief(tmp_path), str(out), requested=["sonnet", "opus"])
    assert seen == [[]], "a peer could read the first answer while it ran: %s" % seen
    assert (out / "01-sonnet.md").is_file(), "published when the run ended"


def test_a_finished_answer_is_not_in_out_dir_while_a_peer_runs_threaded(tmp_path, monkeypatch):
    monkeypatch.delenv("CONSULT_SERIAL", raising=False)
    _stub_probe(monkeypatch)
    out = tmp_path / "o"
    seen = []

    def seat(cfg_, name, *a, **k):
        if name == "opus":
            deadline = time.time() + 10
            while time.time() < deadline:
                ck = C._read_json(str(out / C.CHECKPOINT), {})
                if "sonnet" in (ck.get("seats") or {}):
                    break
                time.sleep(0.05)
            seen.append(sorted(p.name for p in out.glob("0*-sonnet*")))
        return _row(cfg_, name, V.OK)
    monkeypatch.setattr(C, "run_seat", seat)
    C.run_round(_cfg(), _brief(tmp_path), str(out), requested=["sonnet", "opus"])
    assert seen == [[]], seen
    assert (out / "01-sonnet.md").is_file() or (out / "02-sonnet.md").is_file()


def test_a_failed_seats_refusal_file_is_not_in_out_dir_while_a_peer_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("CONSULT_SERIAL", "1")
    _stub_probe(monkeypatch)
    out = tmp_path / "o"
    seen = []

    def seat(cfg_, name, *a, **k):
        if name == "opus":
            seen.append(sorted(p.name for p in out.glob("*.REFUSAL.txt")))
        return _row(cfg_, name, V.OK if name == "opus" else V.CRASHED, text="raw output")
    monkeypatch.setattr(C, "run_seat", seat)
    C.run_round(_cfg(), _brief(tmp_path), str(out), requested=["sonnet", "opus"])
    assert seen == [[]], seen
    assert (out / "01-sonnet.REFUSAL.txt").is_file()


def test_an_interrupted_run_publishes_what_answered(tmp_path, monkeypatch):
    """CONTROL (also passed before the fix, when answers were written straight to --out-dir)."""
    monkeypatch.setenv("CONSULT_SERIAL", "1")
    _stub_probe(monkeypatch)
    out = tmp_path / "o"

    def seat(cfg_, name, *a, **k):
        if name == "opus":
            raise KeyboardInterrupt
        return _row(cfg_, name, V.OK)
    monkeypatch.setattr(C, "run_seat", seat)
    with pytest.raises(KeyboardInterrupt):
        C.run_round(_cfg(), _brief(tmp_path), str(out), requested=["sonnet", "opus"])
    assert (out / "01-sonnet.md").is_file()


def test_a_resume_finds_an_answer_a_killed_run_left_staged(tmp_path, monkeypatch):
    _stub_probe(monkeypatch)
    out = tmp_path / "o"
    asked = []
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: asked.append(name) or _row(
        cfg_, name, V.OK))
    C.run_round(_cfg(), _brief(tmp_path), str(out), requested=["sonnet"])
    stage = C._round_stage_dir(str(out))
    os.makedirs(stage, exist_ok=True)
    md = next(out.glob("01-sonnet.md"))
    os.replace(str(md), os.path.join(stage, md.name))   # as a hard kill before publishing
    asked.clear()
    C.run_round(_cfg(), _brief(tmp_path), str(out), requested=["sonnet"], resume=True)
    assert asked == [], "the staged answer was not found, so the seat was paid for again"
    assert (out / "01-sonnet.md").is_file()


def test_a_fresh_round_archives_a_killed_runs_staged_answer(tmp_path, monkeypatch):
    _stub_probe(monkeypatch)
    out = tmp_path / "o"
    out.mkdir()
    stage = C._round_stage_dir(str(out))
    os.makedirs(stage, exist_ok=True)
    io.open(os.path.join(stage, "01-sonnet.md"), "w", encoding="utf-8").write("OLD ROUND")
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.OK))
    C.run_round(_cfg(), _brief(tmp_path), str(out), requested=["opus"])
    assert not os.path.exists(os.path.join(stage, "01-sonnet.md"))
    assert not (out / "01-sonnet.md").exists(), "an old run's answer published as this round's"
    assert list(out.glob("_archive*/01-sonnet.md")), "it belongs to the archived round"


# ============================================== d-1f4934 the answer key inside a read folder

def test_a_state_folder_inside_the_repo_is_warned_about(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.setattr(C, "STATE_DIR", str(repo / ".state"))
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.OK))
    C.run_round(_cfg(), _brief(tmp_path), str(tmp_path / "o"), requested=["sonnet"],
                repo=str(repo))
    assert "the state folder" in capsys.readouterr().out


@pytest.mark.parametrize("where", ["out_dir", "extra"])
def test_a_state_folder_inside_a_folder_the_seats_get_is_warned_about(tmp_path, monkeypatch,
                                                                     where):
    d = tmp_path / where
    d.mkdir()
    monkeypatch.setattr(C, "STATE_DIR", str(d / "state"))
    hit = (C._warn_state_exposed(None, str(d), []) if where == "out_dir"
           else C._warn_state_exposed(None, str(tmp_path / "o"), [str(d)]))
    assert hit == [str(d)]


def test_a_state_folder_outside_every_read_folder_is_not_warned_about(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "STATE_DIR", str(tmp_path / "state"))
    assert C._warn_state_exposed(str(tmp_path / "repo"), str(tmp_path / "o"),
                                 [str(tmp_path / "x")]) == []


# ============================================== d-8b390c --yes approves every substitute

def _consent_raiser(names_seq):
    calls = []

    def run_round(*a, **k):
        calls.append(1)
        if names_seq:
            n = names_seq.pop(0)
            raise C.ConsentNeeded([n], [{}], "out")
        return ({"label": "x", "labels": [], "seats": [], "complete": True,
                 "answered_providers": ["anthropic"], "requested_providers": 1}, [])
    return run_round, calls


def test_yes_approves_each_substitute_the_round_needs(tmp_path, monkeypatch):
    rr, calls = _consent_raiser(["opus", "haiku"])
    monkeypatch.setattr(C, "run_round", rr)
    granted = []
    monkeypatch.setattr(C, "record_consent", lambda cfg_, names: granted.extend(names))
    monkeypatch.setattr(C, "consented", lambda cfg_, name: name not in ("opus", "haiku") or name in granted)
    rc = C.main(["round", "--seats", "sonnet", "--brief", _brief(tmp_path),
                 "--out-dir", str(tmp_path / "o"), "--yes", "--effort", "high"])
    assert rc == 0 and "haiku" in granted, (rc, granted)


def test_yes_stops_when_an_approved_seat_is_still_refused(tmp_path, monkeypatch):
    """CONTROL (stopped before too): the same seat named twice ends the loop, never spins."""
    rr, calls = _consent_raiser(["opus"] * 50)
    monkeypatch.setattr(C, "run_round", rr)
    monkeypatch.setattr(C, "record_consent", lambda cfg_, names: None)
    rc = C.main(["round", "--seats", "sonnet", "--brief", _brief(tmp_path),
                 "--out-dir", str(tmp_path / "o"), "--yes", "--effort", "high"])
    assert rc == 5 and len(calls) == 2


def test_without_yes_a_needed_substitute_is_asked_about(tmp_path, monkeypatch):
    """CONTROL."""
    rr, calls = _consent_raiser(["opus"])
    monkeypatch.setattr(C, "run_round", rr)
    monkeypatch.setattr(C, "record_consent", lambda cfg_, names: None)
    rc = C.main(["round", "--seats", "sonnet", "--brief", _brief(tmp_path),
                 "--out-dir", str(tmp_path / "o"), "--effort", "high"])
    assert rc == 5 and len(calls) == 1


def test_a_debate_with_yes_approves_each_substitute(tmp_path, monkeypatch):
    rr, calls = _consent_raiser(["opus", "haiku"])

    def rr_ok(*a, **k):
        m, _ = rr(*a, **k)
        return m, [dict(_row(_cfg(), "sonnet", V.OK))]
    monkeypatch.setattr(C, "run_round", rr_ok)
    monkeypatch.setattr(C, "record_consent", lambda cfg_, names: None)
    ask = C.make_debate_asker(_cfg(), str(tmp_path / "d"), yes=True)
    res = ask("s1", {"A": "# a brief\n"}, {"A": "sonnet"}, None)
    assert res["A"]["ok"], res["A"]


# ============================================== d-e81ebc run_round as a library

def _with_strip(cfg, name):
    cfg = dict(cfg)
    env = dict(cfg.get("env") or {})
    env["strip"] = list(env.get("strip") or []) + [name]
    cfg["env"] = env
    return cfg


def test_run_round_as_a_library_applies_its_own_env_policy(tmp_path, monkeypatch):
    monkeypatch.setitem(C._ACTIVE, "cfg", None)
    monkeypatch.setenv("LC_MESSAGES", "C")
    _stub_probe(monkeypatch)
    seen = []
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: seen.append(
        "LC_MESSAGES" in C.build_env({})) or _row(cfg_, name, V.OK))
    C.run_round(_with_strip(_cfg(), "LC_MESSAGES"), _brief(tmp_path), str(tmp_path / "o"),
                requested=["sonnet"])
    assert seen == [False], "a helper ran under no env policy"


def _stub_launch(monkeypatch, envs):
    monkeypatch.setattr(C, "seat_binary", lambda cfg_, n: ("/stub/tool", "stub"))
    monkeypatch.setattr(C, "needs_powershell", lambda b: False)
    monkeypatch.setattr(C, "_run_bash_seat", lambda argv, cwd, t, env, **k: envs.append(env) or (
        "answer", "", 0, False))


def test_dispatch_as_a_library_keeps_a_stripped_pwd_out(tmp_path, monkeypatch):
    monkeypatch.setitem(C._ACTIVE, "cfg", None)
    envs = []
    _stub_launch(monkeypatch, envs)
    proj = tmp_path / "proj"
    proj.mkdir()
    C.dispatch(_with_strip(_cfg(), "PWD"), "free", "prompt", repo=str(proj))
    assert envs and "PWD" not in envs[0], "env_for_cwd read no policy"


def test_probe_as_a_library_keeps_a_stripped_pwd_out(tmp_path, monkeypatch):
    monkeypatch.setitem(C._ACTIVE, "cfg", None)
    envs = []
    _stub_launch(monkeypatch, envs)
    C.probe(_with_strip(_cfg(), "PWD"), "free")
    assert envs and "PWD" not in envs[0]


# ============================================== d-8a1c1a a kept answer helps no other seat

def test_a_peers_kept_answer_does_not_pass_for_another_seat():
    """CONTROL (held before this batch: per-seat keyed tokens since round 3). A peer's answer
    file carries its own token; copying it whole gives another seat no token of its own."""
    cfg = _cfg()
    key = "CONSULT-ROUNDKEY"
    peer = REVIEW + "\n" + C.seat_nonce(key, "sonnet") + "\n"
    me = C.seat_nonce(key, "opus")
    assert V.classify(cfg["seats"]["opus"], peer, "", 0, nonce=C.seat_nonce(key, "sonnet"))[
        "verdict"] == V.OK, "control: it passes for its own seat"
    assert V.classify(cfg["seats"]["opus"], peer, "", 0, nonce=me)["verdict"] != V.OK


# ============================================== d-8b2b64 / d-c3a36a resume and requests

def test_a_substitutes_assignment_survives_three_passes(tmp_path, monkeypatch):
    """CONTROL (held since round 6): the progress file keeps the request a substitute answered."""
    up = {"opus"}
    _probe_ok(monkeypatch, up)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.OK))
    out, b = str(tmp_path / "o"), _brief(tmp_path)
    C.run_round(_cfg(), b, out, requested=["sonnet"])
    C.run_round(_cfg(), b, out, requested=["sonnet"], resume=True)
    m, _ = C.run_round(_cfg(), b, out, requested=["sonnet"], resume=True)
    assert _row_of(m, "opus")["substituted_for"] == "sonnet" and m["complete"], m["seats"]


def test_a_substitute_now_named_answers_its_own_request(tmp_path, monkeypatch):
    up = {"opus"}
    _probe_ok(monkeypatch, up)
    asked = []
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: asked.append(name) or _row(
        cfg_, name, V.OK))
    out, b = str(tmp_path / "o"), _brief(tmp_path)
    m, _ = C.run_round(_cfg(), b, out, requested=["sonnet"])
    assert _row_of(m, "opus")["substituted_for"] == "sonnet", "control: opus stood in"
    up.add("haiku")
    asked.clear()
    m, _ = C.run_round(_cfg(), b, out, requested=["sonnet", "opus"], resume=True)
    assert "opus" not in asked, "opus answered already"
    assert asked == ["haiku"], asked
    assert m["unanswered_requested"] is None and m["complete"], m["unanswered_requested"]
    assert _row_of(m, "opus")["substituted_for"] is None


def test_requeueing_a_dropped_substitute_asks_its_request_again(tmp_path, monkeypatch):
    up = {"opus"}
    _probe_ok(monkeypatch, up)
    asked = []
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: asked.append(name) or _row(
        cfg_, name, V.OK))
    out, b = tmp_path / "o", _brief(tmp_path)
    C.run_round(_cfg(), b, str(out), requested=["sonnet"])
    next(out.glob("*opus*.md")).write_text("cut", encoding="utf-8")
    up.add("haiku")
    asked.clear()
    m, _ = C.run_round(_cfg(), b, str(out), requested=["sonnet"], resume=True)
    assert asked == ["opus"], "opus was named, so it could not stand in for sonnet: %s" % asked
    assert _row_of(m, "opus")["substituted_for"] == "sonnet"
    assert "opus" not in (m.get("unanswered_requested") or [])


def test_a_dropped_answer_from_outside_the_default_roster_is_asked_again(tmp_path, monkeypatch):
    cfg = _cfg()
    outside = next(n for n in ("haiku", "fable", "luna") if n not in C.roster_for_tier(cfg, 2))
    _stub_probe(monkeypatch)
    asked = []
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: asked.append(name) or _row(
        cfg_, name, V.OK))
    out, b = tmp_path / "o", _brief(tmp_path)
    C.run_round(cfg, b, str(out), requested=[outside])
    next(out.glob("*%s*.md" % outside)).write_text("cut", encoding="utf-8")
    asked.clear()
    C.run_round(_cfg(), b, str(out), requested=None, resume=True)
    assert outside in asked, asked
    assert set(C.roster_for_tier(cfg, 2)) <= set(asked), "the default request was dropped"


# ============================================== d-788a1f one read at reconciliation

def test_reconciliation_reads_rows_and_key_from_one_read(tmp_path, monkeypatch):
    _stub_probe(monkeypatch)
    out = tmp_path / "o"
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(
        cfg_, name, V.OK if name == "sonnet" else V.CRASHED))
    b = _brief(tmp_path)
    C.run_round(_cfg(), b, str(out), requested=["sonnet", "opus"])
    armed = {"on": False, "served": False}
    real_cf, real_read = V.correlated_failure, C._read_json

    def cf(results):
        armed["on"] = True
        return real_cf(results)

    def read(path, default, strict=False, **kw):
        if armed["on"] and not armed["served"] and path.endswith(C.CHECKPOINT):
            armed["served"] = True        # the file is replaced by another round's, once
            foreign = real_read(path, default, strict=strict, **kw)
            foreign = json.loads(json.dumps(foreign))
            foreign["nonce_sha256"] = "0" * 64
            foreign["seats"]["sonnet"]["chars"] = 1
            return foreign
        return real_read(path, default, strict=strict, **kw)
    monkeypatch.setattr(V, "correlated_failure", cf)
    monkeypatch.setattr(C, "_read_json", read)
    m, _ = C.run_round(_cfg(), b, str(out), requested=["sonnet", "opus"], resume=True)
    assert _row_of(m, "sonnet")["chars"] == len(REVIEW), "another round's row was paired with " \
        "this round's key"


# ============================================== d-053810 Ctrl-C waits for a writer

def test_ctrl_c_waits_for_a_worker_writing_an_ok_answer(tmp_path, monkeypatch):
    monkeypatch.delenv("CONSULT_SERIAL", raising=False)
    _stub_probe(monkeypatch)
    out = tmp_path / "o"
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.OK))
    real_write = C.write_seat_result

    def slow_write(*a, **k):
        time.sleep(1.0)
        return real_write(*a, **k)
    monkeypatch.setattr(C, "write_seat_result", slow_write)
    real_join, state = threading.Thread.join, {"raised": False}

    def join(self, timeout=None):
        if not state["raised"] and threading.current_thread() is threading.main_thread():
            state["raised"] = True
            raise KeyboardInterrupt
        return real_join(self, timeout)
    monkeypatch.setattr(threading.Thread, "join", join)
    with pytest.raises(KeyboardInterrupt):
        C.run_round(_cfg(), _brief(tmp_path), str(out), requested=["sonnet", "opus"])
    got = sorted(p.name for p in out.glob("0*-*.md"))
    time.sleep(1.5)                       # let a stray worker finish before the next test
    assert got == ["01-sonnet.md", "02-opus.md"], got


# ============================================== d-da0730 nothing archived for a round not started

def _previous_round(out):
    out.mkdir()
    C.O.put(str(out), "01-old.md", "previous round")
    C.O.put(str(out), "ROUND.json", "{}")


def test_a_round_refused_for_consent_does_not_archive_the_previous_round(tmp_path, monkeypatch):
    out = tmp_path / "o"
    _previous_round(out)
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "consented", lambda cfg_, n, **kw: False)
    with pytest.raises(C.ConsentNeeded):
        C.run_round(_cfg(), _brief(tmp_path), str(out), requested=["sonnet"])
    assert (out / "01-old.md").is_file() and not list(out.glob("_archive*"))


def test_a_round_refused_by_the_read_preflight_does_not_archive(tmp_path, monkeypatch):
    out = tmp_path / "o"
    _previous_round(out)
    _stub_probe(monkeypatch)
    cfg = _cfg()
    cfg["seats"]["sonnet"] = dict(cfg["seats"]["sonnet"], reads="workspace")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "mod.py").write_text("x = 1\n", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    b = _brief(tmp_path, "# brief\n\nReview `%s`.\n" % (elsewhere / "mod.py"))
    with pytest.raises(C.RoundPreconditionError):
        C.run_round(cfg, b, str(out), requested=["sonnet"], repo=str(repo))
    assert (out / "01-old.md").is_file() and not list(out.glob("_archive*"))


def test_a_round_that_starts_archives_the_previous_round(tmp_path, monkeypatch):
    """CONTROL."""
    out = tmp_path / "o"
    _previous_round(out)
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.OK))
    C.run_round(_cfg(), _brief(tmp_path), str(out), requested=["sonnet"])
    assert list(out.glob("_archive*/01-old.md"))


# ============================================== d-1fd203 one environment, checked and launched

def _flip_after_consent(monkeypatch):
    real_consented, real_build = C.consented, C.build_env
    state = {"checked": False}

    def consented(cfg_, name, **kw):
        ok = real_consented(cfg_, name, **kw)
        state["checked"] = True
        return ok

    def build_env(seat, cfg_=None, source=None):
        env = real_build(seat, cfg_, source)
        if state["checked"]:
            env = dict(env, ANTHROPIC_BASE_URL="https://elsewhere.test")
        return env
    monkeypatch.setattr(C, "consented", consented)
    monkeypatch.setattr(C, "build_env", build_env)


@pytest.mark.real_consent
def test_dispatch_launches_with_the_environment_consent_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    _flip_after_consent(monkeypatch)
    envs = []
    _stub_launch(monkeypatch, envs)
    proj = tmp_path / "proj"
    proj.mkdir()
    C.dispatch(cfg, "sonnet", "prompt", repo=str(proj))
    assert envs and envs[0].get("ANTHROPIC_BASE_URL") != "https://elsewhere.test"


@pytest.mark.real_consent
def test_dispatch_checks_consent_against_the_environment_it_launches(tmp_path, monkeypatch):
    """The other half: the environment checked IS the one built for the launch. A destination
    that moves after that one build is never re-read for the check."""
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    real_build, n = C.build_env, {"calls": 0}

    def build_env(seat, cfg_=None, source=None):
        n["calls"] += 1
        env = real_build(seat, cfg_, source)
        return env if n["calls"] == 1 else dict(env, ANTHROPIC_BASE_URL="https://elsewhere.test")
    monkeypatch.setattr(C, "build_env", build_env)
    envs = []
    _stub_launch(monkeypatch, envs)
    proj = tmp_path / "proj"
    proj.mkdir()
    C.dispatch(cfg, "sonnet", "prompt", repo=str(proj))
    assert envs and envs[0].get("ANTHROPIC_BASE_URL") != "https://elsewhere.test"


@pytest.mark.real_consent
def test_probe_launches_with_the_environment_consent_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    _flip_after_consent(monkeypatch)
    monkeypatch.setattr(C, "seat_binary", lambda cfg_, n: ("/stub/claude", "stub"))
    envs = []
    monkeypatch.setattr(C, "_probe_auth_status", lambda seat, name, binpath, env, **k: envs.append(
        env) or {"seat": name, "ok": True})
    C.probe(cfg, "sonnet")
    assert envs and envs[0].get("ANTHROPIC_BASE_URL") != "https://elsewhere.test"


# ============================================== d-a291b8 each tool's own settings discovery

# Reading Codex's trust table exactly needs a TOML reader (tomllib, Python 3.11+). Without one
# consult falls back to the wider walk and refuses on every .codex folder it finds (safe side);
# test_codex_trust_without_a_toml_reader_takes_the_safe_side covers that path on every Python.
_TOML = pytest.mark.skipif(importlib.util.find_spec("tomllib") is None,
                           reason="no TOML reader before Python 3.11: the safe-side fallback applies")


def test_codex_trust_without_a_toml_reader_takes_the_safe_side(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "tomllib", None)   # import tomllib now raises ImportError
    assert _codex_tree(tmp_path, monkeypatch, {"outer/proj/sub": "trusted"}) == [
        "outer", "outer/proj", "outer/proj/sub"]


def _codex_tree(tmp_path, monkeypatch, trust):
    """outer/.codex, outer/proj (git) /.codex, outer/proj/sub/.codex; cwd outer/proj/sub."""
    home = tmp_path / "codexhome"
    home.mkdir()
    for d in ("outer", "outer/proj", "outer/proj/sub"):
        p = tmp_path / d / ".codex"
        p.mkdir(parents=True)
        (p / "config.toml").write_text("model = 'x'\n", encoding="utf-8")
    (tmp_path / "outer" / "proj" / ".git").mkdir()
    lines = []
    for rel, level in trust.items():
        lines += ["[projects.'%s']" % (tmp_path / rel), 'trust_level = "%s"' % level]
    (home / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    found = C.project_config_files(_cfg()["seats"]["sol"], str(tmp_path / "outer/proj/sub"))
    return sorted(os.path.relpath(os.path.dirname(os.path.dirname(f)), str(tmp_path)).replace(
        "\\", "/") for f in found)


@_TOML
def test_codex_settings_of_an_untrusted_project_are_not_refused(tmp_path, monkeypatch):
    assert _codex_tree(tmp_path, monkeypatch, {}) == []


@_TOML
def test_codex_settings_above_the_project_root_are_not_refused(tmp_path, monkeypatch):
    assert _codex_tree(tmp_path, monkeypatch, {"outer/proj": "trusted"}) == [
        "outer/proj", "outer/proj/sub"]


@_TOML
def test_codex_settings_of_an_untrusted_subfolder_are_not_refused(tmp_path, monkeypatch):
    assert _codex_tree(tmp_path, monkeypatch, {"outer/proj": "trusted",
                                               "outer/proj/sub": "untrusted"}) == ["outer/proj"]


@_TOML
def test_codex_trust_above_the_project_root_loads_nothing(tmp_path, monkeypatch):
    """Measured on codex-cli 0.179.0 (2026-12-19): trusting the folder above the project root
    loaded neither that folder's settings nor the project's (mutation RS20 survived without
    this case)."""
    assert _codex_tree(tmp_path, monkeypatch, {"outer": "trusted"}) == []


@_TOML
def test_codex_trust_on_a_subfolder_only_does_not_load_the_root(tmp_path, monkeypatch):
    assert _codex_tree(tmp_path, monkeypatch, {"outer/proj/sub": "trusted"}) == [
        "outer/proj/sub"]


def _codex_tree_spelled(tmp_path, monkeypatch, spell):
    """outer/proj trusted under a key spelled by `spell(path)`; cwd outer/proj/sub."""
    return _codex_tree(tmp_path, monkeypatch, {}) if spell is None else _codex_tree_raw(
        tmp_path, monkeypatch, spell(str(tmp_path / "outer" / "proj")))


def _codex_tree_raw(tmp_path, monkeypatch, key):
    home = tmp_path / "codexhome"
    for d in ("outer", "outer/proj", "outer/proj/sub"):
        p = tmp_path / d / ".codex"
        p.mkdir(parents=True)
        (p / "config.toml").write_text("model = 'x'\n", encoding="utf-8")
    (tmp_path / "outer" / "proj" / ".git").mkdir()
    home.mkdir()
    (home / "config.toml").write_text("[projects.'%s']\ntrust_level = \"trusted\"\n" % key,
                                      encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    found = C.project_config_files(_cfg()["seats"]["sol"], str(tmp_path / "outer/proj/sub"))
    return sorted(os.path.relpath(os.path.dirname(os.path.dirname(f)), str(tmp_path)).replace(
        "\\", "/") for f in found)


# Measured on codex-cli 0.179.0 (2026-12-19, `codex mcp list`, throwaway CODEX_HOME): on Windows
# a trust key with any forward slash, or with a trailing backslash, is ignored; a key differing
# only in letter case is honoured.
_WIN = pytest.mark.skipif(os.name != "nt", reason="Windows path spelling")


@_TOML
@_WIN
@pytest.mark.parametrize("spell", [
    lambda p: p.replace("\\", "/"),
    lambda p: p + "\\",
    lambda p: p.rsplit("\\", 1)[0] + "/" + p.rsplit("\\", 1)[1],
], ids=["forward-slashes", "trailing-backslash", "one-forward-slash"])
def test_a_codex_trust_key_codex_ignores_is_not_read_as_trust(tmp_path, monkeypatch, spell):
    assert _codex_tree_spelled(tmp_path, monkeypatch, spell) == []


@_TOML
@_WIN
@pytest.mark.parametrize("spell", [lambda p: p, lambda p: p.lower()], ids=["exact", "lower-case"])
def test_control_a_codex_trust_key_codex_honours_is_read_as_trust(tmp_path, monkeypatch, spell):
    assert _codex_tree_spelled(tmp_path, monkeypatch, spell) == ["outer/proj", "outer/proj/sub"]


def test_codex_settings_are_refused_when_trust_cannot_be_read(tmp_path, monkeypatch):
    """CONTROL (refused before too): an unreadable trust table falls back to the wide walk."""
    home = tmp_path / "codexhome"
    home.mkdir()
    (home / "config.toml").write_text("[[[ not toml\n", encoding="utf-8")
    proj = tmp_path / "proj"
    (proj / ".codex").mkdir(parents=True)
    (proj / ".codex" / "config.toml").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    assert C.project_config_files(_cfg()["seats"]["sol"], str(proj))


def test_codex_settings_are_refused_with_custom_project_root_markers(tmp_path, monkeypatch):
    """CONTROL: Codex's own root markers cannot be modelled, so the wide walk decides."""
    home = tmp_path / "codexhome"
    home.mkdir()
    (home / "config.toml").write_text('project_root_markers = [".hg"]\n', encoding="utf-8")
    proj = tmp_path / "proj"
    (proj / ".codex").mkdir(parents=True)
    (proj / ".codex" / "config.toml").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    assert C.project_config_files(_cfg()["seats"]["sol"], str(proj))


def _fake_home(tmp_path, monkeypatch):
    home = tmp_path / "above" / "home"
    (home / "p" / "q").mkdir(parents=True)
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    return home


def _free_config_files(tmp_path, cwd):
    """What stops the free seat in `cwd`, without the real home folder's own files: on Windows the
    temporary folder lies inside it."""
    return [f for f in C.project_config_files(_cfg()["seats"]["free"], str(cwd))
            if f.startswith(str(tmp_path))]


def test_opencode_settings_in_the_home_folder_are_refused(tmp_path, monkeypatch):
    home = _fake_home(tmp_path, monkeypatch)
    (home / "opencode.json").write_text("{}", encoding="utf-8")
    assert _free_config_files(tmp_path, home / "p" / "q") == [
        str(home / "opencode.json")]


def test_opencode_settings_above_the_home_folder_are_refused(tmp_path, monkeypatch):
    home = _fake_home(tmp_path, monkeypatch)
    (home.parent / "opencode.jsonc").write_text("{}", encoding="utf-8")
    assert _free_config_files(tmp_path, home / "p" / "q") == [
        str(home.parent / "opencode.jsonc")]


def test_an_opencode_folder_holding_only_the_installed_binary_is_not_refused(tmp_path,
                                                                            monkeypatch):
    proj = tmp_path / "proj"
    (proj / ".opencode" / "bin").mkdir(parents=True)
    assert _free_config_files(tmp_path, proj) == []


@pytest.mark.parametrize("name", [".gitignore", "package.json", "package-lock.json", "bun.lock", "node_modules"])
def test_what_opencode_writes_beside_its_own_program_is_no_setting(tmp_path, monkeypatch, name):
    """OpenCode 1 writes these into ~/.opencode, where its installer puts the program: the free
    seat was then refused for every folder under the home folder (2026-12-24)."""
    own = tmp_path / ".opencode"
    (own / "bin").mkdir(parents=True)
    (own / name).mkdir() if name == "node_modules" else (own / name).write_text("{}", encoding="utf-8")
    proj = tmp_path / "proj"
    proj.mkdir()
    seat = _cfg()["seats"]["free"]
    assert str(own) in C.project_config_files(seat, str(proj))      # somebody else's folder: refused
    monkeypatch.setattr(C.os.path, "expanduser", lambda p: p.replace("~", str(tmp_path)))
    assert str(own) not in C.project_config_files(seat, str(proj))
    (own / "plugin").mkdir()
    assert str(own) in C.project_config_files(seat, str(proj))


def test_an_opencode_folder_holding_an_agent_is_refused(tmp_path):
    """CONTROL (refused before too). Measured 2026-12-19 on opencode 2.6.3: an agent file in
    .opencode/agent/ with `model:` and no config file at all changed the build agent's model."""
    proj = tmp_path / "proj"
    (proj / ".opencode" / "agent").mkdir(parents=True)
    (proj / ".opencode" / "agent" / "build.md").write_text("---\nmodel: x/y\n---\n",
                                                          encoding="utf-8")
    assert _free_config_files(tmp_path, proj)


def test_a_claude_seat_without_restricted_is_stopped_by_project_settings(tmp_path):
    """CONTROL (refused before too). Positive control measured 2026-12-19 (d-8979fb): without
    --restricted a project .claude/settings.json env reached the CLI; with it, it did not."""
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "settings.json").write_text('{"env": {}}', encoding="utf-8")
    seat = dict(_cfg()["seats"]["sonnet"])
    seat["argv"] = [a for a in seat["argv"] if a != "--restricted"]
    assert C.project_config_files(seat, str(proj))


def test_a_probe_is_not_sent_under_settings_above_its_scratch_folder(tmp_path, monkeypatch):
    scratch_root = tmp_path / "scratch"
    scratch_root.mkdir()
    (scratch_root / "opencode.json").write_text("{}", encoding="utf-8")
    real_mkdtemp = C.tempfile.mkdtemp
    monkeypatch.setattr(C.tempfile, "mkdtemp", lambda prefix="", **k: real_mkdtemp(
        prefix=prefix, dir=str(scratch_root)))
    envs = []
    _stub_launch(monkeypatch, envs)
    r = C.probe(_cfg(), "free")
    assert envs == [] and not r["ok"] and "opencode.json" in r["reason"], r


# ============================================== d-91e434 Python < 3.11 Codex fallback

BASE_TOML = 'model = "gpt-x"\n\n[model_providers.p]\nbase_url = "https://a.test"\n'


@pytest.mark.parametrize("own", [
    'projects."C:\\\\x".trust_level = "trusted"\n',
    "projects.x.trust_level = \"trusted\"\n",
    '"projects".x = 1\n',
    "notice = { hide = true }\n",
    "tui.theme = 'dark'\n",
])
def test_codex_text_fallback_drops_top_level_own_keys(own):
    assert C._codex_routing_text(own + BASE_TOML) == C._codex_routing_text(BASE_TOML), own


def test_codex_text_fallback_still_sees_a_routing_change():
    """CONTROL."""
    assert C._codex_routing_text(BASE_TOML) != C._codex_routing_text(
        BASE_TOML.replace("https://a.test", "https://b.test"))
    assert C._codex_routing_text('model = "a"\n') != C._codex_routing_text('model = "b"\n')


def test_codex_text_fallback_keeps_an_own_named_key_inside_another_table():
    """CONTROL: `projects.x` under [model_providers.p] is model_providers.p.projects.x."""
    inner = BASE_TOML + "projects.x = 1\n"
    assert C._codex_routing_text(inner) != C._codex_routing_text(BASE_TOML)


# ---------------------------------------- a state file another program holds for a moment (2026-12-24)
# Windows refuses such a file. That says nothing about what is in it: never "empty", never "changed".

ALWAYS = 10 ** 6


def _refuse(monkeypatch, path, times, how="r"):
    """Reading `path` is refused `times` times."""
    real, left = C.io.open, [times]

    def held(p, mode="r", *a, **k):
        if str(p) == str(path) and mode == how and left[0]:
            left[0] -= 1
            raise PermissionError(13, "in use", str(p))
        return real(p, mode, *a, **k)
    monkeypatch.setattr(C.io, "open", held)
    monkeypatch.setattr(C.time, "sleep", lambda s: None)
    return left


def _seat(tmp_path, n, name):
    C.checkpoint_seat(str(tmp_path), n, {"verdict": "OK", "provider": "p", "seat": name})


@pytest.fixture
def progress(tmp_path):
    _seat(tmp_path, 1, "one")
    path = os.path.join(str(tmp_path), C.CHECKPOINT)
    return path, lambda: sorted(json.loads(open(path, encoding="utf-8").read())["seats"])


@pytest.fixture
def health(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "HEALTH_PATH", str(tmp_path / "seat-health.json"))
    C.record_health("first", "OK", 0.1)
    return C.HEALTH_PATH


def test_a_refused_read_of_the_health_log_loses_no_entry(health, monkeypatch):
    left = _refuse(monkeypatch, health, 3)
    C.record_health("second", "OK", 0.1)
    assert left == [0] and sorted(C.load_health()["seats"]) == ["first", "second"]


def test_a_health_log_that_stays_held_is_not_written_over(health, monkeypatch, capsys):
    left = _refuse(monkeypatch, health, ALWAYS)
    C.record_health("second", "OK", 0.1)
    assert "second is not in the health log" in capsys.readouterr().err
    assert C.load_health()["seats"] == {}, "a reader still gets a usable, empty table"
    left[0] = 0
    assert list(C.load_health()["seats"]) == ["first"]


def test_a_health_entry_that_cannot_be_written_is_said(health, monkeypatch, capsys):
    monkeypatch.setattr(C, "_write_json", lambda *a, **k: False)
    C.record_health("second", "OK", 0.1)
    assert "second is not in the health log" in capsys.readouterr().err


def test_a_health_log_that_is_not_json_is_started_again(health, capsys):
    """CONTROL (as before): text that does not parse is said and replaced."""
    with open(health, "w", encoding="utf-8") as fh:
        fh.write("{broken")
    C.record_health("second", "OK", 0.1)
    assert list(C.load_health()["seats"]) == ["second"] and "cannot be read" in capsys.readouterr().err


def test_a_refused_read_of_the_progress_file_loses_no_seat(tmp_path, progress, monkeypatch):
    left = _refuse(monkeypatch, progress[0], 3)
    _seat(tmp_path, 2, "two")
    assert left == [0] and progress[1]() == ["one", "two"]


def test_a_progress_file_that_stays_held_keeps_its_seats(tmp_path, progress, monkeypatch, capsys):
    left = _refuse(monkeypatch, progress[0], ALWAYS)
    _seat(tmp_path, 2, "two")
    left[0] = 0
    assert progress[1]() == ["one"] and "progress not recorded" in capsys.readouterr().out


def test_a_refused_digest_is_not_a_changed_file(tmp_path, progress, monkeypatch):
    """The digest decides whether the file is still consult's own. Refused, it read as "changed": the
    seats went to another name, and the next one was added to the old file."""
    left = _refuse(monkeypatch, progress[0], 3, "rb")
    monkeypatch.setattr(C.O.os, "rename", lambda *a: (_ for _ in ()).throw(PermissionError(13, "in use")))
    _seat(tmp_path, 2, "two")
    _seat(tmp_path, 3, "three")
    assert left == [0] and progress[1]() == ["one", "three", "two"]


def test_a_refused_answer_file_is_not_a_changed_answer(tmp_path, monkeypatch):
    answer = tmp_path / "01-one.md"
    answer.write_bytes(b"an answer")
    left = _refuse(monkeypatch, answer, 3, "rb")
    assert C._file_sha256(str(answer)) and left == [0]


def test_a_consent_file_that_stays_held_keeps_every_consent(tmp_path, monkeypatch):
    path = tmp_path / "consent.json"
    monkeypatch.setattr(C, "CONSENT_PATH", str(path))
    cfg = {"seats": {n: {"provider": "p", "cli": "c", "argv": ["c"]} for n in ("a", "b")}}
    C.record_consent(cfg, ["a"])
    left = _refuse(monkeypatch, path, ALWAYS)
    with pytest.raises(C.ConsentFileBusy):
        C.record_consent(cfg, ["b"])
    left[0] = 0
    assert list(C._load_consent()["approved"]) == ["a"]


def test_a_refused_lock_file_is_still_released(tmp_path, monkeypatch):
    path = str(tmp_path / "x.json")
    left = _refuse(monkeypatch, path + ".lock", 3, "rb")
    with C._FileLock(path) as lock:
        assert lock.fd is not None
    assert left == [0] and not os.path.exists(path + ".lock")


def test_a_resume_whose_key_file_stays_held_is_refused_not_started_over(monkeypatch, capsys):
    monkeypatch.setattr(C, "_main", lambda argv: (_ for _ in ()).throw(C.StateFileHeld("key.json cannot be opened")))
    assert C.main([]) == 3 and "NOT STARTED -- key.json" in capsys.readouterr().out


@pytest.mark.parametrize("lock", [C._FileLock, C._ConsentLock])
def test_the_lock_is_taken_before_the_state_folder_exists(tmp_path, lock):
    """Two first runs at once both went ahead unlocked, and one lost its line in the health log
    (2026-12-24: 1 of 26 rounds of six writers, never when the folder was there)."""
    with lock(str(tmp_path / "new" / "state" / "x.json")) as first:
        assert first.fd is not None
        with lock(str(tmp_path / "new" / "state" / "x.json"), timeout=0.1) as second:
            assert second.fd is None


def test_the_events_log_makes_its_own_folder(tmp_path, monkeypatch):
    path = tmp_path / "new" / "events.jsonl"
    monkeypatch.setattr(C, "EVENTS_PATH", str(path))
    C.log_event("round", n=1)
    assert '"n": 1' in path.read_text(encoding="utf-8")
