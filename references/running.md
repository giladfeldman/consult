# Running a round

## Contents
<!-- md-toc: generated from this file's headings; edit the headings, not this list -->
- 1. Write the brief to a file
- 2. Freeze the tree
- 3. Run it, in the foreground
- Other commands
- Interruptions
- 4. Read every answer in full
- 5. Report

## 1. Write the brief to a file

The brief is most of the yield: [brief-craft.md](brief-craft.md). Put it in a file, never on a
command line. Seats receive a one-line pointer to the file's absolute path (Codex gets the brief on
stdin, see [seats.md](seats.md)). The brief may live inside `--out-dir`; consult works from a scratch
copy and leaves your original in place.

Use a new file for every round (and a new `--out-dir`). An agent that writes round 2's brief over
round 1's path, and whose write does not land, sends round 1's brief again with nothing to say so;
this happened in a clean-install test.

consult plants a per-seat token in its copy of the brief, so the token appears only in the file the
seat must open. If you pass `--repo`, it also plants two lines (45 to 400 characters) taken at random from the
files under review and asks for them back verbatim. See [false-greens.md](false-greens.md).

## 2. Freeze the tree

Commit first and change nothing while the round runs. A seat reading a tree that moves under it
reviews code that no longer exists, and anything you fix afterwards is unreviewed.

## 3. Run it, in the foreground

```
python consult.py round --brief <abs path> --out-dir <round dir> --repo <project root> --caller <your model> --effort <level>
```

Add `--seats sonnet,sol` to name seats (aliases such as `codex` or `claude sonnet` resolve), or
`--tier 3` for two other models. `--quick` is the same as the default (one other model).

`--effort` is required: `low`, `medium`, `high`, `xhigh`, `max` or `default` (the tool's own) for
every seat, or per seat (`sonnet=xhigh,sol=high`). A substitute runs at the level asked for the seat
it stands in for. Each seat's line, ROUND.json and the seat's row say the model asked for, the
level and where it came from; for Codex, the model and level the tool itself reported are read back
and a mismatch is a warning. Measured 2026-12-19: Claude ignores an unknown level with only a
warning, so consult checks the level before anything starts; a seat name or alias it does not know
in `--effort`, `CONSULT_EFFORT` or the config, or an empty level, also stops the run (exit 3). A
debate's guard judge needs a level like the debaters; the judge keeps `debate.judge_effort`.
The short liveness check before a round (`probe`) asks for one word at the tool's own effort: it
is not a consult and its answer is never graded or reported.

**Do not run a round detached or in the background.** Measured 2026-08-25 on Windows: launched
detached, two of three seats died identically (exit 3221225794, 0 characters, empty stderr, both at
59.8 s) and the retry died too. The same seat in the foreground then answered in 21 s. The tools
need a normal parent process. The failure looks like a multi-vendor outage; identical failure times
across different providers point at the launcher, not the providers.

**If your shell tool caps a foreground command** (some agent harnesses stop at 10 minutes, and a
round can take 12 to 16), do not background it: re-run the same command with `--resume`.
`--resume` keeps every seat that already answered, reuses the round's tokens and quotes, and re-runs
only the rest. An answer whose file is missing or changed is dropped and its request (the seat it
stood in for, if it was a substitute) is asked again. A substitute you now ask for by name answers
its own request, and the request it stood in for is asked again. A wall-clock cap then costs one seat, not the round. A run that ends near exactly
600 s is that cap, not a provider.

**`--out-dir` may hold your own files; consult touches only what it wrote.** It lists each file it
writes, with a checksum, in `.consult-files.json` there. A new round moves the listed files of the
earlier one into `_archive-NN/` (once every seat is approved and the round can start; a round that
stops for consent or a read check archives nothing). An answer you edited is archived too, never
overwritten. A file consult did not write stays where it is; when it has a name the round needs
(`01-sonnet.md`, `ROUND.json`), nothing is sent and consult names the file. `run`, `debate` and
`--resume` follow the same rule. A folder made before 1.2.2 has no
list: consult leaves it as it is and asks for a new `--out-dir`.

## Other commands

| command | what it does |
|---|---|
| `roster [--tier N] [--no-probe]` | who would run, after a one-line connection test to each candidate (`--no-probe`: none) |
| `probe --seats a,b` | is each tool signed in and answering |
| `run --seat s --brief f --out-dir d --effort <level> [--repo r]` | one seat, same checks as a round (a different code path from `round`; do not use it to test a failed round) |
| `health` | the advisory ledger of recent seat outcomes (it only orders fallbacks; it never marks a seat unavailable) |
| `config` | which config files are in force, and the merged result ([config.md](config.md)) |

Shared flags: `--caller` (also `$CONSULT_CALLER`), `--allow-seat NAME` and `--yes` (record consent
after you have seen the disclosure; `--yes` approves every substitute the round turns out to need), `--substitute-auth` (use the fallback when a requested seat is
not logged in), `--no-reframe`, `--no-brief-check`.

Exit codes: 0 complete, 2 incomplete (fewer providers than asked), 3 precondition failed (including
no effort level stated), 4 login needed, 5 consent needed, 6 complete but a file the brief names got
no planted line, so reading it is unproven (`named_not_checked` in ROUND.json; answers kept).
Lines are planted only from files inside `--repo`, so a named file outside it (or any named file
when there is no `--repo`) counts, unless it is byte for byte the same as a checked one; and it is judged on the lines each answer was actually
graded against (a retry draws new ones). A precondition failure prints `ROUND NOT STARTED`; it is never a model or
quota problem.

## Interruptions

Each answer is written the moment it arrives, into the round's staging folder in the state folder,
and moved into `--out-dir` when the run ends (however it ends), so a seat still working cannot read
a finished peer's answer. A closed lid, a power cut or Ctrl-C costs at most the seat still running;
`--resume` picks up the rest, including answers a killed run left staged. After Ctrl-C the round
waits up to 10 s for a seat already writing its answer. A seat that never got to answer (a crash, a time
limit, a sleeping machine) is retried once automatically. A quota wall or a bad answer is not.
The pre-round probe is also retried once, since a 30-second network drop cost a whole provider
(2026-08-25).

## 4. Read every answer in full

`wc -c` each file and read all of it, not the first screen; a long review can hide its worst
finding at the end. When a round is large and your own context is tight, have a subagent triage
it with this instruction, and read at tier 2 (one review) yourself:

> For each finding, state it in one line with `file:line`, then say whether you REPRODUCED it,
> REFUTED it, or could not test it, and how. Do not fix anything. If a test you wrote to check a
> finding did not actually exercise it, say so and leave the finding OPEN.

The last sentence matters: a finding rejected by a test that never touched the case is a wrong
reject, and it is invisible.

## 5. Report

The round folder holds `NN-<seat>.md` per answering seat, `NN-<seat>.REFUSAL.txt` for each seat that
produced no review (verbatim), `ROUND-BRIEF.md` (the brief exactly as the seats got it, without the
token and the lines to quote; `ROUND.json`'s `brief` names it) and `ROUND.json`. Each seat row
records its exit code (`rc`) and `challenge_coverage`; `read_check` records what each seat could read.
Before any seat is contacted, consult checks that every path the brief names (and the planted brief
itself, for a seat given it by path) lies inside what each seat's argv and config let it read; a
seat that cannot read one stops the round with the paths named. Report what each seat found, including nothing, and
every seat that could not run. Keep the folder: the next reader needs what was asked as well as what
came back. Failures and their repairs: [refusals.md](refusals.md).
