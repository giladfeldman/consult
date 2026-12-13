"""The failure modes the 2026-08-25 usage scan found recorded in prose and enforced by nothing.

The standing rule this suite exists to satisfy: a failure mode written down and guarded by
nothing is a live defect, because the next session reads the prose as coverage and stops
looking. Three of those are closed here.

1. A CONSULT INHERITS THE BRIEF'S PREMISES, and the gate cannot see it. Three providers
   produced a careful, well-reasoned protocol and not one asked whether the protocol should
   exist -- because the brief did not invite that question. Every seat passed every gate.
   (Lesson recorded 2026-08-25.)

   Its sibling: all three seats independently recommended the status line as a context sensor,
   and measurement showed the status line does not run in the Claude Code desktop app at all.
   The SAME round had all three attack the brief's 50% premise, where they were right. So the
   lesson is not "distrust unanimity" -- it is that agreement on a REASONING question is
   evidence and agreement on an unobservable ENVIRONMENT fact is a shared prior. Asking each
   seat what measurement would refute its own recommendation separates the two.

   Both are brief-craft failures, so the guard is `brief_gaps()` -- a checklist printed BEFORE
   dispatch, while it can still change the answers and before the quota is spent.

2. THE ARCHIVER SWALLOWED A FAILED MOVE (`except OSError: pass`). A file that cannot be moved
   stays in the round directory and is presented as part of the current round -- the exact
   false green `clear_round_dir` was written to prevent, arriving by the error path.

3. THE PROBE HAD NO RETRY. grok's probe died on `Connection lost, reconnecting to
   agentn.global.api5.cursor.sh` (exit 1, 0 chars, 30.2s), the ladder substituted `grok-fast`,
   that seat then failed the round's challenge, and the round finished DEGRADED. A 30-second
   network blip cost an entire PROVIDER, on a seat whose `last_ok` was six minutes earlier.
   SKILL.md already promised a retry for a seat that "never got to answer"; that promise
   described `run_seat` and did not reach the probe.

Run: python test_usagescan_20260825.py     Mutations: bash mutate.sh --usagescan
"""

import io
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C
import validate_output as V


# =====================================================================================
# 1. THE BRIEF CHECKLIST -- the two failures the gate structurally cannot see
# =====================================================================================

FULLY_SPECIFIED = (
    "Review the plan for the rollover mechanism. Should this exist at all -- 'do nothing' is "
    "an allowed answer. What question should I have asked instead? Name the assumptions this "
    "brief treats as settled. The tree is frozen at commit 31d3f7d. Quote the line you cite "
    "verbatim under each file:line. What measurement would refute your recommendation? "
    "Findings: 0 is a legitimate answer. Another consultant answers this brief independently "
    "and you will not see their answer.")


def test_a_brief_that_asks_for_everything_has_no_gaps():
    """THE FALSE-RED CONTROL, and it comes first. A checklist that fires on a good brief
    trains the reader to skip the block, which costs more than never having written it."""
    assert C.brief_gaps(FULLY_SPECIFIED) == [], C.brief_gaps(FULLY_SPECIFIED)


def test_each_clause_is_detected_by_its_absence():
    """Two-sided, clause by clause: removing exactly one clause must surface exactly that
    code, and no others. Without this the checklist could be firing for the wrong reasons."""
    removals = {
        "PREMISE": ("Should this exist at all -- 'do nothing' is an allowed answer. ", ""),
        "REFRAME": ("What question should I have asked instead? Name the assumptions this "
                    "brief treats as settled. ", ""),
        "COMMIT": ("The tree is frozen at commit 31d3f7d. ", ""),
        "QUOTE": ("Quote the line you cite verbatim under each file:line. ", ""),
        "FALSIFY": ("What measurement would refute your recommendation? ", ""),
        "ALLCLEAR": ("Findings: 0 is a legitimate answer. ", ""),
        "INDEPENDENCE": ("Another consultant answers this brief independently and you will "
                         "not see their answer.", ""),
    }
    for code, (old, new) in removals.items():
        assert old in FULLY_SPECIFIED, "the control brief no longer contains %r" % code
        got = [c for c, _h in C.brief_gaps(FULLY_SPECIFIED.replace(old, new))]
        assert got == [code], (code, got)


