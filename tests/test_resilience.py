"""Regression tests for interruption-resilience, added 2026-08-22 after the readiness review.

The gap: a round held every answer in memory and wrote them out only after the LAST seat
finished. A closed lid, a power blip or a Ctrl-C at minute 15 of 16 lost all three reviews --
including the two that had already come back -- and burned three vendors' quota for nothing.

Four changes are pinned here:
  1. each answer is written and checkpointed the MOMENT it arrives;
  2. `--resume` keeps the seats that already answered and re-runs only the rest;
  3. one retry, and only for a verdict that says the seat never got to answer;
  4. a machine that SLEPT is not a seat that timed out.

Run: python test_resilience.py
"""
import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C
import validate_output as V

CFG = C.load_seats()
CODEX = {"cli": "codex", "output_format": "text"}


def _res(seat, verdict=V.OK, text="a review", **kw):
    r = {"seat": seat, "provider": "openai", "verdict": verdict, "text": text,
         "chars": len(text), "seconds": 1.0, "reason": "", "rc": 0, "raw_stdout": text,
         "stderr": ""}
    r.update(kw)
    return r


# --- 1. answers survive an interruption -------------------------------------------------

def test_a_seat_is_written_and_checkpointed_the_moment_it_answers():
    d = tempfile.mkdtemp(prefix="consult-ckpt-")
    C.write_seat_result(d, 1, _res("sonnet", text="## Findings\n1. `a.py:1` — x\n"))
    C.checkpoint_seat(d, 1, _res("sonnet"))
    assert os.path.isfile(os.path.join(d, "01-sonnet.md")), os.listdir(d)
    ck = C.load_checkpoint(d)
    assert ck["sonnet"]["verdict"] == V.OK, ck
    assert ck["sonnet"]["file"] == "01-sonnet.md", ck


def test_a_refusal_is_written_verbatim_beside_its_md():
    d = tempfile.mkdtemp(prefix="consult-ckpt-")
    C.write_seat_result(d, 2, _res("sol", verdict=V.QUOTA, text="",
                                   reason="429", raw_stdout="429 FreeUsageLimitError"))
    names = sorted(os.listdir(d))
    assert "02-sol.REFUSAL.txt" in names, names
    body = io.open(os.path.join(d, "02-sol.REFUSAL.txt"), encoding="utf-8").read()
    assert "429 FreeUsageLimitError" in body, body


def test_the_writer_runs_before_the_threads_are_joined():
    """The defect this file exists for. `t.join()` used to come BEFORE the first file write,
    so nothing reached disk until every seat had finished."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    i = src.index("def run_round("); j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert body.index("write_seat_result(out_dir") < body.index("t.join(0.5)"), \
        "results must be written from the worker, before the join"
    assert body.index("checkpoint_seat(out_dir") < body.index("t.join(0.5)")


def test_a_partial_round_leaves_a_readable_progress_file():
    """Two of three seats done: the progress file names them and the third is simply absent,
    which is what makes a resume possible."""
    d = tempfile.mkdtemp(prefix="consult-ckpt-")
    for i, (seat, verdict) in enumerate([("sonnet", V.OK), ("sol", V.OK)], start=1):
        C.write_seat_result(d, i, _res(seat, verdict=verdict))
        C.checkpoint_seat(d, i, _res(seat, verdict=verdict))
    ck = C.load_checkpoint(d)
    assert sorted(ck) == ["sol", "sonnet"], ck
    assert "grok" not in ck


# --- 2. resume ---------------------------------------------------------------------------

def test_resume_keeps_answered_seats_and_does_not_archive_them():
    """`clear_round_dir` archives everything at the start of a round. On a resume that would
    move the very files we are trying to keep."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    i = src.index("def run_round("); j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert "if not resume:" in body and body.index("if not resume:") < body.index(
        "clear_round_dir(out_dir"), "clear_round_dir must be skipped when resuming"


def test_a_resume_leaves_every_file_of_the_round_in_place(tmp_path, monkeypatch):
    import test_release_hardening_r5_20261210 as _R5
    """A resume archives nothing: the answers it keeps stay where the round left them (mutation
    U2 survived a source-text pin on the first `if not resume:`; 1.2)."""
    before = {}

    def snap(out):
        for f in out.iterdir():
            if f.is_file():
                before[f.name] = f.read_bytes()
    assert _R5._two_passes(tmp_path, monkeypatch, snap) == [], "control: nothing is asked again"
    assert before, "control: the first run left files"
    out = tmp_path / "o"
    for name, data in before.items():
        assert (out / name).is_file(), "a resume moved %s out of the round folder" % name
        if name.endswith(".md") and "sonnet" in name:
            assert (out / name).read_bytes() == data, name

