"""A recovered seat must stop reporting itself blocked.

Measured 2026-08-27: `state/seat-health.json` carried, in ONE row,

    "sol": { "last_verdict": "OK", "last_ok": "2026-08-27T17:41:26Z",
             "last_chars": 6787, "blocked_since": "2026-08-27T14:22:47Z" }

-- a seat that had answered a real review three hours after the timestamp still
claiming to be blocked. `blocked_since` was written on every NEEDS_USER verdict
and cleared by nothing.

Nothing READS the field, so no dispatch was ever wrong. The cost was diagnostic:
the same day, a refusal record concluded that all three seats were unreachable,
and a stale `blocked_since` is exactly the corroboration a reader reaches for.
A health-file line that stays true after it stops being true is worse than no line.

Watched RED against the unfixed code:
    FAIL test_ok_clears_blocked_since: blocked_since survived a later OK
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult

FAILURES = []


def check(name, cond, msg=""):
    """Print, record, and RAISE -- a check that only printed let pytest pass a failing test."""
    if cond:
        print("ok   " + name)
    else:
        print("FAIL " + name + (": " + msg if msg else ""))
        FAILURES.append(name)
        raise AssertionError(name + (": " + msg if msg else ""))


def _isolated_health():
    """Redirect HEALTH_PATH at a temp file.

    NOT optional: HEALTH_PATH is a module global pointing at the live health file,
    and a test that wrote there would corrupt a round in flight -- two were
    running when this test was written.
    """
    fd, path = tempfile.mkstemp(suffix="-seat-health.json")
    os.close(fd)
    os.unlink(path)
    return path


def test_ok_clears_blocked_since():
    path = _isolated_health()
    original = consult.HEALTH_PATH
    consult.HEALTH_PATH = path
    try:
        consult.record_health("probe-seat", consult.V.QUOTA, 5.3, "matched '429'", 0)
        blocked = json.load(open(path))["seats"]["probe-seat"]
        check("test_quota_sets_blocked_since", "blocked_since" in blocked,
              "a NEEDS_USER verdict must record when the block started")

        consult.record_health("probe-seat", consult.V.OK, 476.8, "answered", 6787)
        recovered = json.load(open(path))["seats"]["probe-seat"]
        check("test_ok_clears_blocked_since", "blocked_since" not in recovered,
              "blocked_since survived a later OK")
        check("test_ok_keeps_the_rest_of_the_row",
              recovered.get("last_verdict") == "OK" and recovered.get("last_chars") == 6787,
              "clearing the field must not disturb the row")
    finally:
        consult.HEALTH_PATH = original
        if os.path.exists(path):
            os.unlink(path)


def test_live_health_file_is_untouched():
    """Two-sided control: prove the isolation above is real, not assumed."""
    live = os.path.join(consult.ROOT, "state", "seat-health.json")
    before = os.path.getmtime(live) if os.path.exists(live) else None
    path = _isolated_health()
    original = consult.HEALTH_PATH
    consult.HEALTH_PATH = path
    try:
        consult.record_health("probe-seat", consult.V.OK, 1.0, "x", 1)
    finally:
        consult.HEALTH_PATH = original
        if os.path.exists(path):
            os.unlink(path)
    after = os.path.getmtime(live) if os.path.exists(live) else None
    check("test_live_health_file_is_untouched", before == after,
          "the test wrote to the REAL seat-health.json")


if __name__ == "__main__":
    # Module scope used to run these and call sys.exit() -- pytest imports the module to
    # collect it, so the exit killed `python -m pytest -q` for every suite (2026-09-24).
    for _t in (test_ok_clears_blocked_since, test_live_health_file_is_untouched):
        try:
            _t()
        except AssertionError:
            pass
    print()
    print("%d failure(s)" % len(FAILURES))
    sys.exit(1 if FAILURES else 0)
