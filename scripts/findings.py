"""Per-finding evidence check for an ordinary consult round. Every consult is evidence-based;
an unevidenced claim is flagged OPINION (owner, 2026-12-19). The rule is always on.

The round's proof of reading (token + planted quotes) shows a seat OPENED the files. It says
nothing about whether each finding it reports is backed. This module labels every finding, by
code, never by asking a model. The labels say what was CHECKED, never that a claim is true:

  QUOTE-VERIFIED   at least one `> quoted` line matches the cited file (normalised exact match,
                   the same matcher the debate mode uses). The text exists; whether it bears on
                   the claim is still the reader's call.
  SEARCH-VERIFIED  a finding about something missing: every `Searched: "<text>" in <path>` line
                   was run by the script over files inside the repo and found nothing.
  CHECK-PROPOSED   a check step (`Check:` / `Reproduce:` / `Test:` line, or a `Check:` with a
                   fenced block) anyone can rerun. consult NEVER runs it.
  OPINION          none of these. `declared` when the finding states "No evidence available:
                   <why>"; `undeclared` (flag `format_gap`) when it states nothing.
Opinions are kept and shown, never dropped.

Flags per finding: struck quotes, a search that found its text, a quote far from its cited line,
no reasoning, no falsifier, format gap. The labels are written next to the answer
(`NN-seat.findings.json`, with the policy) and counted in ROUND.json; they never change a seat's
verdict.
"""
import io
import os
import re
import subprocess

import debate as D
import outfiles as O

# `1.`, `1)`, `### 1.`, and the same inside bold or after the word: `**1. ...**`, `**1.** ...`,
# `Finding 1: ...` (a free model wrote its two findings in bold and they counted as 0, 2026-12-22).
ITEM_NUM = re.compile(r"^\s{0,3}(?:#{1,6}\s+)?[*_]{0,3}(?:(\d{1,3})[.)]|"
                      r"(?:finding|issue)\s+#?(\d{1,3})[*_]{0,3}\s*"
                      r"(?:\([^()\n]{1,40}\)|\[[^\[\]\n]{1,40}\])?[*_]{0,3}\s*(?:[.):]|[-\u2013\u2014]))"
                      r"[*_]{0,3}\s+(.*)$", re.I)
# `### Finding 1`, `**Finding 2 (HIGH)**`, `### F1 - ...`, `**F1 (MED)** ...`: a numbered name in a
# heading or in bold needs no punctuation after it. `F1 score` in prose is not one.
ITEM_NAMED = re.compile(r"^\s{0,3}(?:#{1,6}\s+[*_]{0,3}|[*_]{2,3})(?:(?:finding|issue)\s+#?|F-?)\d{1,3}"
                        r"[*_]{0,3}\s*(?:[(\[][^()\[\]\n]{1,40}[)\]]|(?=$|[.):]|[-\u2013\u2014]\s))", re.I)
_NIL = r"(?:none|zero|0|nothing|nil)"
_THING = r"(?:findings?|issues?|defects?|problems?)"
_FOUND = r"(?:[ \t]+(?:were[ \t]+|was[ \t]+)?(?:found|identified|reported|to report|at all))?"
# No pattern below meets a longer run of marks and blanks, or a longer unbroken word: some take
# quadratic time or worse on one.
_RUNS = re.compile(r"((?:[^\w\n]|_){200})(?:[^\w\n]|_)+|(\S{2000})\S+")
# What may follow a zero: the end, a full stop, a dash, an opening bracket. Not a comma or a
# semicolon: "No issues found, but ..." goes on.
_TAIL = (_FOUND + r"(?=[*_`]*[ \t]*(?:$|\.(?!\d)|[!)\u2013\u2014]|-+[ \t]|"
         r"\([^()\n]*\)[*_`. \t]*$))")
ITEM_ONE = re.compile(r"^\s{0,3}(?:#{1,6}\s+)?[*_]{0,3}(finding|issue)[*_]{0,3}\s*:[*_]{0,3}"
                      r"\s+(?![*_`]*(?:" + _NIL + r"\b[*_`]*" + _FOUND +
                      r"[*_`]*\s*(?:$|\.(?!\d)|[;,!\u2013\u2014]|-+[ \t]|\([^()\n]*\)[*_`. \t]*$)|(?:no|0|zero)[ \t]+" +
                      _THING + r"\b))\S", re.I)
# A PLAIN ZERO ABOUT THE WHOLE ANSWER, and nothing less: "findings: 0", "No findings.", "0 issues
# found". "No findings of HIGH severity", "Findings: 0 HIGH, 2 MED", "Claim 2 holds: no issues" and
# "No issues." under a heading for one claim or file are not one (reviews 2026-12-22: each hid
# findings). When in doubt the answer is NOT COUNTED, never zero.
# One character class, never a repeated group: a line of 60 dashes must not backtrack for hours.
_MARK = r"[-*_#` \t]*"
ZERO_LABEL = re.compile(r"(?:^" + _MARK + r"|[.;:][ \t]+[*_`]*)(?:(?:total|all|overall)[ \t]+)?" + _THING +
                        r"[*_`]*[ \t]*:[*_`]*[ \t]*[*_`]*(?:" + _NIL + r"|(?:no|0|zero)[ \t]+" + _THING +
                        r")\b[*_`]*" + _TAIL, re.I)
ZERO_SENTENCE = re.compile(r"^" + _MARK + r"(?:I[ \t]+(?:found|have|see)[ \t]+|there[ \t]+(?:are|were)[ \t]+)?"
                           r"(?:no|0|zero)[*_`]*[ \t]+" + _THING + r"\b" + _TAIL, re.I)
# "findings: 0" alone on its line, the form the evidence clause gives: trusted for the whole answer.
# Any other zero is trusted only in an answer that cites no place in a file.
ZERO_PLAIN = re.compile(r"^" + _MARK + r"findings[*_`]*[ \t]*:[*_`]*[ \t]*[*_`]*0[*_`]*[. \t]*"
                        r"(?:\([^()\n]*\)[*_`. \t]*|[-\u2013\u2014]+[ \t][^\n]*)?[*_`]*$", re.I)
A_PLACE = re.compile(r"\.[A-Za-z0-9]{1,8}[`*_]*:\d|\blines?[ \t]+\d", re.I)
ZERO_ALONE = re.compile(r"^" + _MARK + _NIL + r"\b[*_`]*" + _TAIL, re.I)
# A heading over the whole answer. Under any other one a zero is about that topic only.
WHOLE_HEAD = re.compile(r"^\s{0,3}#{1,6}[ \t]+[*_]*(?:\d{1,2}[.)][ \t]+)?"
                        r"(?:(?:the|all|my|overall|code|final)[ \t]+){0,2}"
                        r"(?:findings?|issues?|review|answer|summary|results?|verdict|conclusions?|overall)"
                        r"[*_]*(?:[ \t]+\((?:numbered|none|total|\d{1,3})\))?[*_: \t]*$", re.I)
# A line about one claim, question or file, and a line that is only a label over what follows.
ONE_PART = re.compile(r"^" + _MARK + r"(?:claims?|questions?|parts?|items?|checks?|files?|sections?|steps?)"
                      r"[ \t]*#?\d", re.I)
LABEL_ONLY = re.compile(r"^\s{0,3}(?:[*_]{2,3}[^*_\n]{1,80}[*_]{2,3}:?|[^\n]{1,80}:[*_]*)[ \t]*$")
# "No issues found. However, ..." says there is something.
CONTRAST = re.compile(r"\b(?:(?:not|n't)[ \t]+hold|but|however|except|although|though|apart from|other than|aside from)\b", re.I)
# Signs of a finding in some layout, whatever else the answer says. `HIGH: none` is not one.
SEVERITY_LINE = re.compile(r"^[-*_#>\[( \t]*(?:(?:CRITICAL|HIGH|MEDIUM|MED|LOW)\b|"
                           r"(?:Critical|High|Medium|Med|Low)(?=[*_`]*[ \t]*(?::|[-\u2013\u2014][ \t])))"
                           r"(?![ \t]*[*_`]*[ \t]*[:=\u2013\u2014-]?[*_` \t]*(?i:" + _NIL + r"\b[*_`]*" +
                           _TAIL + r"))", re.M)
