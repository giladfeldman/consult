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

import debate as D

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
_RUNS = re.compile(r"([^\w\n]{200})[^\w\n]+|(\S{2000})\S+")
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
CONTRAST = re.compile(r"\b(?:but|however|except|although|though|apart from|other than|aside from)\b", re.I)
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
ITEM_BUL = re.compile(r"^[-*]\s+(.*)$")
HEADING = re.compile(r"^\s{0,3}#{1,6}\s")
FILE_LINE = re.compile(r"([A-Za-z0-9_.][A-Za-z0-9_./\\-]*\.[A-Za-z0-9]{1,8}):(\d{1,6})"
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
FENCE = re.compile(r"^\s*(```|~~~)")
LABEL_BULLET = re.compile(r"^[-*]\s+\**(why|reason|reasoning|because|wrong if|falsifier|"
                          r"falsified if|would be wrong if|check|reproduce|repro|test|run|"
                          r"verify|searched|no evidence available|no evidence)\**\s*:", re.I)
SEARCHED = re.compile(r"^\s*[-*]?\s*\**searched\**\s*:\**\s*(.*)$", re.I)
SEARCH_BODY = re.compile(r"^([\"`\u201c])(.+?)([\"`\u201d])\s*(?:in\s+(.*))?$", re.I)
NO_EVIDENCE = re.compile(r"^\s*[-*]?\s*\**no evidence(?: available)?\**\s*:\**\s*(.*)$", re.I)
MIN_SEARCH = 3
MIN_DECLARATION = 10
MAX_SEARCH_FILES = 2000
MAX_SEARCH_BYTES = 2000000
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
    "SEARCH-VERIFIED when the script runs that search and finds nothing);\n"
    "- `Check:` a command or test anyone can rerun (labelled CHECK-PROPOSED; consult never runs "
    "it).\n"
    "Add `Why:` your reasoning and `Wrong if:` what would show the finding is wrong. When you "
    "have no evidence, say so: `No evidence available: <why>`; the finding is then flagged "
    "OPINION (declared). A finding with neither is flagged OPINION (undeclared). Findings are "
    "never dropped, only labelled. \"findings: 0\" is a fine answer.\n")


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


def _fenced(lines):
    """[(line, inside_a_fence)] -- a fence opens with ``` or ~~~ and closes with the same."""
    out, mark = [], None
    for ln in lines:
        m = FENCE.match(ln)
        if m:
            if mark is None:
                mark = m.group(1)
            elif m.group(1) == mark:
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


def _names_a_line(lead):
    """Only the place of a line: markup, numbers, "line 9 of", a path, and one other word."""
    if len(lead) > 200:
        return False
    words = [w for w in re.findall(r"[\w./\\-]+", re.sub(r"#?\bL\d+", "", lead, flags=re.I))
             if re.search(r"[^\W\d]", w) and w.lower().strip(".") not in _LEAD_WORDS]
    other = [w for w in words if not re.search(r"[./\\]", w.strip("."))]
    return len(other) <= 1 and not any(_SEVERITY.match(w) for w in other)


def _is_a_finding(ln):
    """An item, and not only the label over a copied line (`1. `a.py` line 9:`)."""
    label = _names_a_line(ln) and re.search(r"[\w-]\.[A-Za-z]|\bline\b", ln)
    return bool((_is_numbered(ln) or ITEM_ONE.match(ln)) and not label)


def _copied(lines, planted, section=False):
    """Indexes of the lines that ARE a planted line, the first place of each. In the Verification
    section (`section`) that is the first line that contains it, quoted or not, unless it is an item
    that says more. Elsewhere only its place may stand before it, and a `> ` line is evidence."""
    out, have = set(), [D.norm(ln) for ln in lines] if planted else []
    for text in planted or ():
        want = D.norm(D.unwrap_code(text))
        for i, ln in enumerate(have):
            at = ln.find(want) if want else -1
            if at == -1 or i in out:
                continue
            if section and not _is_numbered(lines[i]) and not _A_SEVERITY.search(lines[i][:60]):
                out.add(i)
                break
            if (section or not QUOTE_LINE.match(lines[i])) and _names_a_line(ln[:at]) and (
                    not ln[at + len(want):].strip("`*_\"' .")):
                out.add(i)
                break
    return out


