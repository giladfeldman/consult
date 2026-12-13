"""Regression tests for the false-green gate.

EVERY test here was watched FAIL against a deliberately broken validator before being
recorded as passing (see the bottom of this file for the mutations used). A test authored
after the fix that merely re-asserts current behaviour proves nothing.

Each case cites the real incident it encodes, with the date and the CLI. If you add a case,
add the incident too -- a pattern with no source is a guess, and a guess that over-matches
turns a real review into a false refusal.

Run:  python -m pytest test_validate_output.py -q
  or: python test_validate_output.py        (no pytest needed)
"""
import io
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import validate_output as V

CLAUDE = {"cli": "claude", "output_format": "text", "plan_file_trap": True}
CODEX = {"cli": "codex", "output_format": "text"}
CURSOR = {"cli": "cursor-agent", "output_format": "json",
          "json_result_field": "result", "json_session_field": "session_id"}
OPENCODE = {"cli": "opencode", "output_format": "json-stream"}

REVIEW = ("Findings:\n1. standards/tools/redline.py:88 -- the anchor is a substring, so a "
          "correction lands on the first match, which can be a CORRECT earlier instance. "
          "Failure: author accepts a tracked change against the wrong number.\n")
assert len(REVIEW) > V.MIN_REVIEW_CHARS


# --- the whole point: a real review passes -------------------------------------------

def test_a_real_review_is_ok():
    r = V.classify(CODEX, REVIEW)
    assert r["verdict"] == V.OK, r


def test_a_real_review_with_the_nonce_is_ok():
    r = V.classify(CODEX, REVIEW + "\nnonce: QUOKKA-7731-VELLUM\n", nonce="QUOKKA-7731-VELLUM")
    assert r["verdict"] == V.OK, r


def test_findings_zero_is_a_legitimate_result():
    """`findings: 0` is a real outcome and must NOT be refused -- only an absent or empty
    OUTPUT is refused. Refusing "found nothing" is how a gate stops meaning anything."""
    text = ("I read standards/tools/redline.py, merge_edits.py and consult_gate.py end to "
            "end, looking for paths that emit a tracked change without checking the anchor "
            "occurrence. I found no defect of that class in this diff.")
    r = V.classify(CODEX, text)
    assert r["verdict"] == V.OK, r


# --- every measured false green ------------------------------------------------------

def test_codex_untrusted_directory_is_trust_not_empty():
    """codex exec outside a repo without --skip-git-repo-check: 32 chars, exit 0."""
    r = V.classify(CODEX, "Not inside a trusted directory", returncode=0)
    assert r["verdict"] == V.TRUST, r
    assert r["repairable"] is True


def test_cursor_first_call_workspace_trust():
    r = V.classify(CURSOR, '{"type":"result","result":"Workspace Trust Required. To proceed, pass --trust"}')
    assert r["verdict"] == V.TRUST, r


def test_codex_unauthenticated_is_auth_not_empty():
    """`Not logged in` is 13 chars. The length gate would call it EMPTY; the pattern gate
    must win so the repair is 'log in', not 'the model found nothing'."""
    r = V.classify(CODEX, "Not logged in")
    assert r["verdict"] == V.AUTH, r


def test_cursor_auth_lapsed_midsession_2026_08_20():
    """The Cursor CLI lost auth mid-round and answered with a 0-byte file, exit 0. The
    round was recorded INCOMPLETE; that hour bought two defects nothing else found."""
    r = V.classify(CURSOR, "", stderr="Authentication required. Please run 'agent login' first")
    assert r["verdict"] == V.AUTH, r


def test_zero_bytes_exit_zero_is_never_ok():
    for seat in (CODEX, CLAUDE, CURSOR, OPENCODE):
        r = V.classify(seat, "", returncode=0, plans_dir=os.devnull)
        assert r["verdict"] != V.OK, (seat, r)


def test_claude_permission_warnings_only_2026_08_20():
    """Sonnet's first run that day returned 8 permission warnings and nothing else. That is
    not 'found nothing'."""
    out = "\n".join(["Warning: tool use Read was not permitted"] * 8)
    r = V.classify(CLAUDE, out, plans_dir=os.devnull)
    assert r["verdict"] == V.EMPTY, r


def test_long_prompt_on_stdin_argument_list_too_long():
    """claude --print \"$(cat prompt)\" dies at ~70 KB. Passing the brief as a FILE is the fix."""
    r = V.classify(CLAUDE, "", stderr="bash: /c/…/claude: Argument list too long",
                   returncode=126, plans_dir=os.devnull)
    assert r["verdict"] == V.PROMPT_TOO_LONG, r


def test_cursor_narration_only_is_resumable_2026_08_19():
    """636s, 34,574 output tokens, and `result` held only the reasoning trace. The session
    id is the recovery path -- which is why --output-format json is mandatory."""
    payload = ('{"type":"result","result":"I\'ll read the brief first, then report.",'
               '"session_id":"30039d86-72d2-4ae7-b4da-36bd690cafd5"}')
    r = V.classify(CURSOR, payload, nonce="QUOKKA-7731")
    assert r["verdict"] == V.NARRATION_ONLY, r
    assert r["resumable"] is True, r
    assert r["session_id"] == "30039d86-72d2-4ae7-b4da-36bd690cafd5"


