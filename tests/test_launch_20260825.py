"""Regression tests for the 2026-08-25 backgrounding failure.

The incident (another session, Windows, claude-code 2.1.238): a round launched DETACHED killed
two of three seats with exit 3221225794 (0xC0000142, STATUS_DLL_INIT_FAILED), 0 chars, empty
stderr, **both at 59.8s**. The automatic retry crashed identically. The same seat in the
foreground minutes later: OK in 21.1s. Then the full round, foreground: 3 seats / 3 providers.

The rule was written into SKILL.md the same day -- and **enforced by nothing
and tested by nothing**, which is the "No pretending" shape: a rule that lives only in prose is
a rule the next session can violate without anything noticing.

Two guards, and neither is an `isatty()` check. Detecting "am I detached?" up front would
false-red on every legitimate in-session run, where stdin is not a tty either -- the same
false-red trap this skill has hit twice before. Instead both guards recognise the measured
SIGNATURE after the fact and name the cause correctly:

  1. `launch_failed()`  -- the exact exit status with no output is OUR launcher's fault, not
     the vendor's, and gets its own verdict instead of hiding inside CRASHED.
  2. `correlated_failure()` -- two vendors failing the same way within seconds of each other
     is never about the vendors.

Run: python test_launch_20260825.py
"""
import io
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import validate_output as V

CLAUDE = {"cli": "claude", "output_format": "text"}


# --- 1. the exit status is ours, not the vendor's ----------------------------------------

def test_the_measured_exit_status_is_a_launch_failure_not_a_crash():
    r = V.classify(CLAUDE, "", returncode=3221225794, plans_dir=os.devnull)
    assert r["verdict"] == V.LAUNCH_FAILED, r
    assert r["verdict"] != V.CRASHED


def test_the_signed_spelling_of_the_same_status_is_recognised():
    """Windows exit statuses surface signed or unsigned depending on the layer that reports
    them. Recognising only one spelling would let half the cases through as CRASHED."""
    assert V.launch_failed(-1073741502, 0) is True
    assert V.launch_failed(3221225794, 0) is True


def test_the_reason_names_the_launcher_and_rules_out_the_vendors():
    """The whole point. This failure impersonates a multi-vendor outage: two seats CRASHED
    with 0 chars reads as auth or quota, and nothing in the output points at the launcher."""
    r = V.classify(CLAUDE, "", returncode=3221225794, plans_dir=os.devnull)
    low = r["reason"].lower()
    assert "launcher" in low, r["reason"]
    assert "not a model or quota failure" in low, r["reason"]
    assert "foreground" in low, r["reason"]
    assert "--resume" in r["reason"], "must name the cheap recovery, not just the diagnosis"


def test_a_seat_that_produced_OUTPUT_and_then_exited_badly_is_not_a_launch_failure():
    """Deliberately narrow. Widening this would let a real vendor failure be filed as our own
    fault -- the mirror of the defect it fixes."""
    assert V.launch_failed(3221225794, 900) is False
    assert V.launch_failed(1, 0) is False
    assert V.launch_failed(0, 0) is False


def test_launch_failed_never_raises_on_garbage():
    for rc in (None, "x", "", 3.5):
        V.launch_failed(rc, 0)


def test_a_launch_failure_is_not_retried():
    """The measured case retried automatically and crashed identically, so a retry costs
    another ~60s to learn nothing. The repair is the operator's."""
    assert V.LAUNCH_FAILED not in V.TRANSIENT
    assert V.LAUNCH_FAILED in V.NEEDS_OPERATOR


# --- 2. vendors do not fail in lockstep --------------------------------------------------

def _r(seat, provider, verdict, seconds):
    return {"seat": seat, "provider": provider, "verdict": verdict, "seconds": seconds}


def test_two_providers_failing_within_seconds_is_reported_as_a_LOCAL_fault():
    """The measured tell: both dead seats at 59.8s, different providers. Independent vendors
    do not fail in lockstep -- when they appear to, the fault is on this machine."""
    msg = V.correlated_failure([
        _r("sonnet", "anthropic", V.LAUNCH_FAILED, 59.8),
        _r("grok", "xai", V.LAUNCH_FAILED, 59.8),
        _r("sol", "openai", V.OK, 302.1),
    ])
    assert msg, "must fire"
    assert "different providers" in msg and "this machine" in msg, msg


def test_the_same_vendor_failing_twice_is_not_evidence_of_a_local_fault():
    """Two seats on one subscription hitting the same wall is an ordinary quota story."""
    msg = V.correlated_failure([
        _r("grok", "xai", V.QUOTA, 12.0),
        _r("grok-fast", "xai", V.QUOTA, 12.4),
    ])
    assert msg == "", msg


def test_failures_far_apart_in_time_do_not_correlate():
    msg = V.correlated_failure([
        _r("sonnet", "anthropic", V.CRASHED, 12.0),
        _r("grok", "xai", V.CRASHED, 480.0),
    ])
    assert msg == "", msg


def test_a_single_failure_never_correlates():
    assert V.correlated_failure([_r("sonnet", "anthropic", V.LAUNCH_FAILED, 59.8)]) == ""
    assert V.correlated_failure([]) == ""
    assert V.correlated_failure(None) == ""


def test_successes_are_never_correlated_as_failures():
    msg = V.correlated_failure([
        _r("sonnet", "anthropic", V.OK, 21.1),
        _r("sol", "openai", V.OK, 21.3),
    ])
    assert msg == "", msg


def test_correlated_failure_never_raises_on_malformed_rows():
    V.correlated_failure([None, {}, {"verdict": V.CRASHED}, {"seconds": "x"}])


# --- 3. it is wired to something ---------------------------------------------------------

def test_the_round_surfaces_the_correlation():
    """A detector nothing calls is decoration -- the exact gap this file was written to close
    for the foreground rule itself."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    assert src.count("correlated_failure") >= 1, "defined but never called"
    assert "SUSPECT A LOCAL FAULT" in src


def test_the_launch_check_runs_before_the_generic_nonzero_exit_branch():
    """Order decides the verdict: the generic branch would file it CRASHED and send the
    operator to check quotas."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "scripts", "validate_output.py"), encoding="utf-8").read()
    i = src.index("def classify(")
    body = src[i:]
    assert body.index("launch_failed(returncode") < body.index(
        "        # A nonzero exit means the PROCESS failed."), \
        "the launch check must precede the generic nonzero-exit branch"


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
