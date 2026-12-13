"""A seat that SAYS it could not do the review was recorded verdict=OK.

THE RECORDED EVENTS (the answers below are short synthetic stand-ins that keep the exact phrases
and structure of the real ones)
    2026-10-01: Sonnet answered in 16 s, 1,204 chars -- "I could not do the review. The
    proposal file ... is outside the directories my file tools can read" and
    "CHECKED: 0 demotions opened, 0 merges checked". The round printed `OK sonnet ... OK`.

    2026-10-01: another seat wrote "Bash was disabled, so I could not run `git show` ... I did
    **not** review items 1, 2 and 4", and marked three areas "Not reviewed."
    ROUND.json: verdict OK, complete: true.

    A fast Grok seat could not read the frozen tree, marked six items "Not reviewed." and said
    itself "That is not a clean "no defect" pass." consult.py scored it OK; the calling session
    had to re-label it by hand.

    Found by the scan that wrote this suite (717 answers recorded OK): a Sonnet answer that
    wrote "**not reviewed.** I only grepped its cards ... I can't call it clean." Also recorded OK.

THE MECHANISM. Every one of these carried the nonce and reproduced the planted quotes, so
`classify()` took the proof-of-reading bypass and returned OK. That proof shows the seat OPENED
the challenge files. It says nothing about whether the seat reviewed what the brief asked, and
here the seat said in its own words that it had not. A round built on these rows reported
coverage it did not have.

Run: python -m pytest -q test_declared_coverage_20261001.py     Mutations: bash mutate.sh --coverage
"""
import io
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C
import validate_output as V

NOT_REVIEWED = getattr(V, "NOT_REVIEWED", "NOT_REVIEWED")
PARTIAL_REVIEW = getattr(V, "PARTIAL_REVIEW", "PARTIAL_REVIEW")
CLAUDE = {"cli": "claude"}

# The challenges those rounds planted (synthetic stand-ins for each round's ROUND-PROGRESS.json).
R12_CHALLENGE = [
    {"file": "notes/a-check-never-seen-red.md", "line": 62,
     "text": "deliverable folder reported `junk_files: PASS` while the single file it was "
             "written to"},
    {"file": "notes/agent-trust-grants.md", "line": 29,
     "text": "earlier in the same session and the file is in the repo. A claim-without-action "
             "accusation that was"},
]
R3B_CHALLENGE = [
    {"file": "reviews/item-14.md", "line": 14,
     "text": "example/config.toml:1-37; example/manifest.json:19 (`\"test\": "
             "\"example run\"`); check-guide.md:34,95-101; git log -- "
             "example/config.toml (2026-04-14, abc1234)"},
    {"file": "reviews/item-10.md", "line": 10,
     "text": "- score: 2 (benefit medium + evidence + risk medium + effort M)"},
]
R58_CHALLENGE = [
    {"file": "docs/example/03-seat.md",
     "line": 25,
     "text": "if grep -q \"BELOW THE FLOOR\" \"$OUT/result.txt\" 2>/dev/null; then"},
    {"file": "experiments/example/README.md", "line": 178,
     "text": "3. **A discarded answer was unrecoverable.** Before `--raw-out`, a chunk whose "
             "answer did"},
]


def _classify(text, nonce, challenge=None, seat=CLAUDE, plans_dir=os.devnull, started_at=None):
    return V.classify(seat, text, "", 0, nonce=nonce, challenge=challenge,
                      plans_dir=plans_dir, started_at=started_at)


# --- the reproductions: each was recorded OK -------------------------------------------------

def test_r12_could_not_do_the_review_is_not_reviewed():
    r = _classify(R12_SONNET, "CONSULT-717C9812E98E-SONNET", R12_CHALLENGE)
    assert r["verdict"] == NOT_REVIEWED, (r["verdict"], r["reason"])
    assert "could not do the review" in r["reason"], r["reason"]
    assert "could not do the review" in r.get("refusal_evidence", ""), r


def test_r58_grok_fast_not_a_clean_pass_is_not_reviewed():
    r = _classify(R58_GROKFAST, "CONSULT-42DC6C1F5174-GROKFAST", R58_CHALLENGE, seat={})
    assert r["verdict"] == NOT_REVIEWED, (r["verdict"], r["reason"])


