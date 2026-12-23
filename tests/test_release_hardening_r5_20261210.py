"""Fixes from the fifth release review (2026-12-10, Sonnet and Sol seats), one test per member
of each class they found. The mutations Q1..Q20 in dev/_mutate_apply.py break each guard again;
every test here was also run against the code before these fixes and failed there, except the
POSIX-only process-group test (run in the Linux install matrix)."""
import json
import os
import subprocess
import sys
import threading
import time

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


def _git_repo(tmp_path, lines):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("".join(ln + "\n" for ln in lines), encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "mod.py"], check=True)
    return repo


def _code_lines(n, tag="value"):
    return ["%s_%02d = compute_something_long(argument_%02d, other, and_more)" % (tag, i, i)
            for i in range(n)]


def _stub_probe(monkeypatch):
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})


def _row(cfg_, name, verdict, text=REVIEW):
    return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
            "verdict": verdict, "reason": "stub", "text": text, "chars": len(text),
            "seconds": 0.0, "rc": 0 if verdict == V.OK else 1, "raw_stdout": text, "stderr": ""}


def _in_round(rid):
    threading.current_thread().consult_round = rid


# ---------------------------------------------------- one round's stop is that round's alone

def test_a_stopped_round_does_not_block_other_rounds_or_probes():
    code = [sys.executable, "-c", "print('ran')"]
    _in_round("round-a")
    try:
        C.kill_live_seats()
        out, _e, rc, _t = C._run_proc(code, ".", 60, dict(os.environ))
        assert rc != 0, "the control: the stopped round starts nothing"
    finally:
        _in_round(None)
    out, _e, rc, _t = C._run_proc(code, ".", 60, dict(os.environ))
    assert rc == 0 and "ran" in out, "a probe outside the round was blocked"
    got = {}

    def other():
        _in_round("round-b")
        got["r"] = C._run_proc(code, ".", 60, dict(os.environ))
    t = threading.Thread(target=other)
    t.start()
    t.join(60)
    assert got["r"][2] == 0 and "ran" in got["r"][0], got


def test_stopping_one_round_leaves_another_rounds_seats_running():
    started = threading.Event()
    got = {}

    def other():
        _in_round("round-b")
        started.set()
        got["r"] = C._run_proc([sys.executable, "-c", "import time; time.sleep(3); print('done')"],
                               ".", 60, dict(os.environ))
    t = threading.Thread(target=other)
    t.start()
    started.wait(10)
    t0 = time.time()
    while not C._LIVE_PROCS and time.time() - t0 < 10:
        time.sleep(0.05)
    assert C._LIVE_PROCS, "the control: round B's seat is running"
    assert C.kill_live_seats("round-a") == 0
    t.join(60)
    assert "done" in got["r"][0], got


def test_a_seat_stopped_by_an_interrupt_writes_no_row(tmp_path, monkeypatch):
    """After Ctrl-C a worker whose seat came back "not started" still wrote a REFUSAL row and a
    checkpoint entry, which a --resume read as an answer that failed."""
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    monkeypatch.delenv("CONSULT_SERIAL", raising=False)
    stop = {"on": False}

    def seat(cfg_, name, *a, **k):
        if stop["on"]:
            C.kill_live_seats()
        return _row(cfg_, name, V.CRASHED, "")
    monkeypatch.setattr(C, "run_seat", seat)
    out = tmp_path / "o1"
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet", "opus"])
    assert list(out.glob("*sonnet*")), "the control: a finished seat writes its row"
    stop["on"] = True
    out = tmp_path / "o2"
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet", "opus"])
    assert not list(out.glob("*sonnet*")) and not list(out.glob("*opus*")), \
        [p.name for p in out.iterdir()]


def test_an_exited_launchers_group_is_still_killed_on_posix(monkeypatch):
    if os.name == "nt":
        pytest.skip("POSIX process groups")
    sent = []
    monkeypatch.setattr(C.os, "killpg", lambda pid, sig: sent.append(pid))
    p = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    p.wait()
    C._kill_tree(p)
    assert sent == [p.pid], sent


# ---------------------------------------------------- consent where the brief is sent