FINDING_SIGN = re.compile(r"\bseverity\b[*_`:= \t]{1,8}(?:critical|high|medium|med|low)\b|"
                          r"\b[1-9]\d*[ \t]+(?-i:CRITICAL|HIGH|MEDIUM|MED|LOW)\b|"
                          r"[(\[](?-i:CRITICAL|HIGH|MEDIUM|MED|LOW)[)\]]|"
                          r"^[-* \t]*wrong if\**[ \t]*:", re.I | re.M)
VERIFICATION = re.compile(r"^\s{0,3}(?:#{1,6}\s+[*_]*(?:\d{1,2}[.)]\s+)?verification\b|[*_]{2,3}verification[*_: ]*$)", re.I)
BOLD_HEAD = re.compile(r"^\s{0,3}[*_]{2,3}(?:review\s+)?(?:findings?|issues?|review)\b[^\n]{0,60}[*_]{2,3}:?\s*$",
                       re.I)
FINDINGS_HEAD = re.compile(r"^[\s#*_]*(?:\d{1,2}[.)]\s+)?(?:review\s+)?(?:findings?|issues?)\b", re.I)
PROOF_TOKEN = re.compile(r"\bCONSULT-[0-9A-F]{8,}\b")
ITEM_BUL = re.compile(r"^[-*]\s+(.*)$")
HEADING = re.compile(r"^\s{0,3}#{1,6}\s")
# The start of an absolute path is part of it: without it `C:/private/a.py:12` was looked up as
# `private/a.py` inside the repo, another file (plan review 2026-12-23). Letters of any language: a
# home folder "/home/jürgen" cut the path short and struck true quotes (student test, same day).
FILE_LINE = re.compile(r"((?:(?<![A-Za-z0-9_.])[A-Za-z]:)?[\\/]{0,2}[\w.][\w./\\-]*\.[A-Za-z0-9]{1,8}):(\d{1,6})"
                       r"(?:[-\u2013](\d{1,6}))?")
# A bare `:192-197` after `path:28` means the same file (a common way to cite two places).
BARE_LINE = re.compile(r"(?<![A-Za-z0-9_./\\:-]):(\d{1,6})(?:[-\u2013](\d{1,6}))?(?![\d:])")
QUOTE_LINE = re.compile(r"^\s*>\s?(.*)$")
INLINE = re.compile(r"`([^`\n]{12,})`|\"([^\"\n]{12,})\"")
REPRO = re.compile(r"^\s*[-*]?\s*\**(check|reproduce|repro|test|run|verify)\**\s*:\**\s*(.*)$", re.I)
NO_STEP = re.compile(r"^[\s`*_]*(none|n/?a|-+|no|nothing|not applicable)?[\s`*_.]*$", re.I)
WHY = re.compile(r"^\s*[-*]?\s*\**(why|reason|reasoning|because)\**\s*:\s*(.+)", re.I)
FALS = re.compile(r"^\s*[-*]?\s*\**(wrong if|falsifier|falsified if|would be wrong if)\**\s*:"
                  r"\s*\S", re.I)
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
LABEL_BULLET = re.compile(r"^[-*]\s+\**(why|reason|reasoning|because|wrong if|falsifier|"
                          r"falsified if|would be wrong if|check|reproduce|repro|test|run|"
                          r"verify|searched|no evidence available|no evidence)\**\s*:", re.I)
SEARCHED = re.compile(r"^\s*[-*]?\s*\**searched\**\s*:\**\s*(.*)$", re.I)
SEARCH_BODY = re.compile(r"^([\"`\u201c])(.+?)([\"`\u201d])\s*(?:in\s+(.*))?$", re.I)
NO_EVIDENCE = re.compile(r"^\s*[-*]?\s*\**no evidence(?: available)?\**\s*:\**\s*(.*)$", re.I)
MIN_SEARCH = 3
MIN_DECLARATION = 10
MAX_SEARCH_FILES = 20000
MAX_SEARCH_BYTES = 20000000      # one file
MAX_SEARCH_TOTAL = 200000000     # all the searches of one answer
MIN_QUOTE = 12
MIN_REASONING = 40
WINDOW = 3
MAX_HITS = 500

QUOTE_VERIFIED, SEARCH_VERIFIED, CHECK_PROPOSED, OPINION = (
    "QUOTE-VERIFIED", "SEARCH-VERIFIED", "CHECK-PROPOSED", "OPINION")
OPINION_DECLARED, OPINION_UNDECLARED = "OPINION (declared)", "OPINION (undeclared)"

# The rule in force, recorded in ROUND.json, every findings.json and the report's first line, so
# a reader of any old round knows which rule labelled it.
EVIDENCE_POLICY = {
    "name": "evidence-v2",
    "version": 2,
    "always_on": True,
    "rules": [
        "every finding gives evidence or says plainly that it has none",
        "QUOTE-VERIFIED: a '> ' quote matched the cited file (checked by script)",
        "SEARCH-VERIFIED: a 'Searched:' line found nothing in files inside the repo (run by "
        "script)",
        "CHECK-PROPOSED: a check step anyone can rerun (never run by consult)",
        "OPINION (declared): 'No evidence available: <why>'; OPINION (undeclared): a format gap",
        "opinions are kept and shown, never dropped; labels never change a seat's verdict",
    ],
}


def policy_line():
    return ("Evidence policy %s (always on): every finding is QUOTE-VERIFIED, SEARCH-VERIFIED or "
            "CHECK-PROPOSED, or it is flagged OPINION (declared or undeclared)."
            % EVIDENCE_POLICY["name"])


# Marks the clause consult appended. A brief may well contain the heading text itself (the owner
# writing about the rule); only this marker, which nobody types, says the clause is already there.
EVIDENCE_MARKER = "<!-- consult:evidence-clause v2 -->"

EVIDENCE_CLAUSE = (
    "\n\n" + EVIDENCE_MARKER + "\n## Evidence, not opinion (added by consult)\n\n"
    "Every claim needs evidence, opinions included. Write each finding as a numbered item with "
    "`path:line` and at least one of:\n"
    "- the line(s) it rests on, quoted verbatim on lines starting with `> ` (labelled "
    "QUOTE-VERIFIED when the script finds the quote in the file);\n"
    "- for something MISSING, `Searched: \"<exact text>\" in <path or folder>` (labelled "
    "SEARCH-VERIFIED when the script searches every project file there and finds nothing);\n"
    "- `Check:` a command or test anyone can rerun (labelled CHECK-PROPOSED; consult never runs "
    "it).\n"
    "Add `Why:` your reasoning and `Wrong if:` what would show the finding is wrong. When you "
    "have no evidence, say so: `No evidence available: <why>`; the finding is then flagged "
    "OPINION (declared). A finding with neither is flagged OPINION (undeclared). Findings are "
    "never dropped, only labelled. Number nothing else: checks that passed, notes and pushback "
    "are bullets. End the answer with one line, `findings: <how many it "
    "reports, numbered or not>`, so a finding the script fails to count shows; `findings: 0` is a fine answer.\n")


def ensure_evidence_clause(brief_path):
    """Append EVIDENCE_CLAUSE to the round's scratch copy of the brief, once."""
    try:
        with io.open(brief_path, encoding="utf-8", errors="replace") as fh:
            body = fh.read()
    except OSError:
        return False
    if EVIDENCE_MARKER in body:
        return False
    with io.open(brief_path, "a", encoding="utf-8", newline="") as fh:
        fh.write(EVIDENCE_CLAUSE)
    return True


def _closes(fence, mark):
    """A fence of four backticks may hold one of three; only its own kind, as long or longer, ends it."""
    return fence[0] == mark[0] and len(fence) >= len(mark)