def without_verification(lines, planted=()):
    """The answer minus the proof of reading: the `## Verification` section and every planted line
    the seat copied (`planted`: their texts). A copied line may look like a bullet, a numbered
    item, a heading or a fence; it is none of them. The section ends after its last copied line (and
    the fence around it), and never later than the next heading or the first item that is not a
    label over a copy: a brief asks for no heading over the findings, and one line too many is
    better than a finding lost."""
    clear = _copied(lines, planted)
    lines = ["" if i in clear else ln for i, ln in enumerate(lines)]
    fl = _fenced(lines)
    start = next((i for i, (ln, inf) in enumerate(fl) if not inf and VERIFICATION.match(ln)), None)
    if start is None:
        return lines
    rest = [j for j in range(start + 1, len(fl)) if not fl[j][1]]
    stop = next((j for j in rest if HEADING.match(lines[j]) or BOLD_HEAD.match(lines[j])
                 or _is_a_finding(lines[j])), None)
    if stop is not None:
        # A label right above the finding or heading is not kept for nothing: cut up to there.
        return lines[:start] + lines[stop:]
    inside = clear | {start + 1 + c for c in _copied(lines[start + 1:], planted, section=True)}
    last = max([c for c in inside if c > start], default=start)
    close = next((j for j in range(last + 1, len(fl)) if not fl[j][1] or FENCE.match(lines[j])), None)
    if close is not None and fl[last][1] and fl[close][1]:
        last = close
    return lines[:start] + lines[last + 1:]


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
    between them allowed: `1.` first, then each next number. After a blank line, or with a
    `path:line`, the number that continues the FINDINGS wins, so no finding is lost as a step."""
    out, item, step, armed, blank, check = set(), 0, 0, False, False, False
    for i, (ln, inf) in enumerate(fl):
        if inf:
            continue
        if not ln.strip():
            blank = True
            continue
        m = ITEM_NUM.match(ln)
        number = int(m.group(1)) if m and m.group(1) else None
        indented = bool(check and item and ln[:1].isspace())      # below the `Check:` of an item
        if number is not None and (indented or (
                (number == 1 if armed and not (blank and armed == ".") else step and number == step + 1)
                and not ((blank or FILE_LINE.search(ln)) and item and number == item + 1))):
            out.add(i)
            step = number
        elif m or HEADING.match(ln):
            step, check = 0, False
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
    fl = _fenced(without_verification(_lines(text), planted))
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


def says_zero(text, planted=()):
    """True only when the answer says, about the whole of itself, that it has no findings, and
    nothing in it looks like one. In doubt False: the answer is then NOT COUNTED."""
    lines = [ln for ln, inf in _fenced(without_verification(_lines(text), planted))
             if not inf and not QUOTE_LINE.match(ln)]
    said = "\n".join(lines)
    if SEVERITY_LINE.search(said) or FINDING_SIGN.search(said) or CONTRAST.search(said):
        return False
    part = under = False        # under a heading or label for one topic / right under "Findings"
    topic, found = 0, False     # the level of the topic heading in force / a zero in a sentence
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
        if part or ONE_PART.match(ln):
            continue
        if ZERO_PLAIN.match(ln):
            return True
        found = found or bool(zero or (under and ZERO_ALONE.match(ln)))
        if ln.strip() and not HEADING.match(ln):
            under = False
    return found and not A_PLACE.search(said)


class _Files(object):
    """Resolve `path` from a finding against the repo and the brief's named files."""

    def __init__(self, repo=None, named=()):
        self.repo = os.path.abspath(repo) if repo else None
        self.named = [os.path.abspath(p) for p in named or () if os.path.isfile(p)]
        self.cache = {}

    def inside(self, rel):
        """Files to search for `rel`: a file or a folder INSIDE the repo, or a file the brief
        named. Never a path outside them: a seat's text must not make consult read the disk."""
        rel = rel.replace("\\", "/").strip()
        while rel.startswith("./"):
            rel = rel[2:]
        if self.repo and not os.path.isabs(rel):
            p = os.path.abspath(os.path.join(self.repo, rel))
            if (p == self.repo or p.startswith(self.repo + os.sep)) and os.path.exists(p):
                if os.path.isfile(p):
                    return [p]
                out = []
                for d, dirs, fs in os.walk(p):
                    dirs[:] = sorted(x for x in dirs if not x.startswith("."))
                    for f in sorted(fs):
                        out.append(os.path.join(d, f))
                        if len(out) >= MAX_SEARCH_FILES:
                            return out
                return out
        for n in self.named:
            if n.replace("\\", "/").endswith("/" + rel) or os.path.basename(n) == rel \
                    or os.path.abspath(rel) == n:
                return [n]
        return None

    def rel_of(self, path):
        if self.repo and path.startswith(self.repo + os.sep):
            return os.path.relpath(path, self.repo).replace("\\", "/")
        return path.replace("\\", "/")

    def resolve(self, rel):
        rel = rel.replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        if self.repo:
            p = os.path.join(self.repo, rel)
            if os.path.isfile(p):
                return os.path.abspath(p)
        for n in self.named:
            if n.replace("\\", "/").endswith("/" + rel) or os.path.basename(n) == rel:
                return n
        if os.path.isabs(rel) and os.path.isfile(rel):
            return rel
        return None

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


