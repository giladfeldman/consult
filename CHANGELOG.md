# Changelog

## 1.2.2 - 2026-12-24

Five faults an audit found in 1.2.1, each fixed for every place it could occur. Please update.

- **consult no longer moves files it did not write.** A round started with `--out-dir` pointing at a
  folder with other files moved all of them into `_archive-01`, `.git` included. consult now lists
  the files it writes (`.consult-files.json`) and moves or replaces only those. When a file of yours has a name a
  round, a run or a debate needs, nothing is sent and the file is named. An answer you edited is
  archived, not overwritten, and `run` keeps the earlier answer. A folder from 1.2.1 or older has no such list, so
  consult leaves it as it is and asks for a new `--out-dir`, also with `--resume`. If 1.2.1 moved your files, they are
  all in the `_archive-NN` folder.
- **The consent text names where the brief goes.** It always said "your own login with that provider",
  also when an environment variable or a tool's settings sent the brief to a gateway. It now names that
  address, a proxy and the program that runs, and says so when it cannot tell. If your seat is redirected you are
  asked once more. A debate shows this text for a substitute model too, before it is approved with `--yes`. A
  program of the same name lying in the current folder is never run.
- **An answer with no review is refused.** The token and the quoted lines alone counted as a good
  answer. Short real answers ("No issues found.") still count.
- **Only your project's files are read when checking a quote.** A path with `..`, a full path or a link could
  point outside `--repo`, and a linked file outside it could supply the lines models are asked to quote.
- **`SEARCH-VERIFIED` means every file was searched.** Hidden folders, large files and binary files were skipped
  without a word. They are searched now. When something still cannot be, the finding is
  `CHECK-PROPOSED` and the summary says `NOT SEARCHED` and what. Compressed files (PDF, Office, zip) lying in a
  searched folder do not undo the result; the summary says how many were not searched.
- **A file Windows refuses for a moment is no longer taken for an empty or a changed one.** When another program (a
  virus scanner, a backup) held consult's log of earlier runs, a round's progress file or the consent file for an
  instant, earlier entries could be lost. consult now waits, and never writes over a file it could not open.
- **Two first runs at the same moment keep both entries.** Before consult's state folder existed, its lock could not
  be taken, and one run's line in the log of earlier runs could be lost.
- **An installed OpenCode is not mistaken for project settings.** OpenCode 1 writes a `.gitignore` and package files
  into `~/.opencode`, where its installer puts the program. After that, the free model was refused for every folder
  under the home folder. Agents, plugins and settings files in that folder still stop the send.
- **Paths with letters such as "ü" are read whole.** With a home folder like `/home/jürgen`, true quotes given with
  the full path were marked unverified.

## 1.2.1 - 2026-12-22

Fixes for people who work with a free model in OpenCode (found 2026-12-20 in a test under
student conditions).

- **Consent is the user's.** In a run with nobody to ask, an agent took the request itself as
  consent. The stop message (exit 5) and SKILL.md now say to ask, and to end the run when asking
  is not possible; the message names the free model that would receive the brief.
- **The `free` seat works in a project that has its own `opencode.json` or `.opencode`.** It was
  refused there, because such a file can send the brief elsewhere. It now starts in an empty
  temporary folder, where OpenCode does not read the project's settings, and opens the files by path.
- **The `free` seat avoids your own model.** With `--caller <your model id>` it takes another
  model from `free_models` in `seats.json`, and asks for consent for that one. The default is now
  `mimo-v2.6-flash-free` (was `deepseek-v4.1-flash-free`, the model many free users work with). A seat that still
  is the caller's model is labelled `SAME-MODEL`.
- **Findings written in bold are counted.** `**1. ...**`, `**1.** ...`, `Finding 1:` and a single
  `Finding:` were not recognised, so an answer with two correct findings was summed up as
  "0 finding(s)". Zero is now reported only for the line `findings: 0`, or for a plain
  "No issues found." in an answer that cites no line of a file. Anything else says
  `findings NOT COUNTED`: read the answer.