def _fenced(lines):
    """[(line, inside_a_fence)] -- a fence opens with ``` or ~~~ and closes with the same."""
    out, mark = [], None
    for ln in lines:
        m = FENCE.match(ln)
        if m:
            if mark is None:
                mark = m.group(1)
            elif _closes(m.group(1), mark):
                mark = None
            out.append((ln, True))
            continue
        out.append((ln, mark is not None))
    return out


_LEAD_WORDS = ("line", "lines", "l", "of", "in", "from", "file", "the", "at", "quote", "item", "reads",
               "says", "is", "text", "verbatim", "quoted")
_SEVERITY = re.compile(r"^(?:critical|high|medium|med|low)$", re.I)


def _lines(text):
    """The answer's lines, with every endless run of marks, blanks or non-blanks cut short."""
    return _RUNS.sub(lambda m: m.group(1) or m.group(2), text or "").splitlines()


def _names_a_line(lead, others=1):
    """Only the place of a line: markup, numbers, "line 9 of", a path, and `others` more words."""
    if len(lead) > 200:
        return False
    words = [w for w in re.findall(r"[\w./\\-]+", re.sub(r"#?\bL\d+", "", lead, flags=re.I))
             if re.search(r"[^\W\d]", w) and w.lower().strip(".") not in _LEAD_WORDS]
    other = [w for w in words if not re.search(r"[./\\]", w.strip("."))]
    return len(other) <= others and not any(_SEVERITY.match(w) for w in other)


def _copied(lines, planted, start=None, stop=None):
    """Indexes of the lines that ARE a planted line, the first place of each: only its place may
    stand before it. Between `start` and `stop`, the Verification section, its place may also stand
    after it, and it may be a `> ` line; anywhere else that is evidence for a finding."""
    out, have = set(), [D.norm(ln) for ln in lines] if planted else []
    for text in planted or ():
        want = D.norm(D.unwrap_code(text))
        for i, ln in enumerate(have):
            at = ln.find(want) if want else -1
            if at == -1 or i in out or not _names_a_line(ln[:at]):
                continue
            tail, inside = ln[at + len(want):], start is not None and start < i < stop
            if not tail.strip("`*_\"' .") and not QUOTE_LINE.match(lines[i]) or (
                    inside and _names_a_line(tail, 0)):
                out.add(i)
                break
    return out


def _never_closed(lines):
    """The index of a fence that is opened and never closed, else None."""
    mark = at = None
    for i, ln in enumerate(lines):
        m = FENCE.match(ln)
        if m and mark is None:
            mark, at = m.group(1), i
        elif m and _closes(m.group(1), mark):
            mark = at = None
    return at


def _proof_section(lines):
    """(first, end) of the Verification section, to the next heading; (None, None) without one."""
    fl = _fenced(lines)
    start = next((i for i, (ln, inf) in enumerate(fl) if not inf and VERIFICATION.match(ln)), None)
    if start is None:
        return None, None
    return start, next((j for j in range(start + 1, len(fl)) if not fl[j][1] and (
        HEADING.match(lines[j]) or BOLD_HEAD.match(lines[j]))), len(lines))


def without_verification(lines, planted=()):
    """The answer with the proof of reading blanked: every planted line the seat copied (`planted`:
    their texts), and in the `## Verification` section its heading, the token and a label over a
    copied line. A copied line may look like a bullet, a numbered item, a heading or a fence; it is
    none of them. Nothing else goes, because a brief asks for no heading over the findings and one
    line too many is better than a finding lost. Only when `## Findings` is the next heading, and no
    numbered item stands before it, does the whole section go."""
    out = _copied(lines, planted)
    lines = ["" if i in out else ln for i, ln in enumerate(lines)]
    start, stop = _proof_section(lines)
    if start is None:
        return lines
    more = _copied(lines, planted, start, stop) - out if len(out) < len(planted or ()) else set()
    out |= more
    lines = ["" if i in out or i == start or (start < i < stop and PROOF_TOKEN.search(ln)) else ln
             for i, ln in enumerate(lines)]
    for i in out:
        j = i - 1
        while j > start and (not lines[j].strip() or FENCE.match(lines[j])):
            j -= 1
        if start < j < stop and _names_a_line(lines[j], 0):
            lines[j] = ""
    at = _never_closed(lines)
    if at is not None and any(at < i for i in out):     # around a copied line: it hides the rest
        lines[at] = ""
        stop = next((j for j in range(start + 1, len(lines)) if HEADING.match(lines[j])
                     or BOLD_HEAD.match(lines[j])), len(lines))
    fl = _fenced(lines)
    if stop < len(lines) and FINDINGS_HEAD.match(lines[stop]) and not any(
            not fl[j][1] and _is_numbered(lines[j]) and not _names_a_line(lines[j], 0)
            for j in range(start + 1, stop)):
        lines[start:stop] = [""] * (stop - start)
    return lines


_A_SEVERITY = re.compile(r"\b(?:CRITICAL|HIGH|MEDIUM|MED|LOW)\b")


def _places(text):
    return [(m.group(1).replace("\\", "/").lower(), int(m.group(2)), int(m.group(3) or m.group(2)))
            for m in FILE_LINE.finditer(text)]


def _same_place(a, b):
    """`scripts/a.py:3-5` and `a.py:3` are one place: one path ends the other, the lines overlap."""
    return ((a[0] == b[0] or a[0].endswith("/" + b[0]) or b[0].endswith("/" + a[0]))
            and a[1] <= b[2] and b[1] <= a[2])


def _is_numbered(ln):
    """`## 2. Findings` is a numbered section, not an item."""
    return bool(ITEM_NUM.match(ln) or ITEM_NAMED.match(ln)) and not WHOLE_HEAD.match(ln)


def _numbered_steps(fl):
    """Indexes of the numbered lines that are the steps of a `Check:` line, blank lines and fences
    between them allowed. Indented deeper than their finding, all are; else `1.` first, then each
    next number. A line further left than the steps is a finding again. After a blank line, or with
    a `path:line`, a number beyond the last finding's is a finding, so none is lost as a step."""
    out, item, left, step, at, armed, blank, check = set(), 0, 0, 0, 0, None, False, False
    for i, (ln, inf) in enumerate(fl):
        if inf:
            continue
        if not ln.strip():
            blank = True
            continue
        m = ITEM_NUM.match(ln)
        number = int(m.group(1)) if m and m.group(1) else None
        indent = len(ln) - len(ln.lstrip())
        first = number == 1 if armed and not (blank and armed == ".") else False
        follows = step and number == step + 1 and indent >= at
        if number is not None and ((check and item and indent > left) or (
                (first or follows) and not ((blank or FILE_LINE.search(ln)) and item and number > item))):
            out.add(i)
            step, at = number, indent
        elif m or HEADING.match(ln):
            step, check, left = 0, False, indent
            item = number if number is not None else item
        label = REPRO.match(ln)
        check = check or bool(label)
        armed = label and (":" if not label.group(2).strip() else label.group(2).rstrip()[-1])
        armed = armed if armed in (":", ".") else None
        blank = False
    return out


def _other_finding(fl, i, cur):
    """Does the `Finding:` line at `i`, below the item `cur`, start a finding of its own? Yes when
    that item began the same way or already has one. An indented line, an `Issue:` label and a line
    under a heading are fields of the item. Else yes only after a blank line, when it (or the lines
    right under it) cites a place the item does not."""
    word = ITEM_ONE.match(fl[i][0]).group(1).lower()
    before = [m.group(1).lower() for m in map(ITEM_ONE.match, cur) if m]
    if word in before:
        return True
    if fl[i][0][:1].isspace() or word == "issue" or HEADING.match(cur[0]) or fl[i - 1][0].strip():
        return False
    here = _places(fl[i][0])
    for ln, inf in fl[i + 1:]:
        if here or inf or not ln.strip() or HEADING.match(ln) or _is_numbered(ln) or ITEM_ONE.match(ln):
            break
        here = _places(ln)
    above = _places("\n".join(cur))
    if not above:               # `1. A title` keeps its field; `2. Claim 2 holds.` is complete
        return bool(here and ONE_PART.match(re.sub(r"^\W*\d{1,3}[.)]", "", cur[0])))
    return bool(here) and not any(_same_place(x, y) for x in here for y in above)


