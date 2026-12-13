"""A missed challenge quote must say WHY it missed, and the round must say what would have
changed if misnumbering were forgiven -- without changing any verdict.

THE CASE (2026-09-24, a real round, Sonnet seat, CHALLENGE_MISSED 0 of 2).
The round asked for line 9 of two files. The seat's own transcript shows it READ both files
and its Read tool printed the right numbers -- line 9 was the planted text in each. It then
wrote its review into a plan file from memory and quoted line 8 of one file (the first half
of the same sentence) and line 14 of the other (a line naming the same module), each labelled
"line 9". The verdict was right: the seat did not reproduce what it was asked for. But the
record said only "reproduced 0 of 2 planted quotes -- no evidence this seat opened them",
which reads as fabrication, when the evidence says recall drift.

Design decision 2026-09-24: keep the verdict strict, label the reason, and add a side
analysis of what forgiving misnumbering would have changed. The side analysis never feeds a
verdict, a count or `complete`.

Run: python -m pytest -q test_challenge_analysis_20260924.py
"""
import io
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import challenge_analysis as CA

RULES = (
    "# The rule register -- MOVED\n\n"
    "This file is a pointer. Its content now lives in\n"
    "**[`standards/CONSTITUTION.md`](CONSTITUTION.md), Part I**, together with the other two --\n"
    "because three files meant nobody read any of them (author, 2026-08-20).\n\n"
    "Do not add content here. `test_rules_are_answered.py::test_the_constitution_is_the_only_copy`\n"
    "fails if this file grows a table row or a heading, so a rule written here would break the\n"
    "build rather than quietly become the second copy nobody opens.\n")
BRIEF15 = (
    "# Round 15\n\n## The files under review\n\nEverything below is repo-relative.\n\n"
    "    standards/tools/bridge_arm.py        NEW, ~470 lines -- the whole risk is here\n"
    "    standards/tools/score_delivery.py    NEW, ~170 lines\n"
    "    standards/tools/provenance.py        CHANGED: LAYERS, AUTHORED, AUTHORED_ELSEWHERE\n"
    "    standards/tools/accept_plan.py       CHANGED: two rows in WHAT_ACCEPTING_DOES\n"
    "    standards/tests/test_bridge_arm.py   NEW -- the 13 guards claimed for bridge_arm\n"
    "    standards/tests/test_score_delivery.py  NEW\n\n"
    "The contracts `bridge_arm` must satisfy are in `standards/tools/provenance.py`\n"
    "(`problems`, `unquoted`, `_document_problem`, `_values`, `_rounds_to`, `MINUS`, `NUMBER`)\n")
CHALLENGE = [
    {"file": "standards/RULES.md", "line": 9,
     "text": "build rather than quietly become the second copy nobody opens."},
    {"file": "docs/round15-brief.md", "line": 9,
     "text": "    standards/tools/provenance.py        CHANGED: LAYERS, AUTHORED, AUTHORED_ELSEWHERE"},
]
# The seat's answer, in the shape it actually wrote.
REVIEW = (
    "Token: `CONSULT-TEST`\n\n"
    "- `standards/RULES.md` line 9 (verbatim): `fails if this file grows a table row or a "
    "heading, so a rule written here would break the`\n"
    "- `docs/round15-brief.md` line 9 (verbatim): ``The contracts `bridge_arm` must satisfy are "
    "in `standards/tools/provenance.py```\n\n## Findings\n\n1. something real.\n")


def _repo():
    d = tempfile.mkdtemp(prefix="consult-ca-")
    os.makedirs(os.path.join(d, "standards"))
    os.makedirs(os.path.join(d, "docs"))
    io.open(os.path.join(d, "standards", "RULES.md"), "w", encoding="utf-8").write(RULES)
    io.open(os.path.join(d, "docs", "round15-brief.md"), "w", encoding="utf-8").write(BRIEF15)
    return d


