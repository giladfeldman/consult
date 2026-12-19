"""ROUND.json can contradict the ROUND-PROGRESS.json and the seat file it names.

THE RECORDED EVENT, 2026-08-25, in
a pilot round's output folder:

    ROUND.json          sonnet  OK  9504 chars  243.3s  resumed: true
    ROUND-PROGRESS.json sonnet  OK  6952 chars  182.7s
    01-sonnet.md header sonnet  OK              182.7s

Sol and grok (now modelled as haiku; Cursor seats removed 2026-10-03) reconcile exactly; only the RESUMED row disagrees. And the archived
`_archive-01/_round.log` from the PREVIOUS round in that same directory reads:

    OK  sonnet  anthropic  OK  243.3s  9504 chars

-- so the manifest row is that earlier round's result, verbatim, published as this one's.

THE MECHANISM, which is what this suite pins. `run_round` reads the checkpoint ONCE, at
round start, into `done`. A resumed row is `dict(prior, ..., resumed=True)` -- a copy of
that snapshot. The round then spends ten minutes writing a NEW checkpoint and new seat
files, and at the end builds ROUND.json from `results`, whose resumed rows are still the
snapshot. Nothing ever compares the two.

WHY IT MATTERS MORE THAN THE NUMBERS. ROUND.json is the artifact a reader trusts most: it
is the one file that claims to say what the round did, and a triage session reads it instead
of the seat files precisely because it is the summary. A wrong `chars` there is a wrong
claim about how much review a vendor produced -- the exact "silently wrong value reaching a
published artifact with no test failing" this whole skill exists to prevent, occurring in
the skill's own output.

The fix is not to make the snapshot fresher -- any snapshot can go stale, and the next cause
will be different from this one. It is to RECONCILE at write time against the checkpoint on
disk, adopt the on-disk value, and record that it happened.

Run: python test_manifest_20260825.py     Mutations: bash mutate.sh --manifest
"""

import io
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C
import validate_output as V


def _seat_row(idx, seat, chars, seconds, verdict=V.OK):
    return {"idx": idx, "verdict": verdict, "provider": {"sonnet": "anthropic",
                                                         "sol": "openai"}.get(seat, "anthropic"),
            "chars": chars, "seconds": seconds, "attempts": 1,
            "file": "%02d-%s.md" % (idx, seat), "reason": "", "challenge": None,
            "served_provider": None}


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


