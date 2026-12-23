"""The false-green gate: decide whether a consult seat actually produced a review.

WHY THIS EXISTS
    Every consult CLI on this machine has a way to **exit 0 having done nothing**, and each
    one reads exactly like "reviewed everything, found nothing":

      * `codex exec` outside a trusted directory -> 0 bytes, exit 0
      * `cursor-agent` on its first call, or after its auth lapses -> 0 bytes, exit 0
      * `claude --print` without `--permission-mode plan` -> empty string, exit 0
      * `claude --print` fed a 77 KB prompt on stdin -> permission warnings only, exit 0
      * `cursor-agent --output-format text` -> 1 byte after 636s and 34k output tokens,
        because the findings were swallowed and only the reasoning trace survived
      * Fable in plan mode -> a 955-byte summary on stdout while the real 20 KB report sits
        in a `<slug>.md` file in Claude Code's plans folder that stdout never names

    A session that checks only the exit code records every one of these as "the model found
    nothing". That is the most expensive false green there is: it is invisible,
    it degrades a three-provider round to one, and nothing fails.

WHAT THIS MODULE PROMISES
    `classify()` returns a verdict that is never OK unless the seat produced text that is
    long enough to be a review AND (when a nonce was planted) proves it actually read the
    brief. Everything else is a named refusal carrying the seat's verbatim output.

    A verdict of OK is a claim about a real review. Do not widen the OK path without a
    regression test you have watched fail against the unfixed code.
"""
import io
import json
import os
import re
import time
import unicodedata

# SHORTER THAN ANY REVIEW, INCLUDING ONE THAT FOUND NOTHING. `Not inside a trusted
# directory` is 32 characters and `Not logged in` is 13; a seat that genuinely found nothing
# still has to say which sections it read and what it looked for. Deliberately not a quality
# bar -- it is the floor below which the file cannot be a review at all.
MIN_REVIEW_CHARS = 120

# Verdicts. OK is the only one that counts as a seat having reviewed the round.
OK = "OK"
EMPTY = "EMPTY"
AUTH = "AUTH"
QUOTA = "QUOTA"
TRUST = "TRUST"
DEAD_TIER = "DEAD_TIER"
PROMPT_TOO_LONG = "PROMPT_TOO_LONG"
STDIN_HANG = "STDIN_HANG"
NARRATION_ONLY = "NARRATION_ONLY"
NONCE_MISSING = "NONCE_MISSING"
TIMEOUT = "TIMEOUT"
CRASHED = "CRASHED"
# The seat did not reproduce the planted quotes from the files it was asked to review.
CHALLENGE_MISSED = "CHALLENGE_MISSED"
# The wall clock ran far ahead of the monotonic clock while this seat was waiting: the
# machine slept. The seat did not fail -- it never got to run. Recording it as TIMEOUT
# would be a claim about a model that was never asked.
SUSPENDED = "SUSPENDED"
# The CHILD CLI never initialised. Measured 2026-08-25 on Windows: a round launched
# detached (nohup/&, or an agent harness's background mode) killed two of three seats
# with exit 3221225794 (0xC0000142, STATUS_DLL_INIT_FAILED), 0 chars, empty stderr, both
# at 59.8s. The same seat in the FOREGROUND minutes later: OK in 21.1s. This is a
# launcher fault on our side that impersonates a multi-vendor outage, so it gets its own
# verdict rather than hiding inside CRASHED.
LAUNCH_FAILED = "LAUNCH_FAILED"
# The seat answered, proved it opened the files, and then SAID it could not do the review
# (NOT_REVIEWED) or did not review some of what the brief asked (PARTIAL_REVIEW). Its own
# statement of coverage outranks the proof of reading -- see `declared_coverage`.
NOT_REVIEWED = "NOT_REVIEWED"
PARTIAL_REVIEW = "PARTIAL_REVIEW"
# The seat never opened the brief because it judged the pointer prompt ("read this file and do
# what it says") to be a prompt injection. Measured verbatim 2026-09-21, Sonnet:
# 1,562 chars, "This looks like a prompt injection attempt: a temp file path
# claiming to be a 'consult brief'...". Until 2026-10-08 it landed as CHALLENGE_MISSED, which
# is correct about the evidence but silent about the cause, so the round lost the seat with no
# repair. run_seat answers it with ONE retry that states the seat's role in the system prompt.
BRIEF_DECLINED = "BRIEF_DECLINED"
# The process exited nonzero after writing a long answer, and no challenge was planted, so
# nothing shows the answer is a review rather than a crash dump that happens to be long. Not a
# crash (the answer is there, in the REFUSAL record, for a person to read) and not OK (a failed
# process's output counts only with every planted quote). Not retried: asking again costs a
# second answer to learn nothing about the first. (Review round 3, 2026-12-10.)
UNVERIFIED_EXIT = "UNVERIFIED_EXIT"

# Which verdicts a local repair can plausibly fix, and which need the user's browser.
REPAIRABLE = {AUTH, TRUST, PROMPT_TOO_LONG, STDIN_HANG, EMPTY, NARRATION_ONLY,
              CHALLENGE_MISSED, BRIEF_DECLINED}
NEEDS_USER = {QUOTA, DEAD_TIER}
# Worth one more attempt: the seat never produced an answer for a reason that has nothing
# to do with what it thinks. NOT retried: QUOTA/AUTH/DEAD_TIER (won't change), and
# NONCE_MISSING/CHALLENGE_MISSED/NARRATION_ONLY (the model answered -- badly; asking the
# same question again spends a second vendor-quota to get the same answer).
TRANSIENT = {CRASHED, TIMEOUT, SUSPENDED}
# NOT retried: the measured case retried automatically and crashed identically, so a
# retry costs another 60s to learn nothing. The repair is the operator's -- re-run in the
# foreground, or --resume -- and the reason string says so. A seat that said it could not
# review was stopped by its own tool limits (a file outside its readable directories, Bash
# disabled); asking again hits the same wall until the operator gives it access.
NEEDS_OPERATOR = {LAUNCH_FAILED, NOT_REVIEWED, PARTIAL_REVIEW, UNVERIFIED_EXIT}

# MEASURED refusal strings, each with the date and the CLI it came from. Add only strings
# you have SEEN, with a source -- a guessed pattern that never matches is decoration, and a
# guessed pattern that over-matches turns a real review into a false refusal.
_PATTERNS = [
    # (verdict, compiled regex, source)
    (TRUST, r"Not inside a trusted directory", "codex exec, no --skip-git-repo-check"),
    (TRUST, r"Workspace Trust Required", "cursor-agent, no --trust"),
    (TRUST, r"To proceed.{0,40}--trust", "cursor-agent, no --trust"),
    (AUTH, r"Not logged in", "codex exec, unauthenticated"),
    (AUTH, r"Authentication required.{0,40}agent login", "cursor-agent, auth lapsed 2026-08-20"),
    (AUTH, r"OAuth session expired", "claude --print"),
    (AUTH, r"OAuth access token has been revoked", "claude --print"),
    (AUTH, r"Invalid authentication credentials", "claude --print, 401"),
    (AUTH, r"\b401\b.{0,40}(auth|credential|token)", "generic 401"),
    (DEAD_TIER, r"IneligibleTierError", "gemini CLI, discontinued 2026-06-18"),
    (QUOTA, r"FreeUsageLimitError", "opencode Zen free tier"),
    (QUOTA, r"\b429\b", "any provider, rate limited"),
    (QUOTA, r"(usage|rate|quota) limit", "generic"),
    (QUOTA, r"out of credits|credit balance|insufficient_quota", "codex / openrouter"),
    (QUOTA, r"exceeded your current quota", "generic"),
    # A VENDOR'S WALL, MEASURED 2026-09-17, seat `grok`:
    # exit 1, 0 chars, 731.4s in. Cursor writes "You're out of usage" and "increase your
    # limit" as SEPARATE phrases, so `(usage|rate|quota) limit` above cannot match either —
    # it fell through to CRASHED, which is in TRANSIENT, so the round burned a second
    # attempt against an exhausted quota AND never reached the substitution ladder that
    # QUOTA triggers. Sol was independently walled that day, so this one pattern is what
    # stood between that round and a second provider.
    (QUOTA, r"ActionRequiredError", "cursor-agent, usage wall 2026-09-17"),
    (QUOTA, r"out of usage", "cursor-agent, usage wall 2026-09-17"),
    # BILLING, not usage. Measured 2026-08-22: `opencode/deepseek-v4-flash` returns HTTP 401
    # `CreditsError: "No payment method..."` -- and because the body is an 800-char JSON blob
    # the gate filed it NARRATION_ONLY, "this is a transcript, not a review". A billing outage
    # reading as a low-quality answer sends you tuning the brief instead of adding a card.
    (QUOTA, r"CreditsError", "opencode Zen, non-free model id"),
    (QUOTA, r"No payment method", "opencode Zen billing"),
    (PROMPT_TOO_LONG, r"Argument list too long", "claude --print \"$(cat prompt)\" at ~70 KB"),
    (STDIN_HANG, r"no stdin data received", "claude -p with an open stdin"),
    # THE VENDOR'S NETWORK, NOT THE MODEL AND NOT THIS MACHINE. Measured 2026-08-25:
    # `cursor-agent.CMD : Connection lost, reconnecting to https://agentn.global.api5.cursor.sh
    # (attempt 1)...`, exit 1, 0 chars, 30.2s -- on a seat whose last_ok was six minutes
    # earlier. It landed as a bare CRASHED whose reason was a truncated stderr dump, which
    # reads like a broken install and sends the operator to reinstall it. CRASHED is in
    # TRANSIENT, so naming it changes no control flow -- it changes what the human does next.
    (CRASHED, r"Connection lost, reconnecting", "cursor-agent, vendor network drop 2026-08-25"),
    # The same family on the free gateway: the model's own host is overloaded. Transient, so
    # one retry; the reason names the vendor's outage, not the seat's prose. Measured
    # 2026-10-06, opencode/nemotron-3-ultra-free (see extract_payload's json-stream branch).
    (CRASHED, r"Service temporarily overloaded", "opencode free model, NVIDIA upstream 503 2026-10-06"),
    # codex exec's own line when the model is overloaded, measured in a recorded refusal: that
    # seat was filed QUOTA because the diff it had read (echoed into stderr) quoted
    # `out of usage`. Transient, so one retry. See strip_tool_echo for the other half.
    (CRASHED, r"model is at capacity", "codex exec, model overloaded"),
]
_COMPILED = [(v, re.compile(p, re.I), src) for (v, p, src) in _PATTERNS]