- **A finding that consult fails to count now shows.** Every model is asked to end its answer with
  `findings: <how many it reports>`. When that differs from what consult counted, the summary says
  `COUNT MISMATCH` and tells you to read the answer. When the numbers agree but counted
  items stand outside the findings section, which holds lines that were not counted, it says so: two
  numbered "checks passed" can otherwise stand in for two bulleted findings. For an answer that gives no
  count, consult looks for lines that cite a file line, carry a severity or start an item but are in none
  of the counted findings; it reports how many and lists them in `findings.json` (`unplaced`). With a
  count that agrees, it still names such a line when it opens with a severity. None of this changes a
  count or a label. The search for lines is the weakest check: replayed on 112 losses that review examples had caused in earlier
  versions, none was silent, but it also came up on 54 of 98 past answers (not sorted into false alarms
  and real ones), and it cannot see a lost line that has none of those marks.

And smaller ones:

- **Fixes from a cross-model review of this version.** `run` and `probe` take `--caller` too; the
  free seat never switches to a model your config forbids; without `--repo` it is told the folder
  consult was started in; `--resume` asks a seat again when its model has changed; "0 findings" is
  reported only when the answer says so about the whole of itself (a remark that one claim has no
  issues is not a zero); the lines a seat copies to prove it read the files are no longer
  counted as findings; `ROUND.json` says when an answer's findings were
  not counted (`evidence.unrecognised`) and which model the caller named (`caller_model`); your
  model is recognised in other spellings (`MiMo V2.6 Flash`); the consent file is not written while
  another run holds it, and a consent that could not be written is not reported as recorded; the consent message names the substitutes that `--yes` would approve as well.
- **Tool versions are documented, and an update never asks for consent again.** The version of each
  seat's command-line tool is kept in the consent record with a history of changes, and in every seat
  row of `ROUND.json`. A change prints one line, `claude 2.1.348 -> 2.1.354, consent carried over`.
  A changed provider, command or argument still asks.
- **A substitute that cannot run at the effort you asked for is skipped by name**
  (`SKIPPED_EFFORT`), before it is contacted, and the next one is tried. It used to end in `CRASHED`.
- **Two named files with the same content count as one.** A round no longer ends in exit 6 because
  the second of two identical files got no planted line.
- **`install.ps1` refuses a home folder whose name ends in a no-break space** (exit 2, nothing
  written). PowerShell drops that character in some calls, so the copy landed and the clean-up failed.

## 1.2.0 - 2026-12-20

- **Cross-model review of 1.2 (Sonnet, 2026-12-20), fixed before release.** Exit 6 is judged on
  the lines each answer was graded against, not the first draw (a transient retry draws new ones
  and could drop a file); Codex's start-up report is read before stderr is cut to its tail (a long
  run lost it, so a wrong effort went unflagged); a debate's guard judge outside the debaters needs
  a stated level; the debate warning about the judge's level now says the judge keeps
  `debate.judge_effort` (it said the reverse); a named file outside `--repo` counts as unchecked
  (exit 6); an effort spec naming no known seat, or an empty level, stops the run (exit 3), and
  config `effort` keys may be aliases.

- **Effort is explicit.** `round`, `run` and `debate` take `--effort` (`low`, `medium`, `high`,
  `xhigh`, `max`, or `default` for the tool's own; one level for every seat or `seat=level` pairs).
  A seat with no stated level from `--effort`, `CONSULT_EFFORT` or the config is not started
  (exit 3): a model's effort changes what it finds and what it costs, so nothing runs at a level
  nobody chose. A substitute runs at the level of the request it stands in for; a debate's judge
  keeps `debate.judge_effort`. Each seat's line, its ROUND.json row and its progress record give
  the model asked for, the level and its source; Codex's own start-up report (model, reasoning
  effort) is read back and a mismatch is a warning. Levels measured 2026-12-19: Claude 2.1.348 and
  Codex 0.179.0 take the same five; Claude ignores any other value with only a warning, so consult
  checks it first. The Codex list offered `minimal`, which both Codex models now refuse, and lacked
  `max`.
