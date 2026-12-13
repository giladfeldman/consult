"""`consult.py round --resume` rewrote ROUND.json with only the seats it re-ran.

THE RECORDED EVENT, a real round resumed 2026-09-28T07:22:

    before the resume   sonnet OK 8430 chars   sol QUOTA   grok OK 11000 chars
    after the resume    sonnet OK (resumed)    opus OK (sub for sol)       -- grok row GONE

ROUND-PROGRESS.json still held grok's OK row and `03-grok.md` was still on disk, but the
manifest named two seats and one provider, and labelled the round DEGRADED at [anthropic].

THE MECHANISM. `run_round` built `results` from the resume's ROSTER only, and a seat reached
the roster only by passing a fresh probe. Sol had walled the Cursor billing account on the
way down its ladder, so grok's probe was SKIPPED_SAME_BILLING, grok left the roster, and its
earlier answer had no row to land in. A seat that is simply not requested on the resume
(`--seats sol`) is dropped the same way.

Expected: a resume MERGES -- every seat that already answered OK keeps its row -- and a seat
that already answered is not probed again, so a probe cannot evict it or buy a substitute
to re-review what it already reviewed.

Run: python -m pytest -q test_resume_merge_20260928.py     Mutations: bash mutate.sh --resume
"""

# THE THIRD SEAT IS `free` (opencode pool, provider "varies"). It was `agy` (google) until
# 2026-11-12, when the Google seats were removed (Google ToS forbids third-party tools driving its
# CLI login), and `grok` (xai) before that. That round's third answer came from grok;
# the grok seat was removed from seats.json on 2026-10-03, and a seat the
# registry no longer names has no provider to count, so these fixtures use a seat that
# still exists. The merge logic under test never looks at which seat it is.

import io
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C
import validate_output as V


def _row(idx, seat, verdict, chars, seconds, provider):
    return {"idx": idx, "verdict": verdict, "provider": provider, "chars": chars,
            "seconds": seconds, "attempts": 1, "file": "%02d-%s.md" % (idx, seat),
            "reason": "" if verdict == V.OK else "matched 'usage limit' in stderr (generic)",
            "challenge": {"asked": 2, "matched": 2 if verdict == V.OK else 0},
            "served_provider": None}


# ROUND-PROGRESS.json of that round before the resume, as recorded.
ROUND62 = {
    "sonnet": _row(1, "sonnet", V.OK, 8430, 657.6, "anthropic"),
    "sol": _row(2, "sol", V.QUOTA, 0, 855.4, "openai"),
    "free": _row(3, "free", V.OK, 11000, 1484.7, "varies"),
}


def _leave_what_a_round_leaves(out_dir, seats, nonce="CONSULT-A09929258A48"):
    """A real round leaves each OK seat's answer file and its key in the state folder; a resume
    reuses a row only when both are there (round 4, 2026-12-10)."""
    for row in seats.values():
        if row.get("verdict") == V.OK and row.get("file"):
            path = os.path.join(out_dir, row["file"])
            with io.open(path, "w", encoding="utf-8") as fh:
                fh.write("answer\n")
            row["sha256"] = C._file_sha256(path)   # what the round recorded it wrote
    C._write_json(C._round_secret_path(out_dir), {"nonce": nonce, "challenges": {}})
    # ...and its progress file names that key by hash (round 6: no hash, no reuse).
    import hashlib
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