class _Harness(object):
    """A round with the vendors removed. `run_seat` is replaced, so nothing is dispatched and
    no quota is spent -- what is under test is the bookkeeping, not the models."""

    def __init__(self, stale, fresh_runs):
        self.d = tempfile.mkdtemp(prefix="consult-manifest-")
        self.stale = stale              # what the checkpoint says at round start
        self.fresh_runs = fresh_runs    # seat -> (chars, seconds) for seats that really run
        self.brief = os.path.join(self.d, "brief.md")
        with io.open(self.brief, "w", encoding="utf-8") as fh:
            fh.write("# brief\n\nreview the thing.\n")

    def write_checkpoint(self, seats):
        key = _leave_what_a_round_leaves(self.d, seats)
        with io.open(os.path.join(self.d, C.CHECKPOINT), "w", encoding="utf-8") as fh:
            json.dump({"seats": seats, "updated": "2026-08-25T14:00:00Z", "nonce_sha256": key,
                       "binding": C.round_binding(C.load_seats(), self.brief)}, fh)

    def run(self, roster=("sonnet", "sol", "haiku"), stale_snapshot=None):
        """`stale_snapshot`, when given, is what `run_round` READS at round start, while the
        file on disk keeps whatever `write_checkpoint` put there.

        This models the defect directly rather than racing two threads to produce it. The
        first attempt hooked `checkpoint_seat` and rewrote the file mid-round; the seats are
        stubs and finish instantly, so which write landed last was a coin toss and the test
        passed for the wrong reason twice. A fixture that only sometimes constructs the
        condition is worse than none -- it reports green from a race, not from a guard."""
        saved = (C.run_seat, C.build_challenge, C.probe, C.gateway_warning,
                 C.load_checkpoint)
        h = self
        # The snapshot was taken of the same answer files: it carries their digests too.
        for _r in (stale_snapshot or {}).values():
            _p = os.path.join(self.d, _r.get("file") or "-")
            if _r.get("verdict") == V.OK and os.path.isfile(_p):
                _r.setdefault("sha256", C._file_sha256(_p))

        def fake_run_seat(cfg, name, brief_path, nonce, repo=None, challenge=None, **kw):
            chars, secs = h.fresh_runs[name]
            return {"seat": name, "provider": _seat_row(0, name, 0, 0)["provider"],
                    "display": name, "verdict": V.OK, "reason": "", "text": "x" * chars,
                    "chars": chars, "seconds": secs, "rc": 0, "raw_stdout": "", "stderr": "",
                    "attempts": 1}
        real_load = C.load_checkpoint
        try:
            if stale_snapshot is not None:
                # STALE ON THE FIRST READ ONLY. `run_round` reads the checkpoint at round
                # start (into `done`) and must read it AGAIN before publishing; patching
                # every call would hand the fix the same stale data and the test would fail
                # for a reason that has nothing to do with the guard.
                calls = {"n": 0}

                def _load(out_dir, *a, **k):
                    calls["n"] += 1
                    if calls["n"] == 1:
                        return dict(stale_snapshot)
                    return real_load(out_dir, *a, **k)
                C.load_checkpoint = _load
            C.run_seat = fake_run_seat
            C.build_challenge = lambda repo, nonce: None
            C.probe = lambda cfg, name: {"seat": name, "provider": "x", "display": name,
                                         "verdict": V.OK, "ok": True, "seconds": 1.0,
                                         "reason": "stub", "attempts": 1,
                                         "first_attempt_verdict": None}
            C.gateway_warning = lambda env=None: None
            cfg = C.load_seats()
            manifest, _ = C.run_round(cfg, self.brief, self.d, requested=list(roster),
                                      nonce="CONSULT-TESTTESTTEST", resume=True)
            return manifest
        finally:
            (C.run_seat, C.build_challenge, C.probe, C.gateway_warning,
             C.load_checkpoint) = saved

    def progress(self):
        with io.open(os.path.join(self.d, C.CHECKPOINT), encoding="utf-8") as fh:
            return json.load(fh)["seats"]

    def close(self):
        shutil.rmtree(self.d, ignore_errors=True)


def test_a_resumed_row_matches_the_checkpoint_it_claims_to_report():
    """THE REPRODUCTION. The checkpoint is rewritten underneath the round while it runs --
    which is what a second round sharing the `--out-dir` does, and what the archived log
    shows happened. The manifest must publish what is ON DISK, not the snapshot it read ten
    minutes earlier."""
    h = _Harness(stale=None, fresh_runs={"sol": (8271, 244.7), "haiku": (17967, 292.2)})
    try:
        # ON DISK: what this round actually produced -- and what 01-sonnet.md agrees with.
        h.write_checkpoint({"sonnet": _seat_row(1, "sonnet", 6952, 182.7)})
        # IN THE ROUND'S HAND: the snapshot it read at start, now superseded. In the live
        # case this was the PREVIOUS round's result for the same seat in the same directory.
        manifest = h.run(stale_snapshot={"sonnet": _seat_row(1, "sonnet", 9504, 243.3)})

        row = [s for s in manifest["seats"] if s["seat"] == "sonnet"][0]
        disk = h.progress()["sonnet"]
        assert row["chars"] == disk["chars"], (
            "ROUND.json says %s chars, ROUND-PROGRESS.json says %s -- the manifest is "
            "publishing a stale snapshot as this round's result"
            % (row["chars"], disk["chars"]))
        assert abs((row["seconds"] or 0) - disk["seconds"]) < 0.01, (row["seconds"],
                                                                     disk["seconds"])
    finally:
        h.close()


def test_the_reconciliation_is_recorded_not_silent():
    """Adopting the on-disk value quietly would swap one unexplained number for another. The
    round must say that it happened, and the manifest must carry it, or the next person to
    see a discrepancy starts this investigation over from the archived log."""
    h = _Harness(stale=None, fresh_runs={"sol": (8271, 244.7), "haiku": (17967, 292.2)})
    try:
        h.write_checkpoint({"sonnet": _seat_row(1, "sonnet", 6952, 182.7)})
        manifest = h.run(stale_snapshot={"sonnet": _seat_row(1, "sonnet", 9504, 243.3)})
        rec = manifest.get("reconciled")
        assert rec, "the manifest does not record that a resumed row was corrected"
        assert any(r.get("seat") == "sonnet" for r in rec), rec
        assert any("9504" in json.dumps(r) for r in rec), (
            "the superseded value must be kept -- it is the evidence that this happened")
    finally:
        h.close()


