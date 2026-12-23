"""Regression suite for the 2026-08-25 FALSE RED: a seat that read the files, refused.

WHAT HAPPENED, measured not inferred. Round 2 of a consult
(`ROUND.json`, generated 2026-08-25T15:52:58Z)
recorded Sonnet 5 as CHALLENGE_MISSED with the reason "reproduced 0 of 2 planted quotes
from the files under review -- no evidence this seat opened them", and the round finished
`2 seat(s) - 2 provider(s) [openai, xai] DEGRADED (asked for 3 provider(s))`.

The stated reason was FALSE. The seat wrote its report to
`read-the-file-at-dreamy-stallman.md` in Claude Code's plans folder (10,478 bytes, written 17:40), and
that file carries BOTH planted quotes AND the seat nonce `CONSULT-D8A61C8D3014-SONNET`.
`classify()` even FOUND and MERGED it -- `plan_file` is populated in ROUND.json and the
`--- recovered from plan file ---` marker is present in `01-sonnet.md`. It then reported
0/2 anyway.

THIS IS THE TWIN OF THE FALSE GREEN THE SKILL EXISTS TO PREVENT, and it is the more
expensive twin: a false green is at least visible in the artifact a human reads, while a
false red deletes a real review and downgrades the round, and the operator's own artifact
tells them the seat did not do the work. It cost this round its entire Anthropic seat.

ROOT CAUSE (DEFECT 1), reproduced at the real call site with the real payload.
`classify()` scores the challenge ONCE, against stdout, before the plan-file recovery
runs; the recovery then rebinds `text` to stdout + plan body and never re-scores. Measured
on the live payload:

    challenge_result(stdout)              -> {'asked': 2, 'matched': 0}
    challenge_result(stdout + plan body)  -> {'asked': 2, 'matched': 2}

and a full `classify()` call with `plans_dir` set adopted the plan file, merged the body,
and still returned CHALLENGE_MISSED 0/2.

The recovery block ALREADY fixes exactly this class for `_refusal_in` -- "RE-SCREEN THE
RECOVERED BODY ... the much larger plan-file body was never checked at all" (Sonnet 5,
2026-08-22). The challenge was added after that note and never got the same treatment.
One re-screen was written and the next was not, which is what a seam looks like.

DEFECT 2, latent, found while verifying the first and NOT what fired live. Adoption was
gated on `len(body.strip()) > out["chars"]` -- a bare length comparison. A verbose stdout
summary therefore SUPPRESSES a shorter real report, even one carrying this seat's nonce.
Reproduced two-sided: plan 4000 / stdout 800 -> adopted; plan 1500 / stdout 4000 -> not
adopted, verdict NARRATION_ONLY. The merge is ADDITIVE (body is appended to stdout, never
replacing it), so a short nonce-carrying file could never have clobbered anything; the
length gate was buying no safety and was losing reports.

The live case did NOT hit this: the live stdout is 881 stripped chars against a 10,423-char
plan body, so `10423 > 881` was True and adoption happened. The "11,404" in ROUND.json is
the POST-merge count. Anyone re-deriving this from the artifact will mis-attribute the
live failure to defect 2 unless they measure the pre-merge stdout.

WHY NO TEST CAUGHT EITHER, measured rather than assumed. The obvious answer -- "no test
passes `plans_dir` and `challenge` together" -- is FALSE: `test_round3_20260822.py` passes
both, ten times. Every one of those calls passes `plans_dir=os.devnull`, which is not a
directory, so `find_plan_file` returns None and recovery never runs; and every seat there
is CODEX, which is not a plan-file seat at all. The parameter was present and the PATH was
never taken. That distinction is the whole defect: a 186-test suite, and a coverage check
written by grepping for the two names would have reported this seam closed.

WATCHED FAIL, and this is the part that needed care. The code fix landed before this suite
was written, so nothing here was ever red against the original defect by simply running it
-- which is precisely the "test authored after the fix that merely re-asserts current
behaviour" the project rule forbids. The mutations are how it is discharged. Measured
2026-08-25, each restoring one guard to its pre-fix form:

    X1 (no re-score after recovery -- THE LIVE DEFECT)  -> 8 failures
    X2 (adoption back to a bare length contest)         -> 3 failures
    X3 (bypass only at the stdout call site)            -> 1 failure
    X4 (adopt any non-empty body, attribution dropped)  -> 1 failure

X3 and X4 are 1 each, and both were 0 until a test was written specifically for them --
`test_the_two_proof_of_reading_call_sites_agree` and `test_the_nonce_still_has_to_arrive`.
A mutation scoring 0 is the harness saying the guard is decoration.

Run: python test_planfile_challenge_20260825.py     Mutations: bash mutate.sh --planfile
"""
import io
import os
import sys
import re
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import validate_output as V

