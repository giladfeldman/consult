"""Regression tests for the SECOND consult round (consult-on-consult), 2026-08-22.

Round 2 briefed Sonnet 5 (anthropic, 10,178 chars), Sol (openai — refused, see below) and
Grok 4.6 (xai, 12,766 chars) on the skill *after* round 1's 18 fixes had landed, asking the
same two questions: can `classify()` return OK for a seat that reviewed nothing, and can it
refuse a seat that did review?

The round itself was the first proof the round-1 fixes worked: the gate accepted two genuine
multi-KB reviews that round 1 would have discarded for quoting refusal strings.

Sol refused with `NONCE_MISSING` in 19 s — a REAL defect, not a flake: `codex exec --sandbox
read-only` confines file reads to the workspace, so the planted brief in %TEMP% was denied.
Pinned in test_round_20260822.py.

Findings-per-seat 12 / 0 / 14, overlap ~3. Every test here was watched fail first.

Run: python test_round2_20260822.py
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
OPENCODE = {"cli": "opencode", "output_format": "json-stream"}

NONCE = "CONSULT-1481B86AEBE2"


def _plans_dir(files):
    """files: {name: (content, age_seconds)}"""
    d = tempfile.mkdtemp(prefix="consult-plans2-")
    for name, (body, age) in files.items():
        p = os.path.join(d, name)
        io.open(p, "w", encoding="utf-8").write(body)
        if age:
            t = time.time() - age
            os.utime(p, (t, t))
    return d


REVIEW = ("## Findings\n\n"
          "1. `validate_output.py:212` — the refusal scan runs before the length gate.\n"
          "   Failure: a 13-char `Not logged in` would otherwise be filed EMPTY.\n"
          "2. `consult.py:640` — order_by_health cannot promote across providers.\n"
          "   Failure: the ladder's provider policy would be silently reordered.\n")


# =====================================================================================
# THE SEVEREST: a plan file from ANOTHER process becomes this seat's review
# =====================================================================================

def test_a_plan_file_without_this_seats_nonce_is_never_adopted():
    """GROK §1.1 and §3, SONNET §2/§4.

    `run_seat` never passed `plans_dir`, so recovery scanned the real global
    Claude Code's plans folder — which the PARENT Claude Code session writes to while the round runs.
    Worse, every seat in a round shared one nonce, so Fable's plan file could make Sonnet's
    `stdout="Done."` return OK: the token arrived through another process's file.

    The fix is positive proof rather than timing: a recovered plan file must carry THIS
    SEAT's nonce, and each seat now gets its own.
    """
    d = _plans_dir({"foreign-session.md": (REVIEW * 20 + "\nCONSULT-SOMEONE-ELSE\n", 5)})
    r = V.classify(CLAUDE, "Done.\n" + NONCE + "\n", started_at=time.time() - 60,
                   plans_dir=d, nonce=NONCE)
    assert "plan_file" not in r, ("adopted a foreign plan file", r)
    assert r["verdict"] != V.OK, r


def test_a_plan_file_carrying_this_seats_nonce_is_adopted():
    body = REVIEW * 20 + "\n" + NONCE + "\n"
    d = _plans_dir({"mine.md": (body, 5)})
    r = V.classify(CLAUDE, "I wrote the review to a plan file.", started_at=time.time() - 60,
                   plans_dir=d, nonce=NONCE)
    assert r["verdict"] == V.OK, r
    assert r.get("plan_file"), r


def test_two_fresh_plan_files_are_disambiguated_by_the_nonce_not_dropped():
    """GROK §2.6. The ambiguity guard dropped BOTH candidates, so a parent session writing a
    plan during the wait made Fable's real 20 KB report unreadable. With a per-seat nonce the
    right file is identifiable, so ambiguity is no longer a dead end."""
    mine = REVIEW * 20 + "\n" + NONCE + "\n"
    d = _plans_dir({"foreign.md": (REVIEW * 20 + "\nOTHER-NONCE\n", 3),
                    "mine.md": (mine, 2)})
    r = V.classify(CLAUDE, "Summary only.", started_at=time.time() - 60,
                   plans_dir=d, nonce=NONCE)
    assert r["verdict"] == V.OK, r
    assert os.path.basename(r.get("plan_file", "")) == "mine.md", r


def test_each_seat_in_a_round_gets_its_own_nonce():
    """The cross-seat leak is only closed if the tokens differ."""
    a = C.seat_nonce("CONSULT-ROUND1", "sonnet")
    b = C.seat_nonce("CONSULT-ROUND1", "fable")
    assert a != b, (a, b)
    # One seat's token must not reveal the round token, or every other seat's could be built.
    assert "ROUND1" not in a and "ROUND1" not in b
    assert C.seat_nonce("CONSULT-ROUND1", "longseatname1") != C.seat_nonce(
        "CONSULT-ROUND1", "longseatname2"), "names sharing a prefix must still differ"
    assert C.seat_nonce("CONSULT-ROUND1", "sonnet") == a, "must be deterministic"


def test_run_seat_scopes_plan_recovery_and_does_not_use_the_global_default():
    """GROK §1.1: `run_seat` never passed `plans_dir`, so `classify` fell back to the real
    the plans folder of the Claude Code session that is running the consult."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    i = src.index("def run_seat(")
    j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert "plans_dir" in body, "run_seat must pass plans_dir explicitly"


# =====================================================================================
# WRONG-OK: the planted tail handed back
# =====================================================================================

def test_echoing_only_the_planted_tail_is_not_a_review():
    """GROK §1.2, SONNET §3. `plant_nonce` appends a copy-pasteable `## Verification token`
    block; returning just that block clears the length floor and the nonce check.

    `source_text` (the planted brief) is now passed for EVERY seat, not only stdin seats."""
    brief = ("# Review: the gate\n\nFind defects.\n\n---\n\n## Verification token\n\n"
             "This brief carries a one-time token: `" + NONCE + "`\n\n"
             "End your output with that token on its own line. It is how the caller confirms\n"
             "you read this file; a review without it is discarded unread.\n")
    tail = brief[brief.index("## Verification token"):]
    assert len(tail) > V.MIN_REVIEW_CHARS
    r = V.classify(CLAUDE, tail, nonce=NONCE, plans_dir=os.devnull, source_text=brief)
    assert r["verdict"] != V.OK, r


def test_run_seat_passes_the_brief_as_source_text_for_every_seat():
    """The test above passes `source_text` by hand, so it does not exercise the PRODUCTION
    gap: `run_seat` only passed it for stdin seats, leaving every claude/cursor seat able to
    pass by echoing the planted tail. A test that supplies the fix's input itself proves
    nothing about the call site."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    i = src.index("def run_seat(")
    j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert "source_text=" in body, "run_seat must pass source_text"
    assert "source_text=stdin_text" not in body, \
        "source_text must be the planted brief for EVERY seat, not only stdin seats"


def test_a_real_review_alongside_the_brief_still_passes():
    brief = "# Review\n\nFind defects. Token: " + NONCE + "\n"
    r = V.classify(CODEX, REVIEW + NONCE + "\n", nonce=NONCE, plans_dir=os.devnull,
                   source_text=brief)
    assert r["verdict"] == V.OK, r


# =====================================================================================
# WRONG-OK: prose that never states a finding
# =====================================================================================

def test_a_status_update_that_never_states_a_finding_is_not_ok():
    """SONNET §1, GROK §1.3. Narration was a fixed allowlist of English openers plus a hard
    1200-char ceiling, and nothing ever required OK text to be review-shaped."""
    text = ("Reviewing validate_output.py and consult.py as requested. Working through "
            "classify()'s ordering, cross-checking against seats.json, still verifying the "
            "plan-file mechanism and the health-file locking. Continuing to trace the "
            "dispatch path and the roster construction now.\n" + NONCE + "\n")
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] != V.OK, r


def test_narration_past_the_old_ceiling_is_still_narration():
    text = ("Here is my review of the listed files. " * 60) + "\n" + NONCE + "\n"
    assert len(text) > 1200
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] != V.OK, r


def test_a_genuine_plain_prose_all_clear_still_passes():
    """The counterweight: 'findings: 0' written as plain prose must NOT be refused. This is
    the boundary the structure requirement must not cross."""
    text = ("I read validate_output.py end to end, then consult.py's dispatch and roster "
            "paths, looking specifically for inputs where classify returns OK without a "
            "review having happened. I checked the refusal ordering, the length floor, the "
            "nonce comparison and the plan-file recovery. I found no defect of that class.\n"
            + NONCE + "\n")
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.OK, r


# =====================================================================================
# WRONG-REFUSAL
# =====================================================================================

def test_a_short_review_with_one_marker_is_not_refused():
    """GROK §2.1/§2.2/§2.5, SONNET §2. `looks_like_review` needed TWO markers, and under 200
    chars it was not consulted at all — so a concise findings-only answer mentioning `429` or
    quoting a refusal string was filed as QUOTA/TRUST. The brief asks seats to be concise and
    to discuss these very strings, so this is live, not hypothetical."""
    text = ("consult.py:429 — _read_ps_redirect is used after a timeout without preserving "
            "partial JSON. Failure: a finished review is labelled TIMEOUT.\n" + NONCE + "\n")
    assert len(text) < 300
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.OK, r


def test_a_short_all_clear_quoting_a_refusal_string_is_not_refused():
    text = ("The AUTH pattern for `Not logged in` and the TRUST pattern for `Not inside a "
            "trusted directory` both fire correctly against real refusals I tested. "
            "`classify()` looks right here.\n" + NONCE + "\n")
    assert len(text) < 400
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.OK, r


def test_stderr_noise_does_not_discard_a_substantive_stdout_review():
    """GROK §2.3. stderr matches were unconditional, so `retrying after 429 from MCP` on
    stderr threw away an 8 KB review on stdout."""
    r = V.classify(CODEX, REVIEW * 20 + NONCE + "\n",
                   stderr="retrying after 429 from MCP\n", returncode=0,
                   nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.OK, r
    assert r.get("stderr_warning"), "the stderr signal must still be surfaced, not dropped"


def test_stderr_refusal_still_wins_when_stdout_is_not_a_review():
    r = V.classify(CODEX, "", stderr="429 FreeUsageLimitError", returncode=0,
                   nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.QUOTA, r


def test_a_cli_error_carrying_a_trust_refusal_is_classified_TRUST_so_the_retry_runs():
    """GROK §2.4. `is_error` was checked before the refusal patterns, so a cursor trust
    refusal became CRASHED and `trust_retry` never fired — the round lost the seat."""
    payload = json.dumps({"is_error": True, "session_id": "s1",
                          "result": "Workspace Trust Required. To proceed, pass --trust"})
    r = V.classify(CURSOR, payload, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.TRUST, r


def test_the_nonce_comparison_is_case_insensitive():
    """GROK §2.7. A model that lowercases the token had its whole review discarded."""
    r = V.classify(CODEX, REVIEW + NONCE.lower() + "\n", nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.OK, r


def test_a_markdown_shaped_cli_refusal_is_still_a_refusal():
    """GROK §2.5, the other direction: `looks_like_review` must not be fooled by a refusal
    that happens to be formatted as markdown."""
    text = ("# Workspace Trust Required\n\n"
            "- Cursor Agent can execute code in this directory.\n"
            "- To proceed, pass --trust or open the folder in Cursor.\n")
    r = V.classify(CURSOR, text, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.TRUST, r


# =====================================================================================
# EXTRACTION
# =====================================================================================

def test_json_stream_takes_the_last_assistant_text_not_every_event():
    """GROK §1.4. Joining every text/content/message field meant an early event dumping the
    brief (nonce included) satisfied the nonce check while the real answer was `ok`."""
    events = [json.dumps({"type": "user", "text": "the brief, including " + NONCE}),
              json.dumps({"type": "assistant", "text": REVIEW}),
              json.dumps({"type": "assistant", "text": "ok"})]
    text, _meta = V.extract_payload(OPENCODE, "\n".join(events))
    assert "the brief, including" not in text, text[:200]
    # The answer is the last SUBSTANTIAL assistant turn, alone: not every assistant event joined
    # (which would also pass the line above now that non-model events are dropped earlier).
    assert text.strip() == REVIEW.strip(), text[-200:]


# =====================================================================================
# CLAIMS THE CODE DID NOT KEEP
# =====================================================================================

def test_anthropic_auth_token_is_scrubbed_like_the_api_key():
    """SONNET §7. `SKILL.md` rule 8 is 'subscription login only'. build_env popped
    ANTHROPIC_API_KEY and a redirected ANTHROPIC_BASE_URL but never ANTHROPIC_AUTH_TOKEN — it
    was only ever mentioned in a print statement, and propagated into the subprocess."""
    os.environ["ANTHROPIC_AUTH_TOKEN"] = "should-never-propagate"
    try:
        env = C.build_env(CFG["seats"]["sonnet"])
        assert "ANTHROPIC_AUTH_TOKEN" not in env
    finally:
        os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)


def test_every_claude_seat_scrubs_the_same_env():
    """SONNET §7. sonnet listed two SDK vars that fable and haiku omitted, with no stated
    reason. Same CLI, same nesting hazard — an asymmetry with no measurement behind it."""
    claude_seats = {n: set(s.get("scrub_env", []))
                    for n, s in CFG["seats"].items() if s["cli"] == "claude"}
    sets = list(claude_seats.values())
    assert all(s == sets[0] for s in sets), claude_seats


def test_the_free_seat_records_which_vendor_served_it():
    """SONNET §7. `seats.json` claimed the free seat "earns an independence slot once it
    records which vendor served it" — and nothing ever set that field. A comment describing a
    mechanism that does not exist is the 'No pretending' rule's exact shape."""
    # The first draft of this test asserted "no vendor known before a run". That was wrong:
    # the vendor we ROUTE to is in the configured model id, so it is knowable without a run.
    # What is NOT knowable is the vendor that ANSWERED, if the router substitutes silently --
    # which is stated in seats.json rather than papered over.
    seat = dict(CFG["seats"]["free"])
    assert C.served_provider_for(seat) == "deepseek", C.served_provider_for(seat)
    seat["argv"] = ["opencode", "run", "--format", "json", "--model",
                    "openrouter/qwen3-coder:free"]
    assert C.served_provider_for(seat) == "qwen", C.served_provider_for(seat)
    assert C.served_provider_for({"argv": ["opencode", "run"]}) is None
    # ...and once it is known, the seat earns its independence slot.
    cfg2 = json.loads(json.dumps(CFG))
    cfg2["seats"]["free"]["served_provider"] = "nvidia"
    assert C.count_providers(cfg2, ["sonnet", "sol", "free"]) == 3


def test_the_latency_field_is_not_called_a_median_unless_it_is_one():
    """GROK §4.3. `median_seconds` was `(old + new) / 2` — an exponential moving average
    wearing a median's name."""
    src = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "consult.py"),
                  encoding="utf-8").read()
    assert "median_seconds" not in src, "rename it to what it actually computes"