class _Round(object):
    """A resumed round with the vendors removed: probes and seats are stubs, so nothing is
    dispatched and no quota is spent. `walled` probe as QUOTA; every other probe is OK."""

    def __init__(self, checkpoint, walled=()):
        self.d = tempfile.mkdtemp(prefix="consult-resume-")
        self.walled = set(walled)
        self.probed, self.ran = [], []
        self.brief = os.path.join(self.d, "00-BRIEF.md")
        with io.open(self.brief, "w", encoding="utf-8") as fh:
            fh.write("# brief\n\nreview the thing.\n")
        key = _leave_what_a_round_leaves(self.d, checkpoint)
        with io.open(os.path.join(self.d, C.CHECKPOINT), "w", encoding="utf-8") as fh:
            json.dump({"seats": checkpoint, "nonce": "CONSULT-A09929258A48", "nonce_sha256": key,
                       "updated": "2026-09-28T05:30:29Z",
                       "binding": C.round_binding(C.load_seats(), self.brief)}, fh)

    def run(self, requested):
        saved = (C.run_seat, C.build_challenge, C.probe, C.gateway_warning, C.record_health)
        h = self
        cfg = C.load_seats()

        def fake_probe(cfg_, name):
            h.probed.append(name)
            seat = cfg_["seats"][name]
            bad = name in h.walled
            return {"seat": name, "provider": seat["provider"], "display": seat["display"],
                    "verdict": V.QUOTA if bad else V.OK, "ok": not bad, "seconds": 1.0,
                    "reason": "stub", "attempts": 1, "first_attempt_verdict": None}

        def fake_run_seat(cfg_, name, brief_path, nonce, repo=None, challenge=None, **kw):
            h.ran.append(name)
            seat = cfg_["seats"][name]
            return {"seat": name, "provider": seat["provider"], "display": seat["display"],
                    "verdict": V.OK, "reason": "", "text": "x" * 12449, "chars": 12449,
                    "seconds": 415.1, "rc": 0, "raw_stdout": "", "stderr": "", "attempts": 1}
        try:
            C.run_seat = fake_run_seat
            C.build_challenge = lambda repo, nonce: None
            C.probe = fake_probe
            C.gateway_warning = lambda env=None: None
            C.record_health = lambda *a, **k: None
            manifest, _ = C.run_round(cfg, self.brief, self.d, requested=list(requested),
                                      resume=True)
            return manifest
        finally:
            (C.run_seat, C.build_challenge, C.probe, C.gateway_warning,
             C.record_health) = saved

    def close(self):
        shutil.rmtree(self.d, ignore_errors=True)


def _rows(manifest):
    return dict((s["seat"], s) for s in manifest["seats"])


def test_round62_resume_keeps_the_third_providers_row():
    """THE REPRODUCTION. Sol and Sol-via-Cursor are out of quota, so the Cursor account is
    walled and the third seat's re-probe is skipped. Its earlier OK answer must stay in ROUND.json."""
    r = _Round(dict(ROUND62), walled={"sol", "sol-cursor", "luna", "fable"})  # fable out too: since 2026-11-19 it is the first sol rung
    try:
        m = r.run(["sonnet", "sol", "free"])
        rows = _rows(m)
        assert "free" in rows, "free's OK row was dropped: ROUND.json names %s" % sorted(rows)
        assert rows["free"]["verdict"] == V.OK and rows["free"]["chars"] == 11000, rows["free"]
        assert rows["free"]["resumed"] is True, rows["free"]
        # the free pool is not a countable provider (countable_providers), so the row is kept
        # but the provider count is not inflated by it
        assert "varies" not in m["answered_providers"], m["answered_providers"]
        assert rows["opus"]["substituted_for"] == "sol", rows.get("opus")
    finally:
        r.close()


def test_a_resume_asking_for_fewer_seats_keeps_the_others():
    """`--resume --seats sol`: the seats not named again already answered, and must not vanish."""
    r = _Round(dict(ROUND62))
    try:
        m = r.run(["sol"])
        rows = _rows(m)
        assert set(rows) == {"sonnet", "sol", "free"}, sorted(rows)
        assert r.ran == ["sol"], r.ran
        assert sorted(m["answered_providers"]) == ["anthropic", "openai"], m
    finally:
        r.close()


def test_a_seat_that_already_answered_is_not_probed_again():
    """A probe can only evict an answered seat, or buy a substitute that re-reviews what it
    already reviewed (a walled third-seat probe would have dispatched a substitute)."""
    r = _Round(dict(ROUND62), walled={"free"})
    try:
        m = r.run(["sonnet", "sol", "free"])
        assert "sonnet" not in r.probed and "free" not in r.probed, r.probed
        assert r.ran == ["sol"], "only the seat without an answer may run: %s" % r.ran
        rows = _rows(m)
        assert set(rows) == {"sonnet", "sol", "free"}, sorted(rows)
        assert rows["free"].get("substituted_for") is None, rows["free"]
    finally:
        r.close()