def split_findings(text, planted=()):
    """Numbered items (`1.`, `1)`, `### 1.`, bold or not, `Finding 1:`, `### F1`) outside fences are
    findings; with none, `Finding:` lines are; with none of those, top-level bullets are. A
    `Finding:` line among numbered items: see `_other_finding`. The numbered steps of a `Check:` and
    a bullet that only carries a label (`- Why:`, `- Check:` ...) continue the finding above them.
    Nothing inside a fence, in the Verification section or copied for it starts a finding."""
    # The count at the end is about the whole answer, not a part of its last finding.
    fl = _fenced(["" if DECLARED.match(ln) and not HEADING.match(ln) else ln for ln in without_verification(_lines(text), planted)])
    steps = _numbered_steps(fl)
    named = any(not inf and i not in steps and (_is_numbered(ln) or ITEM_ONE.match(ln))
                for i, (ln, inf) in enumerate(fl))

    def starts_item(i, ln):
        if named:
            if ITEM_ONE.match(ln):
                return cur is None or _other_finding(fl, i, cur)
            return i not in steps and _is_numbered(ln)
        return bool(ITEM_BUL.match(ln)) and not LABEL_BULLET.match(ln)
    out, cur = [], None
    for i, (ln, inf) in enumerate(fl):
        if not inf and starts_item(i, ln):
            if cur is not None:
                out.append(cur)
            cur = [ln]
            continue
        if not inf and HEADING.match(ln):
            if cur is not None:
                out.append(cur)
            cur = None
            continue
        if cur is not None:
            cur.append(ln)
    if cur is not None:
        out.append(cur)
    return ["\n".join(b) for b in out]


# `Finding:` with a sentence after it, whatever its first word, and a numbered one behind a bullet.
FINDING_SAID = re.compile(r"^\W*(?:finding|issue)[*_]*[ \t]*(?:#?\d|:(?:[*_ \t]*\S+){4})", re.I)
# `Makefile:12` has no extension, so nothing else here takes it for a place.
ANY_PLACE = re.compile(r"(?<![\w:/])[A-Za-z_][\w./\\-]{0,200}(?::|:L|#L)\d{1,6}\b")
# A severity in any spelling where one is a label: `[Low]`, `(medium)`, `| high |`, `Low severity`.
ANY_SEVERITY = re.compile(r"[(\[|][*_` \t]*(?:critical|high|medium|med|low|major|minor|blocker)[*_` \t]*[)\]|:]|"
                          r"\b(?:critical|high|medium|low)[- ]severity\b|^[-*_#> \t]*(?:major|minor|blocker)[*_]*:", re.I)
GRADED = re.compile(r"^[-*_#>|\[( \t]*(?:(?:CRITICAL|HIGH|MEDIUM|MED|LOW)\b|(?:Critical|High|Medium|Med|Low)[*_ \t]*[\])|:])")
# A heading or bold label over the findings: `## Findings: 2`, `**Main issues**`; not `## Non-issues`.
OVER_FINDINGS = re.compile(r"^\s{0,3}(?:#{1,6}[ \t]+[*_]*|[*_]{2,3})(?:\d{1,2}[.)][ \t]+(?=\w+[^A-Za-z\n]*$))?"
                           r"(?:(?:review|main|release|open|key)[ \t]+)?(?:findings|issues|blockers)\b", re.I)
ONLY_SEVERITY = re.compile(r"^[\W_]*(?:critical|high|medium|med|low|major|minor|blocker)(?:[- ](?:severity|priority))?[\W_]*$", re.I)
NONE_HERE = re.compile(r"^\W*(?:none|nothing|n/a)(?:[ \t]+(?:found|to report))?\W*$", re.I)
BOLD_LABEL = re.compile(r"^\s{0,3}[*_]{2,3}[^*_\n]{1,80}[*_]{2,3}:?\s*$")
MAX_CLAIM_LINE = 5000
MAX_SEEN = 300


def _squeeze(ln):
    """One blank for each run of them after the first word: some patterns are slow on a long run."""
    return re.sub(r"(?<=\S)[^\S\n]{2,}", " ", ln)


def _claims(ln):
    """Does this line cite a place, carry a severity, start an item or hold a field of a finding?"""
    if len(ln) > MAX_CLAIM_LINE:
        return True
    ln = _squeeze(ln)
    return bool(FILE_LINE.search(ln) or A_PLACE.search(ln) or ANY_PLACE.search(ln) or SEVERITY_LINE.search(ln)
                or FINDING_SIGN.search(ln) or ANY_SEVERITY.search(ln) or _is_numbered(ln) or FINDING_SAID.match(ln)
                or _is_field(ln))


# `findings: 3` alone on a line, with an optional remark: the count the clause asks each seat for.
DECLARED = re.compile(r"^" + _MARK + r"(?:total[ \t]+)?findings[*_`]*[ \t]*:[*_` \t]*(\d{1,4})(?!,?\d)[*_`]*"
                      r"(?:[. \t]*|[ \t]*[(,;\u2013\u2014-][^\n]*)$", re.I)


def declared_count(text):
    """How many findings the answer itself says it has: its last such line outside a `> ` quote, or
    None. Fences are not trusted, since one left open would hide the last line."""
    found = [m for m in map(DECLARED.match, _lines(text)) if m]
    return int(found[-1].group(1)) if found else None


def _is_field(ln):
    return bool(WHY.match(ln) or FALS.match(ln) or REPRO.match(ln) or SEARCHED.match(ln) or NO_EVIDENCE.match(ln))


def _merged(block):
    """Lines inside one counted finding that look like the start of another. Code fences are not
    trusted: one that was never closed makes the next finding look like code."""
    lines, out = block.splitlines(), []
    head = ITEM_NUM.match(lines[0])
    after = int(head.group(1)) + 1 if head and head.group(1) else None
    left = len(lines[0]) - len(lines[0].lstrip())
    seen, graded, above = _places(lines[0]), bool(_A_SEVERITY.search(lines[0])), False
    for i, ln in enumerate(lines[1:], 1):
        if len(ln) > MAX_CLAIM_LINE:
            continue
        ln = _squeeze(ln)
        m, indent = ITEM_NUM.match(ln), len(ln) - len(ln.lstrip())
        here, start = _places(ln), indent <= left and (
            not lines[i - 1].strip() or re.match(r"[-*][ \t]", ln))
        # Past MAX_SEEN places in one finding, a new one says nothing any more.
        new = here and len(seen) < MAX_SEEN and not any(_same_place(x, y) for x in here for y in seen)
        grade = re.match(r"^\W*severity\b", ln, re.I)
        # Only a line that opens with the new place, or a bullet, a heading or bold text about one:
        # a bare place is where the evidence stands, and `Check: b.py:4 ...` is a field.
        opens = new and start and not _names_a_line(ln, 0) and not _is_field(ln) and (
            re.match(r"[-*#]|__", ln.lstrip()) or FILE_LINE.match(ln.lstrip(" `(")))
        if (SEVERITY_LINE.search(ln) and not grade
                or grade and (graded or above) and indent <= left
                or m and m.group(1) and int(m.group(1)) == after and indent <= left
                or _is_numbered(ln) and (here or FINDING_SIGN.search(ln) or _A_SEVERITY.search(ln))
                or opens or start and re.match(r"[-*#]|__", ln.lstrip()) and not grade and ANY_SEVERITY.search(ln)
                or ln.lstrip().startswith("|") and (new or ANY_SEVERITY.search(ln))
                or re.match(r"^\W*(?:finding|issue)[*_]*[ \t]*:", ln, re.I) and indent <= left and (
                    start or ITEM_ONE.match(lines[0]))):
            out.append(ln.strip())
        seen += here[:MAX_SEEN]
        graded, above = graded or bool(grade), bool(new and start)
    return out