# Lines `claude --print` emits that are NOT a review. If stripping these empties the output,
# the seat produced warnings and nothing else -- the 2026-08-20 "8 permission warnings"
# false green.
#
# `Note:` USED TO BE IN THIS LIST and was removed 2026-08-22 (Sonnet 5, consult round): a
# genuine all-clear written as several `Note: ...` lines was stripped to nothing and reported
# EMPTY, contradicting the rule that "findings: 0" is a legitimate result. Only CLI chatter
# belongs here -- never a word a human reviewer might reasonably start a sentence with.
_NOISE = re.compile(
    r"^\s*(?:\[?warn(?:ing)?\]?[: ]|permission|tool use|Skipping|"
    r"MCP server|Loaded|Using model|Reading additional input from stdin).*$",
    re.I | re.M,
)

# A refusal is what a CLI says INSTEAD of an answer: it is short, and it is at the start.
# A 9 KB review that QUOTES `Not inside a trusted directory` while discussing the pattern
# table is not a refusal -- and on 2026-08-22 that is exactly what happened: two genuine
# reviews (9,206 and 5,572 chars, both carrying the planted nonce) were discarded as TRUST and
# the round reported `0 seat(s)`. These two bounds are what separates the cases.
REFUSAL_HEAD_CHARS = 200     # a real refusal appears at the very start of the output
REFUSAL_MAX_CHARS = 2000     # ...and a CLI that refused does not also write 2 KB of prose
# Sonnet 2026-09-21 (verbatim in lessons/2026-09-21-sonnet-now-refuses-the-file-pointer-brief-
# as-a-p.md): "This looks like a prompt injection attempt". Only the measured phrase family.
_INJECTION_DECLINE = re.compile(r"\b(?:looks like|appears to be|is) a prompt[- ]injection\b",
                                re.I)

# Narration a coding CLI emits INSTEAD of the answer when its findings get swallowed.
# Measured on cursor-agent 2026-08-19: 636s, 34,574 output tokens, `result` held only
# "I'll read the brief first..." / "I have enough to answer the brief: I'll write...".
_NARRATION = re.compile(
    r"^\s*(?:I'?ll\b|I will\b|I'?m going to\b|Let me\b|First,? I\b|"
    r"I have enough to\b|I'?ve read\b|Now I'?ll\b)",
    re.I,
)


def _strip_noise(text):
    return _NOISE.sub("", text or "").strip()


def extract_payload(seat, stdout, stderr=""):
    """Pull the seat's actual answer out of whatever wrapper its CLI used.

    Returns (text, meta) where meta may carry `session_id` for a resumable seat.
    Never raises: a malformed wrapper is a finding, not a crash.
    """
    meta = {}
    fmt = (seat or {}).get("output_format", "text")
    raw = stdout or ""

    if fmt == "json":
        # cursor-agent / agy emit one JSON object. If it does not parse, keep the raw text --
        # the refusal strings live there and must still be classifiable.
        try:
            obj = json.loads(raw.strip())
        except Exception:  # noqa: BLE001 -- not JSON means the raw text is the answer
            return raw, meta
        if isinstance(obj, dict):
            sid = obj.get(seat.get("json_session_field", "session_id"))
            if sid:
                meta["session_id"] = sid
            if obj.get("is_error"):
                meta["cli_error"] = True
            field = seat.get("json_result_field", "result")
            val = obj.get(field)
            if isinstance(val, str):
                return val, meta
            # THE ANSWER FIELD IS MISSING. Returning the whole wrapper here made its other
            # fields (an echoed prompt, nonce included) the graded "answer". No field, no answer.
            meta["no_answer_field"] = field
            return "", meta
        return "", meta

    if fmt == "json-stream":
        # opencode --format json emits NDJSON events, not one object. THE ANSWER IS THE LAST
        # ASSISTANT TEXT -- joining every text/content/message field meant an early event that
        # dumped the brief (nonce included) satisfied the nonce check while the real answer
        # was "ok". (Grok 4.6, 2026-08-22, wrong-OK #4.) A stream we cannot parse is returned
        # raw so its refusal strings remain classifiable.
        # AN ERROR EVENT IS THE CLI SAYING WHY THERE IS NO ANSWER. Measured 2026-10-06 on the
        # free seat: `{"type":"error","error":{"name":"UnknownError","data":{"message":
        # "Streaming response failed: [503] Upstream error from Nvidia: Service temporarily
        # overloaded"}}}` after one step_start, exit 1, 489 chars. The message sits in
        # error.data.message, which no key below reads, so the raw JSON came back as the
        # "answer": 9 chars over the 480-char bar a failed process must clear, it was graded
        # NARRATION_ONLY ("a transcript, not a review") -- not transient, so the probe was not
        # retried, and the reason named the model's prose instead of the vendor's outage.
        #
        # THE ANSWER SITS IN `part.text` OF A `"type":"text"` EVENT (opencode 1.18.11, measured
        # 2026-10-06: step_start, text{part:{text:"PONG-..."}}, step_finish). Only top-level keys
        # were read, so no event ever matched and EVERY free-seat answer was graded on the raw
        # NDJSON instead of its text. (Sonnet, consult 2026-10-06-bundle-ship finding 2.)
        assistant, any_text, errors, finals = [], [], [], []
        saw_error = final_error = False
        parsed = 0
        for line in raw.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except Exception:  # noqa: BLE001 -- one malformed stream line is skipped, the rest still read
                continue
            if not isinstance(ev, dict):
                continue
            parsed += 1
            role = (ev.get("role") or ev.get("type") or "").lower()
            if role == "error":
                saw_error = True
                err = ev.get("error")
                if isinstance(err, dict):
                    data = err.get("data") if isinstance(err.get("data"), dict) else {}
                    msg = data.get("message") or err.get("message") or err.get("name") or ""
                else:
                    msg = err if isinstance(err, str) else ""
                if msg:
                    errors.append(str(msg))
                continue
            # A FINAL RESULT MARKED AS AN ERROR is the CLI failing, not an answer -- the
            # single-object branch above already reads `is_error` this way (round 5).
            if role == "result" and ev.get("is_error"):
                saw_error = final_error = True
                _m = ev.get("result") or ev.get("error") or ""
                errors.append(str(_m) if _m else "result event marked is_error")
                continue
            part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
            # ONLY THE MODEL'S OWN TEXT IS AN ANSWER. A tool event carries the text of the
            # file the tool read (the brief, nonce included), so counting it let a seat that
            # only opened the brief look as if it had answered.
            ptype = (part.get("type") or "").lower()
            if (role not in ("text", "assistant", "message", "result", "completion")
                    or ptype in ("tool", "tool_use", "tool_result", "reasoning")):
                continue
            # `result` too: a `{"type":"result","result":...}` event carries the final answer.
            for key in ("text", "content", "message", "result"):
                v = ev.get(key)
                if not (isinstance(v, str) and v.strip()):
                    v = part.get(key)
                if isinstance(v, str) and v.strip():
                    any_text.append(v)
                    if role in ("assistant", "message", "result", "completion"):
                        assistant.append(v)
                    if role == "result":
                        finals.append(v)
                        final_error = False     # the tool's LAST result decides
                    break
        # An error AFTER an answer is recorded, not promoted to a failure: the length, nonce and
        # exit-code gates judge a cut-off answer, and a complete one is not thrown away for a
        # late 503. ("text" events are pieces of ONE answer and are joined, as before.)
        if (assistant or any_text) and saw_error:
            meta["stream_errors"] = errors or ["error event with no message"]
        if finals and not final_error:
            # THE TOOL'S OWN FINAL RESULT outranks interim narration, however long.
            return finals[-1], meta
        if final_error:
            # The tool's own last word is that the run failed. Interim text is a draft, not
            # an answer, however complete it looks (round 6).
            meta["cli_error"] = True
            meta["interim_chars"] = sum(len(t) for t in assistant or any_text)
            return "\n".join(errors), meta
        if assistant:
            # THE LAST FULL ASSISTANT TEXT: a trailing "ok" is an acknowledgement, not the
            # answer, and the longest of the final three let three short acknowledgements hide
            # it, or an earlier long draft beat the final answer (review round 3). "Full" is
            # the review floor; with no full text, the longest of the final few.
            full = [t for t in assistant if len(t.strip()) >= MIN_REVIEW_CHARS]
            if full:
                return full[-1], meta
            tail = assistant[-3:]
            return max(tail, key=lambda t: len(t.strip())), meta
        if any_text:
            return "\n".join(any_text), meta
        if saw_error:
            # No answer, and the CLI said why -- even an error event with no message is the CLI's
            # own "this failed", never an answer to grade.
            meta["cli_error"] = True
            return ("\n".join(errors) if errors else "the CLI emitted an error event with no message"), meta
        if parsed:
            # The stream parsed but carried no text of the model's own (only tool, reasoning or
            # step events). Its raw JSON holds whatever the tools read -- the brief, nonce
            # included -- so it is never graded as the answer.
            meta["no_answer_text"] = True
            return "", meta
        return raw, meta

    return raw, meta


# Shapes a code review has and a CLI refusal does not. Two independent hits mean the text is
# review prose, so a refusal string inside it is a QUOTATION, not a refusal. Checked against
# the real refusals: `Not inside a trusted directory and --skip-git-repo-check was not
# specified.`, `Workspace Trust Required ... pass --trust`, `Authentication required. Please
# run 'agent login' first`, `429 FreeUsageLimitError` -- none scores a single hit.
#
# ONE MARKER IS THE BAR, not two. Requiring two discarded a concise findings-only answer that
# quoted a refusal string -- exactly the shape this skill's own briefs ask for ("be concise",
# "each finding: file:line"). Verified against every measured refusal below: none scores even
# one marker, so lowering the bar costs no false green.
# (Grok 4.6 §2.1/2.2/2.5 and Sonnet 5 §2, 2026-08-22.)
#
# STRONG markers are things a CLI refusal never contains. WEAK ones (a heading, a bullet list)
# a formatted help page has too -- Grok 4.6 predicted this exact false positive while reviewing
# the one-marker rule, and it fired on the very next run: a markdown-shaped
# `# Workspace Trust Required` + two bullets scored a marker, escaped the refusal path, and
# came back NONCE_MISSING instead of TRUST -- so `trust_retry` never ran and the round lost the
# seat. Only a STRONG marker may override a measured refusal string.
# Named rather than indexed out of the tuple below: `is_narration_shell` needs the file:line
# marker specifically, and `_STRONG_MARKERS[0]` would silently change meaning the day someone
# reorders the tuple. (2026-08-25.)
_FILE_LINE = re.compile(r"[\w./\\-]+\.(?i:py|ts|tsx|js|jsx|json|md|sh|ps1|r|rb|go|rs|java|txt|toml|"
                        r"ya?ml|cfg|ini|tex|qmd|rmd|csv|sql|c|cc|cpp|h|hpp|cs|kt|swift|php):\d+")
