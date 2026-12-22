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
ITEM_ONE = re.compile(r"^\s{0,3}(?:#{1,6}\s+)?[*_]{0,3}(?:finding|issue)[*_]{0,3}\s*:[*_]{0,3}"
                      r"\s+(?![*_`]*(?:(?:none|zero|0)[*_`]*\s*(?:$|[.;,(])|"
                      r"no\s+(?:findings?|issues?|defects?|problems?)\b))\S", re.I)
# A PLAIN ZERO, and nothing less: "findings: 0", "No findings.", "0 issues found". "No findings of
# HIGH severity" and "Findings: 0 HIGH, 2 MED" are not one (review 2026-12-22: both hid findings).
_END = r"(?=[*_`]*[ \t]*(?:$|[.;,!)]))"
SAYS_NONE = re.compile(
    r"\b(?:findings?|issues?)[*_`]*[ \t]*:[*_`]*[ \t]*[*_`]*(?:0|none|zero)\b" + _END +
    r"|\b(?:no|0|zero)[*_`]*[ \t]+(?:findings?|issues?|defects?|problems?)"
    r"(?:[ \t]+(?:were[ \t]+)?(?:found|to report|at all))?\b" + _END +
    r"|^\s{0,3}#{1,6}[^\n]*\bfindings?\b[^\n]*\n\s*[*_`]*(?:none|zero|0)\b" + _END, re.I | re.M)
# A line that opens with a severity is a finding in some layout, whatever else the answer says.
SEVERITY_LINE = re.compile(r"^[ \t]*[-*_#>\[( \t]*(?:CRITICAL|HIGH|MEDIUM|MED|LOW)\b", re.M)
VERIFICATION = re.compile(r"^\s{0,3}#{1,6}\s+[*_]*verification\b", re.I)
FINDINGS_HEAD = re.compile(r"^\s{0,3}#{1,6}\s.*\b(?:findings?|issues?|review)\b", re.I)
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


def without_verification(lines):
    """The answer minus its `## Verification` section: the lines a seat copies there (a numbered
    line, a bullet) are the proof of reading, never findings. The section ends at a heading that
    names findings, else at the next heading; with neither, nothing is cut."""
    for i, ln in enumerate(lines):
        if VERIFICATION.match(ln):
            for pattern in (FINDINGS_HEAD, HEADING):
                for j in range(i + 1, len(lines)):
                    if pattern.match(lines[j]):
                        return lines[:i] + lines[j:]
            break
    return lines


def split_findings(text):
    """Numbered items (`1.`, `1)`, `### 1.`, bold or not, `Finding 1:`) outside fences are
    findings; with none, `Finding:` lines are; with none of those, top-level bullets are. Among
    numbered items a `Finding:` line starts its own finding when it cites a place the item above
    does not. A bullet that only carries a label (`- Why:`, `- Check:` ...) continues the finding
    above it. Nothing inside a fence, or in the Verification section, starts a finding."""
    fl = _fenced(without_verification((text or "").splitlines()))
    numbered = any(ITEM_NUM.match(ln) for ln, inf in fl if not inf)
    worded = not numbered and any(ITEM_ONE.match(ln) for ln, inf in fl if not inf)

    def starts_item(ln):
        if numbered:
            if ITEM_ONE.match(ln) and cur is not None:
                here = {m.group(0) for m in FILE_LINE.finditer(ln)}
                return bool(here) and FILE_LINE.search("\n".join(cur)) is not None and not (
                    here & {m.group(0) for m in FILE_LINE.finditer("\n".join(cur))})
            return bool(ITEM_NUM.match(ln) or ITEM_ONE.match(ln))
        if worded:
            return bool(ITEM_ONE.match(ln))
        return bool(ITEM_BUL.match(ln)) and not LABEL_BULLET.match(ln)
    out, cur = [], None
    for ln, inf in fl:
        if not inf and starts_item(ln):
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


def analyze(text, repo=None, named=()):
    files = _Files(repo, named)
    out = [assess_finding(b, files) for b in split_findings(text)]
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
    # ZERO RECOGNISED IS NOT ZERO FOUND: "0 findings" is said only when the answer says so itself,
    # outside fences and the Verification section, and no line opens with a severity.
    said = "\n".join(ln for ln, inf in _fenced(without_verification((text or "").splitlines()))
                     if not inf)
    unrecognised = bool(not out and said.strip()
                        and (not SAYS_NONE.search(said) or SEVERITY_LINE.search(said)))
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