def test_text_mode_discards_the_session_id_so_nothing_is_resumable():
    """The same failure in --output-format text leaves nothing to resume. This is the
    argument for always using json, and the test that would catch a regression to text."""
    r = V.classify({"cli": "cursor-agent", "output_format": "text"}, "\n", nonce="Q-7731")
    assert r["verdict"] in (V.EMPTY, V.NARRATION_ONLY), r
    assert r["resumable"] is False, r


def test_gemini_dead_tier_is_not_repairable():
    r = V.classify({"cli": "gemini", "output_format": "text"}, "",
                   stderr="IneligibleTierError: This client is no longer supported")
    assert r["verdict"] == V.DEAD_TIER, r
    assert r["repairable"] is False
    assert r["verdict"] in V.NEEDS_USER


def test_opencode_free_tier_quota():
    r = V.classify(OPENCODE, "", stderr="429 FreeUsageLimitError")
    assert r["verdict"] == V.QUOTA, r
    assert r["repairable"] is False


def test_quota_beats_length_so_a_long_quota_message_is_not_a_review():
    long_quota = ("You have exceeded your current quota for this billing period. " * 6)
    assert len(long_quota) > V.MIN_REVIEW_CHARS
    r = V.classify(CODEX, long_quota)
    assert r["verdict"] == V.QUOTA, r


# --- the nonce: the only probe a model cannot fake ------------------------------------

def test_fabricated_review_without_the_nonce_is_refused():
    """With tools denied a model FABRICATES plausible file content rather than refusing.
    A long, well-formed, entirely invented review must NOT pass."""
    r = V.classify(CODEX, REVIEW, nonce="QUOKKA-7731-VELLUM")
    assert r["verdict"] == V.NONCE_MISSING, r


def test_no_nonce_requested_means_no_nonce_check():
    r = V.classify(CODEX, REVIEW, nonce=None)
    assert r["verdict"] == V.OK, r


# --- the plan-file trap ---------------------------------------------------------------

def _plans_dir_with(report, name="some-slug.md"):
    d = tempfile.mkdtemp(prefix="consult-plans-")
    p = os.path.join(d, name)
    with io.open(p, "w", encoding="utf-8") as fh:
        fh.write(report)
    os.utime(p, None)
    return d, p


def test_fable_plan_file_is_recovered_by_path_in_stdout():
    """2026-08-16: stdout 955 bytes, the real report 20 KB in a `<slug>.md` file in Claude Code's plans folder.
    13 findings sat unread for hours."""
    big = REVIEW * 40
    d, p = _plans_dir_with(big)
    stdout = "I wrote the full review to %s -- see there for the findings." % p
    r = V.classify(CLAUDE, stdout, started_at=time.time() - 60, plans_dir=d)
    assert r["verdict"] == V.OK, r
    assert r.get("plan_file") == os.path.abspath(p), r
    assert "standards/tools/redline.py:88" in r["text"]


def test_plan_file_recovered_even_when_stdout_never_names_it():
    """listing Claude Code's plans folder, newest first, right after the run is the second half of the recipe --
    two of four consults that day returned a summary that did NOT name the file."""
    big = REVIEW * 40
    d, p = _plans_dir_with(big)
    r = V.classify(CLAUDE, "Done.", started_at=time.time() - 60, plans_dir=d)
    assert r["verdict"] == V.OK, r
    assert r.get("plan_file") == os.path.abspath(p), r


def test_a_stale_plan_file_from_another_session_is_not_adopted():
    """Without the started_at floor, the newest plan file from an UNRELATED session would be
    adopted as this seat's answer -- a fabricated review with a real file behind it."""
    d, p = _plans_dir_with(REVIEW * 40)
    os.utime(p, (time.time() - 86400, time.time() - 86400))
    r = V.classify(CLAUDE, "Done.", started_at=time.time() - 60, plans_dir=d)
    assert r["verdict"] == V.EMPTY, r
    assert "plan_file" not in r


# --- wrapper parsing ------------------------------------------------------------------

def test_cursor_json_result_is_extracted():
    import json as _j
    payload = _j.dumps({"type": "result", "result": REVIEW, "session_id": "abc"})
    r = V.classify(CURSOR, payload)
    assert r["verdict"] == V.OK, r
    assert r["text"].startswith("Findings:")


def test_unparseable_json_still_classifies_the_refusal_inside_it():
    """A malformed wrapper must not swallow the refusal string -- otherwise a broken CLI
    upgrade silently downgrades every seat to EMPTY and hides the real cause."""
    r = V.classify(CURSOR, "{not json at all... Not logged in")
    assert r["verdict"] == V.AUTH, r