def test_r3b_items_not_reviewed_is_partial_not_ok():
    """The live example the fix was asked for: real findings on two areas, none on three."""
    r = _classify(R3B_SONNET, "CONSULT-26662F3ADFFB-SONNET", R3B_CHALLENGE)
    assert r["verdict"] == PARTIAL_REVIEW, (r["verdict"], r["reason"])
    # The record quotes the seat as written, bold markers included.
    assert "I did **not** review items 1, 2 and 4" in r["reason"], r["reason"]


def test_the_evidence_shows_the_phrase_on_a_long_line():
    """A seat's paragraph is often one line. The first version cut the evidence at 300 chars
    from the line start, so a phrase further in left a record that did not show the reason."""
    para = ("**Coverage:** " + "I read `a.py` and `b.py` closely and traced every caller. " * 9
            + "I did **not** review items 3 and 5, which had no diff.")
    text = ("## Verification\n\nCONSULT-AAAABBBBCCCC-SONNET\n\n## Findings\n\n"
            "- `a.py:12` drops the last row.\n\n" + para + "\n")
    r = _classify(text, "CONSULT-AAAABBBBCCCC-SONNET")
    assert r["verdict"] == PARTIAL_REVIEW, (r["verdict"], r["reason"])
    assert "I did **not** review items 3 and 5" in r["refusal_evidence"], r["refusal_evidence"]

    # The phrase is FOUND with bold markers dropped but QUOTED from the original, so the
    # column must be mapped back; 80 bold words before it shift it by 320 characters.
    para = "**word** " * 80 + "I did not review items 2 and 3."
    r = _classify(text.replace("- `a.py:12`", para + "\n- `a.py:12`"),
                  "CONSULT-AAAABBBBCCCC-SONNET")
    assert "I did not review items 2 and 3" in r["refusal_evidence"], r["refusal_evidence"]


def test_r05_file_marked_not_reviewed_is_partial():
    r = _classify(R05_SONNET, "CONSULT-C1BC29BCC008-SONNET")
    assert r["verdict"] == PARTIAL_REVIEW, (r["verdict"], r["reason"])
    assert "not reviewed" in r["reason"].lower(), r["reason"]


def test_the_ordinary_path_catches_it_too():
    """No challenge planted (a round without --repo): the answer reaches the LAST `return out`
    of classify, not the proof bypass. Both exits must check."""
    r = _classify(R12_SONNET, "CONSULT-717C9812E98E-SONNET", challenge=None)
    assert r["verdict"] == NOT_REVIEWED, (r["verdict"], r["reason"])


def test_a_declaration_recovered_from_a_plan_file_is_caught():
    """The third route to OK: the proof arrives in a plan file recovered after stdout."""
    plans = tempfile.mkdtemp(prefix="consult-plans-")
    try:
        started = time.time() - 5
        with io.open(os.path.join(plans, "seat-plan.md"), "w", encoding="utf-8") as fh:
            fh.write(R12_SONNET)
        r = _classify("Done. The full answer is in my plan file.",
                      "CONSULT-717C9812E98E-SONNET", R12_CHALLENGE, plans_dir=plans,
                      started_at=started)
        assert r.get("plan_file"), r
        assert r["verdict"] == NOT_REVIEWED, (r["verdict"], r["reason"])
    finally:
        shutil.rmtree(plans, ignore_errors=True)


def test_the_refusal_record_carries_the_seats_own_words():
    """`with the reason printed`: the REFUSAL file a reader opens must quote the sentence."""
    d = tempfile.mkdtemp(prefix="consult-declared-")
    try:
        r = _classify(R12_SONNET, "CONSULT-717C9812E98E-SONNET", R12_CHALLENGE)
        r.update({"seat": "sonnet", "provider": "anthropic", "seconds": 16.2, "rc": 0,
                  "raw_stdout": R12_SONNET, "stderr": ""})
        C.write_seat_result(d, 1, r)
        path = os.path.join(d, "01-sonnet.REFUSAL.txt")
        assert os.path.exists(path), "a seat that did not review got no REFUSAL record"
        rec = io.open(path, encoding="utf-8").read()
        assert "verdict: %s" % NOT_REVIEWED in rec, rec[:400]
        assert "I could not do the review" in rec.split("--- stdout ---")[0], rec[:600]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_not_retried_automatically():
    """The same access limit would refuse the same way; a retry spends a second quota."""
    assert NOT_REVIEWED not in V.TRANSIENT and PARTIAL_REVIEW not in V.TRANSIENT


# --- the false-red controls: these must stay OK ---------------------------------------------

