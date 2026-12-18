"""Per-finding evidence check for an ordinary consult round: evidence, not opinion.

The round's proof of reading (token + planted quotes) shows a seat OPENED the files. It says
nothing about whether each finding it reports is supported. This module labels every finding,
by code, never by asking a model:

  SUPPORTED     at least one `> quoted` line that matches the cited file (normalised exact
                match, the same matcher the debate mode uses)
  REPRODUCIBLE  no verified quote, but a reproduction step (`Check:` / `Reproduce:` / `Test:`
                line, or a fenced command block) a person can run. consult NEVER runs it.
  UNSUPPORTED   neither: an opinion. Kept and shown, labelled, never dropped.

Flags per finding: struck quotes (a `>` quote not found in any cited file), no reasoning, no
falsifier. The labels are written next to the answer (`NN-seat.findings.json`) and counted in
ROUND.json; they never change a seat's verdict.
"""
import io
import os
import re

import debate as D

ITEM_NUM = re.compile(r"^\s{0,3}(?:#{1,6}\s+)?(\d{1,3})[.)]\s+(.*)$")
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
                          r"verify)\**\s*:", re.I)
MIN_QUOTE = 12
MIN_REASONING = 40
WINDOW = 3
MAX_HITS = 500

SUPPORTED, REPRODUCIBLE, UNSUPPORTED = "SUPPORTED", "REPRODUCIBLE", "UNSUPPORTED"

EVIDENCE_CLAUSE = (
    "\n\n## Evidence, not opinion (added by consult)\n\n"
    "Write each finding as a numbered item with: `path:line`; the line(s) it rests on, quoted "
    "verbatim on lines starting with `> `; `Why:` your reasoning from that quote; `Wrong if:` "
    "what would show the finding is wrong; and, when one exists, `Check:` a command or test "
    "anyone can rerun to confirm it. consult checks every `> ` quote against the file by script "
    "and labels each finding SUPPORTED (a quote matched), REPRODUCIBLE (a check given, not run "
    "by consult) or UNSUPPORTED (opinion). Findings are never dropped, only labelled. "
    "\"findings: 0\" is a fine answer.\n")


def ensure_evidence_clause(brief_path):
    """Append EVIDENCE_CLAUSE to the round's scratch copy of the brief, once."""
    try:
        with io.open(brief_path, encoding="utf-8", errors="replace") as fh:
            body = fh.read()
    except OSError:
        return False
    if "## Evidence, not opinion" in body:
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


def split_findings(text):
    """Numbered items (`1.`, `1)`, `### 1.`) outside fences are findings; with none, top-level
    bullets are. A bullet that only carries a label (`- Why:`, `- Check:` ...) continues the
    finding above it. Nothing inside a fence starts or ends a finding."""
    fl = _fenced((text or "").splitlines())
    numbered = any(ITEM_NUM.match(ln) for ln, inf in fl if not inf)

    def starts_item(ln):
        if numbered:
            return bool(ITEM_NUM.match(ln))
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
            cur_q.append(m.group(1))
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
    repro = _repro_step(fl)
    why = [WHY.match(ln).group(2) for ln in lines if WHY.match(ln)]
    prose = re.sub(r"\s+", " ", " ".join(
        ln for ln in body if not (REPRO.match(ln) or FALS.match(ln)))).strip()
    reasoning_ok = bool(why and len(" ".join(why).strip()) >= MIN_REASONING) or \
        len(prose) >= MIN_REASONING * 2
    falsifier = any(FALS.match(ln) for ln in lines)
    ok_quotes = [c for c in checked if c["status"] == "verified"]
    label = SUPPORTED if ok_quotes else (REPRODUCIBLE if repro else UNSUPPORTED)
    flags = []
    if any(c["status"] == "struck" for c in checked):
        flags.append("struck_quote")
    if any(c.get("far") for c in ok_quotes):
        flags.append("quote_far_from_cited_line")
    if not reasoning_ok:
        flags.append("no_reasoning")
    if not falsifier:
        flags.append("no_falsifier")
    head = lines[0].strip() if lines else ""
    return {"label": label, "flags": flags, "head": head[:200],
            "refs": [("%s:%d" % (r, lo)) + ("-%d" % hi if hi != lo else "")
                     for r, lo, hi in refs], "quotes": checked,
            "reproduction_step": repro, "reproduction_run_by_consult": False}


def analyze(text, repo=None, named=()):
    files = _Files(repo, named)
    out = [assess_finding(b, files) for b in split_findings(text)]
    counts = {SUPPORTED: 0, REPRODUCIBLE: 0, UNSUPPORTED: 0}
    for f in out:
        counts[f["label"]] += 1
    flagged = {k: sum(1 for f in out if k in f["flags"])
               for k in ("struck_quote", "quote_far_from_cited_line", "no_reasoning",
                         "no_falsifier")}
    return {"findings": out, "counts": counts, "flags": flagged, "total": len(out)}


def summary_line(res):
    c = res["counts"]
    line = ("%d finding(s): %d supported by a verified quote, %d reproducible (step given, not "
            "run), %d UNSUPPORTED (opinion)" % (res["total"], c[SUPPORTED], c[REPRODUCIBLE],
                                                c[UNSUPPORTED]))
    if res["flags"].get("struck_quote"):
        line += "; %d with a struck (unverified) quote" % res["flags"]["struck_quote"]
    return line