def test_a_pure_defect_hunt_is_not_asked_whether_the_code_should_exist():
    """`should this exist at all?` is incoherent asked of "can this function return a wrong
    number", and firing it there would train the reader to skip the whole block. PREMISE is
    for briefs that ask for a plan or a recommendation -- and so is REFRAME, for the same
    reason: a defect hunt's question is fixed by the code under review, while a design brief's
    framing is exactly what a seat should be invited to attack (seen 2026-08-28)."""
    hunt = ("Can this return a WRONG number rather than no number? Frozen at commit abc1234. "
            "Quote the line verbatim. Findings: 0 is legitimate. Another reviewer answers "
            "independently. What measurement would disprove your finding?")
    assert C.brief_gaps(hunt) == [], C.brief_gaps(hunt)
    # ...and the same brief, once it asks for a recommendation, DOES get the premise line.
    designish = hunt + " Recommend an approach for the redesign."
    assert [c for c, _h in C.brief_gaps(designish)] == ["PREMISE", "REFRAME"]




def test_a_fix_brief_must_name_the_class_and_ask_for_other_members():
    """CLASS (2026-11-18; an earlier extractor fix on 2026-11-10). Two-sided: a brief
    reviewing a fix that never names the defect class gets CLASS; the same brief asking for
    other members of the class does not; and a brief that reviews no fix is never asked."""
    fix = FULLY_SPECIFIED + " Review the fix for the comma bug in the numeric matcher."
    assert [c for c, _h in C.brief_gaps(fix)] == ["CLASS"], C.brief_gaps(fix)
    named = fix + (" The class: a separator read as part of a number. Find other members "
                   "of this class in every matcher family.")
    assert C.brief_gaps(named) == [], C.brief_gaps(named)
    assert "CLASS" not in [c for c, _h in C.brief_gaps(FULLY_SPECIFIED)]


def test_class_is_not_silenced_by_an_unrelated_class_and_fires_on_defect_words():
    """2026-11-19 tier-2 consult (Sonnet), findings 6-7. The satisfier `\\bclass\\b` let a fix brief
    that merely mentions a Python class go quiet; the trigger missed briefs that say 'patch' or
    'corrects' instead of 'fix'/'bug'. 'wrong number' stays OUT of the trigger: it is the
    question of a pure defect hunt, which reviews no fix (test_a_pure_defect_hunt_...)."""
    pyclass = FULLY_SPECIFIED + (" Review the fix to the Matcher class; the class method "
                                 "parse() now strips commas.")
    assert "CLASS" in [c for c, _h in C.brief_gaps(pyclass)], C.brief_gaps(pyclass)
    for wording in ("Review the patch to the numeric matcher.",
                    "This change corrects the numeric matcher.",
                    "Check the correction to the numeric matcher."):
        b = FULLY_SPECIFIED + " " + wording
        assert "CLASS" in [c for c, _h in C.brief_gaps(b)], (wording, C.brief_gaps(b))
    for named in ("The defect class: a separator read as part of a number.",
                  "Find other members of this bug class.",
                  "Which sibling code paths share the same mechanism?"):
        b = pyclass + " " + named
        assert "CLASS" not in [c for c, _h in C.brief_gaps(b)], (named, C.brief_gaps(b))


def test_an_empty_brief_does_not_crash_the_checklist():
    assert C.brief_gaps("") == []
    assert C.brief_gaps(None) == []


# =====================================================================================
# 2. THE ARCHIVER MUST NOT SWALLOW A FAILED MOVE
# =====================================================================================

