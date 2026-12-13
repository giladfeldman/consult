"""A challenge line no seat can quote back is a check that can only fail. 2026-08-27.

MEASURED, on a real round.

`build_challenge` filtered candidate lines on `len(ln.strip()) >= min_len` and nothing
else, so it planted `comparison.json:297` — a **4 803-character** JSON line holding a whole
embedded metacheck report on one physical line. `challenge_result` requires the WHOLE
planted text to appear in the answer, so that challenge was unmatchable by any seat with a
bounded reply.

What it cost:

    sonnet   CHALLENGE_MISSED   674.0s   12 294 chars
             reason: reproduced 0 of 2 planted quotes -- no evidence this seat opened them

The review was REAL. Sonnet reproduced **1 254 characters of that line verbatim** (26% of
it) and its second quote was a genuine line of `standards/PRINCIPLES.md` — line 8 of a
9-line file, mislabelled 7. It had demonstrably opened both files. The discarded output
carried four findings, each with a reproduction and a refutation criterion, and the round
was recorded DEGRADED at two providers.

That is the mirror of the first design rule in `SKILL.md`, and this is its second instance:
*a working seat reported dead costs the same as a dead seat reported working.* The first
instance discarded two reviews for QUOTING refusal strings while discussing them.

TWO FIXES, and they close different halves:

  * `build_challenge` caps the line (`max_len=400`), so it cannot plant an unquotable one.
  * `challenge_result` accepts a 200-character verbatim PREFIX, so a long line that
    predates the cap — every round already on disk — is still answerable.

The guarantee is not loosened. For any line at or under 200 characters the behaviour is
byte-for-byte what it was, and no fabricator produces 200 exact characters of a file it
never opened.
"""
import io
import os
import tempfile

import consult
import validate_output as V

HERE = os.path.dirname(os.path.abspath(__file__))


def _repo(line):
    """A scratch repo whose only candidate line is `line`."""
    d = tempfile.mkdtemp(prefix="challenge-len-")
    with io.open(os.path.join(d, "mod.py"), "w", encoding="utf-8") as fh:
        fh.write("# a short header line that is far too brief\n")
        fh.write(line + "\n")
        fh.write("# another short one\n")
    return d


LONG = '    "summary_text": "' + ("we found ten non significant p values and " * 130) + '",'
NORMAL = "    hits = [c for c in challenge if norm(c.get('text', '')) and it is in hay]"


def test_a_line_too_long_to_quote_is_never_planted():
    """THE DEFECT. A 4 803-character line was a legal candidate, and no seat can reproduce
    one. `min_len` had no counterpart."""
    assert len(LONG) > 4000, len(LONG)
    got = consult.build_challenge(_repo(LONG), rng_seed=1, count=2)
    assert got == [] or all(len(c["text"]) <= 400 for c in got), (
        "a line too long for any seat to quote back was planted as a challenge: "
        + repr([len(c["text"]) for c in got]))


def test_an_ordinary_line_is_still_planted():
    """THE CONTROL, and the risk of the cap: a bound tight enough to exclude real code
    would leave rounds with no challenge at all, which removes the proof-of-reading
    entirely."""
    got = consult.build_challenge(_repo(NORMAL), rng_seed=1, count=2)
    assert got, "the cap excluded an ordinary line of source"
    assert got[0]["text"] == NORMAL.strip(), got


def test_a_substantial_verbatim_prefix_of_a_long_line_counts():
    """THE SECOND HALF, for every round already on disk. A seat that reproduces 200 exact
    characters of a file it was asked to review has opened it, whatever it did with the
    remaining four thousand."""
    ch = [{"file": "x.json", "line": 297, "text": LONG.strip()}]
    answer = "Here is what I read:\n\n" + LONG.strip()[:1254] + "\n\n(truncated)"
    assert V.challenge_result(answer, ch)["matched"] == 1, (
        "a seat that quoted 1 254 verbatim characters was recorded as having reproduced "
        "nothing")


def test_a_short_prefix_of_a_long_line_does_not_count():
    """THE CONTROL for the prefix rule, and what stops it becoming a loophole. Reproducing
    the first few words is what a seat that read only the BRIEF could do; 200 characters is
    not."""
    ch = [{"file": "x.json", "line": 297, "text": LONG.strip()}]
    answer = "I read the file. It begins " + LONG.strip()[:60]
    assert V.challenge_result(answer, ch)["matched"] == 0, (
        "a 60-character echo counted as proof of reading")


def test_an_ordinary_challenge_still_needs_the_whole_line():
    """THE CONTROL THAT MATTERS MOST: for any line at or under the prefix length — which is
    every challenge `build_challenge` now plants — the rule is exactly what it was. Half of
    a normal line must not pass."""
    ch = [{"file": "mod.py", "line": 2, "text": NORMAL.strip()}]
    whole = "I opened it: " + NORMAL.strip()
    half = "I opened it: " + NORMAL.strip()[:len(NORMAL.strip()) // 2]
    assert V.challenge_result(whole, ch)["matched"] == 1, whole
    assert V.challenge_result(half, ch)["matched"] == 0, (
        "half of an ordinary challenge line counted as reproducing it")