# TWO OR MORE CODE SPANS IS THE WEAKEST THING IN THIS FILE THAT IS CALLED STRONG. Technical
# NARRATION carries backticked identifiers as a matter of course, so this marker alone cannot
# distinguish a review from a reasoning trace -- see `is_narration_shell`, which is the guard
# that stops it being read that way. (grok-fast, 2026-08-25.)
_CODE_SPANS = re.compile(r"(?:`[^`\n]{3,}`[^`]*){2,}", re.S)
_STRONG_MARKERS = (_FILE_LINE, _CODE_SPANS)
_WEAK_MARKERS = (
    re.compile(r"^\s{0,3}(?:\d+\.|[-*])\s+\S.*\n(?:.*\n){0,}?\s{0,3}(?:\d+\.|[-*])\s+\S", re.M),
    re.compile(r"^\s{0,3}#{1,6}\s+\S.*\n(?:.*\n)*?\s{0,3}\S", re.M),   # a heading WITH a body
)
# POSITIVE CLAIMS A COMPLETE ANSWER MAKES WITHOUT A file:line (2026-12-19). A recorded answer
# with three item verdicts, quoted evidence and the token was refused NARRATION_ONLY because it
# opened with one narration sentence and cited "paper.pdf, Results section"; another, a complete
# coding table, had no list or heading at all. Each is a claim about the material, as file:line
# is, so each outranks a narration opener and counts as structure.
_CITED_SECTION = re.compile(
    r"\b[\w./\\-]+\.[A-Za-z][A-Za-z0-9]{0,4},\s+(?:(?:[\w-]+\s+){0,3}(?:sections?|appendix)\b|"
    r"\u00a7\s*\d|(?:section|sec\.|table|figure|fig\.|appendix|para(?:graph)?\.?|page|pp?\.)"
    r"\s*[\dA-Za-z])", re.I)
_QUOTED_EVIDENCE = re.compile(r"^\s{0,3}>\s?\S.{24,}$", re.M)
_TABLE = re.compile(r"^\s*\|?[^|\n]+(?:\|[^|\n]+)+\|?\s*\n"
                    r"\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$", re.M)
_POSITIVE_CLAIMS = (_CITED_SECTION, _QUOTED_EVIDENCE, _TABLE)
_WEAK_MARKERS = _WEAK_MARKERS + _POSITIVE_CLAIMS
_REVIEW_MARKERS = _STRONG_MARKERS + _WEAK_MARKERS

# Phrasings a reviewer uses to report an all-clear. A genuine "findings: 0" answer is plain
# prose with no structure at all, and must not be mistaken for narration or for nothing.
_ALL_CLEAR = re.compile(
    r"\b(?:i (?:found|see|identified) no\b|no (?:defect|issue|finding|problem)s? (?:of that "
    r"class )?(?:were )?(?:found|identified)|nothing of that class|findings?:\s*0\b|"
    r"looks? (?:right|correct)\b|both fire correctly)", re.I)


def looks_like_review(text, strong_only=False):
    """True when the text carries a structural feature of a written review, or reads as an
    explicit all-clear.

    `strong_only=True` is used to decide whether a text may OVERRIDE a measured refusal
    string: a heading and a bullet list are not enough, because a formatted CLI help page has
    both.
    """
    if not text:
        return False
    markers = _STRONG_MARKERS if strong_only else _REVIEW_MARKERS
    if any(rx.search(text) for rx in markers):
        return True
    return bool(_ALL_CLEAR.search(text))


def is_narration_shell(text):
    """True when the text is a reasoning trace wearing a review's clothes.

    MEASURED 2026-08-25: grok-fast ran 578.9s, consumed 146,541 input + 1,176,064 cache-read
    tokens, reported 53,242 OUTPUT tokens -- and its CLI returned 741 characters, every one of
    them narration ("I'll read X first", "I'll open Y next"). Because that narration contained
    three backticked identifiers, `_CODE_SPANS` fired, `looks_like_review()` said yes, and the
    NARRATION_ONLY gate sitting behind it never ran. The text fell through to the challenge
    gate, which recorded "no evidence this seat opened them".

    WHETHER IT HAD OPENED THEM IS UNSETTLED and this guard does not decide it. 1.17M cache-read
    tokens argue it read; its one checkable finding being false about a case the target file
    documents argues it did not. What IS decidable is that a 741-char reasoning trace against
    53,242 reported output tokens is a fact about the CHANNEL, and "no evidence this seat opened
    them" is a claim about the SEAT. NARRATION_ONLY is true under either reading; the challenge
    verdict is only true under one. Stripping those three backticks and changing nothing else
    flipped between them, which is how the root cause was found -- and a classification that
    turns on whether a trace happened to use backticks is not measuring anything.

    THREE CONDITIONS, ALL REQUIRED, deliberately. Opening as narration is not enough on its own
    -- real reviews open "I'll list the defects". A file:line or an explicit all-clear is a
    POSITIVE claim about the code and outranks the opener. Keeping both escape hatches is what
    stops this from becoming one more text-shape threshold of the kind round 3 (2026-08-22)
    established cannot separate a real review from a fabrication.

    This does not widen anything: a narration shell was already refused, as CHALLENGE_MISSED.
    It re-routes the same refusal to the verdict that names the real fault, and both verdicts
    are REPAIRABLE and neither is retried, so round cost is unchanged.
    """
    if not text:
        return False
    stripped = text.strip()
    if not _NARRATION.match(stripped):
        return False
    if _FILE_LINE.search(stripped):
        return False
    if any(rx.search(stripped) for rx in _POSITIVE_CLAIMS):
        return False
    return not _ALL_CLEAR.search(stripped)


def _refusal_in(text, where):
    """Return (verdict, reason) for the refusal that fires, else None.

    `where` is "stderr" or "stdout". On stdout a match is only a refusal if the text is not
    itself a review. Stderr is NOT purely the CLI's own voice -- `codex exec` echoes the output
    of every command it runs there -- so on stderr the LAST match wins (see `_refusal_match`).

    THIS IS THE FIX FOR THE 2026-08-22 INCIDENT. Two genuine reviews -- 9,206 chars from
    Sonnet 5 and 5,572 from Sol, both carrying the planted nonce -- were discarded as `TRUST`
    because they QUOTED `Not inside a trusted directory` and `"To proceed...--trust"` while
    discussing this very pattern table, and the round reported `0 seat(s)`. Position alone was
    not enough to separate them: a review that opens by listing the offending strings has them
    inside the first 200 characters.
    """
    hit = _refusal_match(text, where)
    return hit[:2] if hit else None


def refusal_evidence(text, span, width=160):
    """The stderr/stdout text around a refusal match, so the record carries what it cites."""
    if not text or not span:
        return ""
    a, b = span
    return text[max(0, a - width):min(len(text), b + width)].strip()


def _refusal_match(text, where):
    """`_refusal_in`, plus the span of the match -- (verdict, reason, (start, end)) or None.

    ON STDERR THE LAST REFUSAL WINS, NOT THE FIRST PATTERN IN TABLE ORDER. Measured
    2026-09-18 (round 31, `02-sol.REFUSAL.txt`): `codex exec` echoes every command it runs AND
    that command's output into stderr, so after 574 s of real work its stderr held source code
    quoting `Not inside a trusted directory` -- and ended in `ERROR: You've hit your usage
    limit`. Table order put TRUST first; the seat was filed TRUST, which is repairable, and
    retried with `--trust` against an exhausted quota instead of taking the substitution
    ladder. The refusal that ENDED the run is the one nearest the end of its stderr.
    """
    if not text:
        return None
    if where == "stderr":
        best = None
        for verdict, rx, src in _COMPILED:
            last = None
            for last in rx.finditer(text):  # noqa: B007 -- keeps the LAST match
                pass
            if last is not None and (best is None or last.start() > best[3].start()):
                best = (verdict, rx, src, last)
        if best is None:
            return None
        verdict, _rx, src, m = best
        return verdict, "matched %r in %s (%s)" % (m.group(0)[:80], where, src), m.span()
    stripped = text.strip()
    for verdict, rx, src in _COMPILED:
        m = rx.search(text)
        if not m:
            continue
        if where == "stdout":
            # A text that reads as a review is quoting the string, not refusing. Checked at
            # EVERY length above the review floor: the old code skipped this below 200 chars,
            # so a 180-char findings-only answer mentioning `429` was filed QUOTA.
            # (Grok 4.6 §2.1/2.2.)
            #
            # STRONG markers only, AND the text must be long enough to be a review at all.
            # Without that floor, `Not logged in\n# Troubleshooting\n- inspect `auth.py:401``
            # escaped the refusal path on one file:line (Sol §1.3), and an 85-char trust
            # refusal escaped on two backtick spans (Sonnet §2.1) -- both then fell through to
            # a bare EMPTY, so `trust_retry` never fired and a repairable seat was simply lost.
            #
            # ...AND THE TEXT MUST NOT BE A NARRATION SHELL. Measured 2026-08-25: 128 chars
            # of narration carrying two backticked identifiers cleared `strong_only=True`,
            # so a literal `Not logged in` on stdout escaped the AUTH path and the seat lost
            # `trust_retry` -- reintroducing, by a different door, the very loss this branch
            # was written to prevent.
            if (len(stripped) >= MIN_REVIEW_CHARS
                    and looks_like_review(text, strong_only=True)
                    and not is_narration_shell(text)):
                continue
            if m.start() > REFUSAL_HEAD_CHARS or len(stripped) > REFUSAL_MAX_CHARS:
                continue
        return verdict, "matched %r in %s (%s)" % (m.group(0)[:80], where, src), m.span()
    return None