def test_a_file_that_cannot_be_archived_is_reported_not_swallowed():
    """MEASURED on this machine before the test was written: an open handle makes
    `shutil.move` raise PermissionError [WinError 32], and an unlocked file in the same
    directory moves fine. The two-sided control matters -- a test where nothing moves proves
    the harness broke, not that the guard works."""
    d = tempfile.mkdtemp(prefix="consult-archiver-")
    try:
        locked = os.path.join(d, "03-grok.REFUSAL.txt")
        freefile = os.path.join(d, "01-sonnet.md")
        with io.open(freefile, "w", encoding="utf-8") as fh:
            fh.write("a previous round's answer")
        held = io.open(locked, "w", encoding="utf-8")
        held.write("a previous round's refusal")
        held.flush()
        try:
            dest, stragglers = C.clear_round_dir(d)
            if not stragglers:
                # POSIX moves an open file happily, so the case cannot arise there. On
                # Windows it MUST -- measured above. Returning quietly on every platform
                # would let the `except OSError: pass` mutation slip through green, which
                # is the one thing this test exists to prevent.
                assert os.name != "nt", (
                    "an open handle no longer blocks the move on Windows, OR the archiver "
                    "is swallowing the failure again -- %s" % os.listdir(d))
                return
            names = [n for n, _e in stragglers]
            assert names == ["03-grok.REFUSAL.txt"], stragglers
            # the CONTROL half: the unlocked file really was archived
            assert os.path.isfile(os.path.join(dest, "01-sonnet.md")), os.listdir(dest)
            # and the straggler really is still sitting in the round directory
            assert os.path.isfile(locked)
        finally:
            held.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_clean_archive_reports_no_stragglers():
    d = tempfile.mkdtemp(prefix="consult-archiver-")
    try:
        with io.open(os.path.join(d, "01-sonnet.md"), "w", encoding="utf-8") as fh:
            fh.write("x")
        dest, stragglers = C.clear_round_dir(d)
        assert stragglers == [], stragglers
        assert os.path.isfile(os.path.join(dest, "01-sonnet.md"))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_an_empty_dir_still_returns_a_pair():
    """The caller unpacks two values unconditionally; every return path must supply them or
    the round dies on a TypeError in the one place it is trying to be careful."""
    d = tempfile.mkdtemp(prefix="consult-archiver-")
    try:
        assert C.clear_round_dir(d) == (None, [])
        assert C.clear_round_dir(os.path.join(d, "nope")) == (None, [])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_the_manifest_carries_the_stale_files():
    """A reader of ROUND.json alone must be able to learn the directory is mixed. This pins
    the key's presence in the source, because building a real manifest needs a real round."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    assert '"stale_files"' in src, "the manifest no longer records unarchivable files"
    assert "stale_files = []" in src, "stale_files must be defined on the resume path too"


# =====================================================================================
# 3. THE PROBE IS RETRIED ONCE ON A TRANSIENT FAILURE
# =====================================================================================

class _FakeRuns(object):
    """Replaces the subprocess layer. Each entry is (stdout, stderr, rc, timed_out)."""

    def __init__(self, *runs):
        self.runs = list(runs)
        self.calls = 0

    def __call__(self, argv, cwd, timeout, env, stdin_text=""):
        self.calls += 1
        return self.runs[min(self.calls - 1, len(self.runs) - 1)]


def _probe_with(monkey_runs, seat_name="sol"):
    cfg = C.load_seats()
    saved = (C._run_bash_seat, C._run_powershell_seat, C.seat_binary, C.record_health)
    try:
        C._run_bash_seat = monkey_runs
        C._run_powershell_seat = lambda argv, cwd, timeout, env: monkey_runs(
            argv, cwd, timeout, env)
        C.seat_binary = lambda _cfg, _name: ("C:\\fake\\codex.CMD", "test")
        C.record_health = lambda *a, **k: None      # never touch the live health file from a test
        return C.probe(cfg, seat_name)
    finally:
        (C._run_bash_seat, C._run_powershell_seat, C.seat_binary, C.record_health) = saved


NETWORK_DROP = ("", "cursor-agent.CMD : Connection lost, reconnecting to "
                    "https://agentn.global.api5.cursor.sh (attempt 1)...", 1, False)


def test_a_transient_probe_failure_is_retried_and_can_recover():
    """THE RECORDED EVENT. First attempt is the real 2026-08-25 network drop; second answers.
    Without the retry this seat was dropped from the roster and its whole PROVIDER with it."""
    runs = _FakeRuns(NETWORK_DROP, ("PONG-PLACEHOLDER", "", 0, False))
    r = _probe_with(runs)
    assert runs.calls == 2, runs.calls
    assert r["attempts"] == 2, r
    assert r["first_attempt_verdict"] in V.TRANSIENT, r
    # The second run cannot echo a nonce it was never told, so it is NOT expected to be OK --
    # what is pinned here is that the retry HAPPENED. See the next test for the recovery text.
    assert r["verdict"] != V.OK or "recovered" in r["reason"], r


def test_a_network_drop_names_the_network_rather_than_dumping_stderr():
    """It landed as a bare CRASHED whose reason was a truncated stderr dump, which reads like
    a broken install and sends the operator to debug the install. The verdict is unchanged --
    CRASHED is in TRANSIENT either way -- so this changes only what the human does next."""
    hit = V._refusal_in(NETWORK_DROP[1], "stderr")
    assert hit is not None, "the measured network-drop string is not recognised"
    assert hit[0] == V.CRASHED, hit
    assert "Connection lost" in hit[1], hit


def test_a_quota_wall_is_not_retried():
    """Asking twice buys nothing and the second ask is another vendor's quota. Only verdicts
    meaning the seat NEVER GOT TO ANSWER are retried."""
    runs = _FakeRuns(("", "429 rate limit exceeded", 1, False))
    r = _probe_with(runs)
    assert runs.calls == 1, runs.calls
    assert r["attempts"] == 1, r
    assert r["verdict"] not in V.TRANSIENT, r


def test_an_unresolvable_seat_still_reports_the_attempt_fields():
    """The early return predates the retry loop. If it stops carrying these keys, anything
    reading the probe rows gets a KeyError on exactly the seats that failed worst."""
    cfg = C.load_seats()
    saved_bin, saved_health = C.seat_binary, C.record_health
    try:
        C.seat_binary = lambda _cfg, _name: (None, None)
        C.record_health = lambda *a, **k: None
        r = C.probe(cfg, "sol")
    finally:
        C.seat_binary, C.record_health = saved_bin, saved_health
    assert r["verdict"] == "UNRESOLVED" and r["attempts"] == 1, r
    assert "first_attempt_verdict" in r, sorted(r)


def test_each_probe_attempt_gets_a_fresh_nonce_and_a_fresh_cwd():
    """Reusing either would let a straggler from the first attempt satisfy the second -- the
    same cross-invocation contamination measured on cursor-agent in a shared workspace."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    body = src.split("def probe(cfg, name):", 1)[1].split("\ndef ", 1)[0]
    loop = body.split("while attempt < PROBE_ATTEMPTS:", 1)[1]
    assert 'nonce = "PONG-%s"' in loop, "the nonce is minted outside the retry loop"
    assert "tempfile.mkdtemp" in loop, "the scratch cwd is created outside the retry loop"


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