CLAUDE = {"cli": "claude", "output_format": "text", "plan_file_trap": True}

# ---------------------------------------------------------------- the live payload, verbatim
# Reproduced here rather than read from the round directory: a regression test must not
# depend on a project tree that can move. Both quotes are the ones the round actually
# planted, read back out of the plan file's `## Verification` section.
LIVE_NONCE = "CONSULT-D8A61C8D3014"

LIVE_STDOUT = (
    r"The findings are written to `C:\Users\example\.claude\plans\read-the-file-at-dreamy-"
    r"stallman.md` (ExitPlanMode isn't available in this session, but the plan file itself "
    r"carries the required output). Summary: read the round-2 brief, round-1 brief/reviews, "
    r"and the full `08ca101` diff across `redline.py`, `consult_gate.py`, "
    r"`test_prerequisites.py`, and `mutation_check.py`; verified the two verification-section "
    r"quotes against the named files; then produced 4 concrete defects (a block edit that's "
    r"both withheld and anchor-not-found reaching the author by no route at all; the new "
    r"reconciliation guard being provably unreachable/untested decoration; withheld block "
    r"deletions skipping `until`/table validation; the skip-scanner's file-selection gap "
    r'still missing non-`test_*.py` helpers) plus a "checked and sound" section answering '
    r'Q1/Q2/Q3/Q6/Q7/Q9 and a "not reproduced" note on Q8.'
)

LIVE_CHALLENGE = [
    {"file": "docs/consult/07-grok-4.6-round2.raw.md",
     "line": 1,
     "text": "Round 2 is aimed at the remedies. These are concrete defects in those fixes, "
             "ranked by severity."},
    {"file": "docs/consult/3-fable-planfile.md",
     "line": 46,
     "text": 'integer-valued labeled statistics now draws a **false must** "one row of '
             'column headings'},
]

# The head of the real plan file: the Verification section carrying the seat nonce and both
# planted quotes, then the opening of a real finding with a real file:line.
LIVE_PLAN_BODY = (
    "## Verification\n\n"
    "`%s-SONNET`\n\n"
    "`docs/consult/07-grok-4.6-round2.raw.md` line 1:\n"
    "`%s`\n\n"
    "`docs/consult/3-fable-planfile.md` line 46:\n"
    "`  %s`\n\n"
    "## Findings\n\n"
    "**1. `standards/tools/redline.py:1026-1028` -- a block edit that is BOTH withheld AND "
    "has an unresolvable anchor reaches the author by NO route at all: no tracked change, "
    "no comment.**\n\n"
    "`_withheld_block(e, p0, new_cid)` is only reached at line 1042, AFTER "
    "`start = find(spec[\"anchor\"], ...)` has already succeeded. If the anchor is not "
    "found, line 1027-1028 returns `(0, 0, ...)` first and the caller appends to `failed` "
    "and `continue`s, so no `_comment_over` ever executes for this edit.\n"
) % (LIVE_NONCE, LIVE_CHALLENGE[0]["text"], LIVE_CHALLENGE[1]["text"])