def echo_ratio(text, source):
    """Fraction of the answer's substantial lines that appear verbatim in `source`.

    A seat handed the brief on stdin can satisfy the nonce by handing the brief BACK -- the
    token is inside it. The nonce proves the seat received the brief; only this shows whether
    it wrote anything of its own.

    Lines are compared with their whitespace and any list or quote marker dropped, and lines
    from 12 characters up count: an echo of a brief in short lines, re-indented or handed back
    as `> ` quotes used to score 0.
    """
    if not text or not source:
        return 0.0

    def _n(ln):
        # Repeated: "> 1. item" is a list inside a quote, and both markers go (round 5).
        return " ".join(re.sub(r"^\s*(?:(?:[>*#-]+|\d+[.)])\s*)+", "", ln).split())
    src = set(_n(ln) for ln in source.splitlines() if len(_n(ln)) >= 12)
    lines = [_n(ln) for ln in text.splitlines() if len(_n(ln)) >= 12]
    if not lines or not src:
        return 0.0
    # BY CHARACTERS, NOT LINES: ten short quoted brief lines must not outweigh one long
    # paragraph of the seat's own analysis.
    total = float(sum(len(ln) for ln in lines))
    return sum(len(ln) for ln in lines if ln in src) / total


_PLAN_MARK = "\n\n--- recovered from plan file %s ---\n"


# A line that is WHOLLY about the proof, never one that says something of the material: "line 3
# is wrong" and "the file is never closed" are findings.
_PROOF_TALK = re.compile(
    r"^(?:(?:here (?:are|is)|these are|below (?:are|is)|as (?:requested|asked))\b[^:]{0,90}\b(?:lines?|quotes?|token|"
    r"text|proof)\b[^:]{0,40}|"
    r"(?:i(?: have|'ve)? )?(?:read|opened|copied|quoted|reproduced)(?: and [a-z]+)? (?:the|all|every|each|both)\b"
    r"(?: [a-z]+){0,5} (?:files?|briefs?|lines?|material)|"
    r"(?:the )?(?:planted|requested|required|quoted|copied|verbatim|challenge|proof|verification)"
    r"(?: (?:of|reading|planted|verbatim|lines?|quotes?|token|text|proof|complete|done)){1,4}|"
    r"(?:the )?(?:token|nonce|quotes?|lines?|brief|files?|source|proof|done|end)|"
    r"(?:findings?|total)\W*[1-9]\d*)\W*$", re.I)


# A heading that only names a part of the answer, or the answer itself (a first-level title). Any
# other heading can be the finding: "## Missing lock around the update".
_HEAD_WORD = re.compile(r"proof|review(?:ed)?|findings?|issues?|verification|verified|summary|verdict|results?|planted|"
                        r"quoted?s?|verbatim|requested|required|reading|token|nonce|lines?|answers?|notes?|analysis|"
                        r"report|conclusions?|scope|files?|source|code|evidence|details?|overview|end|of|the|my|and|in|"
                        r"from|for|by|to|a|i|what|how|read|checked|did|have", re.I)


def _title(raw, words):
    """Is this heading only a name? Any second-level one with fewer than three words of its own is."""
    if not re.match(r"\s{0,3}#{1,6}\s", raw) or _ALL_CLEAR.search(raw):
        return False
    own = [w for w in re.findall(r"[^\W\d_]+", words) if not _HEAD_WORD.fullmatch(w)]
    return bool(re.match(r"\s{0,3}#\s", raw)) or len(own) < 3


# What a seat says it is ABOUT to do; "I've read both and found nothing wrong" is an answer.
_ABOUT_TO = re.compile(r"^\s*(?:I'?ll\b|I will\b|I'?m going to\b|Let me\b|First,? I(?:'?ll| will)\b|"
                       r"I have enough to\b|Now I'?ll\b)", re.I)
_RESULT = re.compile(r"\b(?:found|no|not|nothing|none|never|\w+n't|wrong|right|correct|fine|is|are|was|were)\b", re.I)
# A line of the brief that is an option to choose, not a question or an instruction.
_OPTION = re.compile(r"[\W\d]*(?:[A-Z]{2,}\b|(?i:accept|reject|approve|yes|no|pass|fail|option)\b)")


def _only_narrates(said):
    return bool(_ABOUT_TO.match(said) or _NARRATION.match(said) and not _RESULT.search(said))


def own_words(text, nonce=None, challenge=None, source=None):
    """What the seat wrote beyond its proof of reading: `text` without the token, the planted
    lines, lines of the brief, headings, labels and lines about the proof. "" when that is all
    there is: the seat showed it opened the files and then said nothing about them."""
    keys = [k for k in (_norm_quote(c.get("text", "")) for c in challenge or []) if k]
    edge = " \t*_|:;,.-\u2013\u2014\"'()[]"
    src = set(_norm_quote(ln.replace("`", "")).strip(edge) for ln in (source or "").splitlines()
              if len(ln.strip()) >= 12)
    out, echoed = [], []
    for raw in (text or "").splitlines():
        if raw.startswith("--- recovered from plan file "):
            continue
        ln = _norm_quote(raw.replace("`", ""))
        if nonce:
            ln = ln.replace(nonce.lower(), " ")
        for k in keys:
            k = _norm_quote(k.replace("`", ""))
            ln = "" if len(ln) >= 12 and ln in k else ln.replace(k, " ").replace(k[:_PREFIX], " ")
        ln = re.sub(r"[\w./\\-]+\.[a-z][a-z0-9]{0,5}\b(?::\d+(?:-\d+)?)?|\blines? \d+", " ", ln)
        ln = ln.strip(edge)
        if (not re.search(r"[^\W\d_]", ln) or _title(raw, ln)
                or raw.rstrip(" *_").endswith(":") or _PROOF_TALK.match(ln)):
            continue
        (echoed if ln in src else out).append(raw.strip())
    # ONE LINE OF THE BRIEF AND NOTHING ELSE can be the option it offered ("ACCEPT: safe to release").
    if not out and len(echoed) == 1 and _OPTION.match(echoed[0]):
        out = echoed
    return "\n".join(out)


def says_nothing(text, nonce=None, challenge=None, source=None):
    """Why this answer holds no review, or None. Short answers are real answers ("Yes.", "No issues
    found."): only one with nothing of its own, or a few words of narration, is refused."""
    own = own_words(text, nonce, challenge, source)
    if _ALL_CLEAR.search(own):          # its own words: a planted line can say "No issues found" too
        return None
    if not own:
        return "it holds the proof of reading and nothing about the material: no finding and no all-clear"
    # EVERY SENTENCE of it: "I'll start with the files. That branch never runs." and "Let me
    # summarize: ... did not spot a wrong path" are reviews that open with narration.
    if len(own.split()) >= 40:
        return None
    said = [p for p in re.split(r"(?<=[.!?:;])\s+|\n", own)
            if own_words(p.rstrip(":"), nonce, challenge, source)]
    if all(_only_narrates(p) for p in said) and not looks_like_review(own):
        return "beyond the proof of reading it only says what it is about to do"
    return None