- **Proof of reading covers every file.** A correct quote is needed from every file lines were
  planted from (it was "at least two files", so a seat could skip one of three). One line is planted
  per file the brief names, up to 8. A file the brief names that gets no planted line (too short,
  or past the 8) ends the run with **exit 6**: the answers are kept and ROUND.json lists the file
  under `named_not_checked`. A file whose only planted line is misquoted stays unproven; the retry
  asks again with new lines.
- A seat that gets the brief on stdin (Codex) and passes on the token alone is labelled
  `brief token only, delivered, not read`: the token proves delivery, not reading.
- A preapproved seat is pinned on first use: what the name pointed at is recorded, and a changed
  destination asks for consent again.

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
- A quote wrapped in backticks (`` > `code` ``) is checked as the code inside. Before, the backticks
  were compared too, so a real, verbatim quote was struck and its finding labelled an opinion
  (found by the seeded-defect measurement; fixed for rounds and debates alike).
- Measured: what the evidence rule costs, on two seeded-defect files, 16 Sonnet runs with and
  without it (README, "What the rule costs"; harness and per-run results in `dev/measure/`).
- `model_drift.py --scan` reads a skip list from the config (`"model_drift": {"skip": [globs]}`), so
  folders that keep history (lessons, handoffs, run folders) can be left out; a malformed list is
  refused, not ignored.
- **Challenge and answer validation** (`tests/test_challenge_engine_20261219.py`, mutations CB1-CB30):
  - The quote challenge never plants a file named for keys, tokens, passwords, secrets or
    credentials, an `.env`-style file, a licence file, a licence boilerplate line, a line two files
    share, or a second file with the same content. The Verification section says it is the
    requester's own step and that its lines come from the files the brief names (a seat had refused
    the challenge as a prompt injection), and it names the engine version.
  - Each planted line is matched against its own span of the answer: one quote no longer satisfies
    two entries with the same text, or a line nested inside another.
  - A byte-order mark, zero-width character or soft hyphen in a planted line no longer refuses a
    verbatim quote (line 1 of a file saved with a BOM was unquotable).
  - A transient retry gets a fresh token derived from the round key and fresh lines; the lines it
    replaces are recorded so a resume never draws them again. The seat-role retry gets a new token.
  - New verdict `UNVERIFIED_EXIT`: a long answer after a nonzero exit with no challenge planted is no
    longer filed `CRASHED`. A failed exit is judged after the plan file is read, not on stdout alone.
  - A plan file linked into the plans folder from elsewhere is not adopted.
  - A plan file is read once: the text adopted is the text whose token was checked (it was
    opened a second time to adopt it, so a file rewritten in between was adopted unchecked).
    The session-resume recovery is graded against the first brief's token, which is the one its
    session was given; this is now stated and tested.
  - `ROUND.json`: each seat's `rc` and `challenge_coverage` (`none`, `insufficient`, `full`);
    `read_check` per seat; `brief` names `ROUND-BRIEF.md` in the round folder (it named a scratch copy
    deleted at exit), `brief_source` the original.
  - Readability preflight from each seat's argv and config: a `--restricted` argv, a seat that is not
    given the folders, a scratch working folder, or a seat handed the brief by path that cannot read it
    now stops the round before any seat is contacted, naming the paths.
  - The gate: a complete answer that cites `file, section`, quotes evidence with `> ` or is a markdown
    table is no longer `NARRATION_ONLY`; `file:line` is recognised for more extensions, in any case.
  - Refusals are read only from the tool's own stderr lines: the output of commands Codex ran and
    echoed is ignored. Codex `model is at capacity` is `CRASHED` (transient). json-stream takes the
    last full answer, not the longest of the last three events.
