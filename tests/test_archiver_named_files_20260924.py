"""The round archiver must not move a file the brief NAMES.

THE DEFECT (measured 2026-09-21, a regression: "the archiver moves everything in
--out-dir EXCEPT the brief"). A brief written to `<round-dir>/BRIEF.md` pointed seats at
`<round-dir>/DIFF.patch` by absolute path. `secure_brief()` protected the brief; the archiver
then moved `DIFF.patch` -- written by this very round -- into `_archive-01/`. One seat said the
file "doesn't exist on disk" and recovered with `git diff`; the third provider returned 0 chars
and the round shipped DEGRADED. A guarantee that protected one FILE was read as protecting the
DIRECTORY. A later round (2026-09-22) hit the same missing diff.

Since 1.2.2 the archiver moves only files consult itself wrote (test_only_own_files_20261223.py);
this file covers what the brief names among those.

The fix: the archiver keeps every entry of --out-dir that the brief names, by basename or by
path, EXCEPT the round's own output names (NN-seat.md, *.REFUSAL.txt, ROUND*.json, _round.log),
which this round is about to rewrite and which are exactly the stale files the archiver exists
to move.

Run: python -m pytest -q test_archiver_named_files_20260924.py
"""
import io
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C
import outfiles as O


def _round_dir():
    d = tempfile.mkdtemp(prefix="consult-named-")
    for name, body in (("DIFF.patch", "diff --git a/x b/x\n"),
                       ("union.diff", "diff --git a/y b/y\n"),
                       ("unrelated.txt", "old notes\n"),
                       ("03-grok.REFUSAL.txt", "verdict: QUOTA\n"),
                       ("03-grok.md", "stale review\n"),
                       ("ROUND.json", "{}\n")):
        O.put(d, name, body)
    os.makedirs(os.path.join(d, "fixtures"))
    io.open(os.path.join(d, "fixtures", "case.json"), "w", encoding="utf-8").write("{}\n")
    return d


def test_a_file_the_brief_names_by_absolute_path_stays_in_place():
    d = _round_dir()
    brief = ("# Review\n\nRead the diff at `%s` and the fixture `%s`.\n"
             % (os.path.join(d, "DIFF.patch"), os.path.join(d, "fixtures", "case.json")))
    keep = C.brief_named_files(brief, d)
    dest, stragglers = C.clear_round_dir(d, keep=keep)
    assert stragglers == []
    assert os.path.isfile(os.path.join(d, "DIFF.patch")), "the named diff was archived"
    assert os.path.isfile(os.path.join(d, "fixtures", "case.json")), "the named fixture moved"
    assert os.path.isfile(os.path.join(dest, "unrelated.txt")), "an unnamed leftover must still go"


def test_a_file_the_brief_names_by_bare_filename_stays_in_place():
    d = _round_dir()
    keep = C.brief_named_files("Review union.diff (in this directory) for defects.\n", d)
    C.clear_round_dir(d, keep=keep)
    assert os.path.isfile(os.path.join(d, "union.diff"))
    assert not os.path.isfile(os.path.join(d, "DIFF.patch")), "an UNNAMED output is still archived"


def test_the_rounds_own_outputs_are_archived_even_when_the_brief_names_them():
    """A brief that says "compare with 03-grok.md" must not keep a stale review in the round
    directory, where this round will overwrite it and present it as current."""
    d = _round_dir()
    brief = "Last round 03-grok.md and 03-grok.REFUSAL.txt disagreed; see ROUND.json. DIFF.patch\n"
    keep = C.brief_named_files(brief, d)
    assert keep == {"DIFF.patch"}, keep
    dest, _ = C.clear_round_dir(d, keep=keep)
    for n in ("03-grok.md", "03-grok.REFUSAL.txt", "ROUND.json"):
        assert os.path.isfile(os.path.join(dest, n)), n


def test_a_name_that_is_only_a_substring_of_another_word_does_not_count():
    d = _round_dir()
    keep = C.brief_named_files("See MYDIFF.patches and union.diffstat for context.\n", d)
    assert keep == set(), keep


def test_without_names_to_keep_all_that_consult_wrote_goes_and_nothing_else():
    d = _round_dir()
    dest, _ = C.clear_round_dir(d)
    assert sorted(os.listdir(d)) == sorted([os.path.basename(dest), "fixtures", O.JOURNAL])


def test_run_round_passes_the_briefs_names_to_the_archiver():
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    i = src.index("def run_round("); j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert "clear_round_dir(out_dir, keep=" in body, "run_round must protect the named files"
    assert body.index("brief_named_files(") < body.index("clear_round_dir(out_dir"), \
        "the names must be computed before the archiver runs"


# ------------------------------------------------------------------ the brief itself
# REPORTED 2026-09-24 by another user: the brief lived INSIDE
# --out-dir as `00-BRIEF.md`. secure_brief() ran the round from a scratch copy, and the archiver
# then moved the ORIGINAL into _archive-01/ -- a brief never names itself, so
# brief_named_files() could not keep it. The committed round directory lacked its own brief,
# which SKILL.md says must be committed with the round so the next reader can check what was
# asked. The session moved it back by hand.

def _run_round_with_brief_at(rel_brief):
    import validate_output as V
    cfg = C.load_seats()
    d = tempfile.mkdtemp(prefix="consult-selfbrief-")
    brief = os.path.join(d, *rel_brief.split("/"))
    os.makedirs(os.path.dirname(brief), exist_ok=True)
    io.open(brief, "w", encoding="utf-8").write("# brief\n\nreview the thing.\n")
    O.put(d, "stale-notes.txt", "old round\n")
    saved = (C.run_seat, C.build_challenge, C.probe, C.gateway_warning)

    def fake_probe(cfg_, name):
        return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
                "verdict": V.OK, "ok": True, "seconds": 1.0, "attempts": 1,
                "first_attempt_verdict": V.OK, "reason": "stub"}

    def fake_run_seat(cfg_, name, brief_path, nonce, repo=None, challenge=None, **kw):
        return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
                "verdict": V.OK, "reason": "", "text": "x" * 900, "chars": 900,
                "seconds": 1.0, "rc": 0, "raw_stdout": "", "stderr": "", "attempts": 1}
    try:
        C.run_seat, C.probe = fake_run_seat, fake_probe
        C.build_challenge = lambda repo, nonce: None
        C.gateway_warning = lambda env=None: None
        C.run_round(cfg, brief, d, requested=["sonnet"], nonce="CONSULT-TESTSELFBRIEF")
    finally:
        (C.run_seat, C.build_challenge, C.probe, C.gateway_warning) = saved
    return d


def test_a_brief_inside_the_out_dir_stays_in_the_round_directory():
    d = _run_round_with_brief_at("00-BRIEF.md")
    assert os.path.isfile(os.path.join(d, "00-BRIEF.md")), \
        "the round's own brief was archived: %s" % os.listdir(d)
    arch = [n for n in os.listdir(d) if n.startswith("_archive")]
    assert arch and os.path.isfile(os.path.join(d, arch[0], "stale-notes.txt")), \
        "control: a genuine leftover must still be archived"


def test_a_brief_in_a_subdirectory_of_the_out_dir_keeps_that_subdirectory():
    d = _run_round_with_brief_at("inputs/BRIEF.md")
    assert os.path.isfile(os.path.join(d, "inputs", "BRIEF.md")), os.listdir(d)
