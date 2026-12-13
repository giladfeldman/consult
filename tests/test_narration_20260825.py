"""Regression suite for the 2026-08-25 grok-fast CHALLENGE_MISSED.

WHAT HAPPENED. A seat worked 578.9s, consumed 146,541 input + 1,176,064 cache-read tokens
and reported 53,242 output tokens -- and the CLI returned 741 characters, all of them the
reasoning trace ("I'll read X first...", "I'll open Y next...").  The round refused it as
CHALLENGE_MISSED with the reason "no evidence this seat opened them".

WHETHER THAT SEAT READ THE FILES IS NOT SETTLED, AND THIS SUITE DOES NOT ASSERT IT. A peer
session recorded the event as a true catch -- a fabrication caught by proof-of-reading. The
evidence runs both ways and none of it is conclusive:

  FOR reading   1,176,064 cache-read + 146,541 input tokens, and a specific environmental
                note ("Git was blocked from the sandbox, so I'll read the changed files
                directly").
  AGAINST       its one checkable finding is WRONG. It says the skip sweep misses `skipif`.
                The sweep declares `SKIP_MARKS = {"skip", "skipif"}` sixty lines above
                itself, and both module-level `skipif` files are named in `DECLARED_SKIPS`
                with their reasons; the file documents that exact case in a comment. And
                `skipif` is the obvious sibling of the `pytest.skip` the brief does mention,
                so naming it proves nothing either.

TWO THINGS ARE SETTLED, AND THEY ARE WHAT THIS SUITE PINS.

FIRST: "without the challenge it was a clean OK" is FALSE. Measured at the real call site,
which passes `nonce=` unconditionally (consult.py:654) -- with `challenge=None` this payload
returns NONCE_MISSING, because the planted nonce is absent from it. The nonce gate, which
predates the challenge, catches this same text on its own.

SECOND: the verdict blamed the model for something only the transport can be shown to have
done. "No evidence this seat opened them" is a claim about the SEAT; 741 chars of narration
against 53,242 reported output tokens is a fact about the CHANNEL. NARRATION_ONLY -- "the
CLI returned a reasoning trace, not the answer" -- is true whether the seat read or
fabricated, which is exactly why it is the defensible verdict for a text of this shape.

The refusal itself was CORRECT under either reading, and nothing here widens it: no partial
credit is added to the challenge, and a review-shaped fabrication that reproduces no planted
quote still fails (see the guarantee tests below, proven by mutations W1-W6).

ROOT CAUSE, reproduced at the real call site. `_STRONG_MARKERS` counts "two or more code
spans" as structural evidence of a review. Technical NARRATION carries backticked
identifiers as a matter of course -- this payload has three (`31d3f7d`, `git show`,
`skipif`). So `looks_like_review()` returned True, the NARRATION_ONLY gate that sits behind
it never ran, and the text fell through to the challenge gate, which blamed the model for
something the transport did.

Removing exactly those three backticks and changing nothing else flipped the verdict to
NARRATION_ONLY. A classification that turns on whether a reasoning trace happened to use
backticks is not measuring anything.

SECOND DEFECT, same root cause, found while verifying the first. `_refusal_in(..., "stdout")`
lets a text override a MEASURED refusal string when `looks_like_review(strong_only=True)`.
128 characters of narration carrying two code spans therefore defeats the AUTH detector, so
a genuinely unauthenticated seat loses its repair path -- the exact incident the comment
above that branch was written to prevent.

Run: python test_narration_20260825.py     Mutations: bash mutate.sh --narration
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import validate_output as V

# The VERBATIM `result` field of 03-grok-fast.REFUSAL.txt, 2026-08-25T14:37:09Z.
# Embedded rather than read from disk: the round directory belongs to another project and
# will move, and a regression test that silently stops exercising its case is precisely the
# defect this skill exists to catch.
GROK_FAST_20260825 = (
    "I'll read the consult skill and the brief first so I can follow the requested review"
    " exactly.The brief is a code review of commit `31d3f7d`. I’ll open the"
    " verification lines and the changed files next, then report only the defects it asks"
    " for.Git was blocked from the sandbox, so I’ll read the changed files directly"
    " and retry a read-only `git show`.I’ll read the withholding, count, and gate"
    " logic next, plus the tests that claim to cover them.I’ll inspect provenance"
    " attribution, block-edit handling, and the tests next — those are the most likely"
    " silent-failure paths.I have enough to write the review: mixed text+block choice"
    " groups restore the whole-document refusal, and the skip sweep misses `skipif` that"
    " already exists in the suite."
)

# The seat as seats.json defines it -- output_format json, so the payload is unwrapped from
# the CLI envelope exactly as the real round unwrapped it.
CURSOR_SEAT = {"cli": "cursor-agent", "output_format": "json",
               "json_result_field": "result", "json_session_field": "session_id"}
ENVELOPE = ('{"type":"result","subtype":"success","is_error":false,"duration_ms":566745,'
            '"result":%s,"session_id":"67ac897c-61a6-4afd-8f9e-e3a1d80a38cd"}')
NONCE = "CONSULT-29E3A36D3E7F"
QUOTE_A = 'def classify(seat, stdout, stderr="", returncode=0, nonce=None'
QUOTE_B = "the archiver moves pre-existing content into _archive-NN"
CHALLENGE = [{"text": QUOTE_A}, {"text": QUOTE_B}]


def _stdout(result_text):
    return ENVELOPE % json.dumps(result_text)


# =====================================================================================
# 1. THE RECORDED EVENT -- the real bytes, the real call site
# =====================================================================================

def test_the_real_grok_fast_payload_is_narration_not_a_missed_challenge():
    """The 2026-08-25 event. It must be REFUSED (it is not a review) and the verdict must
    name the transport, not accuse the model of never opening the files."""
    r = V.classify(CURSOR_SEAT, _stdout(GROK_FAST_20260825), "", returncode=0,
                   nonce=NONCE, challenge=CHALLENGE)
    assert r["verdict"] != V.OK, "741 chars of narration must never count as a review"
    assert r["verdict"] == V.NARRATION_ONLY, (r["verdict"], r["reason"])
    assert "no evidence this seat opened them" not in r["reason"], (
        "the false accusation is back: this seat demonstrably read the code")


def test_the_real_payload_is_still_refused_when_no_challenge_was_issued():
    """The narration gate must not depend on a challenge having been planted -- rounds
    without a challenge get the same text and carry the same wrong-diagnosis risk."""
    r = V.classify(CURSOR_SEAT, _stdout(GROK_FAST_20260825), "", returncode=0,
                   nonce=NONCE, challenge=None)
    assert r["verdict"] == V.NARRATION_ONLY, (r["verdict"], r["reason"])


def test_the_challenge_was_not_the_only_thing_standing_between_this_and_an_ok():
    """CORRECTS A CLAIM MADE ON 2026-08-25: "without the challenge it was a clean
    OK". It was not. The planted nonce is absent from this payload, and the real call site
    passes `nonce=` unconditionally (consult.py:654), so the nonce gate -- which predates
    proof-of-reading entirely -- refuses this same text on its own.

    This matters because the event is cited as the corpus's headline evidence that the
    challenge works. It is evidence that SOMETHING worked; two independent gates fire here
    and the artifact does not separate their contributions."""
    assert NONCE.lower() not in GROK_FAST_20260825.lower()
    # The pre-fix path, reconstructed: no challenge, and no narration re-routing.
    r = V.classify(CURSOR_SEAT, _stdout(GROK_FAST_20260825), "", returncode=0,
                   nonce=NONCE, challenge=None)
    assert r["verdict"] != V.OK, "this payload was never one gate away from being reported"


def test_three_backticks_are_not_the_difference_between_diagnoses():
    """The reproduction that identified the root cause. Stripping the three code spans and
    changing nothing else used to flip CHALLENGE_MISSED -> NARRATION_ONLY. Both spellings
    must now reach the SAME verdict, because they are the same failure."""
    plain = (GROK_FAST_20260825.replace("`31d3f7d`", "31d3f7d")
             .replace("`git show`", "git show").replace("`skipif`", "skipif"))
    a = V.classify(CURSOR_SEAT, _stdout(GROK_FAST_20260825), "", returncode=0,
                   nonce=NONCE, challenge=CHALLENGE)
    b = V.classify(CURSOR_SEAT, _stdout(plain), "", returncode=0,
                   nonce=NONCE, challenge=CHALLENGE)
    assert a["verdict"] == b["verdict"] == V.NARRATION_ONLY, (a["verdict"], b["verdict"])


# =====================================================================================
# 2. THE GUARANTEE MUST NOT ERODE -- a fabricator still fails
# =====================================================================================

def test_a_fabricated_review_still_fails_the_challenge():
    """THE POINT OF THE CHALLENGE. A review-shaped answer that cites real symbols with
    invented line numbers, does NOT open as narration, and reproduces none of the planted
    quotes must still be CHALLENGE_MISSED. If this ever returns NARRATION_ONLY or OK, the
    re-routing has eaten the guarantee."""
    fake = ("## Findings\n\n"
            "1. `redline.py:412` -- the per-row withholding drops the edit id when the "
            "anchor spans a frozen container, so the comment_only downgrade is attributed "
            "to the wrong row and the reviewer accepts a change they never saw.\n"
            "2. `consult_gate.py:88` -- evidence() compares sizes, not contents, so two "
            "seats sharing one file pass the duplicate check.\n"
            "Nonce: " + NONCE + "\n")
    r = V.classify(CURSOR_SEAT, _stdout(fake), "", returncode=0,
                   nonce=NONCE, challenge=CHALLENGE)
    assert r["verdict"] == V.CHALLENGE_MISSED, (r["verdict"], r["reason"])


def test_a_narration_opener_does_not_discard_a_genuine_review():
    """THE FALSE-RED CONTROL. Plenty of real reviews open 'I'll list the defects'. A text
    that opens as narration but carries file:line findings AND reproduces the planted
    quotes is a review, and must pass."""
    real = ("I'll list the three defects I found.\n\n"
            "1. `standards/tools/redline.py:412` -- " + QUOTE_A + " is called with the "
            "wrong flags here, so a refused block edit ships as comment_only.\n"
            "2. `standards/tools/consult_gate.py:88` -- " + QUOTE_B + " while the writer "
            "still holds the handle.\n"
            "Nonce: " + NONCE + "\n")
    r = V.classify(CURSOR_SEAT, _stdout(real), "", returncode=0,
                   nonce=NONCE, challenge=CHALLENGE)
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


def test_a_narration_opener_does_not_discard_an_explicit_all_clear():
    """A genuine 'findings: 0' is plain prose with no structure at all, and the round is
    entitled to record it. Opening with "I've read the diff" must not turn it into
    narration -- that would silently convert every clean review into a refusal."""
    clear = ("I've read the diff and the three files it touches. " + QUOTE_A + " and "
             + QUOTE_B + " both behave as documented. I found no defects of that class. "
             "Findings: 0. Nonce: " + NONCE + "\n")
    r = V.classify(CURSOR_SEAT, _stdout(clear), "", returncode=0,
                   nonce=NONCE, challenge=CHALLENGE)
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


# =====================================================================================
# 3. THE SECOND DEFECT -- narration must not override a measured refusal string
# =====================================================================================

NARRATION_WITH_AUTH = ("I'll read the module first. Not logged in. I'll open `classify()` "
                       "and then `_refusal_in()` to see which gate fires, then report.")


def test_narration_with_code_spans_does_not_defeat_the_auth_detector():
    """MEASURED 2026-08-25. 128 chars of narration carrying two backticked identifiers
    cleared `looks_like_review(strong_only=True)`, so the AUTH string escaped on stdout,
    `trust_retry` never fired, and a repairable seat was recorded as something else."""
    hit = V._refusal_in(NARRATION_WITH_AUTH, "stdout")
    assert hit is not None, "an unauthenticated seat is escaping the AUTH path"
    assert hit[0] == V.AUTH, hit


def test_a_real_review_quoting_the_refusal_string_still_overrides_it():
    """THE 2026-08-22 INCIDENT CONTROL. Two genuine reviews were discarded as TRUST because
    they QUOTED the pattern table while discussing it. A review that does not open as
    narration must still be allowed to quote these strings."""
    review = ("## Findings\n\n"
              "1. `validate_output.py:88` -- the pattern `Not logged in` is matched "
              "anywhere in stdout, so a review that quotes it is discarded. Reproduce by "
              "feeding a 9,206-char review containing the literal string.\n"
              "2. `seats.json:14` -- `--skip-git-repo-check` is absent for this seat.\n")
    assert V._refusal_in(review, "stdout") is None, "a real review is being refused again"


def test_stderr_is_still_trusted_absolutely():
    """stderr is the CLI's own channel and never review content -- no text-shape test may
    ever suppress a refusal seen there."""
    hit = V._refusal_in(NARRATION_WITH_AUTH, "stderr")
    assert hit is not None and hit[0] == V.AUTH, hit


# =====================================================================================
# 4. THE HELPER ITSELF
# =====================================================================================

def test_narration_shell_needs_all_three_conditions():
    """A narration SHELL is: opens as narration, carries no file:line, states no all-clear.
    No single condition may be enough on its own, or the gate becomes a text-shape
    heuristic of exactly the kind an earlier review (2026-08-22) established cannot separate the
    cases."""
    assert V.is_narration_shell("I'll read `a_helper()` and `b_helper()` and then report.")
    # carries file:line -> a review that happens to narrate
    assert not V.is_narration_shell("I'll start with redline.py:412 which drops the id.")
    # explicit all-clear -> a clean review that happens to narrate
    assert not V.is_narration_shell("I've read the diff. I found no defects of that class.")
    # does not open as narration -> judged by the ordinary markers
    assert not V.is_narration_shell("The `parse()` helper and `emit()` disagree on order.")
    assert not V.is_narration_shell("")


def test_the_narration_verdict_stays_repairable_and_is_not_retried():
    """Re-routing must not change what the round DOES about it. NARRATION_ONLY and
    CHALLENGE_MISSED are both repairable and neither is retried -- a re-run spends a second
    vendor quota to get the same answer. If this changes, round cost changes with it."""
    assert V.NARRATION_ONLY in V.REPAIRABLE
    assert V.CHALLENGE_MISSED in V.REPAIRABLE
    assert V.NARRATION_ONLY not in V.TRANSIENT
    assert V.CHALLENGE_MISSED not in V.TRANSIENT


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
