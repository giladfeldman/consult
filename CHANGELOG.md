# Changelog

## 1.2.0 - unreleased

- **Evidence, not opinion is always on**, for every consult (a review, a design question, a request
  for an opinion) and for debates. `--no-evidence-clause` is refused with the reason, and a config
  `evidence_clause` key is named as removed. Every finding gives evidence or says plainly that it
  has none.
- Labels say what was checked: `SUPPORTED` is now `QUOTE-VERIFIED`, `REPRODUCIBLE` is now
  `CHECK-PROPOSED` (never run by consult), `UNSUPPORTED` is now `OPINION`, split into `declared`
  (the finding says `No evidence available: <why>`) and `undeclared` (a format gap).
- New `SEARCH-VERIFIED`: a finding about something missing writes `Searched: "<text>" in <file or
  folder>`; the script runs the search over files inside the repository only, and the absence is
  confirmed when it finds nothing. A search that finds its text is struck.
- Debate positions follow the same rule (policy `debate-v2`): a verified `count` or the new `search`
  check is evidence like a verified quote; a position resting only on a proposed command is
  `CHECK-PROPOSED` and does not count until someone runs it; `no_evidence` declares an opinion.
- The evidence policy (name, version, rules) is recorded in `ROUND.json`, in every
  `findings.json` and on the first line of every report, so an old round can be read correctly.
- The clause is recognised by a marker, not by its heading: a brief that merely contains the words
  "Evidence, not opinion" no longer silently goes without the clause.
- Tests: the timeout and process-tree tests no longer fail on a slow machine (a child that has not
  started yet is retried, not read as a failed kill); the git fixture of the tracked-files test fails
  loudly when a git call fails, instead of carrying on with a broken repository.
- `dev/live_kill_check.ps1`: a live, headless check on Windows that a seat that runs past its time
  limit is stopped together with every process it started.
- Install matrix updated for this release (`tests/matrix/results.md`).
- **Answers stay private until the run ends.** Each answer (and REFUSAL file) is written to the
  round's staging folder in the state folder and moved into `--out-dir` when the run ends, however
  it ends, so a seat still running cannot read a finished peer's answer. A resume publishes what a
  killed run left staged; a fresh round archives it with the round it belongs to.
- consult warns when the state folder (which holds each round's answer key) is inside `--repo`,
  `--out-dir` or a folder the brief names.
- Consent is checked against the very environment the seat is launched with (built once in
  `dispatch` and in the connection test, not twice).
- `--yes` approves every substitute a round turns out to need, not only the first (rounds and
  debates); a seat still refused after approval stops the round instead of looping.
- A round that stops for consent or for the read check no longer archives the previous round first.
- `run_round`, `dispatch` and `probe` apply the config they are given, so a library caller that
  never loaded the config gets its own environment policy.
- Resume: a dropped substitute's request is asked again (not the substitute by name, which barred
  it from standing in); with no explicit request the default roster is kept and the dropped request
  added; a substitute now asked for by name answers its own request and the one it stood in for is
  asked again. Reconciliation reads the progress file once. After Ctrl-C the round waits up to 10 s
  for a seat already writing its answer.
- Project-settings guard follows each tool's own discovery, measured on this release's tools:
  OpenCode from the folder up to the drive root, the home folder included, and a `.opencode` folder
  counts unless it holds only the installer's `bin`; Codex only the trusted folders between the
  project root and the folder (an untrusted project, or settings above the project root, no longer
  stop the seat). The connection test is held to the same guard.
- Measured (2026-12-19, throwaway folder): without `--restricted`, a project `.claude/settings.json`
  `env` reached the Claude CLI (its hook saw the values; pointed at a closed port, the call never
  answered); with `--restricted` the same folder answered in 6 s and no hook ran. This is the
  positive control behind exempting `--restricted` Claude seats from the guard.
- Without a TOML reader (Python < 3.11), Codex's own top-level keys (`projects."x".trust_level = ...`)
  no longer make consent ask again.

## 1.1.0 - 2026-12-18

- Debate labels hardened after a cross-model review: two debaters answered by the same seat (a substitute) are never labelled consensus; an unsupported change of mind stays flagged when held in a later round; a position whose own count or calculation was struck by code is opinion; a malformed deterministic check is struck instead of aborting the debate; a damaged `decisions.json` is refused, not overwritten; a guard that never answered is not reported as a refusal; `--resume` no longer overwrites a kept seat's findings with an empty label.
- New `consult debate`: debaters answer numbered claims alone, then debate up to two rounds in
  fresh contexts under neutral labels; a script checks every quote against the evidence text
  (invented quotes are struck and recorded) and recomputes every calculation; a judge rules on
  what is still open, and code, not the judge, picks the outcome (evidence resolution, model
  consensus, preferred pair, needs a decision, deferred, blocked). A guard judge from another
  provider must concur when the judge sides only with its own provider's debaters. A preferred
  pair is always raised to the person as a preference with both sides' evidence. Report in
  `REPORT.md`, everything kept in `debate.json` and the per-stage briefs and answers.
