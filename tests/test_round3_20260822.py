"""Regression tests for ROUND 3 — the re-review after round 2's fixes, 2026-08-22.

Round 3 was the first COMPLETE round: `3 seat(s) - 3 provider(s) [anthropic, openai, xai]`,
exit 0, Sonnet 12,490 / Sol 10,382 / Grok 17,336 chars in 16m25s. It verified two round-2
fixes in production — codex reading its brief from stdin (Sol went from `NONCE_MISSING` at 169
chars to a full review) and per-seat nonces.

It also produced the finding that changed the design. Three vendors converged on one thing:

    `classify()` was deciding "is this a review?" from the SHAPE of the prose. Sonnet named
    the root cause — the nonce is planted in the BRIEF, and the brief names the functions to
    inspect, so a fabricated review citing real symbols with invented line numbers passes
    every check. Sol and Grok, from the other side, named five wrong-OK and eight
    wrong-REFUSAL paths that all fall out of that same decision: tighten a threshold and a
    real review is discarded, loosen it and a transcript passes.

So the gate stopped guessing. A CONTENT CHALLENGE — verbatim lines from the target files,
chosen at random, that the seat must quote back — is evidence a fabricator cannot manufacture,
and it is checked against the files rather than against a guess about prose. When that proof
is present it outranks every heuristic; shape becomes an annotation a human reads, never a
verdict. A CLI refusal cannot quote a line from a file it refused to open, which retires the
whole "review that quotes a refusal string" class instead of tuning around it.

Run: python test_round3_20260822.py
"""
import io
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C
import validate_output as V

CFG = C.load_seats()
_REAL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# A plain (non-git) copy of the engine's own source, so the challenge sampler has a fixed,
# known tree to draw from whether or not this checkout has any commits.
import shutil  # noqa: E402
SKILL_ROOT = tempfile.mkdtemp(prefix="consult-r3-")
shutil.copytree(os.path.join(_REAL_ROOT, "scripts"), os.path.join(SKILL_ROOT, "scripts"),
                ignore=shutil.ignore_patterns("__pycache__"))
CODEX = {"cli": "codex", "output_format": "text"}
CURSOR = {"cli": "cursor-agent", "output_format": "json",
          "json_result_field": "result", "json_session_field": "session_id"}
NONCE = "CONSULT-R3TEST-SONNET"


def _challenge(seed="R3SEED", count=2):
    ch = C.build_challenge(SKILL_ROOT, seed, count=count)
    assert len(ch) == count, ch
    return ch


FABRICATION = ("## Findings\n\n" + "".join(
    "%d. `validate_output.py:%d` — invented defect. Failure: invented scenario.\n" % (i, 300 + i)
    for i in range(1, 12)))


def test_a_fabricated_review_citing_real_symbols_is_refused():
    """SONNET §1.1 — the finding that changed the design.

    The brief names the functions, so a seat that read ONLY the brief can produce findings
    that cite real symbols with invented line numbers. Every shape heuristic passes it: strong
    `file:line` markers, over the length floor, nonce present. Only a quote from the files
    themselves separates it from a real review."""
    ch = _challenge()
    text = FABRICATION + "\n" + NONCE + "\n"
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull, challenge=ch)
    assert r["verdict"] == V.CHALLENGE_MISSED, r
    assert r["challenge"] == {"asked": 2, "matched": 0}, r


def test_quoting_the_planted_lines_passes():
    ch = _challenge()
    text = (FABRICATION + "\n## Verification\n" + NONCE + "\n"
            + "\n".join(c["text"] for c in ch) + "\n")
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull, challenge=ch)
    assert r["verdict"] == V.OK, r
    assert r["challenge"]["matched"] == 2, r


def test_a_rewrapped_or_blockquoted_quote_still_counts():
    """A seat that prefixes its quotes with `> ` or re-wraps whitespace has still read the
    line. Matching must be whitespace-insensitive without becoming guessable."""
    ch = _challenge()
    # Every planted line, each re-wrapped and block-quoted: more than half must come back.
    quoted = "".join("> " + " ".join(c["text"].split()) + "\n" for c in ch)
    text = FABRICATION + "\n## Verification\n" + NONCE + "\n" + quoted
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull, challenge=ch)
    assert r["verdict"] == V.OK, r


def test_the_challenge_lines_are_not_guessable_boilerplate():
    """A challenge made of blank lines, comment markers or short fragments would be trivially
    satisfiable and would prove nothing."""
    for c in _challenge(count=2):
        assert len(c["text"]) >= 45, c
        assert c["text"].count(" ") >= 4, c
        assert not c["text"].lstrip().startswith(("#", "//", "*")), c