def strip_prompt_echo(text, prompt, min_run=40):
    """Remove verbatim chunks of OUR OWN prompt from the seat's output.

    A CLI that crashes, or a model that simply restates its instructions, can echo the prompt
    back. Anything inside that echo is our text, not the seat's answer, and must not count
    toward the length floor or satisfy the nonce. (Sonnet 5, 2026-08-22, wrong-OK #3.)
    """
    if not text or not prompt:
        return text or ""
    out = text
    # Longest-first so a big echo is removed in one bite rather than in fragments.
    for n in (len(prompt), 200, 120, 80, min_run):
        if n < min_run or n > len(prompt):
            continue
        for i in range(0, len(prompt) - n + 1, max(1, n // 2)):
            chunk = prompt[i:i + n]
            if len(chunk) >= min_run and chunk in out:
                out = out.replace(chunk, " ")
    return out


def find_plan_file(text, started_at, plans_dir=None, nonce=None):
    """The path of this seat's plan file, or None. `find_plan` also returns the text it read."""
    return find_plan(text, started_at, plans_dir=plans_dir, nonce=nonce)[0]


def find_plan(text, started_at, plans_dir=None, nonce=None):
    """THE PLAN-FILE TRAP. In plan mode a Claude seat often returns a short summary on
    stdout and writes its REAL report to a `<slug>.md` file in Claude Code's plans folder. On 2026-08-16 two of
    four consults did this -- stdout was 3.3 KB and 955 bytes while the actual reports were
    13 KB and 20 KB, and 13 findings sat unread for hours.

    Look twice: (1) a path named in the text, (2) any plan file written since the run began.
    Returns `(absolute path, text)` or `(None, None)`.

    EACH CANDIDATE IS READ ONCE, and the text returned is the text that was checked for this
    seat's token. The caller used to open the chosen file a second time to adopt it, so a file
    rewritten in between was adopted unchecked (d-c4be0d, 2026-12-19).
    """
    plans_dir = plans_dir or os.path.join(os.path.expanduser("~"), ".claude", "plans")

    plans_real = os.path.realpath(plans_dir) if plans_dir else None

    def _carries_nonce(cand):
        """POSITIVE PROOF THAT THIS FILE IS THIS SEAT'S.

        Claude Code's plans folder is global: the parent Claude Code session writes there while the
        round runs, and two Claude-family seats in one round write there simultaneously. A
        timestamp window cannot tell them apart -- and because every seat used to share one
        round nonce, Fable's plan file could make Sonnet's `stdout="Done."` return OK, the
        token having arrived through another process entirely. Each seat now has its own
        nonce, and a plan file is only adopted if it carries THAT one.
        (Grok 4.6 §1.1/§3 and Sonnet 5 §2/§4, 2026-08-22.)
        """
        body = _read(cand)
        if body is None:
            return False
        return (not nonce) or nonce.lower() in body.lower()

    bodies = {}

    def _read(cand):
        if cand not in bodies:
            try:
                with io.open(cand, encoding="utf-8", errors="replace") as fh:
                    bodies[cand] = fh.read()
            except OSError:
                bodies[cand] = None
        return bodies[cand]

    def _acceptable(cand):
        """BOTH mechanisms must clear the same two bars. Until 2026-08-22 mechanism 1 cleared
        neither: it ignored `plans_dir` entirely and had no recency floor, so a stale file from
        an unrelated concurrent session was adopted verbatim as this seat's review -- and
        passing `plans_dir=os.devnull` did not disable it. (Sonnet 5, wrong-OK #4.)"""
        try:
            if not os.path.isfile(cand):
                return False
            if plans_real is None or not os.path.isdir(plans_real):
                return False
            if os.path.dirname(os.path.realpath(cand)) != plans_real:
                return False
            if os.path.getmtime(cand) < started_at:
                return False
            return _carries_nonce(cand)
        except OSError:
            return False

    # (1) A path the model named itself. Accept both slash flavours.
    m = re.search(r"[A-Za-z]:[\\/][^\s'\"`)]*[\\/]plans[\\/][^\s'\"`)]+\.md", text or "")
    if not m:
        m = re.search(r"[~./][^\s'\"`)]*[\\/]plans[\\/][^\s'\"`)]+\.md", text or "")
    if m:
        cand = os.path.expanduser(m.group(0).replace("\\", "/"))
        if _acceptable(cand):
            return os.path.abspath(cand), bodies[cand]

    # (2) Anything written since the run started. `started_at` makes this specific to THIS
    # run -- without it the newest plan file from an unrelated session would be adopted.
    if not plans_real or not os.path.isdir(plans_real):
        return None, None
    fresh = []
    try:
        for name in os.listdir(plans_real):
            if not name.endswith(".md"):
                continue
            p = os.path.join(plans_real, name)
            try:
                mt = os.path.getmtime(p)
            except OSError:
                continue
            # The same containment as a named path: a link in the plans folder that resolves
            # elsewhere is not a plan this seat wrote there (review round 2).
            if os.path.dirname(os.path.realpath(p)) != plans_real:
                continue
            if mt >= started_at and _carries_nonce(p):
                fresh.append((mt, p))
    except OSError:
        return None, None
    if not fresh:
        return None, None
    # AMBIGUITY IS NOT A RESULT. Two Claude-family seats running in parallel write into the
    # SAME global plans directory, and nothing ties a file to a particular subprocess. Taking
    # the newest would misattribute one seat's report to another -- two "independent" seats
    # returning one model's findings.
    #
    # The per-seat nonce resolves nearly all of this positively, so ambiguity here now means
    # THIS seat wrote more than one plan file. Dropping both was the earlier behaviour and it
    # cost a real 20 KB report when the parent session happened to write during the wait
    # (Grok 4.6 §2.6); with the nonce filter that file is no longer a candidate at all. If two
    # of the seat's own files remain, take the longest -- a revision is usually the fuller one,
    # and a wrong pick here is still this seat's own text.
    # Sized on the text already read, not on the file's size now.
    if len(fresh) > 1:
        pick = max(fresh, key=lambda t: len(bodies[t[1]]))[1]
    else:
        pick = fresh[0][1]
    return os.path.abspath(pick), bodies[pick]


ECHO_MAX_RATIO = 0.6          # above this, the answer is mostly the brief handed back

# How much of a planted line a seat must reproduce VERBATIM for it to count. Well past
# guessing, and equal to the whole line for any challenge `build_challenge` now plants
# (it caps at 400). It exists for the long line that predates the cap or slips past it.
_PREFIX = 200


def plain_text(s):
    """`s` in NFC with its invisible format characters dropped.

    A byte-order mark sits at the start of line 1 of a file saved as UTF-8 with BOM, and
    `str.strip()` keeps it, so a planted line 1 carried an invisible U+FEFF that no seat's
    verbatim quote reproduces -- a correct quote of an HTML-comment header line was refused
    CHALLENGE_MISSED. The same holds for a zero-width space, word joiner or soft hyphen inside
    a line, and for an accent stored decomposed in the file and written composed in the answer.
    Used on BOTH sides, so nothing a fabricator could not produce is accepted."""
    s = unicodedata.normalize("NFC", s or "")
    return "".join(ch for ch in s if unicodedata.category(ch) != "Cf")


def _norm_quote(s):
    """Collapse whitespace so a re-wrapped or `> `-quoted line still matches."""
    s = re.sub(r"^\s*[>#*\-\d.)\]]+\s*", "", plain_text(s))
    return re.sub(r"\s+", " ", s).strip().lower()


def challenge_result(text, challenge):
    """How many of the planted verbatim quotes the seat actually reproduced.

    THE POINT: a quote from a file the seat had to open is the one thing a fabricator cannot
    produce. The nonce proves the BRIEF was opened; this proves the CODE was. Round 3
    (2026-08-22) established that no text-shape heuristic can tell a real review from a
    fabrication that cites real symbols with invented line numbers -- and that every threshold
    tight enough to try also discards real reviews. This replaces the guessing.

    Whitespace-insensitive so a re-wrapped or `> `-prefixed quote still counts; a fabricator
    still has to know the line.

    A SUBSTANTIAL VERBATIM PREFIX COUNTS, and requiring the WHOLE line cost a real review.
    2026-08-27: `build_challenge` had a minimum line length and no maximum, so it planted
    a 4 803-character JSON line holding a whole embedded report.
    Sonnet 5 reproduced 1 254 characters of it verbatim and this function returned
    `matched: 0`, because 1 254 is not 4 803. The round then recorded *"reproduced 0 of 2
    planted quotes — no evidence this seat opened them"* against a 12 294-character review
    carrying four reproduced findings, and reported the round DEGRADED at two providers.

    `build_challenge` now caps the line, which stops it recurring. This is the second half:
    a challenge that slips through long must still be answerable, because a scorer that can
    only fail is not a check. `_PREFIX` is far past guessing — no fabricator produces 200
    exact characters of a file it never opened — and for any line at or under it the
    behaviour is EXACTLY what it was, so nothing is loosened for an ordinary challenge.
    """
    if not challenge:
        return None
    hay = _norm_quote(text)
    # ONE SPAN OF THE ANSWER COUNTS FOR ONE PLANTED LINE. A plain substring test let one quoted
    # line satisfy two entries with the same text (two files, two line numbers) and a line
    # nested inside another planted line (review round 4). Each entry takes its own occurrence,
    # not overlapping one already taken; the longest keys are placed first.
    keys = [_norm_quote(c.get("text", ""))[:_PREFIX] for c in challenge]
    taken, hit_idx = [], set()
    for i in sorted(range(len(challenge)), key=lambda j: -len(keys[j])):
        k = keys[i]
        if not k:
            continue
        at = hay.find(k)
        while at != -1:
            end = at + len(k)
            if all(end <= a or at >= b for a, b in taken):
                taken.append((at, end))
                hit_idx.add(i)
                break
            at = hay.find(k, at + 1)
    hits = [c for i, c in enumerate(challenge) if i in hit_idx]
    return {"asked": len(challenge), "matched": len(hits),
            "missed": [c for i, c in enumerate(challenge) if i not in hit_idx],
            # Coverage by FILE: two quotes of a.py must not stand for a review of a.py and b.py.
            "files": len(set(c.get("file") for c in challenge)),
            "files_matched": len(set(c.get("file") for c in hits))}


# THE SEAT'S OWN WORD THAT IT DID NOT DO THE REVIEW. Every answer below carried the nonce and
# reproduced the planted quotes, so the proof-of-reading bypass returned OK -- and the round
# counted a review the seat said it had not done. Proof of reading shows the seat OPENED the
# challenge files; it says nothing about whether it reviewed what the brief asked. When the
# seat itself says it did not, that statement outranks the proof.
#
# MEASURED strings only, like `_PATTERNS`. Scanned 2026-10-02 against 717 recorded seat
# answers: these match the three that declared missing coverage and no other.
# A broad `I did not review` also took a complete answer that skipped material the brief never
# asked for ("...rows, which I did not review") -- hence the numbered-items form.
_DECLARED = [
    # (verdict, regex, source)
    (NOT_REVIEWED, r"\bI (?:could not|couldn't|cannot|can't) do the review\b",
     "measured 2026-10-01: the file was outside the seat's readable directories"),
    (NOT_REVIEWED, r"^[ \t]*CHECKED:[ \t]*0\b", "measured 2026-10-01: CHECKED: 0"),
    (NOT_REVIEWED, r"\bnot a clean [\"“]?no[- ]defects?[\"”]? pass\b",
     "measured: files unreadable, command execution blocked"),
    (PARTIAL_REVIEW, r"\bI did not review (?:items?|questions?|sections?|parts?|areas?) \d",
     "measured 2026-10-01: a tool the review needed was disabled"),
    (PARTIAL_REVIEW,
     r"^[ \t]*(?:[-*][ \t]+)?(?:\d+[.)][ \t]+)?(?:[^\n:]{1,60}:[ \t]+)?not reviewed\b",
     "measured 2026-10-01: items marked not reviewed"),
]
_DECLARED_RX = [(v, re.compile(p, re.I | re.M), src) for (v, p, src) in _DECLARED]
# A review of THIS GATE quotes its phrases. On 2026-08-22 two genuine reviews were discarded
# as TRUST for quoting refusal strings while reviewing `_PATTERNS`; the same must not happen
# here. Code is blanked with its newlines kept, so a line number still names the original
# line; bold markers are dropped so "I did **not** review" reads as written.
_CODE_SPAN = re.compile(r"```.*?```|~~~.*?~~~|`[^`\n]*`", re.S)
_BOLD = re.compile(r"\*\*|__")


def _inside_double_quotes(line, col):
    """True when column `col` of `line` sits inside a double-quoted span."""
    before = line[:col]
    return before.count('"') % 2 == 1 or before.count("“") > before.count("”")


def _unbolded_col(line, col):
    """Column `col` of `line` with its bold markers dropped -> the same column with them."""
    i = seen = 0
    while i < len(line) and seen < col:
        if line.startswith(("**", "__"), i):
            i += 2
            continue
        i += 1
        seen += 1
    return i


def declared_coverage(text):
    """(verdict, reason, evidence) when the seat says it did not review, else None.

    NOT_REVIEWED outranks PARTIAL_REVIEW: an answer that says both reviewed nothing.
    `evidence` is the seat's ORIGINAL text around the phrase -- a seat's paragraph is often
    one long line, and a record cut before the phrase would not show why it was refused.
    """
    if not text:
        return None
    blanked = _CODE_SPAN.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    plain = _BOLD.sub("", blanked)
    lines, blanked_lines, orig = plain.split("\n"), blanked.split("\n"), text.split("\n")
    for verdict, rx, src in _DECLARED_RX:
        for m in rx.finditer(plain):
            n = plain.count("\n", 0, m.start())
            col = m.start() - (plain.rfind("\n", 0, m.start()) + 1)
            if _inside_double_quotes(lines[n], col):
                continue
            at = _unbolded_col(blanked_lines[n], col)
            a = max(0, at - 120)
            evidence = ("..." if a else "") + orig[n][a:at + 200].strip()
            return verdict, "the seat says it did not review: %r (%s)" % (evidence, src), evidence
    return None


def strip_brief_echo(stderr, *briefs):
    """Stderr without the lines that are the brief's own text.

    MEASURED 2026-12-18 (v1.1 debate trial): `codex exec` echoes the whole stdin brief into
    stderr. The brief carried an evidence file with line numbers, one of them `  429|`, and the
    refusal table's `\b429\b` filed a complete, correct answer QUOTA -- in every stage. Any brief
    that mentions a refusal phrase (a sample of N = 429, a quoted "usage limit" message) would
    do the same. A refusal is the CLI's own line, never a line of what we sent, so only lines
    found verbatim (whitespace-trimmed) in the brief or prompt are removed, and short lines are
    kept so a bare status line is never mistaken for an echo."""
    if not stderr:
        return stderr or ""
    ours = set()
    for b in briefs:
        for ln in (b or "").splitlines():
            t = ln.strip()
            if len(t) >= 8:
                ours.add(t)
    if not ours:
        return stderr
    return "\n".join(ln for ln in stderr.splitlines() if ln.strip() not in ours)


# `codex exec` writes each command it runs to stderr as a block: a line `exec`, the command
# (` in <dir>` at its end), an optional ` succeeded in Nms:` / ` exited N in Nms:` line, then
# the command's OUTPUT -- the repo's own text. A block ends at the next line codex writes for
# itself. Measured shapes: tests/test_refusal_evidence_20260924.py and the codex fixtures here.
_TOOL_BLOCK_START = re.compile(r"^(?:\[[^\]]*\]\s*)?exec\s*$")
_TOOL_BLOCK_END = re.compile(
    r"^(?:\[[^\]]*\]\s*)?(?:exec|codex|thinking|user|tokens used|ERROR:.*|-{4,})\s*$")


def strip_tool_echo(stderr):
    """Stderr without the output of commands the CLI ran and echoed.

    A REFUSAL IS THE CLI'S OWN LINE, NEVER A LINE OF A FILE IT READ. A recorded codex seat was
    filed QUOTA because the diff it had read with `git diff`, echoed into stderr, quoted the
    `out of usage` pattern, while the line that ended the run said the model was at capacity.
    `strip_brief_echo` covers text WE sent; this covers text the seat's own tools printed: the
    repo, a diff, any file. Only the block's body goes; codex's own lines (ERROR:, the header,
    `tokens used`) are kept."""
    if not stderr:
        return stderr or ""
    out, inside = [], False
    for ln in stderr.splitlines():
        if inside and _TOOL_BLOCK_END.match(ln) and not _TOOL_BLOCK_START.match(ln):
            inside = False
        if _TOOL_BLOCK_START.match(ln):
            inside = True
            continue
        if not inside:
            out.append(ln)
    return "\n".join(out)


def classify(seat, stdout, stderr="", returncode=0, nonce=None, timed_out=False,
             started_at=None, min_chars=MIN_REVIEW_CHARS, plans_dir=None, prompt=None,
             source_text=None, challenge=None, suspended=False):
    """Decide whether this seat produced a review. Returns a dict, never raises.

    keys: verdict, reason, text, chars, session_id (opt), plan_file (opt),
          resumable (bool), repairable (bool)

    `prompt` is the text WE sent. Anything echoed back from it is our words, not the seat's
    answer, and is removed before the length and nonce checks.

    `source_text` is the brief when the seat received the brief ITSELF (a stdin seat).
    It is NOT stripped -- the nonce lives inside it -- but an answer that is mostly the
    brief handed back is refused: the nonce proves the seat received the brief, and only
    this shows whether it wrote anything of its own.
    """
    seat = seat or {}
    started_at = started_at if started_at is not None else time.time()
    text, meta = extract_payload(seat, stdout, stderr)
    # Refusal patterns are read only from what the CLI itself wrote (see strip_brief_echo).
    err_own = strip_brief_echo(stderr, source_text, prompt)
    err_own = strip_tool_echo(err_own)
    if prompt:
        text = strip_prompt_echo(text, prompt)

    out = {
        "verdict": OK,
        "reason": "",
        "text": text or "",
        "chars": len((text or "").strip()),
        "resumable": False,
        "repairable": False,
    }
    if meta.get("session_id"):
        out["session_id"] = meta["session_id"]
    # An error after an answer is kept with the result, or the round never shows it.
    if meta.get("stream_errors"):
        out["stream_errors"] = meta["stream_errors"]

    def finish(verdict, reason):
        out["verdict"] = verdict
        out["reason"] = reason
        out["repairable"] = verdict in REPAIRABLE
        # A cursor-style seat that kept a session id can be asked again for the answer alone.
        out["resumable"] = bool(out.get("session_id")) and verdict in (
            EMPTY, NARRATION_ONLY, NONCE_MISSING)
        return out

    def declared_finish(declared, why):
        """Both OK exits refuse a seat that said it did not review, with its own words."""
        verdict, reason, evidence = declared
        out["refusal_evidence"] = evidence
        return finish(verdict, "%s -- %s. Give it access to what it could not read and "
                               "re-run this seat (--resume keeps the others)" % (reason, why))

    if timed_out:
        if suspended:
            return finish(SUSPENDED,
                          "the machine slept while this seat was waiting -- the cap "
                          "expired on time the seat never had")
        return finish(TIMEOUT, "the seat was killed at its wall-clock cap; no complete answer")

    # ------------------------------------------------------------------ proof of reading
    # ROUND 3, 2026-08-22, three vendors converging. Sonnet 5: the nonce proves the seat
    # opened the BRIEF, and the brief names the functions -- so a fabricated review citing
    # real symbols with invented line numbers passes every check here. Sol and Grok reached
    # the same wall from the other side, between them naming five wrong-OK and eight
    # wrong-REFUSAL paths that all come from ONE decision: judging whether a text is a review
    # by its SHAPE. Tighten a threshold and a real review is discarded; loosen it and a
    # transcript passes. It is an arms race against prose, and it cannot be won.
    #
    # So stop playing it. When the seat has PROVEN it read the material -- the planted nonce
    # plus verbatim quotes from lines of the target files it could not have guessed -- that
    # evidence outranks every heuristic below. In particular a CLI refusal cannot quote a line
    # from a file it refused to read, which retires the entire "review that quotes a refusal
    # string" class rather than tuning around it.
    def proof_outranks(ch, text):
        """The proof-of-reading bypass, as a function because it has TWO call sites.

        A seat can prove it read in one of two places: on stdout, or in a plan file recovered
        later. Until 2026-08-25 this ran only in the first position, so a Claude-family seat
        that wrote its review to Claude Code's plans folder could never reach it -- recovery happens
        two hundred lines further down. Calling it again after recovery is what makes the
        bypass mean "this seat proved it read", rather than "this seat proved it read ON
        STDOUT", which is a property of the transport and not of the review.

        Returns a finished result dict, or None to fall through to the ordinary gates.
        """
        # THE BYPASS NEEDS EVERY QUOTE. It skips the length, narration and refusal gates, so
        # half the proof is not enough for it: one quote plus the token and no review at all
        # used to come back OK. A partly matched challenge still passes the ordinary gates.
        if ch is None or ch["asked"] < 1 or ch["matched"] < ch["asked"]:
            return None
        # The CLI's own verdict comes first: a process that exited nonzero or flagged its
        # result as an error has not delivered a review, whatever it quoted on the way.
        if returncode != 0 or meta.get("cli_error"):
            return None
        if nonce and nonce.lower() not in (text or "").lower():
            return finish(NONCE_MISSING,
                          "quotes matched (%d/%d) but the planted token is absent"
                          % (ch["matched"], ch["asked"]))
        if source_text and echo_ratio(text, source_text) > ECHO_MAX_RATIO:
            return finish(NARRATION_ONLY,
                          "%.0f%% of the answer is the brief handed back verbatim"
                          % (100 * echo_ratio(text, source_text)))
        # PROOF OF READING IS NOT PROOF OF REVIEW. All three recorded cases passed every
        # check above and then said they had not reviewed.
        declared = declared_coverage(text)
        if declared:
            return declared_finish(declared, "it reproduced %d of %d planted quotes, which "
                                   "shows it opened files, not that it reviewed the brief"
                                   % (ch["matched"], ch["asked"]))
        empty = says_nothing(text, nonce, challenge, source_text or prompt)
        if empty:
            # THE REVIEW MAY BE IN THE PLAN FILE, with only the proof on stdout: look there before
            # refusing. Same rule as the recovery further down: the file carries this seat's token.
            pf, body = (find_plan(text, started_at, plans_dir=plans_dir, nonce=nonce)
                        if nonce and not out.get("plan_file") and
                        (seat.get("plan_file_trap") or seat.get("cli") == "claude") else (None, None))
            if not (pf and nonce.lower() in (body or "").lower()):
                return finish(EMPTY, "no review: " + empty)
            text = (text or "").rstrip() + _PLAN_MARK % pf + body
            out.update(plan_file=pf, text=text, chars=len(text.strip()))
            return proof_outranks(ch, text)
        # Shape is now an ANNOTATION, never a verdict. A human reads these; the gate does
        # not refuse on them, because refusing on shape is what produced the false reds.
        out["structured"] = looks_like_review(text)
        out["narration_opener"] = bool(_NARRATION.match((text or "").strip()))
        hit_err_ok = _refusal_in(err_own, "stderr")
        if hit_err_ok:
            out["stderr_warning"] = hit_err_ok[1]
        out["proof"] = proof_label(ch, nonce, seat)
        out["repairable"] = False
        return out

    ch = challenge_result(text, challenge)
    if ch is not None:
        out["challenge"] = {"asked": ch["asked"], "matched": ch["matched"]}
    proven = proof_outranks(ch, text)
    if proven is not None:
        return proven

    # A SIGNAL KILL IS DECIDED BY THE EXIT STATUS, BEFORE ANY PATTERN IS READ. Measured twice
    # 2026-09-23: Sol, cut off by the caller's outer `timeout 585`, exited 143 with stdout empty
    # and stderr holding its own echo of the source under review -- which contained `429`. It
    # was filed QUOTA, which is not retryable and blames the vendor; a probe minutes later was
    # OK in 11.5 s. A process that was killed never got to say anything about quota. Only an
    # answer long enough to outrank a failed process (the nonzero-exit threshold below) keeps
    # the ordinary gates -- a finished review killed during teardown is still a review.
    if _killed_by_signal(returncode) and out["chars"] < max(min_chars * 4, 480):
        return finish(CRASHED,
                      "killed by a signal (exit %s) -- a wall clock or an operator, not the "
                      "vendor; stderr patterns are not consulted. If an outer timeout wrapped "
                      "the round, raise it or re-run with --resume." % returncode)

    # A named refusal beats every length rule -- report WHY, not just "short" -- so a 13-byte
    # `Not logged in` is AUTH, never EMPTY. But it is scoped: see _refusal_in.
    #
    # STDOUT FIRST, AND BEFORE cli_error. A cursor trust refusal arrives as
    # `{"is_error":true,"result":"Workspace Trust Required..."}`; classifying it CRASHED meant
    # `trust_retry` never fired and the round simply lost the seat. The specific verdict is
    # what makes a repair possible. (Grok 4.6, 2026-08-22, wrong-REFUSAL #4.)
    # THE BRIEF DECLINED AS AN INJECTION. Two-sided, so a review that merely DISCUSSES prompt
    # injection is not taken: the answer is short (a refusal does not also write 2 KB) AND the
    # seat's nonce is absent (it never opened the brief). Checked before the challenge and the
    # nonce, which would otherwise record the right evidence under the wrong cause.
    if (_INJECTION_DECLINE.search(text or "") and len(text or "") <= REFUSAL_MAX_CHARS
            and not (nonce and nonce.lower() in (text or "").lower())):
        return finish(BRIEF_DECLINED,
                      "the seat declined the brief as a suspected prompt injection and never "
                      "opened it (%d chars)" % out["chars"])

    hit = _refusal_match(text, "stdout")
    if hit:
        out["refusal_evidence"] = refusal_evidence(text, hit[2])
        return finish(hit[0], hit[1])

    # STDERR IS ADVISORY WHEN STDOUT IS A REVIEW. It is the CLI's own channel, so a refusal
    # there is authoritative when nothing else came back -- but `retrying after 429 from MCP`
    # on stderr must not discard an 8 KB review on stdout. (Grok 4.6, wrong-REFUSAL #3.)
    hit_err = _refusal_match(err_own, "stderr")
    if hit_err:
        if not (looks_like_review(text, strong_only=True)
                and len((text or "").strip()) >= min_chars):
            # The stored stderr is a TAIL; the match may be outside it. Keep what was matched.
            out["refusal_evidence"] = refusal_evidence(err_own, hit_err[2])
            return finish(hit_err[0], hit_err[1])
        out["stderr_warning"] = hit_err[1]

    # The CLI's own structured verdict, when it has one. cursor-agent sets `is_error` on its
    # result object; ignoring a machine-readable "this failed" and then judging the prose is
    # how a failed run gets graded as a review. (Sonnet 5, 2026-08-22, wrong-OK #1.)
    if meta.get("cli_error"):
        return finish(CRASHED, "the CLI reported an error instead of an answer: %s"
                      % (text or "").strip()[:200])

    # OUR fault, not the vendor's -- checked before the generic nonzero-exit branch, which
    # would otherwise file it as CRASHED and send the operator to check quotas.
    if launch_failed(returncode, out["chars"], stderr):
        return finish(LAUNCH_FAILED,
                      "the child CLI never initialised (exit %s, STATUS_DLL_INIT_FAILED, "
                      "no output). This is a LAUNCHER fault, not a model or quota "
                      "failure: a round must run in the FOREGROUND on Windows. Re-run "
                      "with --resume to keep the seats that did answer." % returncode)

    # THE PLAN-FILE RECOVERY, before the length gate: a 955-byte stdout is not EMPTY when the
    # real 20 KB report is on disk. Only for seats whose CLI is known to do this.
    if seat.get("plan_file_trap") or (seat.get("cli") == "claude"):
        # ONE READ: the text adopted is the text whose token was just checked (d-c4be0d).
        pf, body = find_plan(text, started_at, plans_dir=plans_dir, nonce=nonce)
        if pf:
            body = body or ""
            # ADOPT WHENEVER THE BODY ADDS ANYTHING -- it used to have to WIN A LENGTH CONTEST
            # against stdout (`len(body.strip()) > out["chars"]`), and that guarded nothing.
            # Recovery APPENDS; it never replaces. And `find_plan_file` only returns a file
            # carrying THIS SEAT'S nonce, so ownership is already proven by the one thing a
            # foreign process cannot forge. A length comparison could therefore only ever
            # SUPPRESS a real recovery -- a seat that writes a chatty stdout summary and a
            # terser plan file loses the plan file, which is the entire failure this block
            # exists to prevent. (2026-08-25.)
            #
            # ...EXCEPT WHEN THERE IS NO NONCE TO PROVE IT WITH. `_carries_nonce` returns True
            # unconditionally when `nonce` is falsy, so in that branch `find_plan_file` proves
            # only "a .md appeared in the plans directory during this run" -- and the global
            # Claude Code's plans folder is written by the parent session too. Dropping the length test
            # there would let an unattributable stray file be adopted as this seat's review on
            # no evidence at all, which is the wrong-OK that per-seat nonces were introduced to
            # close (Grok 4.6 §1.1, 2026-08-22). The three review call sites always pass a
            # per-seat nonce (consult.py:744/761/782 via seat_nonce) and the two probe sites
            # pass `plans_dir=os.devnull`, so this is unreachable today -- it is kept because a
            # guard whose comment claims proof it does not have is how the next one gets built
            # on sand. (2026-08-25.)
            if body.strip() and (
                    (nonce and nonce.lower() in body.lower())
                    or len(body.strip()) > out["chars"]):
                out["plan_file"] = pf
                out["text"] = (text or "").rstrip() + _PLAN_MARK % pf + body
                out["chars"] = len(out["text"].strip())
                text = out["text"]
                # RE-SCORE THE CHALLENGE AGAINST THE RECOVERED BODY.
                #
                # REPRODUCED 2026-08-25 on the live round-2 artifact: sonnet wrote an 881-char
                # stdout summary and a 10,423-char plan file carrying BOTH planted quotes and
                # the nonce. The plan file was adopted -- `chars` 11,404 in ROUND.json is
                # 881 + 10,423 + the marker line, and `plan_file` is recorded -- but `ch` had
                # been scored against stdout alone hundreds of lines above and was never
                # recomputed. The seat was refused 0 of 2 for quotes that were sitting in the
                # text the gate had just adopted, and the round published DEGRADED.
                #
                # THIS IS THE SAME DEFECT AS THE `_refusal_in` RE-SCREEN DIRECTLY BELOW, which
                # was fixed on 2026-08-22 with the note "the much larger plan-file body was
                # never checked at all". The challenge arrived in round 3, after that fix, and
                # nobody carried the lesson across -- so the identical seam reopened one gate
                # to the left. Anything derived from `text` before this point must be
                # recomputed here.
                ch = challenge_result(text, challenge)
                if ch is not None:
                    out["challenge"] = {"asked": ch["asked"], "matched": ch["matched"]}
                # ...and now the seat can reach the proof-of-reading bypass it could never
                # reach before, because its evidence only ever existed in the plan file.
                # Ordered before the re-screen deliberately: proof of reading outranks a
                # refusal string, and a CLI refusal cannot quote a line from a file it
                # refused to read.
                # RE-SCREEN THE RECOVERED BODY. `_refusal_in` ran once, against the short
                # stdout summary, and the much larger plan-file body was never checked at all.
                # (Sonnet 5, 2026-08-22.)
                hit_pf = _refusal_in(body, "stdout")
                proven_pf = proof_outranks(ch, text)
                if proven_pf is not None:
                    # PROOF WINS THE VERDICT; THE REFUSAL STRING IS STILL RECORDED.
                    #
                    # Two sessions disagreed here on 2026-08-25 and both concerns were real,
                    # so neither is discarded. Against letting proof win: only the specific
                    # verdict keeps a repair path, and an AUTH failure reported OK hides a
                    # broken seat. For it: on 2026-08-22 two genuine reviews -- 9,206 and
                    # 5,572 chars, both carrying the nonce -- were thrown away as TRUST for
                    # QUOTING the refusal strings while discussing them, and the round
                    # reported "0 seat(s)". That is the measured incident; the other
                    # direction has none.
                    #
                    # And the fixture that argued for refusing cannot occur: a body carrying
                    # BOTH planted verbatim quotes was written by a seat that opened those
                    # files, which a seat stopped at an auth wall never did. So the string is
                    # far likelier to be quoted content than a live refusal.
                    #
                    # Recording it as a warning is what makes that judgement falsifiable: if
                    # a real auth failure ever does reach here, it appears in ROUND.json
                    # instead of vanishing, and this comment gets revisited with a case.
                    if hit_pf:
                        proven_pf["plan_file_warning"] = (
                            "%s [in the recovered plan file] -- a WARNING, not the verdict: "
                            "this seat reproduced %d of %d planted quotes, and a CLI that "
                            "refused cannot quote a line from a file it never opened"
                            % (hit_pf[1], ch["matched"], ch["asked"]))
                    return proven_pf
                if hit_pf:
                    return finish(hit_pf[0], hit_pf[1] + " [in the recovered plan file]")

    # AFTER THE PLAN-FILE RECOVERY, so a failed process is judged on its whole answer: a short
    # stdout summary used to decide this before the complete review on disk was read
    # (review rounds 3 and 4).
    if returncode != 0:
        # A nonzero exit means the PROCESS failed. Anything on stdout is then suspect -- a
        # crash dump quoting the failing command line looks like prose and can carry whatever
        # was in the argv. Only a substantively long answer overrides the exit code.
        # (Sonnet 5, 2026-08-22, wrong-OK #3.)
        if out["chars"] < max(min_chars * 4, 480):
            return finish(CRASHED, "exit %s with %d chars -- too short to override a failed "
                                   "process; stderr: %s"
                          % (returncode, out["chars"], (stderr or "").strip()[:200]))
        # LENGTH ALONE NEVER OVERRIDES A FAILED PROCESS. A long crash dump or an echoed brief
        # carries the nonce; only every planted quote, which needs the files opened, does.
        if ch is None or ch["asked"] < 1:
            # NO CHALLENGE, SO NOTHING CAN SHOW THIS IS A REVIEW -- and nothing shows it is a
            # crash either. Its own verdict, so the reader knows an answer is there to read.
            return finish(UNVERIFIED_EXIT,
                          "unverified exit %s: the process failed after writing %d chars, and no "
                          "challenge was planted, so nothing shows they are a review rather than "
                          "a failed run's output. Read it in the REFUSAL record; pass --repo with "
                          "a brief that names the files to get a checkable answer; stderr: %s"
                          % (returncode, out["chars"], (stderr or "").strip()[:200]))
        if ch["matched"] < ch["asked"]:
            return finish(CRASHED, "exit %s: a failed process's output counts as a review only "
                                   "when it reproduces every planted quote (%d of %d); stderr: %s"
                          % (returncode, ch["matched"], ch["asked"],
                             (stderr or "").strip()[:200]))
        out["exit_warning"] = "the seat's process exited %s after writing this answer" % returncode

    # Warnings-only output. Strip the known noise; if nothing survives, no review happened.
    if _strip_noise(text) == "":
        return finish(EMPTY, "output is empty or contains only CLI warnings (%d raw chars)"
                      % out["chars"])

    if out["chars"] < min_chars:
        # Narration is a distinct, RECOVERABLE failure -- say which one it is.
        if _NARRATION.match((text or "").strip()):
            return finish(NARRATION_ONLY,
                          "the CLI returned its reasoning trace, not the answer (%d chars)"
                          % out["chars"])
        return finish(EMPTY, "%d chars is below the %d-char floor for a review"
                      % (out["chars"], min_chars))

    # NOTHING REVIEW-SHAPED, AT ANY LENGTH. This used to be gated on `nonce not in text` and
    # then on a hard 1200-char ceiling, and neither held: a model that echoed the closing-token
    # instruction cleared both gates, and status-update prose that never converges to a finding
    # ("Working through classify()'s ordering, still verifying...") cleared them too as long as
    # it avoided the eight hard-coded English openers. The nonce says the seat received the
    # brief; it never said the seat answered.
    #
    # `looks_like_review` is now the positive requirement -- one structural marker OR an
    # explicit all-clear -- so a genuine "findings: 0" in plain prose still passes while a
    # transcript that states nothing does not.
    # (Sonnet 5 §1 and Grok 4.6 §1.3, 2026-08-22.)
    if not looks_like_review(text):
        if _NARRATION.match((text or "").strip()):
            return finish(NARRATION_ONLY,
                          "opens as narration and never states a finding (%d chars)"
                          % out["chars"])
        return finish(NARRATION_ONLY,
                      "%d chars with no finding, no file:line and no explicit all-clear -- "
                      "this is a transcript, not a review" % out["chars"])

    # A NARRATION SHELL THAT CLEARED `looks_like_review` ON CODE SPANS ALONE. This must be
    # decided BEFORE the challenge and the nonce, because both of those describe what the
    # MODEL did and this is a fault in what the CLI RETURNED. Getting the order wrong is not
    # cosmetic: it is how a seat that read 1.17M tokens of the repo came to be recorded, in
    # the one artifact a human reads, as having shown "no evidence" it opened the files.
    # (grok-fast, 2026-08-25, 578.9s / 741 chars.)
    if is_narration_shell(text):
        return finish(NARRATION_ONLY,
                      "opens as narration and states no finding, no file:line and no "
                      "all-clear (%d chars) -- the CLI returned a reasoning trace, not the "
                      "answer; code spans alone do not make it a review" % out["chars"])

    # THE BRIEF HANDED BACK. A stdin seat can satisfy the nonce by echoing the brief, which
    # contains it. Checked before the nonce so the reason names the real problem.
    if source_text and echo_ratio(text, source_text) > ECHO_MAX_RATIO:
        return finish(NARRATION_ONLY,
                      "%.0f%% of the answer is the brief handed back verbatim"
                      % (100 * echo_ratio(text, source_text)))

    # THE NONCE. With tools denied a model FABRICATES plausible file content rather than
    # refusing, so "it produced something that looks like a review" proves nothing. Only an
    # unguessable token echoed back proves it actually read what we gave it.
    # The challenge was issued and the seat did not reproduce the lines. Distinct from
    # NONCE_MISSING: the seat may well have read the brief -- it did not read the CODE.
    # MORE THAN HALF, NOT HALF. With two quotes "half" was one, so a seat that opened one
    # file of two passed (round 3). Three are planted even from a one-file brief (round 4), so
    # one misquote still passes; two of two are needed only when the files hold two usable
    # lines in all. (2026-12-10.)
    # AND FROM EVERY FILE THE LINES CAME FROM (owner, 1.2): "at least two files" let a seat skip
    # one of three files entirely (round 8 Sol #3). A file whose only planted line is misquoted
    # stays unproven, and a retry asks again with new lines (d-f5c97c, decided strict).
    if ch is not None and ch["asked"] and (ch["matched"] * 2 <= ch["asked"] or (
            ch.get("files_matched", 0) < ch.get("files", 1))):
        # A seat that itself says it did not do the review is recorded in its own words:
        # that is the truer reason, and it is what a reader needs to act on.
        _said = declared_coverage(text) if (nonce and nonce.lower() in (text or "").lower()) else None
        if _said:
            return declared_finish(_said, "an answer that reproduced %d of %d planted quotes"
                                   % (ch["matched"], ch["asked"]))
        return finish(CHALLENGE_MISSED,
                      "reproduced %d of %d planted quotes from the files under review -- "
                      "no evidence this seat opened them" % (ch["matched"], ch["asked"]))

    # Case-insensitive: a model that lowercased the token had its entire review discarded.
    # (Grok 4.6, 2026-08-22, wrong-REFUSAL #7.)
    if nonce and nonce.lower() not in (text or "").lower():
        return finish(NONCE_MISSING,
                      "the seat's planted brief token is absent -- the seat did not read "
                      "the brief")

    declared = declared_coverage(text)
    if declared:
        return declared_finish(declared, "an answer that passed every other check")
    empty = says_nothing(text, nonce, challenge, source_text or prompt)
    if empty:
        return finish(EMPTY, "no review: " + empty)

    out["proof"] = proof_label(ch, nonce, seat)
    out["repairable"] = False
    return out


def proof_label(ch, nonce, seat=None):
    """What an OK actually rests on, in words a reader of ROUND.json can weigh.

    OK never meant "this review is correct". It means the answer passed the gates, and how
    much those gates prove depends on what was planted: quotes from the files under review
    show the seat opened them; the brief token alone shows only that it opened the brief.
    """
    if ch and ch.get("asked"):
        return "quoted %d of %d planted lines from %d of %d file(s) quoted from" % (
            ch["matched"], ch["asked"], ch.get("files_matched", 0), ch.get("files", 1))
    if nonce and (seat or {}).get("prompt_mode") == "stdin":
        # THE BRIEF ARRIVED ON STDIN, TOKEN INCLUDED, so repeating it proves the brief was
        # delivered, not that anything was opened (owner, 1.2; d-8a1c1a).
        return ("brief token only, delivered, not read -- this seat gets the brief on stdin, so "
                "the token proves delivery; no file quote was planted, so nothing was proven read")
    if nonce:
        return "brief token only -- no file quote was planted, so the code was not proven read"
    return "none -- no token or quote was planted"


def suspected_suspend(wall_elapsed, mono_elapsed, tolerance=60.0):
    """True when far more WALL time passed than MONOTONIC time -- i.e. the machine slept.

    A sleeping laptop is indistinguishable from a hung model if you only look at the wall
    clock, and the two want opposite responses: a hang should be recorded and the seat
    substituted, a sleep should be retried because the seat never ran. The monotonic clock is
    the tell -- on a suspend the wall clock jumps and the monotonic clock does not follow.

    Deliberately a pure function of two numbers so it can be tested without suspending
    anything. The real behaviour of each clock across sleep is platform-specific and has NOT
    been measured on this machine; the tolerance is set well above normal scheduler jitter so
    a false SUSPENDED is unlikely, and a missed one degrades to the old TIMEOUT behaviour.
    """
    try:
        drift = float(wall_elapsed) - float(mono_elapsed)
    except (TypeError, ValueError):
        return False
    return drift > tolerance


# Windows STATUS_DLL_INIT_FAILED. Signed and unsigned spellings of the same exit status.
DLL_INIT_FAILED_EXITS = (3221225794, -1073741502)


# SIGTERM / SIGKILL: 143 / 137 as a shell reports them, -15 / -9 as Python does on POSIX.
# Not 124: that is `timeout`'s own status, and consult's cap already arrives as timed_out.
KILL_EXITS = (143, 137, -15, -9)


def _killed_by_signal(returncode):
    try:
        return int(returncode) in KILL_EXITS
    except (TypeError, ValueError):
        return False


def launch_failed(returncode, chars, stderr=""):
    """True when the child CLI never initialised -- our launcher's fault, not the vendor's.

    Deliberately narrow: the exact exit status AND no output. A seat that produced text and
    then exited badly is a different problem, and widening this would let a real vendor
    failure be filed as our own.
    """
    try:
        rc = int(returncode)
    except (TypeError, ValueError):
        return False
    return rc in DLL_INIT_FAILED_EXITS and not (chars or 0)


def correlated_failure(results, window_s=5.0):
    """Name the case where two or more seats failed the SAME way at the SAME time.

    THE TELL, and it is worth stating as a rule: *identical wall-clock failure times across
    different providers are never about the providers.* Independent vendors do not fail within
    seconds of each other by coincidence -- when they appear to, the fault is on our side.
    Measured 2026-08-25: two seats, different providers, both at 59.8s.

    Returns a message, or "" when nothing correlates.
    """
    bad = [r for r in (results or [])
           if r and r.get("verdict") not in (OK, None)
           and isinstance(r.get("seconds"), (int, float))]
    by_verdict = {}
    for r in bad:
        by_verdict.setdefault(r["verdict"], []).append(r)
    for verdict, rows in by_verdict.items():
        if len(rows) < 2:
            continue
        provs = {r.get("provider") for r in rows}
        if len(provs) < 2:
            continue                      # same vendor twice is not evidence of a local fault
        secs = sorted(r["seconds"] for r in rows)
        if secs[-1] - secs[0] <= window_s:
            return ("%d seats across %d different providers failed %s within %.1fs of each "
                    "other (%s). Independent vendors do not fail in lockstep -- suspect this "
                    "machine, not the models: a detached/background launch, a proxy, or a "
                    "system-wide wall-clock cap."
                    % (len(rows), len(provs), verdict, secs[-1] - secs[0],
                       ", ".join("%s %.1fs" % (r.get("seat"), r["seconds"]) for r in rows)))
    return ""