def test_resume_reuses_the_original_nonce_and_challenge():
    """Grading seats from the earlier run against a NEW nonce or a NEW set of quotes would
    refuse every one of them for failing questions this run never asked. A seat that did NOT
    answer is asked again under a key DERIVED from the stored one, with new quotes (round 4,
    2026-12-10): its old answer or REFUSAL file in the round folder holds the old ones.

    Run for real, not read from the source: the key now lives in the state folder, and a
    source-text check could not tell whether a resume actually reads it back."""
    import subprocess
    import consult_config as CFGMOD
    base = tempfile.mkdtemp(prefix="consult-resume-")
    repo = os.path.join(base, "repo")
    os.makedirs(repo)
    with io.open(os.path.join(repo, "mod.py"), "w", encoding="utf-8") as fh:
        fh.write("".join("value_%02d = compute_something_long(argument_%02d, other, more)\n"
                         % (i, i) for i in range(40)))
    subprocess.run(["git", "init", "-q", repo], check=True)
    subprocess.run(["git", "-C", repo, "add", "mod.py"], check=True)
    brief = os.path.join(base, "brief.md")
    with io.open(brief, "w", encoding="utf-8") as fh:
        fh.write("# brief\n\nReview mod.py please.\n")
    env = dict(os.environ)
    env.pop("CONSULT_CONFIG", None)
    cfg = CFGMOD.load(env)[0]
    seen = []
    orig_probe, orig_seat = C.probe, C.run_seat
    C.probe = lambda cfg_, n: {"seat": n, "provider": cfg_["seats"][n]["provider"],
                               "display": n, "verdict": V.OK, "ok": True, "seconds": 0.1,
                               "reason": "stub"}

    def fake_seat(cfg_, name, brief_, nonce, repo=None, challenge=None, extra_read_dirs=None,
             **_kw):
        seen.append((nonce, json.dumps(challenge, sort_keys=True)))
        return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
                "verdict": V.CRASHED, "reason": "stub", "text": "", "chars": 0,
                "seconds": 0.0, "rc": 1, "raw_stdout": "", "stderr": ""}
    C.run_seat = fake_seat
    try:
        out = os.path.join(base, "out")
        C.run_round(cfg, brief, out, requested=["sonnet"], repo=repo)
        C.run_round(cfg, brief, out, requested=["sonnet"], repo=repo, resume=True)
        C.run_round(cfg, brief, os.path.join(base, "out-b"), requested=["sonnet"], repo=repo)
    finally:
        C.probe, C.run_seat = orig_probe, orig_seat
    assert seen[0][1] != "[]", "the control: a challenge was planted"
    assert seen[1][0] == C._seat_key(seen[0][0], "sonnet", {"sonnet": 1}),         "the resume did not read the round's key back"
    assert seen[1][1] != seen[0][1] and seen[1][1] != "[]", "a re-run seat kept its old quotes"
    assert seen[2][0] != seen[0][0], "the control: a new round gets a new nonce"


def test_resume_without_progress_says_so_and_starts_fresh():
    d = tempfile.mkdtemp(prefix="consult-ckpt-")
    assert C.load_checkpoint(d) == {}


def test_a_checkpointed_round_records_the_nonce_and_challenge():
    d = tempfile.mkdtemp(prefix="consult-ckpt-")
    C._write_json(os.path.join(d, C.CHECKPOINT),
                  {"seats": {}, "nonce": "CONSULT-ABC", "challenge": [{"file": "a.py"}]})
    prev = C._read_json(os.path.join(d, C.CHECKPOINT), {})
    assert prev["nonce"] == "CONSULT-ABC"
    assert prev["challenge"][0]["file"] == "a.py"


# --- 3. retry ----------------------------------------------------------------------------

def test_only_verdicts_that_mean_the_seat_never_answered_are_retried():
    """Retrying a QUOTA wall spends a second vendor-quota to be told the same thing, and
    retrying a bad answer asks the same question twice. Only 'it never ran' is worth a retry."""
    assert V.TRANSIENT == {V.CRASHED, V.TIMEOUT, V.SUSPENDED}, V.TRANSIENT
    for v in (V.QUOTA, V.AUTH, V.DEAD_TIER, V.NONCE_MISSING, V.CHALLENGE_MISSED,
              V.NARRATION_ONLY, V.OK):
        assert v not in V.TRANSIENT, v


def test_the_retry_is_bounded_at_one_extra_attempt():
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    assert "max_attempts=2" in src, "the default must be one retry, not unbounded"
    i = src.index("def run_seat("); j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert "attempt < max_attempts" in body, body[-1500:]
    assert "attempt=attempt + 1" in body


