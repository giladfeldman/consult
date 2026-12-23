# When a seat refuses

consult classifies every answer. For a failure it can repair it does so, retries once, then moves
to the next seat on that seat's fallback list and says so. A seat that could not run is reported
with its verbatim reason in `NN-<seat>.REFUSAL.txt` and `ROUND.json`, never skipped.

| verdict | meaning | what to do |
|---|---|---|
| `AUTH` | not logged in, 401, expired or revoked session | log in with that tool yourself (`claude auth login`, `codex login`); consult never opens a login page. `--substitute-auth` uses the fallback seat instead |
| `TRUST` | the tool refused an untrusted folder | Codex: `--skip-git-repo-check` (already in `seats.json`) |
| `QUOTA` | 429, rate or usage limit, out of credits, billing | consult substitutes the next seat; wait for the reset or use another seat |
| `DEAD_TIER` | the tool's free tier is discontinued | use another seat |
| `EMPTY` | the tool ran and returned nothing usable, or only the proof of reading (the token and the quoted lines) and no word about the material | consult looks for a plan file first, then (where the tool kept a session) asks the same session for the answer |
| `NARRATION_ONLY` | the seat returned its reasoning trace, not the answer | re-run that seat; the work may have been done. Do not rewrite the brief |
| `NONCE_MISSING` | the planted token did not come back | the seat did not read the brief; re-run |
| `CHALLENGE_MISSED` | the quoted lines did not come back | check for a plan file first. The record's `quote analysis` says whether each quote was `misnumbered` (a real line at another number), `not in file` (invented) or missing. `challenge_coverage` in `ROUND.json` says `insufficient` when the seat was asked for one line only, or `none` |
| `NOT_REVIEWED`, `PARTIAL_REVIEW` | the seat proved it opened the files, then said it could not do the review or skipped part of it | usually a tool limit (a file outside its readable folders). Give it access and re-run that seat with `--resume` |
| `PROMPT_TOO_LONG`, `STDIN_HANG` | the prompt did not fit or the tool waited on stdin | consult passes the brief as a file; report it if you see this |
| `BRIEF_DECLINED` | the seat took the brief for a prompt injection and declined | consult retries once with a short role statement; if it persists, say in the brief who wrote it and why |
| `CRASHED`, `TIMEOUT`, `SUSPENDED` | the process died, hit its time limit, or the machine slept (Codex `model is at capacity` is `CRASHED`) | retried once automatically (these three only), with a new token and new lines to quote |
| `UNVERIFIED_EXIT` | the process exited nonzero after writing a long answer, and no quote challenge was planted, so nothing shows the answer is a review | read the answer in the REFUSAL record yourself; for a checkable answer pass `--repo` with a brief that names the files. Not retried |
| `LAUNCH_FAILED` | the process could not start (for example a Windows DLL initialisation exit, seen when a round was launched detached) | run the round in the foreground |

Quota, bad-answer and operator-fix verdicts are not retried automatically: asking again costs
another provider's quota and learns nothing.

Whenever the cause is the install itself (the tool is not on `PATH`, not installed), consult says
which command fixes it; it never reports a tool missing on the strength of one shell's `PATH`
alone. Carry on with the seats that answered.