- New `consult debate-decide`: records a person's decision, versioned and bound to the evidence
  hashes; refused when the evidence changed since the debate.
- A model-error ledger in the state folder (struck quotes, changes of mind, overruled verdicts),
  summarised per model in each debate report.
- New `debate` config object (`references/debate.md`); `preferred_pairs` is empty by default.
- Evidence, not opinion. Every round's brief now asks each model to give, per finding, `file:line`,
  a verbatim `> ` quote, `Why:`, `Wrong if:` and, when one exists, `Check:`. A script labels each
  finding `SUPPORTED` (a quote matches the file), `REPRODUCIBLE` (a check step, never run by
  consult) or `UNSUPPORTED` (opinion), flags struck quotes and missing reasoning or falsifier, and
  writes the labels to `NN-seat.findings.json` and `ROUND.json`. Findings are never dropped and the
  labels never change a seat's verdict. `--no-evidence-clause` skips the brief request.
- In a debate, a position with no verified quote, short reasoning, reasoning that names no verified
  evidence, or no falsifier is labelled OPINION, ranked below evidence, and never counts toward an
  outcome. New `deterministic_check` field: a `count` is checked by code, a `command` is listed for
  a person and never run. A preferred-pair outcome is labelled opinion-based in the report.
- A seat's CLI that echoes the brief into its error output no longer has a number or phrase from
  the brief (for example a line numbered `429`) read as a usage-limit refusal.
- Windows: a seat that times out is stopped through a job object holding its whole process tree,
  instead of `taskkill /T`, which took 13-14 s per call on a measured laptop. A 3 s timeout now
  returns in about 3 s (it took 25-36 s).

## 1.0.0 - 2026-12-11

First public release.

- Rounds against other models through their own command-line tools (`claude`, `codex`, `opencode`),
  each read-only, seats in parallel; answers count only with proof of reading (a planted token and
  verbatim quotes from the files the brief names).
- The other model is chosen from the calling model (`--caller`, or detected per family); rounds say
  `CALLER-UNKNOWN`, `SAME-MODEL` or `SAME-FAMILY` when that applies.
- Consent is asked once per model and destination (provider, tool and arguments) before anything
  is sent to it, the connection test included (`--allow-seat`, `--yes`).
- User config file laid over the shipped `seats.json` (merge rules in `references/config.md`);
  example stricter config in `examples/strict.json`.
- Child tools get an allow-listed environment; a config can strip names (such as API keys) from
  every seat.
- A timeout or Ctrl-C stops the tool and everything it started; output written before a timeout
  is kept when the tool closes its output within 30 seconds of being stopped.
- `--resume` reuses answers only for the same brief, config, version, `--repo` and unchanged
  named files; otherwise it starts fresh and keeps nothing from the earlier run. A reused answer
  must be byte-for-byte the file the round wrote, under the same round key, and stays credited
  to the request it answered.
- A seat is not sent when its tool would read the reviewed project's own settings file
  (`opencode.json`, `.codex/config.toml`), which can change where the brief goes.
- A tool's own failed final result is never graded from the text it wrote before failing.
- Each answer counts for one request: a substitute answers the seat it stood in for.
- Ctrl-C stops only that round's tools, starts no new one, and writes no row for a model stopped before it answered;
  another round or a connection test in the same process is unaffected.
- The proof-of-reading answer key (token and quotes) is kept in the state folder, never in the
  round folder the models can read; `ROUND.json` holds only a hash of the round token. Each model
  gets its own token and its own lines to quote, so one model's answer file cannot help another.
- An answer counts only when it reproduces more than half of its planted quotes (three are
  planted, from one file if the brief names only one, never a line the brief itself holds,
  and from more than one file when they were drawn from more than one);
  every `OK` row records in `proof` what it rests on, including how many files its quotes came
  from. A named file that gets no planted line (its usable lines are all in the brief, or held
  inside another planted line) is named in a warning, because reading it is not checked. The
  single-seat `run --repo` command plants the same quotes as a round. A model asked again on
  `--resume` gets a new token and new lines.
- Consent covers every setting that changes where a brief goes (command, probe command, injected
  settings, passed variables, tool location, what it may read, its working folder, and the
  gateway address and config the tool will actually be given, and what in OpenCode's and
  Codex's own user config files can route a request: Codex's parsed settings apart from its own
  bookkeeping tables, OpenCode's whole file with every file and variable it substitutes, read
  from the config folder the tool itself will be given) and is checked by the engine
  itself wherever it contacts a model, so `probe`, `roster` and `model_drift.py --probe-next`
  ask for it too.
- Installers for Linux/macOS (`install.sh`) and Windows (`install.ps1`) into Claude Code, Codex and
  OpenCode skill folders; updates move the previous copy to a backup folder, never delete.