def test_clear_round_dir_survives_a_concurrent_archive():
    """SONNET §4. `os.makedirs(dest)` after a check-then-act loop, with no exist_ok and no
    except: two rounds against one out-dir could compute the same n and crash one of them."""
    d = tempfile.mkdtemp(prefix="consult-round2-")
    io.open(os.path.join(d, "01-sonnet.md"), "w", encoding="utf-8").write("x")
    os.makedirs(os.path.join(d, "_archive-01"))       # the name it would pick first
    C.clear_round_dir(d)                              # must not raise
    assert not os.path.exists(os.path.join(d, "01-sonnet.md"))


# =====================================================================================
# GUARDS THAT HAD NO TEST AT ALL (Sonnet §6)
# =====================================================================================

def test_stdin_hang_is_classified():
    """SONNET §6. `STDIN_HANG` had zero coverage in all three suites — deleting the pattern
    left every suite green."""
    r = V.classify(CLAUDE, "", stderr="Warning: no stdin data received in 3s, proceeding",
                   returncode=124, timed_out=False, plans_dir=os.devnull)
    assert r["verdict"] == V.STDIN_HANG, r


def test_the_review_floor_sits_where_it_is_set():
    """SONNET §6. MIN_REVIEW_CHARS had no boundary test, so halving it passed everything."""
    # Review-shaped on both sides, so the ONLY variable is length. The first draft padded with
    # structureless prose and then blamed the floor for a NARRATION_ONLY verdict that the
    # structure requirement had produced -- a test measuring the wrong thing.
    short = "`validate_output.py:39` — the floor is `MIN_REVIEW_CHARS`."
    assert len(short) < V.MIN_REVIEW_CHARS, len(short)
    assert V.classify(CODEX, short, plans_dir=os.devnull)["verdict"] != V.OK

    long_enough = (short + " Failure: a plausible-but-empty answer clears the gate and the "
                           "round publishes it as a completed review by that provider.")
    assert len(long_enough) >= V.MIN_REVIEW_CHARS, len(long_enough)
    assert V.classify(CODEX, long_enough, plans_dir=os.devnull)["verdict"] == V.OK


def test_a_recovered_plan_body_is_screened_for_refusals_too():
    """SONNET §1 (low). `_refusal_in` ran before plan-file recovery, against the short stdout
    summary only, and was never re-applied to the much larger recovered body."""
    body = "Not logged in\n" * 3
    d = _plans_dir({"mine.md": (body + NONCE + "\n", 2)})
    r = V.classify(CLAUDE, "See the plan file.", started_at=time.time() - 60,
                   plans_dir=d, nonce=NONCE)
    assert r["verdict"] != V.OK, r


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
