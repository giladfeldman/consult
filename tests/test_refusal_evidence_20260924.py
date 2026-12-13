"""A refusal verdict must come from the refusal that ENDED the run, must carry its evidence, and
a seat that fails the pre-round probe must leave a record like any other seat.

THE DEFECT, measured on a real round (2026-09-18, `02-sol.REFUSAL.txt`):

    verdict: TRUST
    reason: matched 'Not inside a trusted directory' in stderr (codex exec, ...)

...on a seat that had worked for 574 s and whose stderr ENDS in

    ERROR: You've hit your usage limit. ... try again at Sep 19th, 2026 11:30 AM.
    tokens used
    127,137

The record's stderr contains no trust string at all. `codex exec` echoes every command it runs
and that command's output into stderr; the seat had read source code that quotes the trust
refusal, and `_refusal_in` treated stderr as "always trusted -- the CLI's own channel", took the
first pattern in table order, and filed a quota wall as a trust refusal. TRUST is repairable, so
the dispatcher retried with `--trust` against an exhausted quota instead of taking the
substitution ladder. The record kept only the last 2,000 chars of stderr, so the text the
verdict was based on was not in the record that reported it.

SECOND HALF, same round: `grok`, `grok-fast`, `gemini`, `kimi`, `glm` and `agy` failed the
pre-round PROBE. `consult.py` wrote a REFUSAL only for seats it DISPATCHED, so the manifest
said "2 seat(s)" where seven had been tried; the running session transcribed the probe lines
into hand-written REFUSAL files to make the record honest.

Run: python -m pytest -q test_refusal_evidence_20260924.py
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

CODEX = {"cli": "codex", "output_format": "text", "provider": "openai"}

ECHOED_SOURCE = (
    "exec\n\"powershell\" -Command 'Get-Content standards/tools/consult_gate.py' in C:\\repo\n"
    " succeeded in 812ms:\n"
    "    # codex refuses outside a repo: 'Not inside a trusted directory and\n"
    "    # --skip-git-repo-check was not specified.'\n"
    "    TRUST_PATTERNS = ['Not inside a trusted directory']\n"
) * 3
USAGE_WALL = (
    "ERROR: You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), "
    "visit https://chatgpt.com/codex/settings/usage to purchase more credits or try again at "
    "Sep 19th, 2026 11:30 AM.\ntokens used\n127,137\n")


# ------------------------------------------------------------------ (a) the verdict

def test_a_usage_wall_after_echoed_source_is_quota_not_trust():
    stderr = ("OpenAI Codex v0.1\n--------\nworkdir: C:\\repo\n" + ECHOED_SOURCE
              + "x" * 3000 + "\n" + USAGE_WALL)
    r = V.classify(CODEX, "", stderr, returncode=1)
    assert r["verdict"] == V.QUOTA, (r["verdict"], r["reason"])


def test_control_a_bare_codex_trust_refusal_is_still_trust():
    """Two-sided: the real refusal, which is the whole of stderr, must keep its verdict."""
    stderr = "Not inside a trusted directory and --skip-git-repo-check was not specified.\n"
    r = V.classify(CODEX, "", stderr, returncode=1)
    assert r["verdict"] == V.TRUST, (r["verdict"], r["reason"])


def test_control_a_trust_refusal_after_an_echoed_429_is_still_trust():
    """Position decides, not table order -- in both directions."""
    stderr = "note: retrying after 429 from MCP\n" + "y" * 500 + \
             "\nNot inside a trusted directory and --skip-git-repo-check was not specified.\n"
    r = V.classify(CODEX, "", stderr, returncode=1)
    assert r["verdict"] == V.TRUST, (r["verdict"], r["reason"])


# ------------------------------------------------------------------ (b) the evidence

def test_the_refusal_record_quotes_the_text_the_verdict_matched():
    stderr = ("Not inside a trusted directory and --skip-git-repo-check was not specified.\n"
              + "z" * 5000 + "\n")   # the match falls outside the stored stderr tail
    r = V.classify(CODEX, "", stderr, returncode=1)
    assert r["verdict"] == V.TRUST
    ev = r.get("refusal_evidence") or ""
    assert "Not inside a trusted directory" in ev, ev
    d = tempfile.mkdtemp(prefix="consult-evidence-")
    try:
        res = dict(r, seat="sol", provider="openai", seconds=574.0, rc=1,
                   raw_stdout="", stderr=stderr[-2000:])
        C.write_seat_result(d, 2, res)
        body = io.open(os.path.join(d, "02-sol.REFUSAL.txt"), encoding="utf-8").read()
        assert "evidence:" in body and "Not inside a trusted directory" in body, body[:600]
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ------------------------------------------------------------------ (c) probe failures

def _run_round_with_probe_failures():
    """sonnet probes OK; `sol` and every rung of its ladder but the last fail the probe.
    (Was the grok ladder until the Cursor seats were removed 2026-10-03.)"""
    cfg = C.load_seats()
    ladder = [s for s in cfg["substitution"]["sol"] if s in cfg["seats"]]
    floor = ladder[-1]
    failing = ["sol"] + ladder[:-1]
    d = tempfile.mkdtemp(prefix="consult-probefail-")
    brief = os.path.join(tempfile.mkdtemp(prefix="consult-probebrief-"), "brief.md")
    io.open(brief, "w", encoding="utf-8").write("# brief\n\nreview the thing.\n")
    saved = (C.run_seat, C.build_challenge, C.probe, C.gateway_warning)

    def fake_probe(cfg_, name):
        bad = name in failing
        return {"seat": name, "provider": cfg_["seats"][name]["provider"],
                "display": name, "verdict": V.CRASHED if bad else V.OK, "ok": not bad,
                "seconds": 3.0, "attempts": 2 if bad else 1,
                "first_attempt_verdict": V.CRASHED if bad else V.OK,
                "reason": ("exit 1 with 0 chars; stderr: codex failed to start"
                           if bad else "answered in 3.0s"),
                "stderr": "codex: failed to start" if bad else ""}

    def fake_run_seat(cfg_, name, brief_path, nonce, repo=None, challenge=None, **kw):
        return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
                "verdict": V.OK, "reason": "", "text": "x" * 900, "chars": 900,
                "seconds": 5.0, "rc": 0, "raw_stdout": "", "stderr": "", "attempts": 1}
    try:
        C.run_seat, C.probe = fake_run_seat, fake_probe
        C.build_challenge = lambda repo, nonce: None
        C.gateway_warning = lambda env=None: None
        manifest, _ = C.run_round(cfg, brief, d, requested=["sonnet", "sol"],
                                  nonce="CONSULT-TESTPROBEFAIL")
    finally:
        (C.run_seat, C.build_challenge, C.probe, C.gateway_warning) = saved
    return d, manifest, failing, floor


def test_a_seat_that_fails_the_probe_leaves_a_refusal_record():
    d, manifest, failing, _floor = _run_round_with_probe_failures()
    try:
        for name in failing:
            p = os.path.join(d, "probe-%s.REFUSAL.txt" % name)
            assert os.path.isfile(p), "no record for probe failure %s: %s" % (name, os.listdir(d))
            body = io.open(p, encoding="utf-8").read()
            assert "verdict: CRASHED" in body and "codex" in body, body
        assert not os.path.exists(os.path.join(d, "probe-sonnet.REFUSAL.txt"))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_the_manifest_counts_every_seat_attempted_not_only_those_dispatched():
    d, manifest, failing, floor = _run_round_with_probe_failures()
    try:
        assert manifest["seats_attempted"] == 2 + len(failing), manifest.get("seats_attempted")
        assert sorted(manifest["probe_refusals"]) == sorted(failing), manifest["probe_refusals"]
        assert "attempted" in manifest["label"] and "failed the pre-round probe" in manifest["label"], \
            manifest["label"]
        on_disk = json.load(io.open(os.path.join(d, "ROUND.json"), encoding="utf-8"))
        assert on_disk["seats_attempted"] == manifest["seats_attempted"]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_probe_refusal_from_a_previous_round_is_archived():
    d = tempfile.mkdtemp(prefix="consult-probe-arch-")
    try:
        io.open(os.path.join(d, "probe-grok.REFUSAL.txt"), "w", encoding="utf-8").write("x")
        assert C.brief_named_files("see probe-grok.REFUSAL.txt", d) == set()
        dest, _ = C.clear_round_dir(d)
        assert os.path.isfile(os.path.join(dest, "probe-grok.REFUSAL.txt"))
    finally:
        shutil.rmtree(d, ignore_errors=True)