@pytest.mark.real_consent
def test_dispatch_refuses_a_seat_without_consent(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    looked = []
    monkeypatch.setattr(C, "seat_binary", lambda cfg_, n: looked.append(n) or (None, "stub"))
    cfg = _cfg()
    with pytest.raises(C.ConsentNeeded):
        C.dispatch(cfg, "sonnet", "prompt")
    assert looked == []
    C.record_consent(cfg, ["sonnet"])
    del looked[:]       # recording the consent notes which program it is for
    C.dispatch(cfg, "sonnet", "prompt")
    assert looked == ["sonnet"], "the control: an approved seat is dispatched"


@pytest.mark.real_consent
def test_consent_covers_every_config_selector(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    monkeypatch.delenv("OPENCODE_CONFIG_DIR", raising=False)
    cfg = _cfg()
    C.record_consent(cfg, ["free"])
    assert C.consented(cfg, "free"), "control"
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(tmp_path / "elsewhere"))
    assert C.build_env(cfg["seats"]["free"], cfg).get("OPENCODE_CONFIG_DIR"), \
        "the control: the seat is given this variable"
    assert not C.consented(cfg, "free")


def test_variable_names_are_compared_without_case():
    """Windows names are case-insensitive, so openai_base_url is a gateway too."""
    cfg = _cfg()
    seat = dict(cfg["seats"]["sonnet"], set_env={"openai_base_url": "https://gw.example.test"})
    key = "OPENAI_BASE_URL" if os.name == "nt" else "openai_base_url"
    assert C._effective_destination(seat, cfg).get(key) == "https://gw.example.test"


@pytest.mark.real_consent
def test_consent_follows_the_working_folder_not_the_list_order(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    moved = json.loads(json.dumps(cfg))
    moved["seats"]["sonnet"]["pass_env"] = list(reversed(cfg["seats"]["sonnet"]["pass_env"]))
    assert C.consented(moved, "sonnet"), "the same variables in another order are the same place"
    moved["seats"]["sonnet"]["cwd"] = "scratch"
    assert not C.consented(moved, "sonnet"), "a new working folder was approved by an old consent"


@pytest.mark.real_consent
def test_an_environment_that_cannot_be_built_is_never_consented(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    cfg = _cfg()
    C.record_consent(cfg, ["sonnet"])
    assert C.consented(cfg, "sonnet"), "control"

    def broken(*a, **k):
        raise RuntimeError("no env")
    monkeypatch.setattr(C, "build_env", broken)
    C.record_consent(cfg, ["sonnet"])         # recorded while the environment is broken
    assert not C.consented(cfg, "sonnet")


# ---------------------------------------------------- what a set of quotes proves

def test_quotes_from_one_file_do_not_stand_for_two():
    ch = [{"file": "a.py", "line": 1, "text": "alpha_line = compute_the_thing(argument_one, two)"},
          {"file": "a.py", "line": 9, "text": "beta_line = compute_other_thing(argument_three, 4)"},
          {"file": "b.py", "line": 3, "text": "gamma_line = compute_third_thing(argument_five, 6)"}]
    both = REVIEW + "CONSULT-Q1\n> " + ch[0]["text"] + "\n> " + ch[2]["text"] + "\n"
    one = REVIEW + "CONSULT-Q1\n> " + ch[0]["text"] + "\n> " + ch[1]["text"] + "\n"
    assert V.classify({}, both, nonce="CONSULT-Q1", challenge=ch)["verdict"] == V.OK, "control"
    assert V.classify({}, one, nonce="CONSULT-Q1", challenge=ch)["verdict"] == V.CHALLENGE_MISSED


def test_two_planted_lines_never_share_the_scored_prefix(tmp_path):
    stem = "result_value = compute(" + "argument_alpha, " * 14
    repo = _git_repo(tmp_path, [stem + "first)", stem + "second)"] + _code_lines(1))
    picked = C.build_challenge(str(repo), "seed-q", count=3)
    assert len([c for c in picked if c["text"].startswith(stem)]) == 1, picked


def test_a_rerun_seat_never_gets_its_old_lines_back_at_new_positions(tmp_path, monkeypatch):
    lines = _code_lines(3)
    repo = _git_repo(tmp_path, lines + lines)           # every line twice
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n\nReview mod.py please.\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    seen = []
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, b, n, repo=None, challenge=None, **k:
                        seen.append(challenge) or _row(cfg_, name, V.CRASHED, ""))
    out = str(tmp_path / "o")
    C.run_round(_cfg(), str(brief), out, requested=["sonnet"], repo=str(repo))
    C.run_round(_cfg(), str(brief), out, requested=["sonnet"], repo=str(repo), resume=True)
    first = {c["text"] for c in seen[0] or []}
    again = {c["text"] for c in seen[1] or []}
    assert len(first) == 3, "the control: the first run planted all three texts"
    assert not (first & again), again


def test_an_answered_seat_is_not_given_lines_after_the_fact(tmp_path, monkeypatch):
    repo = _git_repo(tmp_path, _code_lines(30))
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n\nReview mod.py please.\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(
        cfg_, name, V.OK if name == "sonnet" else V.CRASHED))
    out = str(tmp_path / "o")
    C.run_round(_cfg(), str(brief), out, requested=["sonnet", "opus"], repo=str(repo))
    sp = C._round_secret_path(out)
    sec = C._read_json(sp, {})
    assert sec["challenges"].get("sonnet"), "control"
    sec["challenges"].pop("sonnet")
    C._write_json(sp, sec)
    C.run_round(_cfg(), str(brief), out, requested=["sonnet", "opus"], repo=str(repo),
                resume=True)
    assert not C._read_json(sp, {})["challenges"].get("sonnet")


# ---------------------------------------------------- what a resume may reuse

def _two_passes(tmp_path, monkeypatch, between):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    asked = []
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: asked.append(name) or _row(
        cfg_, name, V.OK))
    out = tmp_path / "o"
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"])
    asked.clear()
    between(out)
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"], resume=True)
    return asked