def test_a_clean_round_records_no_reconciliation():
    """THE FALSE-RED CONTROL. A round whose checkpoint never changes underneath must report
    nothing. A field that is always populated says nothing when it is populated."""
    h = _Harness(stale=None, fresh_runs={"sol": (8271, 244.7), "haiku": (17967, 292.2)})
    try:
        h.write_checkpoint({"sonnet": _seat_row(1, "sonnet", 6952, 182.7)})
        manifest = h.run()
        assert not manifest.get("reconciled"), manifest.get("reconciled")
        row = [s for s in manifest["seats"] if s["seat"] == "sonnet"][0]
        assert row["chars"] == 6952 and row["resumed"] is True, row
    finally:
        h.close()


def test_seats_that_actually_ran_are_untouched():
    """Only RESUMED rows come from the snapshot. A seat that ran in this round is its own
    authority and must not be rewritten from the checkpoint -- that would invert the fix."""
    h = _Harness(stale=None, fresh_runs={"sol": (8271, 244.7), "haiku": (17967, 292.2)})
    try:
        h.write_checkpoint({"sonnet": _seat_row(1, "sonnet", 6952, 182.7)})
        manifest = h.run()
        for name, (chars, secs) in h.fresh_runs.items():
            row = [s for s in manifest["seats"] if s["seat"] == name][0]
            assert row["chars"] == chars and abs(row["seconds"] - secs) < 0.01, row
            assert not row.get("resumed"), row
    finally:
        h.close()


def test_a_seat_that_ran_is_not_rewritten_from_a_corrupted_checkpoint():
    """THE INVERSE OF THE FIX, and the code claims it in a comment ("a seat that RAN is its
    own authority"), so it needs a test. If another round overwrites a seat's checkpoint
    entry after it answered, the manifest must still report what THIS round's dispatch
    returned -- reconciling everything would turn the repair into the same defect pointed
    the other way.

    Two seats, so only one dispatches and the checkpoint hook is deterministic; with three
    the stubs finish instantly and which write lands last is a race."""
    h = _Harness(stale=None, fresh_runs={"sol": (8271, 244.7)})
    try:
        h.write_checkpoint({"sonnet": _seat_row(1, "sonnet", 6952, 182.7)})
        real_ckpt = C.checkpoint_seat

        def corrupt_after(out_dir, idx, res, **kw):
            real_ckpt(out_dir, idx, res, **kw)
            p = os.path.join(out_dir, C.CHECKPOINT)
            data = json.load(io.open(p, encoding="utf-8"))
            data["seats"]["sol"] = _seat_row(2, "sol", 111, 1.1)   # another round's write
            json.dump(data, io.open(p, "w", encoding="utf-8"))
        C.checkpoint_seat = corrupt_after
        try:
            manifest = h.run(roster=("sonnet", "sol"))
        finally:
            C.checkpoint_seat = real_ckpt
        row = [s for s in manifest["seats"] if s["seat"] == "sol"][0]
        assert row["chars"] == 8271, (
            "a seat that ran was overwritten from the checkpoint: %r" % row)
        assert not manifest.get("reconciled"), manifest.get("reconciled")
    finally:
        h.close()


def test_a_resumed_seat_missing_from_the_checkpoint_is_left_alone():
    """If the checkpoint entry has vanished there is nothing to reconcile against, and
    guessing would be worse than the snapshot. It must not crash, and must not blank the
    row."""
    h = _Harness(stale=None, fresh_runs={"sol": (8271, 244.7), "haiku": (17967, 292.2)})
    try:
        h.write_checkpoint({})          # the entry is simply not there to reconcile against
        stale = {"sonnet": _seat_row(1, "sonnet", 9504, 243.3)}
        _leave_what_a_round_leaves(h.d, stale)   # its answer file is still on disk
        manifest = h.run(stale_snapshot=stale)
        row = [s for s in manifest["seats"] if s["seat"] == "sonnet"][0]
        assert row["chars"] == 9504, row
    finally:
        h.close()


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
