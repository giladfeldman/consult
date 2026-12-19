"""A seat killed by a signal is a KILL, not whatever its stderr happens to quote.

THE DEFECT, measured twice on 2026-09-23 (a reference-rotation review):
Sol was cut off by the outer `timeout 585` the round was wrapped in. `01-sol.REFUSAL.txt`:
`rc: 143` (SIGTERM), stdout EMPTY, and stderr holding Sol's own echo of the source under review
-- which contained the digits `429`. The classifier matched `'429'` and wrote `verdict: QUOTA`.
A live `probe --seats sol` minutes later answered OK in 11.5 s. The verdict was false twice, and
it pointed at the vendor when the fault was our own wall clock. QUOTA is also NOT retryable, so
the seat went down the substitution ladder instead of being offered `--resume`.

rc 143 / 137 (and -15 / -9, the same signals as Python reports them on POSIX) is decided by the
exit status, BEFORE any stderr pattern is consulted. 2026-09-24 separately made `_refusal_match`
take the LAST stderr match; that does not cover this case, because here the only match is echo.

Run: python -m pytest -q test_killed_seat_20260924.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import validate_output as V

CODEX = {"cli": "codex", "provider": "openai"}

# What Sol's stderr looked like: codex echoing a command and the source it printed. Since 1.2 the
# body of a block that starts with codex's own `exec` line is removed before refusals are read
# (validate_output.strip_tool_echo), so that shape is never QUOTA at any exit. These tests are about
# the KILL rule, so they use an echo the stripper cannot recognise (no `exec` line): the control
# below shows it still reads as QUOTA at an ordinary exit, and the kill rule is what changes that.
ECHOED_SOURCE = (
    "bash -lc 'sed -n 1,80p src/client.py'\n"
    "    if resp.status_code == 429:\n"
    "        raise TooManyRequests(resp)\n"
    "    return resp.json()\n")


def _classify(rc, stderr=ECHOED_SOURCE, stdout=""):
    return V.classify(CODEX, stdout, stderr=stderr, returncode=rc, timed_out=False,
                      plans_dir=os.devnull)


def test_the_control_echoed_429_with_a_normal_failure_exit_still_reads_as_quota():
    """THE CONTROL, first. The same stderr with an ordinary failure exit must still match the
    quota pattern -- otherwise the kill test below would pass because the pattern stopped
    matching, not because the kill rule outranks it."""
    assert _classify(1)["verdict"] == V.QUOTA, _classify(1)


def test_sigterm_with_an_echoed_429_is_a_kill_not_quota():
    """THE RECORDED EVENT: rc 143, stdout empty, stderr = echoed source containing 429."""
    r = _classify(143)
    assert r["verdict"] != V.QUOTA, r
    assert r["verdict"] == V.CRASHED, r
    assert r["verdict"] in V.TRANSIENT, r
    assert "signal" in r["reason"] or "killed" in r["reason"], r


def test_every_kill_status_is_a_kill():
    for rc in (143, 137, -15, -9):
        r = _classify(rc)
        assert r["verdict"] == V.CRASHED, (rc, r)


def test_a_kill_reason_names_the_wall_clock_and_resume():
    """The reason is what the operator acts on. It must send them to their own timeout and to
    --resume, not to the vendor's quota page."""
    reason = _classify(143)["reason"]
    assert "--resume" in reason, reason
    assert "wall" in reason or "timeout" in reason, reason


def test_a_killed_seat_that_had_already_written_a_long_answer_is_not_discarded():
    """The kill rule decides only when there is no answer long enough to outrank a failed
    process -- the same threshold the generic nonzero-exit branch uses. A seat that finished
    its review and was killed during teardown keeps the ordinary gates."""
    review = ("## Findings\n\n" + "- `src/client.py:12` -- the retry ignores Retry-After.\n" * 40)
    r = _classify(143, stderr="", stdout=review)
    assert r["verdict"] != V.CRASHED or "signal" not in r["reason"], r


if __name__ == "__main__":
    fails = 0
    for _name, _fn in sorted(list(globals().items())):
        if not _name.startswith("test_") or not callable(_fn):
            continue
        try:
            _fn()
        except Exception as _e:
            fails += 1
            print("FAIL %s: %s" % (_name, _e))
    print("%d failure(s)" % fails)
    sys.exit(1 if fails else 0)