def test_a_review_that_skips_unasked_extras_stays_ok():
    """MEASURED in the scan of recorded OK answers: a complete answer to every asked claim
    that also says "...rows, which I did not review" and "I did not review the eta-squared
    call sites" about material the brief never asked for. A broad `I did not review` pattern
    took it."""
    r = _classify(STATS_SONNET, "CONSULT-DD3CA708C8F8-SONNET")
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


def test_a_review_quoting_the_phrases_in_code_spans_stays_ok():
    """THE 2026-08-22 FAILURE, one table over: two genuine reviews were discarded as TRUST for
    QUOTING refusal strings while reviewing the pattern table. A review of this very gate
    quotes its phrases."""
    text = ("## Verification\n\nCONSULT-AAAABBBBCCCC-SONNET\n\n## Findings\n\n"
            "- `validate_output.py:140` matches `I could not do the review` and "
            "`CHECKED: 0` anywhere in the answer.\n"
            "```\nCHECKED: 0 demotions opened\n1. Not reviewed.\n```\n"
            "- `consult.py:1936` counts only OK rows, which is right. Findings: 0 beyond the "
            "above.\n")
    r = _classify(text, "CONSULT-AAAABBBBCCCC-SONNET")
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


def test_a_review_quoting_the_phrase_in_double_quotes_stays_ok():
    text = ("## Verification\n\nCONSULT-AAAABBBBCCCC-SONNET\n\n## Findings\n\n"
            "- `consult.py:1936`: the r12 seat wrote \"I could not do the review\" and the "
            "round counted it. Its row in ROUND.json says OK.\n"
            "- `validate_output.py:597`: classify() returns OK from two places.\n")
    r = _classify(text, "CONSULT-AAAABBBBCCCC-SONNET")
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


# --- synthetic fixtures: short stand-ins that keep the phrases and structure the gate reads ---
# Each mirrors the SHAPE of a seat answer that was once recorded OK: the nonce line, the
# reproduced challenge quotes, then a declaration of missing coverage. Do not tidy them: the
# gate reads the exact phrases ("I could not do the review", "I did **not** review items 1, 2
# and 4", "Not reviewed.", "CHECKED: 0", "not a clean "no defect" pass").

R12_SONNET = r'''## Verification

CONSULT-717C9812E98E-SONNET

`notes/a-check-never-seen-red.md` line 62:
`deliverable folder reported `junk_files: PASS` while the single file it was written to`

`notes/agent-trust-grants.md` line 29:
`earlier in the same session and the file is in the repo. A claim-without-action accusation that was`

## Findings

I could not do the review. The proposal file, `pool-final.json`, is outside the directories my file tools can read. The tool refused it with: "--restricted confines the file tools to the working directory." I did not try to get around that restriction with a shell command.

Without the proposal I don't know which cards are demoted or which groups are merged. Any finding I wrote would be invented, and the brief requires verbatim quotes tied to specific proposal entries.

CHECKED: 0 demotions opened, 0 merges checked

To unblock this, either of these would work:
- Copy `pool-final.json` into a directory I can read.
- Allow reads of the scratch path.
'''


R3B_SONNET = r'''## Verification

CONSULT-26662F3ADFFB-SONNET

`reviews/item-14.md` line 14:
example/config.toml:1-37; example/manifest.json:19 (`"test": "example run"`); check-guide.md:34,95-101; git log -- example/config.toml (2026-04-14, abc1234)

`reviews/item-10.md` line 10:
- score: 2 (benefit medium + evidence + risk medium + effort M)

**Coverage limit:** Bash was disabled, so I could not run `git show` on any commit. I read `toc-helper.py`, `gate.sh` and the five `inputs/*.diff` files. I did **not** review items 1, 2 and 4 (the router split, the closing checklists, `map-helper.py`) or the checker split, which has no diff in `inputs/`. I found nothing there because I did not look, not because those areas are clean.

## Findings

| Sev | Location | Quoted text | What goes wrong | Fix |
|---|---|---|---|---|
| MED | `gate.sh:25` | `"$helper" check --staged` | The wrapper is sourced by a pre-commit hook and this call is not guarded. If the helper raises, the commit fails although the comment says it never does. | Append `\|\| true`. |
| LOW | `toc-helper.py:104` | `at = title[2] + 1 if title else fm` | A file with no leading H1 gets its list at the very top, before any intro paragraph. | Insert after the first paragraph. |

## By area

**1. router split:** Not reviewed. I could not read the diff.

**2. closing checklists:** Not reviewed. I could not read the diff.

**3. toc helper and the gate:** I found no way to corrupt a file; one edge case is listed above.

**4. map helper:** Not reviewed.
'''