- Installers: when the new copy cannot be moved into place after the old one went to the
  backups, the old one is put back (or, if something else took the name meanwhile, the installer
  prints where the old one is) and the real reason is printed. The move into place is one
  no-merge rename, so a folder that appears at that moment is never written into.
- Installers: a backup folder name taken by someone else between the check and its creation no
  longer stops `install.ps1` with an error.
- Installers: the `CONSULT_TEST_TAKE_TARGET` test hook is gone from both installers; the tests
  inject that failure themselves.
- Installers: "opencode: uses the copy above" is printed only when that copy was really
  installed; otherwise OpenCode is reported NOT INSTALLED.
- Installers: a missing Python 3.9+ is now exit code 3 (was 0), and the "Restart the agent" line
  is not printed.
- Installers behave alike: `install.sh` accepts agent names in any case and never expands `*` in
  `--agents`; `install.ps1` accepts names separated by spaces; both record a relative `--home` /
  `-HomeDir` as an absolute `SKILL_DIR`; `install.ps1` counts hidden files and empty folders as a
  change; `install.sh` treats a dangling link at the target as a different skill, not a race.
- Windows: the Claude auth-status probe and `model_drift.py --probe-next` start a `.cmd`/`.ps1`
  shim through the same PowerShell launcher as a round (an npm-installed `.ps1`-only CLI failed
  the probe as "not signed in").
- `model_drift.py --probe-next` resolves Codex the way a round does (`path_hint` included) and
  asks for consent whatever runner it is given.
- A timed-out seat keeps what it wrote even when a process it started still holds the output
  pipe open (it was discarded); the report says the pipe was still open.
- Windows: a timed-out seat's process tree kill is confirmed, not assumed. After the job
  termination consult checks that the job is empty and stops any process still in it; the
  taskkill fallback takes a handle to every descendant first, checks taskkill's exit code and
  stops what is still running. Anything that could not be stopped is named in the seat's stderr.
- SKILL.md tells the agent to write every round's brief to a new file: in a clean-install test an
  agent reused the earlier path and the earlier brief was sent.
- Windows launcher matrix (`dev/launcher_matrix.py`, results in `tests/matrix/results.md`):
  `.exe`, `.cmd` and `.ps1` stubs, arguments with spaces, accents and `% & ^ "`, UTF-8 stdin and
  stderr with exit 0, run headless through consult's own launcher. Known limits it found, each
  logged to fix: cmd.exe re-parses `% & ^ "` in a `.cmd` shim's arguments; Windows PowerShell 5.1
  drops embedded double quotes when a `.ps1` shim calls its program; stdin through a shim arrives
  with CRLF line endings and one extra newline. PowerShell 7 was not run (not installed, and
  consult always starts Windows PowerShell).
- Windows script shims (an npm `.cmd` or `.ps1` in place of an `.exe`): stdin now reaches the
  shim byte for byte. It is inherited instead of piped through PowerShell, which had turned LF into
  CRLF and added a newline. An argument a shim would silently alter is refused before anything
  starts, naming the character: `% & ^ | < >`, a double quote or a line break through a `.cmd`
  (cmd.exe re-parses them), a double quote through a `.ps1` (Windows PowerShell 5.1 drops it).
  The launcher matrix (`dev/launcher_matrix.py`) now reads 32 PASS, 10 REFUSED, 0 FAIL.
- `model_drift --probe-next` applies the config's `forbidden` rules before contacting a seat, like
  every other command that contacts one.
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
  stop the seat). The connection test is held to the same guard. On Windows a Codex trust entry
  written with a forward slash or a trailing backslash is not read as trust, because Codex ignores
  it (measured on codex-cli 0.179.0; letter case does not matter to either).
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