def _plans_dir(files):
    """files: {name: content}. mtimes are left at NOW so every file is newer than the
    `started_at` the tests pass."""
    d = tempfile.mkdtemp(prefix="consult-planch-")
    for name, body in files.items():
        io.open(os.path.join(d, name), "w", encoding="utf-8").write(body)
    return d


def _classify(stdout, plan_body, nonce=LIVE_NONCE, challenge=LIVE_CHALLENGE, **kw):
    d = _plans_dir({"a-plan.md": plan_body}) if plan_body is not None else os.devnull
    return V.classify(CLAUDE, stdout, "", returncode=0, nonce=nonce,
                      started_at=time.time() - 300, plans_dir=d, challenge=challenge, **kw)


# =====================================================================================
# 1. DEFECT 1 -- the challenge is scored before recovery and never re-scored
# =====================================================================================

def test_the_live_round2_payload_is_not_challenge_missed():
    """THE INCIDENT ITSELF. The real 881-char stdout, the real two planted quotes, and the
    real plan body that carries both. This seat read the files; the gate must not say it
    did not."""
    r = _classify(LIVE_STDOUT, LIVE_PLAN_BODY)
    assert r["plan_file"], "the plan file must still be found and merged"
    assert r["verdict"] != V.CHALLENGE_MISSED, (
        "the live payload is recorded as CHALLENGE_MISSED: %s" % r["reason"])
    assert r["verdict"] == V.OK, "%s: %s" % (r["verdict"], r["reason"])


def test_the_challenge_is_rescored_against_the_recovered_body():
    """The RECORDED count, not just the verdict. `challenge` is written into ROUND.json and
    a human reads it; leaving 0/2 there while returning OK would swap one false statement
    for another."""
    r = _classify(LIVE_STDOUT, LIVE_PLAN_BODY)
    assert r["challenge"] == {"asked": 2, "matched": 2}, r["challenge"]


def test_quotes_in_the_plan_body_alone_are_proof_of_reading():
    """Reduced to the mechanism, with no live text: the quote exists ONLY in the plan body.
    stdout says nothing but where the report went -- which is exactly what a Claude seat in
    plan mode returns."""
    quote = "the reconciliation guard is unreachable and therefore untested decoration"
    ch = [{"file": "a.py", "line": 7, "text": quote}]
    body = ("## Verification\n\n`%s`\n\n`a.py` line 7:\n`%s`\n\n"
            "## Findings\n\n1. `a.py:7` -- the guard never runs.\n" % (LIVE_NONCE, quote))
    r = _classify("Findings written to the plan file. Token %s." % LIVE_NONCE, body,
                  challenge=ch)
    assert r["verdict"] == V.OK, "%s: %s" % (r["verdict"], r["reason"])
    assert r["challenge"] == {"asked": 1, "matched": 1}, r["challenge"]


# =====================================================================================
# 2. DEFECT 2 -- adoption gated on relative length, so a verbose summary suppresses a
#    shorter real report
# =====================================================================================

def _short_plan_long_summary():
    quote = "the skip scanner selects only test_ prefixed files and misses the helpers"
    ch = [{"file": "b.py", "line": 12, "text": quote}]
    body = ("## Verification\n\n`%s`\n\n`b.py` line 12:\n`%s`\n\n"
            "## Findings\n\n1. `b.py:12` -- the sweep misses non-test_ helpers.\n"
            % (LIVE_NONCE, quote))
    summary = ("I have written the findings to the plan file. Token %s. " % LIVE_NONCE
               + "I read the diff, then the four changed modules, then the brief again. "
                 "This took several passes because the tree is large. " * 12)
    return summary, body, ch


def test_a_plan_file_shorter_than_the_summary_is_still_adopted():
    """DEFECT 2. The merge is ADDITIVE -- the body is appended to stdout, never replacing
    it -- so a shorter plan file can never clobber anything and the length gate bought no
    safety. It only lost reports."""
    summary, body, ch = _short_plan_long_summary()
    assert len(body.strip()) < len(summary.strip()), "fixture must have plan < stdout"
    r = _classify(summary, body, challenge=ch)
    assert r["plan_file"], "a shorter nonce-carrying plan file was not adopted"
    assert r["verdict"] == V.OK, "%s: %s" % (r["verdict"], r["reason"])


