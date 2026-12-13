"""AUTH readiness gate (2026-10-01): a requested seat with a login problem is REPORTED, not substituted.

THE INCIDENT, 2026-09-24: all three Claude seats were refused "not signed in" by a probe bug
(fixed separately, test_auth_probe_20260925.py) and the round quietly walked each one down the
substitution ladder. A login problem is a one-command fix for the user, not a vendor outage;
substituting it hid the problem and ran a different round from the one asked for.

Two-sided: AUTH on the requested seat blocks (and the round refuses to start), while a crash still
substitutes, AUTH on a mere fallback is still skipped, and --substitute-auth restores the walk.

Run: python -m pytest -q test_auth_gate_20261001.py
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C

CFG = C.load_seats()


def _roster(verdicts, requested=("sonnet",), **kw):
    """build_roster with probe() stubbed: `verdicts` maps seat -> non-OK verdict."""
    real = C.probe
    probed = []

    def fake(cfg, name):
        probed.append(name)
        seat = cfg["seats"][name]
        v = verdicts.get(name, "OK")
        return {"seat": name, "provider": seat["provider"], "display": seat["display"],
                "verdict": v, "ok": v == "OK", "seconds": 0.1, "reason": "stub %s" % v}
    C.probe = fake
    try:
        roster, meta = C.build_roster(CFG, list(requested), **kw)
    finally:
        C.probe = real
    return roster, meta, probed


def test_auth_on_the_requested_seat_is_reported_not_substituted():
    roster, meta, probed = _roster({"sonnet": "AUTH"})
    assert [r["seat"] for r in roster] == [], roster
    assert probed == ["sonnet"], "the ladder was walked: %s" % probed
    assert [b["seat"] for b in meta["auth_blocked"]] == ["sonnet"]
    assert any(p.get("status") == "AUTH_BLOCKED" for p in meta["probes"]), meta["probes"]


def test_a_crash_on_the_requested_seat_still_substitutes():
    """Control: the gate is AUTH-only. (CRASHED, not QUOTA: a quota wall also skips every
    sibling on the same billing account, which would empty the ladder here.)"""
    roster, meta, _ = _roster({"sonnet": "CRASHED"})
    assert roster and roster[0].get("substituted_for") == "sonnet", roster
    assert meta["auth_blocked"] == []


def test_auth_on_a_fallback_is_skipped_not_blocking():
    """Nobody asked for the fallback, so its login problem is not the round's problem."""
    ladder = [s for s in CFG["substitution"]["sonnet"] if s in CFG["seats"]]
    assert ladder, "sonnet has no substitution ladder; this case is vacuous"
    roster, meta, _ = _roster({"sonnet": "CRASHED", ladder[0]: "AUTH"})
    assert roster and roster[0]["seat"] != ladder[0], roster
    assert meta["auth_blocked"] == []


def test_substitute_auth_restores_the_walk():
    roster, meta, _ = _roster({"sonnet": "AUTH"}, substitute_auth=True)
    assert roster and roster[0].get("substituted_for") == "sonnet", roster
    assert meta["auth_blocked"] == []


def test_the_round_refuses_to_start(tmp_path):
    brief = tmp_path / "brief.md"
    brief.write_text("Review this.\n", encoding="utf-8")
    real = C.probe

    def fake(cfg, name):
        seat = cfg["seats"][name]
        return {"seat": name, "provider": seat["provider"], "display": seat["display"],
                "verdict": "AUTH", "ok": False, "seconds": 0.1, "reason": "not signed in"}
    C.probe = fake
    try:
        with pytest.raises(C.SeatAuthNotReady) as ei:
            C.run_round(dict(CFG), str(brief), str(tmp_path / "round"), requested=["sonnet"])
    finally:
        C.probe = real
    assert [b["seat"] for b in ei.value.blocked] == ["sonnet"]
