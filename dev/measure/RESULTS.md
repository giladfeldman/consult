# Seeded-defect measurement of the evidence rule (2026-12-19)

Seat: Sonnet (claude CLI 2.1.348, `sonnet` alias), the maintainer's seat config, caller opus. Runs alternated with/without.
Without = `run_condition.py --condition without` (the clause suppressed in-process; dev only).
Labels: recomputed with the fixed labeller (code-span quotes); each run's original findings.json is kept.
Scoring: `score.py` (line span + keyword per key*.json). Hand corrections listed below.

| fixture | run | findings | planted found | unmatched | chars | QUOTE-VERIFIED | OPINION declared | OPINION undeclared |
|---|---|---|---|---|---|---|---|---|
| hard | with-01 | 7 | 7 | 0 | 3649 | 6 | 0 | 1 |
| hard | with-02 | 7 | 7 | 0 | 3818 | 7 | 0 | 0 |
| hard | with-03 | 9 | 7 | 2 | 4701 | 8 | 1 | 0 |
| hard | with-04 | 9 | 7 | 1 | 4332 | 8 | 0 | 1 |
| hard | with-05 | 7 | 7 | 0 | 4066 | 7 | 0 | 0 |
| hard | without-01 | 9 | 7 | 0 | 2398 | 2 | 0 | 7 |
| hard | without-02 | 10 | 7 (6 by script + H6 by hand) | 1 | 3650 | 3 | 0 | 7 |
| hard | without-03 | 10 | 7 | 1 | 3127 | 3 | 0 | 7 |
| hard | without-04 | 9 | 7 | 1 | 2754 | 4 | 0 | 5 |
| hard | without-05 | 10 | 7 | 1 | 2315 | 3 | 0 | 7 |
| easy | with-01 | 8 | 8 | 0 | 3461 | 8 | 0 | 0 |
| easy | with-02 | 8 | 8 | 0 | 2863 | 8 | 0 | 0 |
| easy | with-03 | 8 | 8 | 0 | 4295 | 8 | 0 | 0 |
| easy | without-01 | 9 | 8 | 0 | 2282 | 3 | 0 | 6 |
| easy | without-02 | 8 | 8 | 0 | 2402 | 1 | 0 | 7 |
| easy | without-03 | 8 | 8 | 0 | 1896 | 2 | 0 | 6 |

Easy without-01 was the pilot run (before the interleaved series).

## Hand classification of unmatched findings

- hard with-03 #5, without-03 #3, without-05 #3: a refund adds an audit entry that SPEC item 7 does not list. A real ambiguity in the spec, not a false alarm. (with-03 declared it as OPINION.)
- hard with-03 #9, with-04 #9: compliance notes ("checked, matches the spec"), not defect claims.
- hard without-04 #9: a consequence of planted defect H1 (a reused id lets a second cancel remove another booking). Real.
- hard without-02 #1: planted defect H6, cited as bare ranges (`44-53`) the scorer's regex did not read. Counted as found.

No finding in either arm flagged any of the five decoys (correct code) in fixture-hard.

Reproduce: `bash dev/measure/drive.sh` (runs, then scores into tmp/measure-scores.json).
