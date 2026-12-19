"""Why a seat missed its challenge quotes -- and what forgiving misnumbering would change.

ANNOTATION ONLY. Nothing here feeds a verdict, a seat count or a round's `complete`. The
challenge stays strict: a seat asked for line N that quotes another line did not do what it
was asked (design decision 2026-09-24).

WHY IT EXISTS (2026-09-24, a Sonnet seat). The round asked for
line 9 of two files. The seat's transcript shows it read both files and its Read tool printed
the right numbers; it then wrote its review from memory and quoted line 8 of one file (the
first half of the same sentence) and line 14 of the other (a line naming the same module),
each labelled "line 9". The record said "no evidence this seat opened them", which reads as
fabrication when the evidence says recall drift. A reader deciding whether to trust the
review needs the difference: `misnumbered` (a real line of the file, elsewhere),
`not_in_file` (no line of the file says that -- invented), or `no_quote`.

The side analysis (`sensitivity`) says which seats would have counted had misnumbering been
forgiven, EXCEPT where the quoted line was also visible in the brief or a file the brief names
-- copying a line from the brief proves nothing about opening the file.
"""
import io
import os
import re
import unicodedata

_MIN_SPAN = 25         # shorter spans are identifiers and paths, not quotes
_COVER = 0.6           # a span must cover this share of the line it is said to quote
_PREFIX = 200          # ...or be at least this long (validate_output's prefix rule)
_MAX_READ = 2_000_000


def _norm(s):
    # NFC, invisible format characters (a byte-order mark, zero-width spaces) dropped: the
    # same normal form as validate_output._norm_quote, or the two disagree about one quote.
    s = "".join(ch for ch in unicodedata.normalize("NFC", s or "")
                if unicodedata.category(ch) != "Cf")
    s = re.sub(r"^\s*[>#*\-\d.)\]]+\s*", "", s)
    return re.sub(r"\s+", " ", s).strip().lower()


def _spans(text):
    """Candidate quotes in a seat's answer: ``double``- and `single`-backtick spans, quoted
    strings, and `> ` blockquote lines. Deliberately format-agnostic -- seats answer the
    challenge in many shapes, and the file decides what is a quote, not the shape."""
    text = text or ""
    out = [m.group(1) for m in re.finditer(r"``\s?(.+?)\s?``", text)]
    rest = re.sub(r"``.+?``", " ", text)
    out += re.findall(r"`([^`\n]+)`", rest)
    out += re.findall(r"\"([^\"\n]{%d,})\"" % _MIN_SPAN, text)
    out += [m.group(1) for m in re.finditer(r"^\s*>\s?(.+)$", text, re.M)]
    return [s for s in (_norm(x) for x in out) if len(s) >= _MIN_SPAN]


def _read_lines(path):
    try:
        with io.open(path, encoding="utf-8-sig", errors="replace") as fh:
            return fh.read(_MAX_READ).splitlines()
    except OSError:
        return None


def _span_quotes_line(span, line_norm):
    if not line_norm:
        return False
    if span == line_norm:
        return True
    if line_norm.startswith(span):
        return len(span) >= _PREFIX or len(span) >= _COVER * len(line_norm)
    return False


def brief_context(brief_path):
    """The brief's text plus every file it names by absolute path -- what a seat could have
    copied a line from without opening the file under review."""
    parts = []
    try:
        with io.open(brief_path, encoding="utf-8", errors="replace") as fh:
            body = fh.read(_MAX_READ)
    except (OSError, TypeError):
        return ""
    parts.append(body)
    for p in set(re.findall(r"(?:[A-Za-z]:[\\/]|/)[^\s`'\"<>|*?]+", body)):
        p = p.rstrip(".,;:)")
        if os.path.isfile(p):
            lines = _read_lines(p)
            if lines:
                parts.append("\n".join(lines))
    return "\n".join(parts)