def test_a_design_brief_without_the_reframe_clause_gets_it_appended(tmp_path):
    """2026-08-28: the SEATS must be prompted to attack the
    brief, so the clause is written into the seats' copy rather than warned about.
    Two-sided: a design brief lacking it gains it (and then no longer reports REFRAME); a
    brief that already carries it, and a pure defect hunt, are left byte-identical."""
    design = tmp_path / "design.md"
    design.write_text("Recommend an approach for the redesign. Should this exist at all -- "
                      "do nothing is allowed.", encoding="utf-8")
    assert "REFRAME" in [c for c, _h in C.brief_gaps(design.read_text(encoding="utf-8"))]
    assert C.ensure_reframe(str(design)) is True
    body = design.read_text(encoding="utf-8")
    assert body.endswith(C.REFRAME_CLAUSE)
    assert "REFRAME" not in [c for c, _h in C.brief_gaps(body)]
    assert C.ensure_reframe(str(design)) is False            # idempotent
    assert design.read_text(encoding="utf-8") == body

    hunt = tmp_path / "hunt.md"
    hunt.write_text("Can this return a WRONG number? Quote the line verbatim.", encoding="utf-8")
    before = hunt.read_text(encoding="utf-8")
    assert C.ensure_reframe(str(hunt)) is False
    assert hunt.read_text(encoding="utf-8") == before


def test_run_round_appends_reframe_to_the_scratch_copy_never_the_original(tmp_path):
    """The committed brief is what a reader checks later; only `secure_brief`'s scratch copy
    may change."""
    orig = tmp_path / "brief.md"
    orig.write_text("Recommend an approach. Should this exist? do nothing is fine.",
                    encoding="utf-8")
    safe, _inside = C.secure_brief(str(orig), str(tmp_path / "out"))
    assert C.ensure_reframe(safe) is True
    assert "added by consult" in open(safe, encoding="utf-8").read()
    assert "added by consult" not in orig.read_text(encoding="utf-8")