def test_the_longer_plan_file_case_still_works():
    """Two-sided control on the same gate: the case that always worked must keep working,
    so a green above is not a green from having disabled adoption altogether."""
    summary, body, ch = _short_plan_long_summary()
    long_body = body + ("\n2. `b.py:44` -- the same gap in the sibling sweep.\n" * 40)
    assert len(long_body.strip()) > len(summary.strip())
    r = _classify(summary, long_body, challenge=ch)
    assert r["plan_file"]
    assert r["verdict"] == V.OK, "%s: %s" % (r["verdict"], r["reason"])


# =====================================================================================
# 3. THE FIX MUST NOT WIDEN. These are the false GREENS the re-score could buy.
# =====================================================================================

def test_another_seats_plan_file_is_still_not_adopted():
    """The nonce scoping at `find_plan_file` is what stops one seat's report becoming
    another's. Re-scoring the challenge must not reach around it: a plan file carrying a
    DIFFERENT seat's nonce is not a candidate at all, however well it quotes."""
    body = LIVE_PLAN_BODY.replace(LIVE_NONCE, "CONSULT-SOMEONEELSE")
    r = _classify(LIVE_STDOUT, body)
    assert not r.get("plan_file"), "adopted a plan file carrying another seat's nonce"
    assert r["verdict"] == V.CHALLENGE_MISSED, r["verdict"]
    assert r["challenge"] == {"asked": 2, "matched": 0}, r["challenge"]


def test_a_recovered_body_that_quotes_nothing_is_still_challenge_missed():
    """The re-score must be a re-SCORE, not an amnesty. A plan file that carries the seat
    nonce but reproduces no planted line is exactly the fabrication the challenge exists to
    catch, and recovery must not launder it."""
    body = ("## Verification\n\n`%s`\n\n## Findings\n\n"
            "1. `redline.py:1026` -- the withheld block edit reaches nobody.\n"
            "2. `consult_gate.py:88` -- the reconciliation guard is unreachable.\n"
            % LIVE_NONCE)
    r = _classify(LIVE_STDOUT, body)
    assert r["plan_file"], "the file should still be adopted; only the verdict is at issue"
    assert r["verdict"] == V.CHALLENGE_MISSED, "%s: %s" % (r["verdict"], r["reason"])
    assert r["challenge"] == {"asked": 2, "matched": 0}, r["challenge"]


def test_proof_of_reading_outranks_a_refusal_string_in_the_recovered_body():
    """A DELIBERATE ORDERING, pinned because it is a decision and not an accident.

    The recovered body is re-screened by `_refusal_in`, and the challenge re-score is
    placed BEFORE that screen. That ordering is the round-3 rule applied to the new
    position: a CLI that refused cannot quote a line from a file it refused to read, so
    once the planted quotes are reproduced, a refusal string in the same body is quoted or
    incidental text -- not a refusal. Refusing on it is exactly the "review that quotes a
    refusal string" false red that a later round retired.

    I asserted the opposite when writing this suite and was wrong; the reasoning above is
    what settled it. Pinned so the order cannot flip silently in either direction.
    """
    # `OAuth session expired` is a MEASURED entry in the refusal table, not an invented
    # string. An unrecognised one would make both halves of this test vacuous -- the first
    # would pass because nothing was detected rather than because proof outranked it.
    refusal = "OAuth session expired"
    assert V._refusal_in(refusal, "stdout"), "fixture must use a real refusal pattern"

    body = ("## Verification\n\n`%s`\n\n`x` line 1:\n`%s`\n`y` line 46:\n`%s`\n\n"
            "## Findings\n\n1. `auth.py:14` -- the retry path swallows `%s` and reports "
            "success, so a dead seat is recorded as a clean review.\n"
            % (LIVE_NONCE, LIVE_CHALLENGE[0]["text"], LIVE_CHALLENGE[1]["text"], refusal))
    r = _classify(LIVE_STDOUT, body)
    assert r["verdict"] == V.OK, "%s: %s" % (r["verdict"], r["reason"])
    # ...and with NO quotes reproduced, the same string IS an auth refusal. Two-sided, so a
    # green above cannot come from the re-screen having been disabled altogether.
    bare = "## Verification\n\n`%s`\n\n%s\n" % (LIVE_NONCE, refusal)
    r2 = _classify(LIVE_STDOUT, bare)
    assert r2["verdict"] == V.AUTH, "%s: %s" % (r2["verdict"], r2["reason"])
    assert "recovered plan file" in r2["reason"], r2["reason"]