def test_a_substitute_that_answered_is_reused_not_rerun():
    """That round resumed a SECOND time: opus answered for sol. Sol is asked for by name, so it
    is probed again -- a third provider is the point of resuming. Still walled, the ladder
    lands on opus, and opus's answer is reused: one row, nothing dispatched."""
    ck = dict(ROUND62)
    ck["opus"] = _row(2, "opus", V.OK, 12449, 415.1, "anthropic")
    r = _Round(ck, walled={"sol", "sol-cursor", "luna", "fable"})  # fable out too: since 2026-11-19 it is the first sol rung
    try:
        m = r.run(["sonnet", "sol", "free"])
        assert r.ran == [], r.ran
        assert "sonnet" not in r.probed and "free" not in r.probed, r.probed
        assert [s["seat"] for s in m["seats"]].count("opus") == 1, m["seats"]
        rows = _rows(m)
        assert rows["opus"]["substituted_for"] == "sol", rows["opus"]
        assert "sol" not in rows, "sol's QUOTA row is not an answer: %r" % rows.get("sol")
    finally:
        r.close()


def test_a_seat_back_from_quota_runs_and_the_substitute_is_kept():
    """Same checkpoint, but sol's quota has reset: sol runs, and opus's earlier answer for it
    stays in the round rather than being dropped for not being on this run's roster."""
    ck = dict(ROUND62)
    ck["opus"] = _row(2, "opus", V.OK, 12449, 415.1, "anthropic")
    r = _Round(ck)
    try:
        m = r.run(["sonnet", "sol", "free"])
        assert r.ran == ["sol"], r.ran
        assert set(_rows(m)) == {"sonnet", "sol", "free", "opus"}, sorted(_rows(m))
    finally:
        r.close()


def test_an_answered_seat_already_on_the_roster_is_not_added_twice():
    """`--seats sol,opus` after opus answered for sol: opus is asked by name, so sol's ladder may
    not take it (since 2026-11-12) and the `opus` ask reuses its answer -- one opus row. The
    named-ask rule itself is pinned by test_consult.py::test_a_named_seat_is_not_taken_as_* (K5)."""
    ck = {"sol": ROUND62["sol"], "opus": _row(2, "opus", V.OK, 12449, 415.1, "anthropic")}
    r = _Round(ck, walled={"sol", "sol-cursor", "luna", "fable"})  # fable out too: since 2026-11-19 it is the first sol rung
    try:
        m = r.run(["sol", "opus"])
        assert [s["seat"] for s in m["seats"]].count("opus") == 1, m["seats"]
    finally:
        r.close()


def test_an_answer_from_the_walled_billing_pool_is_kept_and_not_reprobed():
    """The real mechanism: the answered third seat shared a billing pool with the walled
    one (grok on Cursor's account then), so a re-probe would have been SKIPPED_SAME_BILLING and the
    answer evicted. Today's same-pool pair is sol + luna (ChatGPT). Luna answered before the wall;
    the resume must keep its row, once, without probing or re-running it. (Sonnet, consult
    2026-10-06-bundle-ship finding 10: the agy fixture above has its own billing.)"""
    ck = {"sonnet": ROUND62["sonnet"], "sol": ROUND62["sol"],
          "luna": _row(3, "luna", V.OK, 9100, 812.0, "openai")}
    r = _Round(ck, walled={"sol", "luna"})
    try:
        m = r.run(["sonnet", "sol", "luna"])
        seats = [s["seat"] for s in m["seats"]]
        assert seats.count("luna") == 1, seats
        row = _rows(m)["luna"]
        assert row["verdict"] == V.OK and row["chars"] == 9100 and row["resumed"] is True, row
        assert "luna" not in r.probed and "luna" not in r.ran, (r.probed, r.ran)
        assert "openai" in m["answered_providers"], m["answered_providers"]
    finally:
        r.close()


def test_only_ok_rows_are_merged():
    """THE CONTROL. A seat that failed before and is not re-run this time has no answer to
    keep; publishing its old row as part of the merged round would count a refusal."""
    r = _Round(dict(ROUND62))
    try:
        m = r.run(["sonnet"])
        rows = _rows(m)
        assert "sol" not in rows, rows.get("sol")
        assert set(rows) == {"sonnet", "free"}, sorted(rows)
    finally:
        r.close()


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