def test_a_real_line_at_the_wrong_number_is_labelled_misnumbered_with_its_offset():
    d = _repo()
    try:
        a = CA.analyse(REVIEW, CHALLENGE, d, brief_text="review these files")
        by = {x["file"]: x for x in a["items"]}
        assert by["standards/RULES.md"]["status"] == "misnumbered", by
        assert by["standards/RULES.md"]["quoted_lines"] == [8]
        assert by["standards/RULES.md"]["offset"] == -1
        assert by["docs/round15-brief.md"]["status"] == "misnumbered"
        assert by["docs/round15-brief.md"]["quoted_lines"] == [14]
        assert by["docs/round15-brief.md"]["offset"] == 5
        assert a["misnumbered"] == 2 and a["not_in_file"] == 0
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_quote_that_is_in_no_line_of_the_file_is_labelled_not_in_file():
    """Two-sided: the analysis must still be able to say 'invented'."""
    d = _repo()
    try:
        fake = ("- `standards/RULES.md` line 9 (verbatim): `every rule must be "
                "enforced by a test before it is merged into main`\n")
        a = CA.analyse(fake, CHALLENGE[:1], d, brief_text="")
        assert a["items"][0]["status"] == "not_in_file", a
        assert a["misnumbered"] == 0 and a["not_in_file"] == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_no_quote_at_all_is_labelled_no_quote():
    d = _repo()
    try:
        a = CA.analyse("## Findings\n\nnone.\n", CHALLENGE[:1], d, brief_text="")
        assert a["items"][0]["status"] == "no_quote", a
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_misnumbered_line_the_seat_could_have_copied_from_the_brief_is_flagged():
    """A line visible in the brief or a file it names proves nothing about opening the file,
    so the side analysis must not forgive it."""
    d = _repo()
    try:
        brief = "Context: fails if this file grows a table row or a heading, so a rule written here would break the\n"
        a = CA.analyse(REVIEW, CHALLENGE, d, brief_text=brief)
        by = {x["file"]: x for x in a["items"]}
        assert by["standards/RULES.md"]["visible_in_brief"] is True
        assert by["docs/round15-brief.md"]["visible_in_brief"] is False
        assert a["forgivable"] == 1, a
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_the_reason_line_names_recall_drift_not_fabrication():
    d = _repo()
    try:
        a = CA.analyse(REVIEW, CHALLENGE, d, brief_text="")
        line = CA.reason_suffix(a)
        assert "real line 8" in line and "real line 14" in line and "recall drift" in line, line
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_sensitivity_reports_what_would_change_and_changes_no_verdict():
    results = [
        {"seat": "sol", "provider": "openai", "verdict": "OK", "challenge": {"asked": 2, "matched": 2}},
        {"seat": "opus", "provider": "anthropic", "verdict": "OK", "challenge": {"asked": 2, "matched": 1}},
        {"seat": "sonnet", "provider": "anthropic", "verdict": "CHALLENGE_MISSED",
         "challenge": {"asked": 2, "matched": 0},
         "challenge_analysis": {"forgivable": 2, "misnumbered": 2, "not_in_file": 0, "items": []}},
        {"seat": "grok", "provider": "xai", "verdict": "CHALLENGE_MISSED",
         "challenge": {"asked": 2, "matched": 0},
         "challenge_analysis": {"forgivable": 0, "misnumbered": 0, "not_in_file": 2, "items": []}},
    ]
    before = [dict(r) for r in results]
    s = CA.sensitivity(results)
    assert s["would_count"] == ["sonnet"], s
    assert s["seats_now"] == 2 and s["seats_if_forgiven"] == 3, s
    assert s["providers_now"] == ["anthropic", "openai"]
    assert s["providers_if_forgiven"] == ["anthropic", "openai"], "sonnet adds no new provider"
    assert "does not change any verdict" in s["note"]
    assert results == before, "the side analysis must not mutate a result"


def test_sensitivity_is_none_when_nothing_was_misnumbered():
    assert CA.sensitivity([{"seat": "sol", "provider": "openai", "verdict": "OK",
                             "challenge": {"asked": 2, "matched": 2}}]) is None


# ------------------------------------------------------------------ wiring into consult.py