def test_the_nonce_still_has_to_arrive():
    """A plan file is adopted on the nonce, so this pins the OTHER direction: with no nonce
    configured at all, quotes appearing only in a plan body must not be enough on their own
    to bypass the length gate into a green. Recovery still happens on relative length, and
    the verdict is decided by the same gates as before."""
    quote = "the reconciliation guard is unreachable and therefore untested decoration"
    ch = [{"file": "a.py", "line": 7, "text": quote}]
    body = "## Findings\n\n1. `a.py:7` -- the guard never runs.\n`%s`\n" % quote
    short = "Wrote the findings to the plan file."
    r = _classify(short, body, nonce=None, challenge=ch)
    assert r["plan_file"], "with no nonce, the longer body is still recovered on length"
    assert r["verdict"] == V.OK, "%s: %s" % (r["verdict"], r["reason"])
    # ...and with no nonce a SHORTER stray file must NOT be pulled in, because nothing ties
    # it to this seat. This is the safety the length gate was actually providing.
    long_summary = short + (" I read every changed module in turn, then the brief. " * 40)
    r2 = _classify(long_summary, body, nonce=None, challenge=ch)
    assert not r2.get("plan_file"), "adopted an unattributable plan file on no evidence"


def test_the_two_proof_of_reading_call_sites_agree():
    """PARITY, which is the whole point of the fix and the one thing the other tests here
    do not require.

    `proof_outranks` has two call sites: once against stdout, once against the recovered
    plan body. If only the first exists, the bypass means "this seat proved it read ON
    STDOUT" -- a property of the TRANSPORT, not of the review. The same payload must get
    the same verdict whichever channel carried it.

    The payload is deliberately one that ONLY the bypass can pass: verbatim quotes, the nonce and
    a few words of answer (since 1.2.2 the proof alone is no review) -- no finding, no file:line,
    no all-clear. Shape alone would refuse it. Delivered on stdout it is accepted today; delivered in a plan file it must
    be accepted too, or the two channels are being judged by different rules.
    """
    quote = "the reconciliation guard is unreachable and therefore untested decoration"
    ch = [{"file": "a.py", "line": 7, "text": quote}]
    proof = "## Verification\n\n`%s`\n\n`a.py` line 7:\n`%s`\n\nYes, that branch never runs.\n" % (LIVE_NONCE, quote)

    on_stdout = V.classify(CLAUDE, proof, "", returncode=0, nonce=LIVE_NONCE,
                           started_at=time.time() - 300, plans_dir=os.devnull,
                           challenge=ch)
    via_plan = _classify("I'll start by reading the files, then report back.", proof,
                         challenge=ch)

    assert on_stdout["verdict"] == V.OK, "%s: %s" % (on_stdout["verdict"],
                                                     on_stdout["reason"])
    assert via_plan["plan_file"], "the plan file must be adopted for this to test anything"
    assert via_plan["verdict"] == on_stdout["verdict"], (
        "same proof, different channel, different verdict: stdout=%s but plan file=%s (%s)"
        % (on_stdout["verdict"], via_plan["verdict"], via_plan["reason"]))


