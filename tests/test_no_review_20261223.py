"""An answer with no review in it is never OK, on any of the ways an answer becomes OK; a short
real answer still is. One probe per member; the refusals fail on 1.2.1 (audit 2026-12-22)."""
import os

import pytest

import validate_output as V

TOKEN = "CONSULT-TOKEN-123"
LINES = ["alpha_line = compute_alpha_value(argument_one, argument_two)",
         "beta_line = `compute_beta`(argument_three, argument_four)",
         "gamma_line = compute_gamma_value(argument_five, argument_six)"]
PLANTED = [{"file": "a.py", "line": i + 1, "text": t} for i, t in enumerate(LINES)]
BRIEF = "ACCEPT: the change is safe to release\nIs the alpha value computed correctly for an empty list of arguments?\nReply with findings.\n" + TOKEN
PROOF = TOKEN + "\n" + "\n".join(LINES) + "\n"

NOTHING = {
    "bare proof": PROOF,
    "quoted, with places": TOKEN + "\n" + "\n".join("> %s\n(a.py:%d)" % (t, i + 1) for i, t in enumerate(LINES)),
    "headings and labels": "# Proof of reading\n\nToken: %s\n\n**Planted lines**\n\n%s\n\n## Findings\n" % (
        TOKEN, "\n".join("%d. a.py line %d: `%s`" % (i + 1, i + 1, t) for i, t in enumerate(LINES))),
    "an introduction": "Here are the three lines you asked me to copy from the files:\n" + PROOF,
    "says it read": "I have read the brief and the files.\n" + PROOF + "Done.",
    "a count and no findings": PROOF + "findings: 3\n",
    "the brief's own words": PROOF + BRIEF.splitlines()[1],
    "narration": PROOF + "I'll now go through the compute functions one by one and check them.",
    "a plural name": PROOF + "## Results",
    "headings over the quotes": PROOF + "## Quotes from the files\n### Quote 1 (a.py:1)\n## What I checked\n",
    "says what comes next": PROOF + "I've read the files and will report findings next.",
    "says what is needed": PROOF + "First I need to check the configuration.",
    "an instruction of the brief": PROOF + "Reply with findings.",
    "says it is complete": PROOF + "Verification complete.",
    "a title": "# Review of the alpha module\n" + PROOF + "## Findings (3)\n## Files read\n",
    "fenced and wrapped": TOKEN + "\n```\n" + "\n".join(t.replace("(", "(", 1).replace(", ", ",\n", 1) for t in LINES) + "\n```\n",
}
REAL = {
    "yes": PROOF + "Yes.",
    "none": PROOF + "No issues found.",
    "zero": PROOF + "findings: 0",
    "one line": PROOF + "line 3 is wrong",
    "a file finding": PROOF + "The file is never closed.",
    "a reading finding": PROOF + "read() ignores the error it gets back",
    "on the quoted line": TOKEN + "\n" + LINES[1] + "\n" + LINES[2] + "\n1. HIGH a.py:1 `" + LINES[0] + "` divides by zero",
    "narration, then a finding": PROOF + "I'll list the defects.\n1. HIGH a.py:3 the count is wrong\n2. LOW a.py:9 unused",
    "narration, then a short answer": "I'll start by reading the files.\n" + PROOF + "That branch never runs.",
    "narration and an answer on one line": "Let me summarize: I read it all and did not spot a wrong path.\n" + PROOF,
    "the all-clear is a heading": "## No issues found\n\n" + PROOF,
    "ok": PROOF + "OK.",
    "read and found nothing": PROOF + "I've read both files and found nothing wrong with the change.",
    "the finding is a heading": PROOF + "## Missing lock around the update",
    "the verdict is a heading": PROOF + "## Verdict: no blocking defect",
    "here is the bug": PROOF + "Here is the bug: the token is logged in plain text.\nfindings: 1",
    "the option the brief offered": PROOF + "ACCEPT: the change is safe to release",
    "a table": PROOF + "| item | verdict |\n|---|---|\n| 1 | right |",
}


def classify(answer, **kw):
    kw.setdefault("min_chars", 40)
    return V.classify({}, answer, returncode=0, nonce=TOKEN, challenge=PLANTED, plans_dir=os.devnull,
                      source_text=BRIEF, **kw)


@pytest.mark.parametrize("name", sorted(NOTHING))
def test_proof_of_reading_alone_is_not_a_review(name):
    r = classify(NOTHING[name])
    assert r["verdict"] == V.EMPTY and r["reason"].startswith("no review: "), r
    assert r["repairable"]


@pytest.mark.parametrize("name", sorted(REAL))
def test_a_short_real_answer_is_still_ok(name):
    r = classify(REAL[name])
    assert r["verdict"] == V.OK, r["reason"]


def test_with_two_quotes_of_three_the_ordinary_gate_refuses_it_too():
    two = [dict(p, file="a.py") for p in PLANTED]
    r = V.classify({}, TOKEN + "\n1. a.py:1 " + LINES[0] + "\n2. a.py:2 " + LINES[1] + "\n", returncode=0,
                   nonce=TOKEN, challenge=two, min_chars=40, plans_dir=os.devnull)
    assert r["verdict"] == V.EMPTY and "no review" in r["reason"], r


def test_an_all_clear_in_a_planted_line_is_not_the_seats():
    lines = LINES[:2] + ['logger.info("No issues found.")  # said when the run ends']
    r = V.classify({}, TOKEN + "\n" + "\n".join(lines), returncode=0, nonce=TOKEN, min_chars=40, plans_dir=os.devnull,
                   challenge=[{"file": "a.py", "line": i + 1, "text": x} for i, x in enumerate(lines)])
    assert r["verdict"] == V.EMPTY and "no review" in r["reason"], r


def test_without_planted_lines_the_token_and_headings_are_not_a_review():
    r = V.classify({}, "# Review of the module\n\n%s\n\n## Findings\n\n# End of the review\n" % TOKEN, returncode=0,
                   nonce=TOKEN, min_chars=10, plans_dir=os.devnull)
    assert r["verdict"] == V.EMPTY and "no review" in r["reason"], r


def _with_plan(tmp_path, stdout, plan):
    started = os.path.getmtime(str(tmp_path)) - 5
    (tmp_path / "plan.md").write_text(plan, encoding="utf-8")
    return V.classify({"cli": "claude"}, stdout, returncode=0, nonce=TOKEN, challenge=PLANTED, min_chars=40,
                      plans_dir=str(tmp_path), started_at=started)


@pytest.mark.parametrize("stdout", ["", PROOF, "Planted lines:"])
def test_a_recovered_plan_file_with_only_the_proof_is_refused(tmp_path, stdout):
    r = _with_plan(tmp_path, stdout, PROOF)
    assert r.get("plan_file") and r["verdict"] == V.EMPTY and "no review" in r["reason"], r


def test_the_proof_on_stdout_and_the_review_in_the_plan_file_is_a_review(tmp_path):
    r = _with_plan(tmp_path, PROOF, "# Review\n%s\n1. HIGH a.py:3 the count is wrong for an empty list\n" % TOKEN)
    assert r["verdict"] == V.OK and r.get("plan_file") and "the count is wrong" in r["text"], r
