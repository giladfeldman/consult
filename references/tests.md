# Tests

Run from the repository root (needs `pytest`; no model is called, nothing leaves the computer):

```
python -m pytest -q
```

Most test files are named after the date the failure they guard was first measured. Every
suite on disk is listed here (a test checks that the list is complete):

- `test_consult.py` - seat registry, alias resolution, launchers, roster and ladder mechanics
- `test_validate_output.py` - the answer checker: empty, refusal, quota, nonce and length rules
- `test_public_core_20261210.py` - config overlay, environment allow-list, caller-relative tiers,
  consent, resume binding, validator order, process-tree kill, state files
- `test_release_hardening_20261210.py` - the answer key kept out of the round folder, full proof
  for the review-gate bypass and for a failed process, consent per destination before any contact,
  fresh-means-fresh resume, every helper command in the cleaned environment, Ctrl-C, accented
  Windows account names
- `test_release_hardening_r3_20261210.py` - one token and one set of quotes per seat, no round token
  in any round file, more-than-half proof, the `proof` label, unknown exit status, echo of short or
  re-indented lines, stream `result` events and late errors kept, named folders bound by their
  files, `complete` counted per requested seat, consent on `probe`/`roster`/drift, per-seat drift
  environment, Ctrl-C in a parallel round, a script shim that sets no exit code
- `test_release_hardening_r4_20261210.py` - no seat starts or retries once a round is stopping,
  no kill of an exited process by its number, consent checked inside the engine and against the
  seat's effective gateway, a 128-bit round token, a seat run again on resume gets a new token
  and new lines, a resume never reuses an answer whose file is gone, challenge lines never taken
  from the brief and three quotes even from one file, implicit requests owed an answer, a
  stream's final result first, echo counted by characters, a shim that reports an error, and a
  regression check (never watched failing) for a shim path with brackets
- `test_release_hardening_r5_20261210.py` - stopping one round never blocks or kills another
  round or a probe, a stopped seat writes no row, a launcher's process group is still killed on
  POSIX after the launcher exits (run on Linux only), consent checked where the brief is sent
  and against every config selector, variable names without case, the working folder and an
  environment that cannot be built, quotes must cover more than one file when drawn from more
  than one, no two planted lines share the scored prefix, a re-run seat never gets its old lines
  back, an answered seat gets no lines after the fact, a resume reuses only an unchanged answer
  under the same key and keeps the request it answered, a brief handed back as a quoted list is
  an echo, a stream's error result is not the answer, a consent refusal and a token-only round
  say why
- `test_release_hardening_r6_20261210.py` - a project's own OpenCode or Codex settings stop the
  seat (a `--restricted` Claude seat reads none), POSIX variables differing only in case are
  both compared (Linux only), a planted line is never contained in another or scored by a
  prefix the brief holds, a tool's own failed result is never graded from interim text, one
  answer answers one request, a dropped answer is really asked again, a progress file with no
  key hash or taken over mid-round is not trusted, an answer finished before a stop is kept;
  round 7: the single-seat command reports a refused seat, settings above a linked project are
  found, a line inside another's tail is not planted with it, a tool's last result decides,
  and a probe token inside a CLI error is not a live seat
- `test_release_hardening_r8_20261210.py` - the single-seat command plants the same file
  challenge as a round, a named file left without a planted line is said, the proof says how
  many files its quotes covered, and an endpoint edited in OpenCode's or Codex's own config
  file needs new consent while an unrelated edit does not
- `test_release_hardening_r9_20261211.py` - consent sees a Codex URL changed inside a
  multi-line string, an OpenCode endpoint read from a `{file:...}` or `{env:...}`
  substitution, and the config folder the child is given rather than this process's; and
  without a TOML reader (Python < 3.11) Codex's own tables are skipped unless the file has a
  multi-line string, when the whole file decides
- `test_debate_20261218.py` - `consult debate` (v1.1) on stub seats: the evidence check, routing,
  the guard, the preferred pair, the report and the decisions
- `test_findings_evidence_20261218.py` - evidence, not opinion, in a round: each finding labelled
  by script (QUOTE-VERIFIED / CHECK-PROPOSED / OPINION), never dropped, a check step never run
- `test_evidence_rule_v2_20261219.py` - the 1.2 rule, always on: the off switch refused with the
  reason, SEARCH-VERIFIED absences (repo-only, every search must hold), declared and undeclared
  OPINION, the policy in ROUND.json, every findings.json and the report's first line
- `test_debate_evidence_v2_20261219.py` - the same rule for debate positions: a verified count or
  search is evidence, a proposed command is CHECK-PROPOSED and does not count, declared and
  undeclared OPINION, the policy line on the debate report