def test_the_challenge_is_deterministic_for_a_given_round():
    """Seeded from the round nonce, so a resumed or repeated round asks the same questions."""
    assert _challenge("SEED-A") == _challenge("SEED-A")
    assert _challenge("SEED-A") != _challenge("SEED-B")


def test_no_repo_means_no_challenge_and_the_weaker_rules_still_apply():
    """Without `--repo` there is nothing to quote from. The gate must fall back to the
    shape-based rules rather than silently passing everything."""
    assert C.build_challenge(None, "s") == []
    assert C.build_challenge(os.path.join(tempfile.mkdtemp(), "nope"), "s") == []
    r = V.classify(CODEX, FABRICATION + "\n" + NONCE + "\n", nonce=NONCE,
                   plans_dir=os.devnull, challenge=None)
    assert r["verdict"] == V.OK, "shape rules still apply when no proof is available"


# --- proof outranks the heuristics, in BOTH directions --------------------------------

def test_a_proven_read_is_not_refused_for_quoting_a_refusal_string():
    """The class this design retires. A review that has quoted the code cannot be a CLI
    refusal, whatever strings it contains — no threshold needed."""
    ch = _challenge()
    text = ("## Findings\n\n1. The `Not logged in` and `Not inside a trusted directory` "
            "patterns both fire correctly. 429 handling looks right.\n"
            "## Verification\n" + NONCE + "\n" + "\n".join(c["text"] for c in ch) + "\n")
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull, challenge=ch)
    assert r["verdict"] == V.OK, r


def test_a_proven_read_is_not_refused_for_plain_prose_or_a_narration_opener():
    """SOL §2.4 and SONNET §2.3: a substantive plain-prose answer with no markdown, or one
    opening with `Let me`, was filed NARRATION_ONLY. With proof of reading, shape is an
    ANNOTATION — recorded for a human, never a verdict."""
    ch = _challenge()
    text = ("Let me summarize: I read validate_output.py and consult.py end to end, focusing "
            "on classify() and the nonce, and did not spot a wrong-OK path in either file.\n"
            + NONCE + "\n" + "\n".join(c["text"] for c in ch) + "\n")
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull, challenge=ch)
    assert r["verdict"] == V.OK, r
    assert r.get("narration_opener") is True, "the shape must still be REPORTED"
    assert "structured" in r


def test_a_proven_read_survives_transient_stderr_noise():
    """SOL §2.8 / GROK §2.3, permanently: `retrying after 429 from MCP` cannot discard an
    answer that quoted the code, and the signal is still surfaced."""
    ch = _challenge()
    text = (FABRICATION + "\n## Verification\n" + NONCE + "\n"
            + "\n".join(c["text"] for c in ch) + "\n")
    r = V.classify(CODEX, text, stderr="retrying after 429 from MCP\n",
                   nonce=NONCE, plans_dir=os.devnull, challenge=ch)
    assert r["verdict"] == V.OK, r
    assert r.get("stderr_warning"), r


def test_proof_does_not_excuse_a_missing_nonce_or_a_regurgitated_brief():
    """Proof of reading outranks the SHAPE heuristics — not the integrity checks."""
    ch = _challenge()
    quotes = "\n".join(c["text"] for c in ch)
    r = V.classify(CODEX, FABRICATION + "\n" + quotes + "\n", nonce=NONCE,
                   plans_dir=os.devnull, challenge=ch)
    assert r["verdict"] == V.NONCE_MISSING, r

    brief = ("# Review\n\nFind defects in classify() and the roster logic, then report each "
             "one with a file and a line number and a concrete failure scenario.\n"
             "## Verification\n" + NONCE + "\n" + quotes + "\n")
    r2 = V.classify(CODEX, brief, nonce=NONCE, plans_dir=os.devnull, challenge=ch,
                    source_text=brief)
    assert r2["verdict"] == V.NARRATION_ONLY, r2


# --- the concrete defects round 3 named, independent of the challenge ------------------

def test_the_resume_turn_strips_its_own_prompt_not_the_original():
    """SONNET §1.4. The recovery dispatch sends a NEW instruction, but classify() was still
    handed the ORIGINAL pointer prompt to strip — so a seat could echo the resume text back
    and have it counted as content."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    i = src.index("def run_seat(")
    j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert "resume_prompt" in body, "the resume turn must name its own prompt"
    assert "prompt=(None if stdin_text else resume_prompt)" in body, body[-900:]


def test_a_refusal_that_happens_to_carry_a_file_line_is_still_a_refusal():
    """SOL §1.3: one `file.py:401` in a troubleshooting blurb made a genuine refusal read as
    a review. Without proof of reading, a refusal string near the start of a SHORT output
    still wins — the strong-marker override is bounded by the same head/size bounds."""
    text = ("Not logged in\n# Troubleshooting\n- inspect `auth.py:401`\n- run `agent login`\n")
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.AUTH, r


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