def _text_file(path):
    try:
        if os.path.getsize(path) > MAX_SEARCH_BYTES:
            return None
        with io.open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    if b"\0" in raw[:4096]:
        return None          # binary: not searched, and not counted as searched
    return raw.decode("utf-8", errors="replace")


_TRAIL = re.compile(r"\s*(?:(?:--|\u2013|\u2014|->|\u2192|:|;)\s*.*|\s+(?:found|returns?|"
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
    for place in places:
        found = files.inside(place)
        if not found:
            return dict(rec, status="struck", hits=None,
                        reason="%s is not a file or folder inside the repo" % place)
        for p in found:
            text = _text_file(p)
            if text is None:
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
        return dict(rec, status="struck", hits=None, reason="no text file to search")
    if rec["hits"]:
        return dict(rec, status="struck", reason="found %d time(s), first at %s:%d"
                    % (rec["hits"], first[0], first[1]))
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
    elif repro:
        label = CHECK_PROPOSED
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


def analyze(text, repo=None, named=(), planted=()):
    """`planted`: the texts of the lines this seat was asked to copy (its proof of reading)."""
    files = _Files(repo, named)
    out = [assess_finding(b, files) for b in split_findings(text, planted)]
    counts = {QUOTE_VERIFIED: 0, SEARCH_VERIFIED: 0, CHECK_PROPOSED: 0, OPINION_DECLARED: 0,
              OPINION_UNDECLARED: 0}
    for f in out:
        if f["label"] == OPINION:
            counts[OPINION_DECLARED if f["opinion"] == "declared" else OPINION_UNDECLARED] += 1
        else:
            counts[f["label"]] += 1
    flagged = {k: sum(1 for f in out if k in f["flags"])
               for k in ("struck_quote", "search_found_hits", "search_struck",
                         "quote_far_from_cited_line", "no_reasoning", "no_falsifier",
                         "format_gap")}
    # ZERO RECOGNISED IS NOT ZERO FOUND: "0 findings" is said only when the answer says so itself.
    unrecognised = bool(not out and (text or "").strip() and not says_zero(text, planted))
    return {"policy": dict(EVIDENCE_POLICY), "findings": out, "counts": counts,
            "flags": flagged, "total": len(out), "unrecognised": unrecognised}


def summary_line(res):
    if res.get("unrecognised"):
        return ("findings NOT COUNTED: the answer has no finding in a layout consult recognises "
                "(numbered items) and does not plainly say there are none, so nothing was "
                "labelled; this is not \"0 findings\": read the answer")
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
    return line