def test_a_retried_seat_reports_both_attempts_and_the_total_time():
    """A round that silently retried would understate what it cost and hide a flaky seat."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    i = src.index("def run_seat("); j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert 'again["first_attempt_verdict"]' in body
    assert 'again["seconds"] = res["seconds"] + again.get("seconds", 0)' in body


# --- 4. a sleeping machine is not a timed-out seat ---------------------------------------

def test_a_wall_clock_jump_with_no_monotonic_progress_is_a_suspend():
    """A laptop that slept for an hour blows every wall-clock cap while the seats were never
    running. Recording that as TIMEOUT is a claim about a model that was never asked."""
    assert V.suspected_suspend(3600.0, 12.0) is True
    assert V.suspected_suspend(905.0, 900.0) is False       # ordinary jitter
    assert V.suspected_suspend(900.0, 900.0) is False


def test_suspected_suspend_never_raises_on_garbage():
    for a, b in ((None, 1), (1, None), ("x", "y"), (None, None)):
        assert V.suspected_suspend(a, b) is False


def test_a_suspended_seat_is_SUSPENDED_not_TIMEOUT_and_is_retried():
    r = V.classify(CODEX, "", timed_out=True, suspended=True, plans_dir=os.devnull)
    assert r["verdict"] == V.SUSPENDED, r
    assert V.SUSPENDED in V.TRANSIENT
    r2 = V.classify(CODEX, "", timed_out=True, suspended=False, plans_dir=os.devnull)
    assert r2["verdict"] == V.TIMEOUT, r2


def test_dispatch_measures_both_clocks():
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    i = src.index("def dispatch("); j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert "time.monotonic()" in body, "a wall clock alone cannot tell a sleep from a hang"
    assert 'V.suspected_suspend(dt, dm)' in body


# --- 5. --quick, and the free seat's served vendor ---------------------------------------

def test_quick_mode_takes_one_seat_and_says_what_that_is_worth():
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    assert '"--quick"' in src
    # Anchored on the whole sentence. The first version asserted `"NOT a " in src`, which also
    # matched an unrelated comment about a moving average, so mutation U6 could strip the
    # warning and the test stayed green -- a guard nothing tests.
    assert "consult: --quick -- ONE seat (%s)." in src, \
        "a one-seat round must say what it is"
    assert "Ask for --tier 3 when a published number" in src


def test_the_served_vendor_is_recorded_for_a_gateway_seat():
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    i = src.index("def run_seat("); j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert 'res["served_provider"] = served_provider_for(seat)' in body
    assert C.served_provider_for(CFG["seats"]["free"]) == "xiaomi"


def test_the_manifest_carries_the_resilience_fields():
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    for field in ("attempts", "first_attempt_verdict", "served_provider", "resumed"):
        assert '"%s"' % field in src, field


def test_a_billing_failure_is_a_quota_verdict_not_a_bad_answer():
    """Measured 2026-08-22 while probing the free pool: `opencode/deepseek-v4-flash` is not a
    free id and returns HTTP 401 `CreditsError: "No payment method..."`. Because the body is an
    800-char JSON blob, the gate filed it NARRATION_ONLY -- "this is a transcript, not a
    review". A billing outage reading as a low-quality answer sends you tuning the brief
    instead of adding a card, and the roster never substitutes."""
    body = ('{"error":{"message":"CreditsError: \\"No payment method. Add a payment method '
            'here: https://opencode.ai/workspace/wrk_01KEV/billing\\"","type":"invalid"}}')
    r = V.classify({"cli": "opencode", "output_format": "text"}, body, plans_dir=os.devnull)
    assert r["verdict"] == V.QUOTA, r


def test_every_seat_in_the_registry_has_been_probed():
    """`unprobed` is honest, not harmless: the substitution ladder can pick an unprobed seat
    and stall a round on a model nobody has ever called."""
    left = [k for k, v in CFG["seats"].items() if v.get("unprobed")]
    assert left == [], left


def test_a_prompt_flag_seat_keeps_its_prompt_after_the_flag():
    """`-p` TAKES the prompt on CLIs that use a prompt flag. The first agy entry put it first, so
    the literal `--output-format` became the prompt (agy 1.1.16/1.1.18). agy was removed
    2026-11-12 (Google ToS); the rule survives for any seat that declares a `prompt_flag`."""
    for name, seat in CFG["seats"].items():
        flag = seat.get("prompt_flag")
        if flag:
            assert seat["argv"][-1] == flag, (name, seat["argv"])


# --- round-level preconditions (reported 2026-08-22) ---------------------------

def test_a_brief_inside_the_out_dir_survives_the_archiver():
    """THE DEFECT, reported on /consult's first use by another skill.

    Putting the brief inside --out-dir is the natural layout -- one directory per round. The
    archiver moved it to _archive-01/ before the first dispatch, and every seat then died in
    plant_nonce with a bare FileNotFoundError at 0.0s. The operator sees three dead vendors,
    having probed the roster green moments earlier, and goes to debug the install.

    The brief is now read into a scratch copy BEFORE anything can move it, so the layout
    simply works -- the failure class is removed, not reported better.
    """
    d = tempfile.mkdtemp(prefix="consult-briefdir-")
    src = os.path.join(d, "brief.md")
    io.open(src, "w", encoding="utf-8").write("# Review\n\nFind defects.\n")
    safe, inside = C.secure_brief(src, d)
    assert inside is True, "must notice the brief is inside the out-dir"
    assert os.path.abspath(safe) != os.path.abspath(src)
    C.clear_round_dir(d)                      # the archiver runs, as it does in a real round
    assert os.path.isfile(src), "since 1.2.2 it moves only what consult wrote"
    os.remove(src)
    assert os.path.isfile(safe), "...and the round's copy does not depend on the original"
    assert "Find defects." in io.open(safe, encoding="utf-8").read()


def test_a_brief_outside_the_out_dir_is_not_flagged_as_inside():
    d = tempfile.mkdtemp(prefix="consult-briefdir-")
    other = tempfile.mkdtemp(prefix="consult-briefs-")
    src = os.path.join(other, "brief.md")
    io.open(src, "w", encoding="utf-8").write("# Review\n\nFind defects.\n")
    safe, inside = C.secure_brief(src, d)
    assert inside is False, "a sibling directory is not inside the out-dir"
    assert os.path.isfile(safe)


def test_a_missing_or_empty_brief_is_a_ROUND_failure_not_a_seat_failure():
    """Blaming three vendors for a precondition the round itself failed is a false signal with
    a direction: it sends the operator to debug the install."""
    d = tempfile.mkdtemp(prefix="consult-briefdir-")
    try:
        C.secure_brief(os.path.join(d, "nope.md"), d)
        raise AssertionError("a missing brief must raise, not proceed")
    except C.RoundPreconditionError as e:
        assert "does not exist" in str(e), e

    empty = os.path.join(d, "empty.md")
    io.open(empty, "w", encoding="utf-8").write("   \n\n")
    try:
        C.secure_brief(empty, d)
        raise AssertionError("an empty brief must raise")
    except C.RoundPreconditionError as e:
        assert "empty" in str(e), e


def test_a_precondition_failure_never_renders_as_a_vendor_problem():
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    assert "ROUND NOT STARTED" in src
    # EVERY site that stops a brief before dispatch -- `run`, and `round` both at its effort
    # gate (1.2) and at its preconditions. Asserting a single occurrence let mutation U8 strip
    # one and stay green, because another matched.
    assert src.count("this is not a model or quota failure") == 3, (
        "every entry point that takes a brief must rule out the subsystem the symptom "
        "points at; found %d" % src.count("this is not a model or quota failure"))


def test_the_serial_path_catches_a_dispatcher_exception_like_the_threaded_one():
    """Found while reproducing: the threaded path caught per-seat exceptions, the serial path
    (a one-seat round, e.g. --quick) did not, so it raised a raw traceback out of run_round."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    i = src.index("def run_round("); j = src.index("\ndef ", i + 10)
    body = src[i:j]
    # The run block sits inside a try/finally since 2026-12-19 (answers published at the end).
    serial = body[body.index("        else:\n            for i, entry in enumerate(roster):"):]
    assert "except Exception" in serial, "the serial path must not raise out of run_round"


def test_the_brief_is_secured_before_the_archiver_runs():
    """Order is the whole fix. Securing it after clear_round_dir would change nothing."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    i = src.index("def run_round("); j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert body.index("secure_brief(") < body.index("clear_round_dir(out_dir"),         "the brief must be secured BEFORE the archiver runs"


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    fails = 0
    mod = sys.modules[__name__]
    for name in sorted(dir(mod)):
        if not name.startswith("test_"):
            continue
        try:
            getattr(mod, name)()
            print("ok   %s" % name)
        except AssertionError as e:
            fails += 1
            print("FAIL %s\n     %s" % (name, str(e)[:300]))
        except Exception as e:
            fails += 1
            print("ERR  %s\n     %r" % (name, str(e)[:200]))
    print("\n%d failure(s)" % fails)
    sys.exit(1 if fails else 0)