def test_opencode_stream_events_are_joined():
    import json as _j
    lines = [_j.dumps({"type": "text", "text": chunk})
             for chunk in (REVIEW[:60], REVIEW[60:])]
    r = V.classify(OPENCODE, "\n".join(lines))
    assert r["verdict"] == V.OK, r
    assert "redline.py:88" in r["text"]


def test_timeout_is_its_own_verdict():
    r = V.classify(CODEX, REVIEW, timed_out=True)
    assert r["verdict"] == V.TIMEOUT, r


def test_classify_never_raises_on_garbage():
    for bad in (None, "", "\x00\xff", "{", "[]", "null"):
        for seat in (CODEX, CURSOR, OPENCODE, CLAUDE, {}):
            V.classify(seat, bad, plans_dir=os.devnull)


# --- MUTATIONS USED TO WATCH THESE TESTS FAIL (2026-08-22) ----------------------------
# Each was applied to validate_output.py, the suite run (red), then reverted (green):
#   M1  finish() returns without setting the verdict          -> 16 failed
#   M2  neuter the _COMPILED refusal-pattern loop             -> 9 failed (AUTH/TRUST -> EMPTY)
#   M3  drop the `nonce and nonce not in text` check          -> 1 failed (fabricated review passes)
#   M4  drop the started_at floor in find_plan_file()         -> 1 failed (stale plan adopted)
#   M5  skip _strip_noise, test `text == ""` only             -> 1 failed (warnings-only -> OK)
#   M6  do not extract cursor's `result` field                -> 2 failed
# Measured 2026-08-22 by copying both files to a scratch dir, applying the mutation there,
# and running the suite. Reproduce with: bin/mutate.sh
# Re-run any mutation before trusting a change to this module.

if __name__ == "__main__":
    # The runner must survive printing a mutant's mojibake. Without this, a
    # UnicodeEncodeError under cp1252 kills the run and the suite reports NOTHING --
    # which reads exactly like a pass to any caller checking only the exit code.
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
            print("FAIL %s\n     %s" % (name, str(e)[:400]))
        except Exception as e:
            fails += 1
            print("ERR  %s\n     %r" % (name, e))
    print("\n%d failure(s)" % fails)
    sys.exit(1 if fails else 0)


# --- cursor's quota wall, measured 2026-09-17 -----------------------------------------

#: VERBATIM from a real round, seat `grok`, 731.4s, exit 1, 0 chars.
#: PowerShell wraps a native command's stderr, so the vendor's own words arrive inside a
#: NativeCommandError envelope.
CURSOR_OUT_OF_USAGE = (
    "cursor-agent.CMD : ActionRequiredError: Increase limits for faster responses "
    "You're out of usage. Switch to Auto, or \r\nask your admin to increase your limit "
    "to continue.\r\nAt C:\\home\\example\\AppData\\Local\\Temp\\consult-ps-rb2ckk16\\"
    "run.ps1:5 char:1\r\n+ & 'C:\\home\\example\\AppData\\Local\\cursor-agent\\"
    "cursor-agent.CMD' @a 1>  ...\r\n    + CategoryInfo          : NotSpecified: "
    "(ActionRequiredE...it to continue.:String) [], RemoteException\r\n"
)


def test_cursor_out_of_usage_is_QUOTA_and_not_CRASHED():
    """A QUOTA WALL FILED AS `CRASHED` COSTS THE SEAT TWICE OVER.

    Measured 2026-09-17: `cursor-agent` walled 731s into a round and returned exit 1 with
    0 chars. No pattern matched, so it fell through to `CRASHED` — and `CRASHED` is in
    `TRANSIENT`, so the round spent a SECOND attempt against an exhausted quota
    (`attempts: 2` in that round's manifest), while `QUOTA` is in `NEEDS_USER` and would
    have sent the roster down the substitution ladder to a different vendor.

    The round ended `2 seat(s) - 1 provider(s) [anthropic] DEGRADED`. Sol was independently
    walled, so this misclassification is exactly what stood between that round and a second
    provider. `a-quota-is-not-an-unreachable-host` — and the mirror: a quota is not a crash.

    The existing `(usage|rate|quota) limit` pattern cannot match: Cursor writes "out of
    usage" and "increase your limit" as separate phrases, never adjacent.
    """
    r = V.classify({"cli": "cursor-agent", "output_format": "json"}, "",
                   stderr=CURSOR_OUT_OF_USAGE)
    assert r["verdict"] == V.QUOTA, r
    assert r["verdict"] in V.NEEDS_USER, "a quota wall must reach the substitution ladder"
    assert r["verdict"] not in V.TRANSIENT, "retrying an exhausted quota buys nothing"
    assert r["repairable"] is False


def test_the_old_pattern_really_could_not_match_it():
    """THE TWO-SIDED HALF. If `(usage|rate|quota) limit` had matched, the fix above would
    be decoration and the real cause would still be unfound."""
    import re as _re
    assert _re.search(r"(usage|rate|quota) limit", CURSOR_OUT_OF_USAGE, _re.I) is None
    assert "out of usage" in CURSOR_OUT_OF_USAGE