def test_a_resume_reuses_an_unchanged_answer(tmp_path, monkeypatch):
    assert _two_passes(tmp_path, monkeypatch, lambda out: None) == []


def test_a_resume_does_not_reuse_a_changed_answer(tmp_path, monkeypatch):
    def truncate(out):
        for f in out.glob("*sonnet*.md"):
            f.write_text("cut", encoding="utf-8")
    assert _two_passes(tmp_path, monkeypatch, truncate) == ["sonnet"]


def test_a_resume_under_another_key_starts_fresh(tmp_path, monkeypatch):
    def rekey(out):
        sp = C._round_secret_path(str(out))
        sec = C._read_json(sp, {})
        sec["nonce"] = "CONSULT-" + "0" * 32
        C._write_json(sp, sec)
    assert _two_passes(tmp_path, monkeypatch, rekey) == ["sonnet"]


def test_a_reused_answer_keeps_the_request_it_answered(tmp_path, monkeypatch):
    """A substitute's answer was credited to whatever the next pass's ladder asked for."""
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    real = C.build_roster
    standing_in_for = {"name": "sonnet"}

    def ladder(cfg_, requested, **kw):
        roster, meta = real(cfg_, ["opus"], probe_seats=False)
        roster[0]["substituted_for"] = standing_in_for["name"]
        meta["requested_keys"] = list(requested or [])
        return roster, meta
    monkeypatch.setattr(C, "build_roster", ladder)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.OK))
    out = str(tmp_path / "o")
    m, _ = C.run_round(_cfg(), str(brief), out, requested=["sonnet"])
    assert m["complete"], "the control: opus answered for sonnet"
    standing_in_for["name"] = "haiku"
    m, _ = C.run_round(_cfg(), str(brief), out, requested=["haiku"], resume=True)
    assert not m["complete"], "opus's answer for sonnet was credited to haiku"


# ---------------------------------------------------- the validator

def test_a_brief_handed_back_as_a_quoted_list_is_an_echo():
    brief = "\n".join("%d. Check item %d of the list carefully." % (i, i) for i in range(1, 21))
    echoed = "\n".join("> " + ln for ln in brief.splitlines())
    assert V.echo_ratio(echoed, brief) > V.ECHO_MAX_RATIO
    assert V.echo_ratio(REVIEW, brief) < V.ECHO_MAX_RATIO, "control"


def test_a_streams_error_result_is_not_the_answer():
    answer = "The answer with findings. " * 20
    stream = "\n".join(json.dumps(e) for e in [
        {"type": "assistant", "text": answer},
        {"type": "result", "is_error": True, "result": "API Error: overloaded"}])
    text, meta = V.extract_payload({"output_format": "json-stream"}, stream)
    assert text != answer and meta.get("cli_error"), (text[:60], meta)
    ok = "\n".join(json.dumps(e) for e in [
        {"type": "assistant", "text": answer}, {"type": "result", "result": "Final."}])
    assert V.extract_payload({"output_format": "json-stream"}, ok)[0] == "Final.", "control"


# ---------------------------------------------------- saying what happened

@pytest.mark.real_consent
def test_a_seat_refused_for_consent_says_so(tmp_path, monkeypatch):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "consented", lambda cfg_, n, **kw: True)

    def seat(cfg_, name, *a, **k):
        raise C.ConsentNeeded([name], [cfg_["seats"][name]], "(not sent)")
    monkeypatch.setattr(C, "run_seat", seat)
    m, _ = C.run_round(_cfg(), str(brief), str(tmp_path / "o"), requested=["sonnet"])
    row = [s for s in m["seats"] if s["seat"] == "sonnet"][0]
    assert "consent" in row["reason"], row["reason"]


def test_a_token_only_round_says_why_when_the_brief_quotes_its_files(tmp_path, monkeypatch,
                                                                       capsys):
    lines = _code_lines(5)
    repo = _git_repo(tmp_path, lines)
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n\nReview mod.py:\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.CRASHED))
    C.run_round(_cfg(), str(brief), str(tmp_path / "o"), requested=["sonnet"], repo=str(repo))
    said = capsys.readouterr().out
    assert "NO challenge planted" in said, "control"
    assert "already in the brief" in said, said[-400:]