def analyse(text, missed, repo, brief_text=""):
    """For each MISSED challenge item: what the seat quoted instead, and where it is."""
    spans = _spans(text)
    brief_norm = _norm(" ".join((brief_text or "").splitlines()))
    brief_lines = {_norm(ln) for ln in (brief_text or "").splitlines()}
    items = []
    for c in missed or []:
        f, asked = c.get("file", ""), c.get("line")
        lines = _read_lines(os.path.join(repo, f)) if repo else None
        item = {"file": f, "asked_line": asked, "status": "no_quote", "quoted_lines": [],
                "offset": None, "visible_in_brief": False}
        if lines is None:
            item["status"] = "file_unreadable"
            items.append(item)
            continue
        norms = [_norm(ln) for ln in lines]
        hit_lines, hit_text = set(), {}
        for s in spans:
            for i, ln in enumerate(norms, 1):
                if i != asked and _span_quotes_line(s, ln):
                    hit_lines.add(i)
                    hit_text[i] = ln
        if hit_lines:
            q = sorted(hit_lines, key=lambda i: (abs(i - (asked or 0)), i))
            item.update(status="misnumbered", quoted_lines=sorted(hit_lines),
                        offset=q[0] - (asked or 0))
            item["visible_in_brief"] = any(
                hit_text[i] in brief_lines or (len(hit_text[i]) >= _MIN_SPAN and hit_text[i] in brief_norm)
                for i in hit_lines)
        else:
            base = os.path.basename(f)
            mentioned = [s for s in spans if s]
            if re.search(re.escape(base), text or "", re.I) and mentioned:
                item["status"] = "not_in_file"
        items.append(item)
    mis = [i for i in items if i["status"] == "misnumbered"]
    return {"items": items, "misnumbered": len(mis),
            "not_in_file": sum(i["status"] == "not_in_file" for i in items),
            "forgivable": sum(not i["visible_in_brief"] for i in mis)}


def reason_suffix(analysis):
    """One clause for the refusal reason, so the record says WHY the quotes missed."""
    if not analysis or not analysis.get("items"):
        return ""
    parts = []
    for i in analysis["items"]:
        if i["status"] == "misnumbered":
            parts.append("%s: asked line %s, quoted real line %s%s" % (
                i["file"], i["asked_line"], ", ".join(str(n) for n in i["quoted_lines"]),
                " (also in the brief)" if i["visible_in_brief"] else ""))
        elif i["status"] == "not_in_file":
            parts.append("%s: quoted text is in no line of the file" % i["file"])
        elif i["status"] == "no_quote":
            parts.append("%s: no quote given" % i["file"])
        else:
            parts.append("%s: %s" % (i["file"], i["status"]))
    verdict = ("misnumbering of real lines (recall drift), not fabrication"
               if analysis["misnumbered"] and not analysis["not_in_file"]
               else "at least one quote is not in the file" if analysis["not_in_file"]
               else "no quotes to check")
    return " -- quote analysis: %s -- %s" % ("; ".join(parts), verdict)


def _threshold(ch):
    return max(1, (ch.get("asked", 0) + 1) // 2)


def sensitivity(results):
    """What forgiving misnumbered (and not brief-visible) quotes would change. Pure; never
    mutates a result. None when no seat misnumbered anything."""
    ok = [r for r in results if r.get("verdict") == "OK"]
    would = []
    for r in results:
        a, ch = r.get("challenge_analysis"), r.get("challenge") or {}
        if r.get("verdict") != "CHALLENGE_MISSED" or not a or not a.get("misnumbered"):
            continue
        if ch.get("matched", 0) + a.get("forgivable", 0) >= _threshold(ch):
            would.append(r)
    if not any((r.get("challenge_analysis") or {}).get("misnumbered") for r in results):
        return None
    prov_now = sorted({r.get("provider") for r in ok if r.get("provider")})
    prov_if = sorted({r.get("provider") for r in ok + would if r.get("provider")})
    return {
        "rule": "a quote that is a real line of the named file at another line number counts, "
                "unless that line was also visible in the brief or a file it names",
        "would_count": [r["seat"] for r in would],
        "seats_now": len(ok), "seats_if_forgiven": len(ok) + len(would),
        "providers_now": prov_now, "providers_if_forgiven": prov_if,
        "note": "Side analysis only: it does not change any verdict, seat count or `complete`.",
    }