# =====================================================================================
# 4. THE SEAM ITSELF -- the reason this went unnoticed
# =====================================================================================

def test_recovery_and_challenge_are_exercised_together_somewhere():
    """The defect existed because no test ran a LIVE plan-file recovery and a challenge in
    the same call. This pins the coverage itself, so the seam cannot silently reopen.

    THE OBVIOUS VERSION OF THIS TEST PASSES ON THE UNFIXED CODE. `test_round3_20260822.py`
    contains both the string `plans_dir` and the string `challenge=` -- ten times each --
    so a grep for the two names is satisfied and reports the seam covered. Every one of
    those calls passes `plans_dir=os.devnull`, which is not a directory, so `find_plan_file`
    returns None and recovery never runs; and every seat there is CODEX, which is not a
    plan-file seat at all. Presence of the parameter is not exercise of the path, and that
    distinction is the whole reason this defect survived a 186-test suite.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    both = []
    for name in sorted(os.listdir(here)):
        if not (name.startswith("test_") and name.endswith(".py")):
            continue
        src = io.open(os.path.join(here, name), encoding="utf-8", errors="replace").read()
        if "challenge" not in src:
            continue
        # A plans_dir that is a real, writable directory -- not os.devnull.
        real_dir = ("mkdtemp" in src or "tmp_path" in src) and "plans_dir=" in src
        if real_dir:
            both.append(name)
    assert both, ("no test file exercises LIVE plan-file recovery and the challenge "
                  "together -- that is the exact gap that produced the 2026-08-25 false "
                  "red, and a test that only greps for the two parameter names does not "
                  "close it")


def test_skill_md_documents_every_suite_and_the_real_guard_count():
    """SKILL.md's Tests section is a CLAIM about what exists, and it has been wrong twice:
    "25 guards" while `mutate.sh --all` ran 37, and a list of 5 files while 7 were on disk.

    Both errors point the same way -- FEWER than reality -- and that is the direction that
    hides a gap: a reader who runs the documented list believes they ran the suite. The
    numbers are pinned here rather than corrected again, because correcting a number by
    hand is what produced the second wrong number.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    # 2026-09-30: the Tests list moved verbatim from SKILL.md to references/tests.md (router split)
    skill = io.open(os.path.join(here, "..", "references", "tests.md"), encoding="utf-8",
                    errors="replace").read()

    on_disk = sorted(n for n in os.listdir(here)
                     if n.startswith("test_") and n.endswith(".py"))
    missing = [n for n in on_disk if n not in skill]
    assert not missing, ("SKILL.md's Tests section does not list: %s" % ", ".join(missing))

    # The guard count must equal what `mutate.sh --all` actually runs.
    dev = os.path.join(here, "..", "dev")
    sh = io.open(os.path.join(dev, "mutate.sh"), encoding="utf-8",
                 errors="replace").read()
    line = [l for l in sh.splitlines() if l.strip().startswith("--all)")]
    assert line, "mutate.sh has no --all selector"
    # Ids of more than one letter (EV1, DV1, IA1, LA1) count too: a one-letter pattern missed
    # them, so the documented count and this check disagreed by 21 at 1.2's start.
    ids = re.findall(r"\b[A-Z]+\d+\b", line[0])
    assert len(ids) == len(set(ids)), "--all lists a mutation twice: %s" % (
        sorted({i for i in ids if ids.count(i) > 1}),)
    claimed = re.search(r"break each of the (\d+) guards", skill)
    assert claimed, "SKILL.md no longer states a guard count"
    assert int(claimed.group(1)) == len(ids), (
        "SKILL.md claims %s guards; mutate.sh --all runs %d"
        % (claimed.group(1), len(ids)))

    # ...and every id --all names must actually be defined, or --all silently runs short.
    sys.path.insert(0, dev)
    import _mutate_apply
    undefined = [i for i in ids if i not in _mutate_apply.MUTATIONS]
    assert not undefined, "--all names undefined mutation(s): %s" % ", ".join(undefined)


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
