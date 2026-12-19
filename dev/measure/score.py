"""Score seeded-defect runs: defects found, unmatched findings, evidence labels, answer length.

  python dev/measure/score.py DIR [DIR...]   (each DIR holds <condition>-NN/out/)

A finding matches a planted defect when it cites ledger.py at a line inside the defect's span
(+-1), else when it names one of the defect's keywords. Unmatched findings are listed in full so a
person can classify each as a real unplanted issue or a false finding; the script does not judge.
"""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "scripts"))
import findings as F  # noqa: E402

KEYS = {"ledger.py": "key.json", "booking.py": "key-hard.json"}
KEY, REF = {}, None


def use_key(target):
    global KEY, REF
    KEY = json.load(open(os.path.join(HERE, KEYS[target]), encoding="utf-8"))["defects"]
    REF = re.compile(re.escape(target) + r":(\d+)(?:\s*[-\u2013]\s*(\d+))?")


def match(text):
    hits = set()
    lines = []
    for m in REF.finditer(text):
        a = int(m.group(1))
        b = int(m.group(2) or a)
        lines.extend(range(a, b + 1))
    low = text.lower()
    for d, spec in KEY.items():
        lo, hi = spec["span"]
        in_span = any(lo - 1 <= n <= hi + 1 for n in lines)
        has_kw = any(k.lower() in low for k in spec["keywords"])
        if (in_span and has_kw) if spec.get("need_keyword") else (in_span or (not lines and has_kw)):
            hits.add(d)
    return hits


def answer_of(out):
    cands = [p for p in glob.glob(os.path.join(out, "[0-9][0-9]-*.md"))
             if not p.endswith((".brief.md", ".findings.md"))]
    return max(cands, key=os.path.getsize) if cands else None


def score_run(run):
    out = os.path.join(run, "out")
    use_key("booking.py" if os.path.exists(os.path.join(run, "repo", "booking.py")) else "ledger.py")
    ans = answer_of(out)
    if not ans:
        return {"run": run, "error": "no answer"}
    text = open(ans, encoding="utf-8", errors="replace").read()
    blocks = F.split_findings(text)
    found, unmatched = set(), []
    for b in blocks:
        h = match(b)
        found |= h
        if not h:
            unmatched.append(b.strip()[:400])
    fj = glob.glob(os.path.join(out, "*.findings.json"))
    counts = json.load(open(fj[0], encoding="utf-8"))["counts"] if fj else {}
    # Labels again with the labeller as it is now (the run's findings.json keeps what it was then).
    relabel = F.analyze(text, repo=os.path.join(run, "repo"))["counts"]
    return {"run": os.path.basename(run), "answer": os.path.basename(ans), "chars": len(text),
            "findings": len(blocks), "defects_found": sorted(found), "n_found": len(found),
            "omissions_found": sum(1 for d in found if KEY[d]["kind"] == "omission"),
            "unmatched": unmatched, "labels": counts, "labels_now": relabel}


def main(dirs):
    rows = []
    for d in dirs:
        for run in sorted(glob.glob(os.path.join(d, "*-[0-9][0-9]"))):
            rows.append(score_run(run))
    print(json.dumps(rows, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