def _proof_lines(lines, planted):
    """Indexes, in the Verification section only, of the first copy of each planted line and of a line
    right above it that only names its place."""
    start, stop = _proof_section(lines)
    out = set()
    if start is None:
        return out
    for want in [D.norm(D.unwrap_code(t)) for t in planted or ()]:
        for i in range(start + 1, stop if want else start + 1):
            ln = D.norm(lines[i])
            at = ln.find(want)
            if at == -1 or i in out or not _names_a_line(ln[:at]) or not _names_a_line(ln[at + len(want):], 0):
                continue
            out.add(i)
            j = i - 1
            while j > start and (not lines[j].strip() or FENCE.match(lines[j])):
                j -= 1
            if j > start and _names_a_line(lines[j], 0):
                out.add(j)
            break
    return out


def unplaced(text, blocks, planted=()):
    """The backstop: lines that look like part of a finding and are in none of the counted ones, or
    look like a finding of their own inside another. Built on the raw answer, not on how it was
    split, so a layout that loses a finding shows here instead of passing in silence. It changes no
    count and no label: a false alarm costs one look."""
    out, inside = [], {}
    for b in blocks:
        out += _merged(b)
        for ln in b.splitlines():
            inside[ln] = inside.get(ln, 0) + 1
    lines = _lines(text)
    proof = _proof_lines(lines, planted)
    for i, ln in enumerate(lines):
        if i in proof:
            continue
        if inside.get(ln):
            inside[ln] -= 1
        elif _claims(ln):
            out.append(ln.strip())
    return out


def outside_findings(text, blocks, planted=()):
    """How many counted items stand outside the section headed as the findings, when that section has a
    line that was not counted; else 0. Equal counts can hide a loss: two numbered "checks passed" stand
    in for two bulleted findings. It asks where the items stand, so no wording of a severity matters.
    Without such a heading, or for a line under a counted finding, it says nothing."""
    lines = _lines(text)
    fl, proof = _fenced(lines), _proof_lines(lines, planted)
    left, level = {}, None
    for i, (ln, inf) in enumerate(fl):
        head = HEADING.match(ln) if not inf else None
        if not inf and OVER_FINDINGS.match(ln) and (head or BOLD_LABEL.match(ln)):
            mine = len(head.group(0).split()[0]) if head else 7
            if level is None or mine <= (2 if level == 7 else level):
                level = mine        # `### Blockers` under `## Findings` is a part of that section
            continue
        if level is None:
            continue
        if head and not _is_numbered(ln) and not ONLY_SEVERITY.match(ln):
            if len(head.group(0).split()[0]) <= (2 if level == 7 else level):
                level = None
        elif level == 7 and not inf and BOLD_LABEL.match(ln) and not ONLY_SEVERITY.match(ln):
            # A bold line may be the title of a finding; over a numbered item it is the next section.
            after = next((x for x, _ in fl[i + 1:] if x.strip()), "")
            if _is_numbered(after):
                level = None
        if level is not None and i not in proof:
            left[ln] = left.get(ln, 0) + 1
    away = 0
    for b in blocks:
        own = b.split("\n")
        if not left.get(own[0]):
            away += 1
            continue
        for ln in own:
            left[ln] = left.get(ln, 0) - 1

    def lost(ln):
        # A heading or a bold label over counted items is no finding; over none of them it may be one.
        if NONE_HERE.match(ln):
            return False
        if not re.search(r"[^\W\d]", ln) or DECLARED.match(ln) or away < len(blocks) and (HEADING.match(ln) or LABEL_ONLY.match(ln)):
            return False
        return bool(re.match(r"\s*(?:[-*+|#]|__)", ln)) or _claims(ln)
    return away if away and any(n > 0 and lost(ln) for ln, n in left.items()) else 0


def says_zero(text, planted=()):
    """True only when the answer says, about the whole of itself, that it has no findings, and
    nothing in it looks like one. In doubt False: the answer is then NOT COUNTED."""
    lines = [ln for ln, inf in _fenced(without_verification(_lines(text), planted))
             if not inf and not QUOTE_LINE.match(ln)]
    said = "\n".join(lines)
    if SEVERITY_LINE.search(said) or FINDING_SIGN.search(said) or CONTRAST.search(said):
        return False
    part = under = one = False  # under a heading or label for one topic / right under "Findings"
    topic, found, asked = 0, False, False       # the level of the topic heading in force / a zero in a sentence
    for ln in lines:
        zero = ZERO_LABEL.search(ln) or ZERO_SENTENCE.match(ln)
        if HEADING.match(ln):
            level, whole = len(ln.split()[0]), bool(WHOLE_HEAD.match(ln))
            if not topic or level <= topic:
                topic = 0 if whole else level
            under, part = whole and not topic, bool(topic)
            if found and part:
                return False        # "No issues found." and then another topic
        elif not zero and LABEL_ONLY.match(ln):
            under = not topic and bool(WHOLE_HEAD.match("# " + ln.strip()))
            part = not under
            if found and part:
                return False
            continue
        if ONE_PART.match(ln):
            one = True              # `**Claim 1** - proof` and the lines right under it
        one = one and bool(ln.strip())
        if part or one:
            continue
        if ZERO_PLAIN.match(ln):
            if not re.search(r"[(\u2013\u2014]|0\W*-", ln):
                return True
            asked = True            # with a remark, which may narrow it: read on
        found = asked or found or bool(zero or (under and ZERO_ALONE.match(ln)))
        if ln.strip() and not HEADING.match(ln):
            under = False
    return found and (asked or not A_PLACE.search(said))


def real_inside(path, root):
    """Is `path` in `root` once every link on the way is followed? The one test for "inside the
    repo": `..`, an absolute path and a link that leaves it all answer no."""
    try:
        p = os.path.normcase(os.path.realpath(path))
        r = os.path.normcase(os.path.realpath(root))
        return os.path.commonpath([p, r]) == r
    except (ValueError, OSError):
        return False