R05_SONNET = r'''Status: I've finished reading. Below are the findings, with an honest note at the end on how much I covered.

## Verification

CONSULT-C1BC29BCC008-SONNET

`ExampleApp/notes/probe-suite.md` line 5:
```
  `BASE_URL=https://example.test npx e2e test --config tests/probes.config.ts`
```

`ExampleApp/notes/roll-up.md` line 74:
```
- `Effect Size Computation` (`escalc`) -- placeholder only, no actual call
```

## Findings

```
FINDING 1 -- DISTORTED -- severity MED
file: ExampleApp/LESSONS.md
rule: "Do not let a cleaned-data function overwrite `data`: a missing data load must fail loudly"
card: notes/known-bugs.md
evidence: "Then `data` resolves to the base `data()` function, and every downstream analysis errors."
why: The rule fuses two separate bugs, so a reader would chase the wrong cause.
fix: Split the rule into two.
```

```
FINDING 2 -- MISCITED -- severity LOW
file: ExampleApp/notes/rules.md
rule: "Install packages only with a clean PATH"
card: notes/2026-06-25-install.md
evidence: "install.packages() segfaults from a bash shell; use a clean PATH."
why: The cited card has no exit code; another card of the same date has it.
fix: Cite the other card.
```

## Files with no findings

- `ExampleApp/docs/RULES.md`: no findings in the rules I checked.
- `ExampleApp/notes/iterate.md`: **not reviewed.** I only grepped its cards for a few facts. I can't call it clean.

CHECKED: about 75 of 128 rules checked against their cards; 29 cards opened in full.
'''


STATS_SONNET = r'''## Verification

Nonce echoed: `CONSULT-DD3CA708C8F8-SONNET`

`ExampleR/coverage/KNOWN_ISSUES.md` line 13:
```
(`correlational|n=50|eff=0.5`, nrep 40, seed 20260805) computed under `632f6ea`
```

`notes/review-guide.md` line 259:
```
5. **Empty input.** A green result from an empty input is a false green. Any
```

## Findings

I did not run R. Everything below comes from reading the code and the artifact.

**Claim 1: CONFIRMED for the mechanism.**
- Evidence: `run_coverage.R:326-331` scores a replicate as covered if it contains +truth or, failing that, -truth, so the rule applies to every package.
- Strongest reason it could be wrong: the artifact has no un-mirrored coverage column.

**Claim 2: CONFIRMED.**
- Evidence: `compute_ci_packages.R:366-371` passes the literal `"95%"` for an interval computed at the default level, and `run_coverage.R:314` scores whatever level the row carries.
- Strongest reason it could be wrong: the cell at n=20 has a Wilson interval that only just contains 0.90.

**Claim 3: REFUTED as stated.**
- Evidence: `compute_stats.R:629-630` passes an explicit method argument, so those rows are deterministic.

**Anything else that makes a published number wrong, not imprecise:**
- Any package whose level label disagrees with its real level is scored against the wrong nominal level. I did not audit the other rows, which I did not review, and I did not review the eta-squared call sites (99 artifact rows).
- The one-sample rows are scored against the right truth but with a wrong estimator, so they should be flagged as a harness defect.
'''


R58_GROKFAST = r'''I'll read the brief in full and follow only the review it specifies. The brief is a read-only defect hunt. I'll open the named verification lines and the diff, then check the surrounding engine code.## Verification

CONSULT-42DC6C1F5174-GROKFAST

`experiments/example/run-option.sh:174`

3. **A discarded answer was unrecoverable.** Before `--raw-out`, a chunk whose answer did

## Findings

The frozen tree `4b16dd1` is not the checkout that can be read. The working tree is a different commit, the diff is not in that working tree, and the scratch directory this seat was started in is empty. Command execution was blocked, so `git show` could not be run. The functions this brief names are not in the readable copy. No `file:line` from the changed engine is reported. That is not a clean "no defect" pass.

1. **Not reviewed.** The first named function at `4b16dd1` was not opened. No input is claimed.

4. **Not reviewed.** The second named function at `4b16dd1` was not opened. No false credit is claimed.

6. **Not reviewed.** The registry code at `4b16dd1` was not opened. No wrong insert is claimed.
'''
