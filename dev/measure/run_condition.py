"""Seeded-defect measurement of the evidence rule (consult 1.2, owner point 6, 2026-12-19).

DEV ONLY. Runs ordinary rounds on dev/measure/fixture with the evidence clause (the shipped
behaviour, condition "with") or with the clause suppressed in this process only ("without").
The suppression is a measurement control, not a user switch: it lives here, patches one function
in memory, and is never reachable from the consult command.

  python dev/measure/run_condition.py --condition with|without --runs N --out DIR [--seat sonnet]
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import consult  # noqa: E402
import findings as F  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--condition", choices=("with", "without"), required=True)
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seat", default="sonnet")
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--fixture", default="fixture", choices=("fixture", "fixture-hard"))
    a = ap.parse_args()
    if a.condition == "without":
        F.ensure_evidence_clause = lambda path: False  # control arm only, this process only
    rcs = []
    for i in range(a.start, a.start + a.runs):
        run = os.path.join(os.path.abspath(a.out), "%s-%02d" % (a.condition, i))
        if os.path.exists(os.path.join(run, "out", "ROUND.json")):
            print("skip %s (done)" % run)
            continue
        repo = os.path.join(run, "repo")
        os.makedirs(run, exist_ok=True)
        if not os.path.isdir(repo):
            shutil.copytree(os.path.join(HERE, a.fixture), repo)
        with open(os.path.join(run, "MEASUREMENT.txt"), "w", encoding="utf-8") as fh:
            fh.write("condition=%s seat=%s (dev measurement; in the 'without' arm ROUND.json's clause "
                     "field is not meaningful: the clause was suppressed in-process)\n" % (a.condition, a.seat))
        brief = os.path.join(run, "brief.md")
        shutil.copyfile(os.path.join(HERE, "brief.md" if a.fixture == "fixture" else "brief-hard.md"), brief)
        rc = consult.main(["round", "--brief", brief, "--out-dir", os.path.join(run, "out"),
                           "--seats", a.seat, "--repo", repo, "--no-reframe", "--no-brief-check"])
        print("run %s rc=%s" % (run, rc))
        rcs.append(rc)
    return 0 if all(r == 0 for r in rcs) else 1


if __name__ == "__main__":
    sys.exit(main())