- `test_quote_code_span_20261219.py` - a quote wrapped in a Markdown code span is checked as the
  code inside, in rounds and in debates; an invented line in backticks is still struck
- `test_shim_args_stdin_20261219.py` - Windows script shims: stdin reaches a .cmd or .ps1 shim
  byte for byte (inherited, not piped), and an argument a shim would alter (% & ^ | < > quotes or a
  line break through .cmd, a quote through .ps1) is refused before anything starts
- `test_planfile_one_read_20261219.py` - plan-file recovery reads each candidate once and adopts
  the text whose token it checked; a plan file without this seat's token never supplies quotes;
  the session-resume recovery is graded against its own session's first token and challenge
- `test_owner_decisions_20261219.py` - 1.2 owner decisions: a quote from every planted file, one
  line per named file, exit 6 for a named file left unchecked, a stdin seat's token labelled
  delivered-not-read, a preapproved seat pinned on first use, and explicit effort (required, the
  measured levels, a substitute's inherited level, the judge's own, Codex's banner read back);
  mutations OD1-OD11
- `test_review_r1_20261220.py` - fixes from the cross-model review of 1.2: exit 6 from the lines
  each answer was graded on, Codex's banner read before stderr is cut, the guard judge's effort,
  the judge-effort warning, named files outside `--repo`, effort-spec typos and config aliases;
  mutations RV1-RV10
- `test_student_conditions_20261222.py` - the free seat in a folder with its own `opencode.json`,
  never the caller's own free model, and consent that only the user can give; mutations SC1-SC5
- `test_findings_layouts_20261222.py` - bold and worded findings are counted, an unknown layout is
  never "0 findings"; mutations FL1-FL3
- `test_small_debts_20261222.py` - tool versions kept beside the consent, a substitute without the
  stated effort skipped by name, identical named files, `install.ps1`'s home; mutations SD1-SD8
- `test_review_r1_20261222.py` - fixes from the cross-model review of 1.2.1: only a plainly said zero
  is zero, no switch to a forbidden model, a resume after the seat's model changed, the consent file
  written only under its lock, what `--yes` would add; mutations RW1-RW16
- `test_review_r2_20261222.py` - second review: the proof of reading is cut without losing a finding, a
  zero is about the whole answer, the caller's model in other spellings, lock takeover; mutations
  RX1-RX34
- `test_review_r3_20261222.py` - third review: no answer can hang a round, a zero under one topic, steps
  and `Finding:` fields, the lock's waits; mutations RY1-RY15
- `test_review_r4_20261222.py` - fourth review: copied lines in fences and quotes, a topic's verdict, a
  kept answer is read again for its record; mutations RZ1-RZ12
- `test_review_r5_20261222.py` - fifth review: a zero in prose is trusted only when no line is cited, a
  finding is never cut with the proof of reading, an unlisted caller id, a consent that was not written;
  mutations RU1-RU16
- `test_review_r6_20261222.py` - sixth review: only lines known to be the proof of reading are taken
  out, a step never takes the findings after it, a zero with a remark; mutations RT1-RT9
- `test_guards_20261222.py` - one probe for each guard of the findings reader and the consent lock that a
  later rule had come to hide
- `test_only_own_files_20261223.py` - a round, a run and a debate move and replace only files consult
  wrote: a project folder stays as it was, a user's file with a needed name stops the command before
  anything is sent, an edited answer is archived, folders of older versions are left as they are.
- `test_disclosure_20261223.py` - the consent text names the gateway, proxy and program, never a
  key; what cannot be determined is said; an old consent does not cover a redirection.
- `test_no_review_20261223.py` - the proof of reading alone is no answer; short real answers are.
- `test_paths_and_searches_20261223.py` - a cited path is read only in the project or where the
  brief pointed (`..`, absolute, links, network paths), and a search that left something out never
  confirms an absence.
- `test_unplaced_20261222.py` - the backstop: every finding of every review answer is left out of the count
  in turn and must raise the flag, and each answer gives its own count to compare; mutations BS1-BS37
- `test_drift_forbidden_20261219.py` - `model_drift --probe-next` never contacts a seat a
  `forbidden` rule names
- `test_model_drift_skip_20261219.py` - `model_drift --scan` honours the configured skip list (a
  file, a whole folder that is not even walked) and refuses a malformed list
- `test_round_state_20261219.py` - answers staged privately until the run ends, a warning when
  the state folder sits inside a folder the seats read, `--yes` approving every substitute, the
  engine applying its own config as a library, consent checked against the environment that is
  launched, a resume asking for the request (not the seat) again, one read at reconciliation,
  Ctrl-C waiting for a writer, nothing archived for a round that did not start, each tool's own
  project-settings discovery (Codex trust and project root, OpenCode up to the drive root) and
  Codex's top-level own keys without a TOML reader
- `test_brief_echo_20261218.py` - a refusal word the seat's CLI echoes back from the brief is not a
  refusal, while the CLI's own refusal line still is
- `test_challenge_engine_20261219.py` - the quote challenge and answer gate of 1.2: no secret-shaped,
  licence, shared or duplicate-file lines; one span per planted line; invisible characters; a
  retry's fresh token and lines; `UNVERIFIED_EXIT`; coverage, `rc`, kept brief and `read_check` in
  ROUND.json; the readability preflight; complete non-list answers; echoed command output in stderr
- `test_job_kill_20261218.py` - on Windows a timed-out seat's whole tree is stopped through a job
  object, and a child that cannot be resumed is reported, never left hanging
- `test_round_20260822.py`, `test_round2_20260822.py`, `test_round3_20260822.py` - round
  orchestration and the proof-of-reading challenge
- `test_resilience.py` - retries, sleep detection, quick mode
- `test_launch_20260825.py` - a tool that could not start is reported as such
- `test_narration_20260825.py` - narration that is not a review
- `test_usagescan_20260825.py` - usage-limit messages inside answers
- `test_planfile_challenge_20260825.py` - answers recovered from plan files
- `test_manifest_20260825.py` - `ROUND.json` matches what was resumed
- `test_blockedsince_20260827.py` - blocked-seat bookkeeping
- `test_challenge_length_20260827.py`, `test_challenge_venv_20260827.py`,
  `test_challenge_tracked_only_20260828.py` - where challenge lines may come from
- `test_archiver_named_files_20260924.py` - the round folder archiver keeps files the brief names
- `test_challenge_analysis_20260924.py` - the side analysis of near-miss quotes
- `test_collect_20260924.py` - every test file collects
- `test_killed_seat_20260924.py` - a killed seat is not a quota failure
- `test_refusal_evidence_20260924.py` - refusals are recorded verbatim
- `test_auth_probe_20260925.py` - the login check under `policy.claude_auth: "subscription"`
- `test_resume_merge_20260928.py` - resume keeps answers already given
- `test_auth_gate_20261001.py` - a requested seat that is not signed in stops the round
- `test_declared_coverage_20261001.py` - a seat that says it did not review is not counted
- `test_student_conditions_20261222.py` - a free model as the caller, a project with its own OpenCode
  settings, and a run where nobody can be asked for consent.
- `test_findings_layouts_20261222.py` - each numbering layout is counted; an unknown one is never "0 findings".
- `test_free_seat_20261006.py` - the OpenCode seat
- `test_brief_declined_20261008.py` - a brief declined as a suspected prompt injection
- `test_effort_20261102.py` - reasoning-effort flags
- `test_google_cli_forbidden_20261112.py` - Google CLIs are refused
- `test_install.py` - the installers (Linux/macOS shell and Windows PowerShell)
- `test_install_hardening_20261219.py` - 1.2 installer fixes, every failure injected from the test
  side: the previous copy put back when the new one cannot be moved into place, a name taken at
  the move never nested into (even for a moment) and the backup path named, a backup name taken
  between check and create, no environment-variable hook in the shipped installers, OpenCode
  pointed only at a copy that landed, exit 3 without Python, and the two installers agreeing on
  agent names, globs, a relative home, empty folders, hidden files and a dangling link; SKILL.md's
  one-new-brief-file-per-round rule
- `test_launch_kill_20261219.py` - 1.2: every seat launch (round, PONG probe, auth-status probe,
  model_drift) through the one launcher that runs .cmd/.ps1/.bat shims through PowerShell;
  model_drift resolving codex as a seat and asking consent for any runner; output written before
  a timeout kept when a pipe never closes; a Windows tree kill confirmed (job and taskkill paths)
  and what could not be stopped reported
- `dev/launcher_matrix.py` (a dev script, not a suite) - the Windows launcher matrix; its last
  run is recorded in `tests/matrix/results.md`

## Mutation guards

`bash dev/mutate.sh --all` is the check: in a scratch copy it tries to break each of the 633 guards,
one at a time, and confirms that the matching suite fails. A guard whose suite stays green is a check nothing tests.
A suite that freezes is stopped after 600 seconds (`CONSULT_MUTATE_LIMIT`) and reported as `caught by
time limit`; unbroken, it must pass in half that time.
