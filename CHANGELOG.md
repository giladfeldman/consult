# Changelog

## 1.1.0 - 2026-12-18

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