def _git_files(folder, *how):
    """The names `git ls-files` gives for `folder`, or None when git cannot say."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    try:
        got = subprocess.run(["git", "-C", folder, "ls-files", "-z", "--exclude-standard"] + list(how),
                             capture_output=True, timeout=60, env=env, check=False,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    if got.returncode != 0:
        return None
    return sorted(set(n for n in got.stdout.decode("utf-8", "surrogateescape").split("\0") if n))


class _Files(object):
    """Resolve `path` from a finding against the repo and the brief's named files."""

    def __init__(self, repo=None, named=(), skip=()):
        self.repo = os.path.abspath(repo) if repo else None
        self.named = [os.path.abspath(p) for p in named or () if os.path.isfile(p)]
        # A folder the brief named counts, but not one so wide that naming it says nothing: the
        # disk, the home folder, or anything above the home folder or the repo.
        wide = [x for x in (os.path.expanduser("~"), self.repo) if x]
        self.folders = [os.path.abspath(p) for p in named or () if os.path.isdir(p)
                        and not any(real_inside(x, p) for x in wide)]
        # Never searched: the files consult itself wrote in these folders. Not the folder: an --out-dir
        # can be a folder of the project (diff review 2026-12-23).
        self.skip_files = {os.path.normcase(os.path.abspath(x)) for x in skip if x and os.path.isfile(x)}
        self.skip = [(os.path.normcase(os.path.abspath(x)) + os.sep,
                      {os.path.normcase(n) for n in list(O.listed(x)) + [O.JOURNAL]}) for x in skip if x and not os.path.isfile(x)]
        self.roots = [os.path.normcase(os.path.realpath(r)).rstrip(os.sep) + os.sep
                      for r in [self.repo] + self.folders if r]
        self.real_dirs = {}
        self.total = 0
        self.read, self.ignored = {}, False         # {path: bytes}: a file searched twice counts once
        self.packed, self.tool_dirs = set(), set()
        self.cache = {}

    def inside(self, rel):
        """(files to search for `rel`, [(name, why) of what could not be searched]), or None when
        `rel` is neither inside the repo nor named by the brief. A link is followed before the
        question is asked: a seat's text must not make consult read the rest of the disk."""
        rel = rel.replace("\\", "/").strip()
        while rel.startswith("./"):
            rel = rel[2:]
        p = self.resolve(rel)
        if p:
            return [p], []
        p = self._folder(rel)
        if not p:
            return None
        out, skipped = [], []
        for full, why in self._listed(p) or self._walked(p):
            if self._ours(full):
                continue                # this round's own answers quote the text they looked for
            if why is None and not self._allowed(full):
                why = "a link to a file elsewhere"
            if why is None and len(out) >= MAX_SEARCH_FILES:
                skipped.append((self.rel_of(full), "past the first %d files" % MAX_SEARCH_FILES))
                break
            if why:
                skipped.append((self.rel_of(full), why))
            else:
                out.append(full)
        return out, skipped

    def _ours(self, path):
        path = os.path.normcase(os.path.abspath(path))
        if path in self.skip_files:         # the brief: it names what a seat then says is missing
            return True
        for top, names in self.skip:
            if path.startswith(top):
                first = path[len(top):].split(os.sep)[0]
                if first in names or re.match(r"_archive-\d\d\d?$", first):
                    return True
        return False

    def _allowed(self, path):
        """Is this file, with EVERY link on the way to it followed, in the repo or a named folder? A
        tracked file can lie behind a folder that has become a link out of the repo."""
        d, name = os.path.split(path)
        if d not in self.real_dirs:
            self.real_dirs[d] = os.path.realpath(d)
        real = os.path.realpath(path) if os.path.islink(path) else os.path.join(self.real_dirs[d], name)
        return os.path.normcase(real).startswith(tuple(self.roots))

    def _listed(self, folder):
        """[(path, why it cannot be searched or None)] of the project's files under `folder`, or None
        when git cannot say. In a git project a search covers what is in the project: tracked
        files and new ones, hidden folders included. What git ignores (a `.venv`, build output)
        is outside it, and `ignored` says so next to the result."""
        if not (self.repo and real_inside(folder, self.repo)):
            return None
        names = _git_files(folder, "-co")
        if not names:
            return None
        out = []
        for n in sorted(names):
            full = os.path.join(folder, n)
            if os.path.isdir(full):
                inner = os.path.islink(full) and real_inside(full, folder)
                if not inner:
                    out.append((full, "another repository or a link to a folder"))
            elif os.path.lexists(full):
                out.append((full, None))
        self.ignored = self.ignored or bool(_git_files(folder, "-oi", "--directory"))
        return out

    def _walked(self, folder):
        """The same for a folder git knows nothing of: everything in it but git's own store and the
        folders tools keep installed packages and caches in, which the summary line names."""
        top, bad = os.path.realpath(folder), []
        for d, dirs, fs in os.walk(folder, onerror=bad.append):
            keep, here = [], os.path.realpath(d)
            for x in sorted(dirs):
                full = os.path.join(d, x)
                if x in _TOOL_DIRS:
                    self.tool_dirs.add(x)
                elif x != ".git":
                    real = os.path.realpath(full)
                    if os.path.normcase(real) == os.path.normcase(os.path.join(here, x)):
                        keep.append(x)
                    elif not real_inside(real, top):
                        yield full, "a link to a folder elsewhere"
            dirs[:] = keep
            for f in sorted(fs):
                yield os.path.join(d, f), None
        for e in bad:
            yield getattr(e, "filename", None) or folder, "folder not readable"

    def rel_of(self, path):
        if self.repo and path.startswith(self.repo + os.sep):
            return os.path.relpath(path, self.repo).replace("\\", "/")
        return path.replace("\\", "/")

    def _named(self, rel):
        """The file `rel` means among what the brief named: the file itself, or a file in a
        folder it named. An absolute path, or one with `..`, must BE that file."""
        if os.path.isabs(rel) or ".." in rel.split("/"):
            if not os.path.isabs(rel):
                if not self.repo:
                    return None
                rel = os.path.join(self.repo, rel)
            real = os.path.normcase(os.path.realpath(rel))
            for n in self.named:
                if real == os.path.normcase(os.path.realpath(n)):
                    return n
            if os.path.isfile(rel) and any(real_inside(rel, d) for d in self.folders):
                return os.path.abspath(rel)
            return None
        for n in self.named:
            if n.replace("\\", "/").endswith("/" + rel) or os.path.basename(n) == rel:
                return n
        return None

    def _elsewhere(self, rel):
        """A network path (`//server/share`) that is not written as the repo or a named path. Only
        its text is looked at: asking whether it exists would already contact that server."""
        if not rel.startswith("//"):
            return False
        p = os.path.normcase(os.path.normpath(rel))
        return not any(p == r or p.startswith(r.rstrip(os.sep) + os.sep) for r in (
            os.path.normcase(x) for x in [self.repo] + self.folders + self.named if x))

    def _folder(self, rel):
        """The folder to search for `rel`: inside the repo, or inside a folder the brief named."""
        if self._elsewhere(rel):
            return None
        p = os.path.abspath(os.path.join(self.repo or "", rel)) if self.repo or os.path.isabs(rel) else None
        if p and os.path.isdir(p) and any(real_inside(p, r) for r in [self.repo] + self.folders if r):
            return p
        return None

    def resolve(self, rel):
        """The file a finding cites: inside the repo (links followed first), or one the brief named.
        Never another file on this computer, however the path is written (audit 2026-12-22)."""
        rel = rel.replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        if self._elsewhere(rel):
            return None
        if self.repo:
            p = os.path.abspath(os.path.join(self.repo, rel))
            if os.path.isfile(p) and real_inside(p, self.repo):
                return p
        got = self._named(rel)
        if got is None and re.match(r"[^\x00-\x7f]", rel):
            # Text without spaces before the path, as in Chinese: "见src/a.py:3".
            cut = re.sub(r"^[^\x00-\x7f]+", "", rel)
            return self.resolve(cut) if cut else None
        if got is None and self.repo and re.match(r"^/[^/]", rel):
            # "/scripts/a.py" for a file of the repo is a common way to write it; nothing is there.
            p = os.path.join(self.repo, rel[1:])
            if not os.path.exists(rel) and os.path.isfile(p) and real_inside(p, self.repo):
                return os.path.abspath(p)
        return got

    def index(self, path):
        if path not in self.cache:
            try:
                with io.open(path, encoding="utf-8", errors="replace") as fh:
                    self.cache[path] = D._norm_index(fh.read().splitlines())
            except OSError:
                self.cache[path] = ("", [0])
        return self.cache[path]


def _find(files, path, needle, cited):
    hay, starts = files.index(path)
    i, hits = hay.find(needle), []
    while i != -1 and len(hits) < MAX_HITS:
        hits.append(D._line_at(starts, i))
        i = hay.find(needle, i + 1)
    if not hits:
        return None
    lo, hi = cited if isinstance(cited, tuple) else (cited, cited)
    for h in hits:
        if lo is not None and lo - WINDOW <= h <= hi + WINDOW:
            return h
    return hits[0]


def _near(h, cited):
    lo, hi = cited
    return lo - WINDOW <= h <= hi + WINDOW


def _locate(files, paths, needle):
    """(rel, line, far) for the best hit over EVERY citation of the finding: a hit near any
    cited line or range wins over a hit elsewhere. None when no cited file holds the text."""
    far_hit = None
    for rel, p, cited in paths:
        h = _find(files, p, needle, cited)
        if h is None:
            continue
        if _near(h, cited):
            return rel, h, False
        if far_hit is None:
            far_hit = (rel, h, True)
    return far_hit


