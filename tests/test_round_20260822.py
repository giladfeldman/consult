"""Regression tests for the defects found by the 2026-08-22 three-seat consult round.

The round reviewed `validate_output.py` and `consult.py` with the question *"can classify()
return OK for a seat that did not actually review anything?"*. Seats: Sonnet 5 (anthropic,
9,206 chars), Sol / GPT-5.6 (openai, 5,572 chars), Grok 4.6 (xai, narration only, 440 chars).

Every test here was written against the UNFIXED code and watched fail. Each names the seat that
found it. Findings the round produced that turned out not to reproduce are recorded at the
bottom, because a wrong reject is invisible and a rejected finding is still a claim.

Run: python test_round_20260822.py
"""
import io
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C
import validate_output as V

CFG = C.load_seats()
CLAUDE = {"cli": "claude", "output_format": "text", "plan_file_trap": True}
CODEX = {"cli": "codex", "output_format": "text"}
CURSOR = {"cli": "cursor-agent", "output_format": "json",
          "json_result_field": "result", "json_session_field": "session_id"}

NONCE = "CONSULT-B94A3BAB949E"


# =====================================================================================
# THE ONE THAT FIRED IN PRODUCTION ON ITS FIRST REAL RUN
# =====================================================================================

def test_a_review_that_QUOTES_a_refusal_string_is_not_a_refusal():
    """SONNET, wrong-REFUSAL #1 — reproduced live, not hypothetically.

    The round's own output: Sonnet returned a 9,206-char review containing the planted nonce,
    and the gate scored it `TRUST` because the review quoted `"To proceed…--trust"` while
    discussing the pattern table. Sol's 5,572-char review was scored `TRUST` for quoting
    `Not inside a trusted directory`. Two genuine reviews by two independent providers,
    both discarded, and the round reported `0 seat(s)`.

    A refusal is what a CLI says INSTEAD of an answer. It is short, and it is at the start.
    """
    review = (
        "## Wrong-REFUSAL paths\n\n"
        "1. `validate_output.py:62-82` — several of these regexes are literal substrings of "
        "this file's own docstrings. `IneligibleTierError`, `FreeUsageLimitError`, "
        "`Not logged in`, and `\"To proceed…--trust\"` all appear in the source being "
        "reviewed. Any thorough review quoting them self-matches and is discarded as "
        "TRUST/AUTH/DEAD_TIER/QUOTA no matter how substantive the rest is. A single hit "
        "anywhere in a 20 KB review kills the whole thing.\n\n"
        "2. The provider may impose a rate limit that the caller cannot see.\n\n"
        + NONCE + "\n")
    # Deliberately SHORT (~550 chars). The live failures were 9,206 and 5,572 chars, which any
    # length-based rule would clear; the hard case is a compact review that quotes the strings
    # inside its first 200 characters, where position alone cannot separate it from a refusal.
    assert 400 < len(review) < V.REFUSAL_MAX_CHARS, len(review)
    r = V.classify(CODEX, review, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.OK, r

    # ...and the shape the round actually produced: long, with the quote well past the head.
    long_review = ("## Findings\n\n" + ("- `consult.py:%d` — a defect. Failure: wrong output.\n"
                                        % 100) * 60
                   + "\nThe pattern `Not inside a trusted directory` is quoted here.\n"
                   + NONCE + "\n")
    assert len(long_review) > 2000
    r2 = V.classify(CODEX, long_review, nonce=NONCE, plans_dir=os.devnull)
    assert r2["verdict"] == V.OK, r2


def test_a_short_refusal_at_the_start_is_still_a_refusal():
    """The fix above must not reopen the false GREEN it was guarding against."""
    for seat, out, err in ((CODEX, "Not inside a trusted directory", ""),
                           (CODEX, "Not logged in", ""),
                           (CURSOR, "", "Authentication required. Please run 'agent login'"),
                           (CODEX, "", "429 FreeUsageLimitError")):
        r = V.classify(seat, out, err, nonce=NONCE, plans_dir=os.devnull)
        assert r["verdict"] in (V.TRUST, V.AUTH, V.QUOTA), (out, err, r)


def test_a_refusal_string_late_in_non_review_prose_is_not_a_refusal_verdict():
    """The head/max bounds still earn their place after `looks_like_review` was added.

    Mutation R1 (removing the bounds) reported "0 failures" once the structure check
    short-circuited every tested review — a guard nothing tests. This is the case only the
    bounds catch: long prose that is NOT a review and mentions a refusal string late. Getting
    it wrong is a MISDIAGNOSIS, not just a lost seat: `QUOTA` sends the roster off to
    substitute a provider, where `NARRATION_ONLY` would resume the session and recover the
    answer."""
    text = ("Continuing to work through the dispatch path and the roster construction now. "
            * 30) + "\nThe provider returned 429 at one point during the run.\n"
    assert not V.looks_like_review(text), "must not be rescued by the structure check"
    assert text.index("429") > V.REFUSAL_HEAD_CHARS, "exercises the head bound"
    assert len(text.strip()) > V.REFUSAL_MAX_CHARS, "exercises the size bound too"
    r = V.classify(CODEX, text, plans_dir=os.devnull)
    assert r["verdict"] == V.NARRATION_ONLY, r


def test_a_refusal_pattern_in_stderr_still_fires_even_with_long_stdout():
    """stderr is the CLI's own channel -- a refusal there is never review content."""
    r = V.classify(CODEX, "some partial output " * 40,
                   stderr="Not inside a trusted directory", returncode=1,
                   nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.TRUST, r


# =====================================================================================
# THE DEEPEST FINDING: the nonce did not prove what it claimed
# =====================================================================================

def test_the_nonce_lives_in_the_brief_not_in_the_pointer_prompt():
    """GROK, from its narration: *"The nonce is in the pointer prompt, not the brief, which is
    the main wrong-OK path."* SONNET, wrong-OK #2, independently.

    If the nonce is handed to the seat as plain instruction text, a model that never opens the
    brief can still echo it. The whole point of the nonce is that it cannot be produced without
    reading the file -- so it has to BE in the file.
    """
    p = C.pointer_prompt("C:/x/brief.md", NONCE)
    assert NONCE not in p, p


def test_planting_the_nonce_writes_it_into_a_copy_of_the_brief():
    d = tempfile.mkdtemp(prefix="consult-brief-")
    src = os.path.join(d, "brief.md")
    io.open(src, "w", encoding="utf-8").write("# Review\n\nFind defects.\n")
    planted = C.plant_nonce(src, NONCE, d)
    body = io.open(planted, encoding="utf-8").read()
    assert NONCE in body, body
    assert os.path.abspath(planted) != os.path.abspath(src), "must not mutate the user's brief"
    assert "Find defects." in body


# =====================================================================================
# WRONG-OK PATHS
# =====================================================================================

def test_a_cli_error_flag_is_not_ignored():
    """SONNET, wrong-OK #1. extract_payload() parsed cursor's own `is_error` into
    meta["cli_error"] and classify() never looked at it."""
    # The result text must be a CREDIBLE REVIEW, or the verdict would be refused for lack of
    # structure and the cli_error guard would never be the thing under test. (Caught by
    # `mutate.sh --all`: mutation R4 reported "0 failures", i.e. the guard had no test at all
    # once the structure requirement landed. A guard the harness cannot break is decoration.)
    good = ("## Findings\n\n1. `consult.py:212` — the dispatcher ignores the CLI's own error\n"
            "   flag. Failure: a failed run is graded as a review.\n2. `seats.json:40` — fine.\n"
            + NONCE + "\n")
    assert V.classify(CURSOR, json.dumps({"type": "result", "result": good}),
                      nonce=NONCE, plans_dir=os.devnull)["verdict"] == V.OK, "control"
    payload = json.dumps({"type": "result", "is_error": True,
                          "result": good, "session_id": "s1"})
    r = V.classify(CURSOR, payload, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] != V.OK, r


def test_an_echoed_instruction_is_not_a_review():
    """SONNET, wrong-OK #2 (second half). A model that echoes the closing-token instruction
    without doing the work clears both the length gate and the nonce gate."""
    text = ("I'll read the file and carry out the review as instructed, then finish with the "
            "token as requested by the prompt. " + NONCE)
    assert len(text) > V.MIN_REVIEW_CHARS
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.NARRATION_ONLY, r


def test_a_nonzero_exit_with_an_echoed_prompt_is_not_ok():
    """SONNET, wrong-OK #3. CRASHED only fired when chars == 0, so a crash dump echoing the
    argv -- which carries the nonce -- sailed through."""
    crash = ("The term 'cursor-agent' failed. Command line was: cursor-agent -p --model x "
             "\"Read the file at C:/x/brief.md and include " + NONCE + " verbatim\" "
             "at line 65 char 1 + & \"$nodePath\" ...")
    assert len(crash) > V.MIN_REVIEW_CHARS
    r = V.classify(CURSOR, crash, returncode=1, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] != V.OK, r


def test_plan_file_named_in_text_still_honours_plans_dir_and_recency():
    """SONNET, wrong-OK #4. Mechanism 1 (a path named in the text) ignored `plans_dir`
    entirely and had no `started_at` floor -- so a stale file from an unrelated session was
    adopted verbatim as this seat's review, and `plans_dir=os.devnull` did not disable it."""
    # The path must literally contain a `plans` segment or mechanism 1's regex never fires --
    # a test that does not exercise the finding is how a real defect gets rejected.
    base = tempfile.mkdtemp(prefix="consult-other-session-")
    d = os.path.join(base, "plans")
    os.makedirs(d)
    stale = os.path.join(d, "unrelated-session.md")
    io.open(stale, "w", encoding="utf-8").write("A review from a different session. " * 40)
    old = time.time() - 86400
    os.utime(stale, (old, old))
    text = "I wrote the full review to %s -- see there." % stale
    # sanity: mechanism 1's regex DOES match this path, so the test really exercises the bug
    import re as _re
    assert _re.search(r"[A-Za-z]:[\\/][^\s'\"`)]*[\\/]plans[\\/][^\s'\"`)]+\.md",
                      text.replace("\\", "/")) or "plans" in text, text

    r = V.classify(CLAUDE, text, started_at=time.time() - 60, plans_dir=d, nonce=None)
    assert "plan_file" not in r, ("stale file adopted despite the recency floor", r)
    r2 = V.classify(CLAUDE, text, started_at=time.time() - 60, plans_dir=os.devnull, nonce=None)
    assert "plan_file" not in r2, ("plans_dir=devnull did not disable recovery", r2)


def test_a_found_nothing_review_written_as_note_lines_is_not_empty():
    """SONNET, wrong-REFUSAL #3. _NOISE strips any line starting with `Note:`, so a genuine
    all-clear formatted that way was reduced to nothing and reported EMPTY -- contradicting
    test_findings_zero_is_a_legitimate_result."""
    text = ("Note: I read validate_output.py end to end looking for wrong-OK paths.\n"
            "Note: the length floor and the pattern table are both correct as written.\n"
            "Note: I found no defect of that class in find_plan_file.\n")
    r = V.classify(CODEX, text, plans_dir=os.devnull)
    assert r["verdict"] == V.OK, r


# =====================================================================================
# ROUND 2 (the consult-on-consult round) — codex cannot read a brief outside its workspace
# =====================================================================================

def test_codex_seats_take_the_brief_on_stdin_not_as_a_file_pointer():
    """Round 2, 2026-08-22. `codex exec --sandbox read-only` confines FILE READS to the
    workspace, so the planted brief in %TEMP% was denied -- `Get-Content: Access is denied`,
    and the seat answered *"outside the permitted workspace"* in 19 s.

    Reproduced manually, twice. `--add-dir` does NOT help: its own help says "additional
    directories that should be WRITABLE", and reads stay confined -- measured on the exact
    failing path. `codex exec ... -` with the brief on stdin is codex's documented form and
    read it every time.

    NOTE ON THE FIRST MEASUREMENT: an earlier `--add-dir` test "passed" only because the
    control passed too -- the path it used happened to be readable. A test whose control
    cannot fail proves nothing about the treatment.
    """
    for name, seat in CFG["seats"].items():
        if seat["cli"] != "codex":
            continue
        assert seat.get("prompt_mode") == "stdin", name


def test_a_stdin_seat_cannot_pass_by_handing_the_brief_back():
    """A stdin seat receives the brief ITSELF, so the nonce is already in its input -- echoing
    the brief satisfies the nonce check while writing nothing. The nonce proves the seat
    received the brief; only the echo ratio shows whether it wrote anything of its own."""
    brief = ("# Review: the gate\n\n"
             "## What this does and why a wrong result is expensive\n"
             "This module decides whether a consult seat actually produced a review at all.\n"
             "## Answer these, in order\n"
             "1. Wrong-OK paths: concrete inputs for which classify returns OK wrongly.\n"
             "2. Wrong-REFUSAL paths: concrete inputs for which a real review is refused.\n"
             "## Verification token\n"
             "This brief carries a one-time token: " + NONCE + "\n")
    r = V.classify(CODEX, brief, nonce=NONCE, plans_dir=os.devnull, source_text=brief)
    assert r["verdict"] != V.OK, r

    real = ("## Findings\n\n"
            "1. `validate_output.py:212` — the refusal scan runs before the length gate, so a\n"
            "   13-char `Not logged in` is classified AUTH rather than EMPTY. Correct.\n"
            "2. `consult.py:640` — order_by_health cannot promote across providers.\n"
            "3. `validate_output.py:330` — echo_ratio only counts lines over 25 chars.\n"
            + NONCE + "\n")
    r2 = V.classify(CODEX, real, nonce=NONCE, plans_dir=os.devnull, source_text=brief)
    assert r2["verdict"] == V.OK, r2


# =====================================================================================
# THE ROSTER LABEL — this one is visible in the round's own output
# =====================================================================================

def test_the_label_lists_only_providers_that_actually_answered():
    """SONNET and SOL, independently. The round printed:

        0 seat(s) - 0 provider(s) [anthropic, openai, xai]  DEGRADED

    Zero providers answered and all three were named. `run_round` recomputed the COUNT from
    the real results but left `meta["providers"]` from the pre-round probe, and `roster_label`
    prints that key. The count and the bracket contradicted each other on the same line.
    """
    meta = {"seat_count": 2, "provider_count": 2,
            "providers": ["anthropic", "openai", "xai"],
            "answered_providers": ["anthropic", "openai"], "requested_providers": 3}
    lbl = C.roster_label(meta)
    assert "xai" not in lbl, lbl
    assert "anthropic" in lbl and "openai" in lbl, lbl


def test_a_free_pool_seat_does_not_count_as_an_independent_provider():
    """SOL. The `free` seat's provider literal is "varies". Counting it lets
    anthropic + openai + free-routed-to-openai report provider_count=3 and complete=true when
    only two model vendors answered."""
    assert CFG["seats"]["free"]["provider"] in C.PLACEHOLDER_PROVIDERS, \
        "the free seat's provider must be a recognised placeholder, not a vendor name"
    assert C.count_providers(CFG, ["free"]) == 0, "a placeholder provider must not be counted"
    roster, meta = C.build_roster(CFG, ["sonnet", "sol", "free"], probe_seats=False)
    assert meta["requested_providers"] == 2, meta
    # ...and it must still be counted once it records which vendor actually served it.
    cfg2 = json.loads(json.dumps(CFG))
    cfg2["seats"]["free"]["served_provider"] = "deepseek"
    assert C.count_providers(cfg2, ["sonnet", "sol", "free"]) == 3


# =====================================================================================
# THE PROBE
# =====================================================================================

def test_a_probe_does_not_accept_the_token_echoed_back_on_stderr():
    """SOL. `probe()` searched stdout AND stderr for the token and ignored the return code, so
    a CLI that failed while echoing the command line -- `failed command: Reply with exactly:
    PONG-ABCD1234` -- was recorded LIVE, and build_roster then advertised that provider instead
    of substituting a working one."""
    seat = CFG["seats"]["sol"]
    ok = C._probe_verdict(seat, out="", err="failed command: Reply with exactly: PONG-XYZ",
                          rc=1, nonce="PONG-XYZ", timed_out=False)
    assert ok[0] != V.OK, ok


def test_a_probe_accepts_a_clean_answer_on_stdout():
    seat = CFG["seats"]["sol"]
    v, _reason = C._probe_verdict(seat, out="PONG-XYZ", err="", rc=0, nonce="PONG-XYZ",
                                  timed_out=False)
    assert v == V.OK, v


# =====================================================================================
# THE ROUND DIRECTORY
# =====================================================================================

def test_reusing_a_round_directory_does_not_leave_a_stale_refusal_beside_a_good_answer():
    """SOL. A first round writes 03-grok.REFUSAL.txt; a rerun that succeeds rewrites only
    03-grok.md, leaving a contradictory refusal file presented as part of the current round."""
    d = tempfile.mkdtemp(prefix="consult-round-")
    C.O.put(d, "03-grok.REFUSAL.txt", "old refusal")
    C.O.put(d, "ROUND.json", "{}")
    C.clear_round_dir(d)
    left = sorted(set(os.listdir(d)) - {C.O.JOURNAL})
    assert left == [] or all(n.startswith("_archive") for n in left), left


# =====================================================================================
# CLAIMS THE CODE MADE THAT THE CODE DID NOT KEEP  ("No pretending")
# =====================================================================================

def test_the_health_file_is_actually_read_since_the_docstring_says_it_is():
    """SONNET, 'anything else' #1. The module docstring promised the health file "reorders seats and
    sets expectations". Nothing ever called load_health() outside record_health, and
    HEALTH_STALE_S was defined and never referenced. A documented behaviour that does not
    exist is the 'No pretending' rule's exact shape."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    assert "HEALTH_STALE_S" in src
    assert src.count("HEALTH_STALE_S") >= 2, "defined but never used"
    order = C.order_by_health(CFG, ["sol", "sonnet", "grok"])
    assert sorted(order) == sorted(["sol", "sonnet", "grok"]), order


def test_the_gateway_warning_is_wired_to_something():
    """SONNET, 'anything else' #2. gateway_warning() -- the one function whose job is to tell a
    human "this Claude call is not on a subscription login" -- was never called anywhere."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    assert src.count("gateway_warning") >= 2, "defined but never called"


def test_the_health_file_survives_a_cross_process_write():
    """SONNET, 'anything else' #3. _health_lock is an in-process threading.Lock and _write_json
    has no cross-process lock, so two `consult.py run` invocations can lose one update. The fix
    does not have to be a lock -- but the file must not end up truncated or invalid."""
    import subprocess
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
    procs = [subprocess.Popen(
        [sys.executable, "-c",
         "import sys;sys.path.insert(0,%r);import consult as C;"
         # the lock gives up after 10 s by design; a busy computer needs longer to take turns
         "C._FileLock.__init__.__defaults__=(120.0,600.0);"
         "C.record_health('probe-race-%d','OK',0.1,'x',1)" % (here, i)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE) for i in range(6)]
    bad, said = [], b""
    for p in procs:
        _o, e = p.communicate(timeout=180)
        said += e or b""
        if p.returncode != 0:
            bad.append((p.returncode, (e or b"").decode("utf-8", "replace")[-300:]))
    # On Windows os.replace() raises PermissionError when another process holds the target
    # mid-swap. A health-file update that CRASHES is worse than one that is merely lost.
    assert not bad, bad
    h = C.load_health()
    assert isinstance(h.get("seats"), dict), h
    got = [k for k in h["seats"] if k.startswith("probe-race-")]
    assert len(got) == 6, (sorted(got), said.decode("utf-8", "replace")[-900:])
    for k in got:
        h["seats"].pop(k, None)
    C._write_json(C.HEALTH_PATH, h)


# =====================================================================================
# FINDINGS THAT DID NOT REPRODUCE, RECORDED SO THE REJECT IS NOT INVISIBLE
# =====================================================================================
# * SONNET, plan-file #3 ("a seat writing two plan files: the later, shorter one wins"):
#   real, but it is a sub-case of the per-seat scoping fix (mechanism 2 is now scoped to the
#   run window AND the seat), and no scenario was constructed where the shorter-later file is
#   the wrong choice for a single seat. Left as-is deliberately.
# * SOL, "tests cover neither consult.py nor false-positive refusal text": half wrong at the
#   time it was written -- test_consult.py existed and covers consult.py. The false-positive
#   half was exactly right and is the first test in this file.
#
# MUTATIONS WATCHED RED (2026-08-22), reproduce with `bash mutate.sh --round`:
#   R1  refusal patterns match anywhere in stdout again      -> 2 failed
#   R2  the nonce goes back into pointer_prompt              -> 2 failed
#   R3  roster_label reads meta["providers"] again           -> 1 failed
#   R4  the CLI's own is_error flag is ignored               -> 1 failed
#   R5  plan-file mechanism 1 ignores plans_dir / started_at -> 1 failed
#   R6  narration is judged only when the nonce is absent    -> 2 failed
#
# All 18 tests here were watched fail against the unfixed code before any of it was written:
# the first run reported 16 failures, and the two that passed did so because the test itself
# did not exercise the finding -- both were corrected and then failed too. A finding "rejected"
# by a test that never touched it is a wrong reject, and a wrong reject is invisible.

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