def test_a_missed_seat_result_carries_the_analysis_and_a_reason_that_says_why():
    import consult as C
    d = _repo()
    brief = os.path.join(d, "brief.md")
    io.open(brief, "w", encoding="utf-8").write("# brief\n\nreview the files.\n")
    try:
        res = {"seat": "sonnet", "verdict": "CHALLENGE_MISSED", "text": REVIEW,
               "reason": "reproduced 0 of 2 planted quotes from the files under review",
               "challenge": {"asked": 2, "matched": 0, "missed": CHALLENGE}}
        C.annotate_challenge(res, d, brief)
        assert res["verdict"] == "CHALLENGE_MISSED", "the verdict must never change"
        assert res["challenge_analysis"]["misnumbered"] == 2
        assert "recall drift" in res["reason"] and "line 14" in res["reason"], res["reason"]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_an_ok_seat_with_one_miss_is_annotated_but_its_reason_is_untouched():
    import consult as C
    d = _repo()
    try:
        res = {"seat": "opus", "verdict": "OK", "text": REVIEW, "reason": "",
               "challenge": {"asked": 2, "matched": 1, "missed": CHALLENGE[:1]}}
        C.annotate_challenge(res, d, None)
        assert res["verdict"] == "OK" and res["reason"] == ""
        assert res["challenge_analysis"]["items"][0]["status"] == "misnumbered"
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_the_refusal_record_lists_each_missed_quote():
    import consult as C
    d = tempfile.mkdtemp(prefix="consult-ca-rec-")
    try:
        res = {"seat": "sonnet", "provider": "anthropic", "verdict": "CHALLENGE_MISSED",
               "reason": "x", "text": REVIEW, "seconds": 1.0, "rc": 0,
               "challenge_analysis": {"items": [
                   {"file": "standards/RULES.md", "asked_line": 9, "status": "misnumbered",
                    "quoted_lines": [8], "offset": -1, "visible_in_brief": False}],
                   "misnumbered": 1, "not_in_file": 0, "forgivable": 1}}
        C.write_seat_result(d, 1, res)
        body = io.open(os.path.join(d, "01-sonnet.REFUSAL.txt"), encoding="utf-8").read()
        assert "quote analysis:" in body and "asked line 9" in body and "real line(s) 8" in body, body
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_round_json_carries_the_side_analysis_and_an_unchanged_label():
    import consult as C
    import validate_output as V
    cfg = C.load_seats()
    d = tempfile.mkdtemp(prefix="consult-ca-round-")
    bdir = tempfile.mkdtemp(prefix="consult-ca-brief-")
    brief = os.path.join(bdir, "brief.md")
    io.open(brief, "w", encoding="utf-8").write("# brief\n\nreview.\n")
    analysis = {"items": [], "misnumbered": 2, "not_in_file": 0, "forgivable": 2}

    def fake_probe(cfg_, name):
        return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
                "verdict": V.OK, "ok": True, "seconds": 1.0, "attempts": 1,
                "first_attempt_verdict": V.OK, "reason": "stub"}

    def fake_run_seat(cfg_, name, brief_path, nonce, repo=None, challenge=None, **kw):
        missed = name == "sonnet"
        r = {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
             "verdict": V.CHALLENGE_MISSED if missed else V.OK, "reason": "", "text": "x" * 900,
             "chars": 900, "seconds": 1.0, "rc": 0, "raw_stdout": "", "stderr": "", "attempts": 1,
             "challenge": {"asked": 2, "matched": 0 if missed else 2}}
        if missed:
            r["challenge_analysis"] = analysis
        return r
    saved = (C.run_seat, C.build_challenge, C.probe, C.gateway_warning)
    try:
        C.run_seat, C.probe = fake_run_seat, fake_probe
        C.build_challenge = lambda repo, nonce: None
        C.gateway_warning = lambda env=None: None
        manifest, _ = C.run_round(cfg, brief, d, requested=["sonnet", "sol"], nonce="CONSULT-TESTCA")
    finally:
        (C.run_seat, C.build_challenge, C.probe, C.gateway_warning) = saved
        shutil.rmtree(bdir, ignore_errors=True)
    try:
        s = manifest.get("sensitivity")
        assert s and s["would_count"] == ["sonnet"], s
        assert manifest["label"].startswith("1 seat(s)"), "the headline must not count it"
        row = [r for r in manifest["seats"] if r["seat"] == "sonnet"][0]
        assert row.get("challenge_analysis") == analysis
    finally:
        shutil.rmtree(d, ignore_errors=True)