def _repro_step(lines):
    """A `Check:`-style line with a real value, or a bare `Check:` followed by a fence."""
    for i, (ln, inf) in enumerate(lines):
        if inf:
            continue
        m = REPRO.match(ln)
        if not m:
            continue
        val = m.group(2)
        if val.strip() and not NO_STEP.match(val):
            return True
        if not val.strip():
            nxt = [x for x in lines[i + 1:] if x[0].strip()]
            if nxt and FENCE.match(nxt[0][0]):
                return True
    return False


# A compressed document hides its text from a plain search: PDF, Office and zip, gzip, bzip2, xz,
# 7-Zip, Zstandard, old Office. Pictures and programs are searched byte for byte instead.
_PACKED = (b"%PDF", b"PK\x03\x04", b"\x1f\x8b", b"BZh", b"\xfd7zXZ", b"7z\xbc\xaf", b"\x28\xb5\x2f\xfd",
           b"\xd0\xcf\x11\xe0")


_PACKED_WHY = "compressed (its text cannot be searched)"
# Where tools keep installed packages and caches. In a git project git's own ignore list decides.
_TOOL_DIRS = (".venv", "venv", "node_modules", "__pycache__", ".tox", ".nox", ".mypy_cache", ".pytest_cache",
              ".ruff_cache")


def _text_file(path, files, word=""):
    """(text, None), or (None, why it could not be searched). `word` is a plain word of the text
    looked for: a plain-ASCII file without it cannot hold the text, and "" stands for that file."""
    try:
        size = os.path.getsize(path)
        if size > MAX_SEARCH_BYTES:
            return None, "too large (%.1f MB)" % (size / 1e6)
        if files.total - files.read.get(path, 0) + size > MAX_SEARCH_TOTAL:
            return None, "past the first %d MB searched for this answer" % (MAX_SEARCH_TOTAL // 1000000)
        with io.open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return None, "not readable"
    files.total += len(raw) - files.read.get(path, 0)
    files.read[path] = len(raw)
    if raw.startswith(_PACKED):
        return None, _PACKED_WHY
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace"), None
    raw = raw.replace(b"\0", b"")
    if word and raw.isascii() and word.encode("ascii") not in raw.lower():
        return "", None
    return raw.decode("utf-8", errors="replace"), None


_TRAIL = re.compile(r"\s*(?:(?:--|\u2013|\u2014|->|\u2192|:(?![\\/])|;)\s*.*|\s+(?:found|returns?|"
                    r"gives?|with)\b.*)$", re.I)


def _search_paths(spec):
    spec = _TRAIL.sub("", spec or "").strip()
    toks = [t.strip("`\"'*()[]").rstrip(".,;:") or t for t in re.split(r"[,\s]+", spec) if t]
    return [t for t in toks if t and t.lower() not in ("and", "or", "in", "the", "files")]


def run_search(line, files):
    """One `Searched:` line, run by the script: literal text, normalised like a quote, over the
    named files or folders inside the repo. Verified only when every named place resolves and
    none holds the text."""
    m = SEARCH_BODY.match(line.strip())
    if not m:
        return {"text": line.strip()[:200], "status": "struck", "hits": None, "files": [],
                "reason": 'write it as Searched: "<exact text>" in <path or folder>'}
    needle = D.norm(m.group(2))
    rec = {"text": m.group(2)[:200], "files": [], "hits": 0}
    if len(needle) < MIN_SEARCH:
        return dict(rec, status="struck", hits=None,
                    reason="search text shorter than %d characters" % MIN_SEARCH)
    places = _search_paths(m.group(4))
    if not places:
        return dict(rec, status="struck", hits=None, reason="no file or folder named to search")
    first = None
    word = max(re.findall(r"[a-z0-9]+", needle) or [""], key=len)
    skipped, packed = [], []
    for place in places:
        got = files.inside(place)
        if got is None:
            return dict(rec, status="struck", hits=None,
                        reason="%s is not a file or folder inside the repo" % place)
        skipped += got[1]
        for p in got[0]:
            text, why = _text_file(p, files, word)
            if text is None:
                # A PDF OR OFFICE FILE LYING IN THE FOLDER is said beside the result: papers kept next to
                # the code must not make every absence unprovable. One the finding names is a gap.
                aside = why == _PACKED_WHY and files.resolve(place.strip()) is None
                (packed if aside else skipped).append((files.rel_of(p), why))
                continue
            rec["files"].append(files.rel_of(p))
            hay, starts = D._norm_index(text.splitlines())
            i = hay.find(needle)
            while i != -1:
                rec["hits"] += 1
                if first is None:
                    first = (files.rel_of(p), D._line_at(starts, i))
                i = hay.find(needle, i + 1)
    if not rec["files"]:
        skipped, packed = skipped + packed, []      # nothing but such files: nothing was searched
    rec["skipped"] = ["%s: %s" % x for x in skipped]
    rec["compressed"] = [n for n, _w in packed]
    files.packed.update(rec["compressed"])
    if not rec["files"] and not skipped:
        return dict(rec, status="struck", hits=None, reason="no text file to search")
    if rec["hits"]:
        return dict(rec, status="struck", reason="found %d time(s), first at %s:%d"
                    % (rec["hits"], first[0], first[1]))
    if skipped:
        # NOT FOUND IN WHAT WAS SEARCHED is not "not there" (audit 2026-12-22).
        return dict(rec, status="incomplete", reason="not found in %d file(s), but NOT SEARCHED: %d, "
                    "first %s" % (len(rec["files"]), len(skipped), rec["skipped"][0]))
    return dict(rec, status="verified", reason="")


def _split_stacked(quotes, paths, files):
    """A run of `> ` lines is one quote when it matches as a whole (a passage). When it does
    not, models usually stacked lines from different places, so each line is its own quote:
    joining them made every real line look invented (measured on a real round, 2026-12-18)."""
    out = []
    for group in quotes:
        whole = " ".join(group)
        if len(group) == 1:
            out.append(whole)
            continue
        needle = D.norm(D._LINE_PREFIX.sub("", whole))
        if _locate(files, paths, needle):
            out.append(whole)
        else:
            out.extend(ln for ln in group if ln.strip())
    return out


def assess_finding(block, files):
    fl = _fenced(block.splitlines())
    quotes, inline, body, cur_q = [], [], [], []
    for ln, inf in fl:
        if inf:
            continue      # fenced text is neither checked nor counted: it is not a quote
        m = QUOTE_LINE.match(ln)
        if m:
            cur_q.append(D.unwrap_code(m.group(1)))
            continue
        if cur_q:
            quotes.append(cur_q)
            cur_q = []
        body.append(ln)
    if cur_q:
        quotes.append(cur_q)
    # Citations come from the finding's own prose, never from inside a quote or a fence.
    refs, prose_txt = [], "\n".join(body)
    marks = sorted([(m.start(), m.group(1), m.group(2), m.group(3))
                    for m in FILE_LINE.finditer(prose_txt)] +
                   [(m.start(), None, m.group(1), m.group(2))
                    for m in BARE_LINE.finditer(prose_txt)])
    last = None
    for _pos, rel, a, b in marks:
        rel = rel or last
        if rel is None:
            continue
        last = rel
        lo = int(a)
        hi = int(b) if b and int(b) >= lo else lo
        refs.append((rel, lo, hi))
    paths = []
    for rel, lo, hi in refs:
        p = files.resolve(rel)
        if p:
            paths.append((rel, p, (lo, hi)))
    for m in INLINE.finditer("\n".join(body)):
        inline.append(m.group(1) or m.group(2))
    checked = []
    for q in _split_stacked(quotes, paths, files):
        needle = D.norm(D._LINE_PREFIX.sub("", q))
        rec = {"text": q[:300], "kind": "blockquote"}
        if len(needle) < MIN_QUOTE:
            rec.update(status="struck", reason="shorter than %d characters" % MIN_QUOTE)
        elif not paths:
            rec.update(status="struck", reason="no cited file:line resolves to a file")
        else:
            hit = _locate(files, paths, needle)
            if hit:
                rel, h, far = hit
                rec.update(status="verified", file=rel, found_line=h, far=far,
                           reason="found at line %d, not near any cited line" % h
                           if far else "")
            else:
                rec.update(status="struck", reason="not found in %s" % ", ".join(
                    r for r, _p, _l in paths))
        checked.append(rec)
    # Inline `code` or "quoted" spans count when they match; a miss is not struck (it may be
    # a command or a paraphrase), so it neither helps nor hurts.
    for q in inline:
        needle = D.norm(q)
        if len(needle) < MIN_QUOTE:
            continue
        hit = _locate(files, paths, needle)
        if hit:
            rel, h, far = hit
            checked.append({"text": q[:300], "kind": "inline", "status": "verified",
                            "file": rel, "found_line": h, "far": far,
                            "reason": "found at line %d, not near any cited line" % h
                            if far else ""})
    lines = [ln for ln, inf in fl if not inf]
    searches = [run_search(SEARCHED.match(ln).group(1), files) for ln in lines
                if SEARCHED.match(ln)]
    decl = None
    for ln in lines:
        mm = NO_EVIDENCE.match(ln)
        if mm:
            val = mm.group(1).strip()
            if len(val) >= MIN_DECLARATION and not NO_STEP.match(val):
                decl = val[:300]
                break
    repro = _repro_step(fl)
    why = [WHY.match(ln).group(2) for ln in lines if WHY.match(ln)]
    prose = re.sub(r"\s+", " ", " ".join(
        ln for ln in body if not (REPRO.match(ln) or FALS.match(ln) or SEARCHED.match(ln)
                                  or NO_EVIDENCE.match(ln)))).strip()
    reasoning_ok = bool(why and len(" ".join(why).strip()) >= MIN_REASONING) or \
        len(prose) >= MIN_REASONING * 2
    falsifier = any(FALS.match(ln) for ln in lines)
    ok_quotes = [c for c in checked if c["status"] == "verified"]
    search_ok = bool(searches) and all(x["status"] == "verified" for x in searches)
    if ok_quotes:
        label = QUOTE_VERIFIED
    elif search_ok:
        label = SEARCH_VERIFIED
    elif repro or any(x["status"] == "incomplete" for x in searches):
        label = CHECK_PROPOSED      # a search consult could not finish is a check still to be done
    else:
        label = OPINION
    opinion = None if label != OPINION else ("declared" if decl else "undeclared")
    flags = []
    if any(c["status"] == "struck" for c in checked):
        flags.append("struck_quote")
    if any(x["status"] == "struck" and x.get("hits") for x in searches):
        flags.append("search_found_hits")
    elif any(x["status"] == "struck" for x in searches):
        flags.append("search_struck")
    if any(x["status"] == "incomplete" for x in searches):
        flags.append("search_incomplete")
    if opinion == "undeclared":
        flags.append("format_gap")
    if any(c.get("far") for c in ok_quotes):
        flags.append("quote_far_from_cited_line")
    if not reasoning_ok:
        flags.append("no_reasoning")
    if not falsifier:
        flags.append("no_falsifier")
    head = lines[0].strip() if lines else ""
    return {"label": label, "opinion": opinion,
            "no_evidence_reason": decl if opinion == "declared" else None,
            "flags": flags, "head": head[:200],
            "refs": [("%s:%d" % (r, lo)) + ("-%d" % hi if hi != lo else "")
                     for r, lo, hi in refs], "quotes": checked, "searches": searches,
            "reproduction_step": repro, "reproduction_run_by_consult": False}


def analyze(text, repo=None, named=(), planted=(), skip=()):
    """`planted`: the texts of the lines this seat was asked to copy (its proof of reading).
    `skip`: folders a search leaves out (the round's own output)."""
    files = _Files(repo, named, skip)
    blocks = split_findings(text, planted)
    out = [assess_finding(b, files) for b in blocks]
    counts = {QUOTE_VERIFIED: 0, SEARCH_VERIFIED: 0, CHECK_PROPOSED: 0, OPINION_DECLARED: 0,
              OPINION_UNDECLARED: 0}
    for f in out:
        if f["label"] == OPINION:
            counts[OPINION_DECLARED if f["opinion"] == "declared" else OPINION_UNDECLARED] += 1
        else:
            counts[f["label"]] += 1
    flagged = {k: sum(1 for f in out if k in f["flags"])
               for k in ("struck_quote", "search_found_hits", "search_struck", "search_incomplete",
                         "quote_far_from_cited_line", "no_reasoning", "no_falsifier",
                         "format_gap")}
    # ZERO RECOGNISED IS NOT ZERO FOUND: "0 findings" is said only when the answer says so itself.
    unrecognised = bool(not out and (text or "").strip() and not says_zero(text, planted))
    return {"policy": dict(EVIDENCE_POLICY), "findings": out, "counts": counts,
            "flags": flagged, "total": len(out), "unrecognised": unrecognised,
            "ignored": files.ignored, "compressed": sorted(files.packed),
            "tool_dirs": sorted(files.tool_dirs), "declared": declared_count(text), "outside": outside_findings(text, blocks, planted),
            "unplaced": [ln[:200] for ln in unplaced(text, blocks, planted)]}


def summary_line(res):
    declared = res.get("declared")
    if res.get("unrecognised"):
        return ("findings NOT COUNTED%s: the answer has no finding in a layout consult recognises "
                "(numbered items) and does not plainly say there are none, so nothing was "
                "labelled; this is not \"0 findings\": read the answer"
                % (" (the answer says it has %d)" % declared if declared else ""))
    c = res["counts"]
    line = ("%d finding(s): %d QUOTE-VERIFIED, %d SEARCH-VERIFIED (absence confirmed by search), "
            "%d CHECK-PROPOSED (not run), %d OPINION (declared), %d OPINION (undeclared: format "
            "gap)" % (res["total"], c[QUOTE_VERIFIED], c[SEARCH_VERIFIED], c[CHECK_PROPOSED],
                      c[OPINION_DECLARED], c[OPINION_UNDECLARED]))
    if res["flags"].get("struck_quote"):
        line += "; %d with a struck (unverified) quote" % res["flags"]["struck_quote"]
    if res["flags"].get("search_found_hits"):
        line += "; %d whose search found the text it said was missing" % \
            res["flags"]["search_found_hits"]
    if res["flags"].get("search_incomplete"):
        left = sorted({x for f in res.get("findings") or [] for q in f["searches"]
                       if q["status"] == "incomplete" for x in q["skipped"]})
        line += "; %d whose search did not cover everything, so absence is NOT confirmed: NOT SEARCHED: %d " \
            "file(s) or folder(s), first %s" % (res["flags"]["search_incomplete"], len(left), left[0])
    if res.get("ignored") and c[SEARCH_VERIFIED]:
        line += "; searches cover the project's files, not those git ignores"
    if res.get("tool_dirs") and c[SEARCH_VERIFIED]:
        line += "; searches leave out folders of installed packages and caches (%s)" % ", ".join(res["tool_dirs"])
    if res.get("compressed") and c[SEARCH_VERIFIED]:
        line += "; NOT SEARCHED: %d compressed file(s) (PDF, Office, zip), first %s" % (
            len(res["compressed"]), res["compressed"][0])
    # The answer's own count settles it in any layout; the search for stray lines is for an answer that
    # gives none. A stray line that opens with a severity is named even when the counts agree: numbered
    # "checks passed" can add up to the number of bulleted findings that were lost.
    graded = [ln for ln in res.get("unplaced") or [] if len(ln) <= MAX_CLAIM_LINE and GRADED.search(ln)]
    if declared is not None and declared != res["total"]:
        line += ("; COUNT MISMATCH: the answer says it has %d finding(s): read the answer" % declared)
    elif declared is not None and res.get("outside"):
        line += ("; %d of the counted item(s) stand outside the findings, where lines were left out: read the "
                 "answer" % res["outside"])
    elif graded or declared is None and res.get("unplaced"):
        line += ("; %d line(s) that look like part of a finding are not in the counted ones: read the "
                 "answer" % len(res["unplaced"] if declared is None else graded))
    return line
