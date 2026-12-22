# Seats: how each model is reached, what it can read, what breaks

## Contents
<!-- md-toc: generated from this file's headings; edit the headings, not this list -->
- Why more than one provider
- What each seat can read
- Anthropic: the `claude` tool
- OpenAI: the `codex` tool
- Free models: the `opencode` tool
- What consult will not drive
- Probing

`seats.json` is the machine-readable source of truth; this file explains it. Every command line
in `seats.json` was run and checked on the date in its `measured_on` field. Change one only after
re-probing it and updating that date. Your own settings go in a separate config file, never in
`seats.json` ([config.md](config.md)).

## Why more than one provider

Models from different providers find different kinds of defect. On one frozen diff (2026-08-20),
three seats from three providers found 14, 9 and 15 defects with only six overlaps among 34
distinct ones; two of the three seats would have missed 13 of the third's 15. That is why the
roster counts **providers**, not models. Two seats from one provider are "a second model", not
"independent vendors".

## What each seat can read

| seat | tool | can read |
|---|---|---|
| sonnet, opus, fable, haiku | `claude` | only the `--repo` folder, the brief's folder, and the folders of files the brief names outside `--repo` (consult passes each with `--add-dir`) |
| sol, luna | `codex exec --sandbox read-only` | the sandbox blocks writes; reads were measured on 2026-12-10 to reach files **outside** its folder too |
| free | `opencode` | anywhere on the machine |

Send only what you are willing to show the seat's provider. The first use of each seat asks for
your consent and prints exactly what is sent (exit 5).

## Anthropic: the `claude` tool

```
claude --restricted --tools Read,Grep,Glob --disable-slash-commands --print \
       --model <alias> --permission-mode plan --strict-mcp-config "<one-line prompt>"
```

- `--permission-mode plan` is load-bearing. Without it file reads are blocked and `--print` returns
  an empty string with exit 0, which looks like "reviewed, found nothing".
- `--tools Read,Grep,Glob` and `--restricted --disable-slash-commands` drop every other tool, and
  skip user and project settings, hooks, memory and skill listings. Measured 2026-09-24: a trivial
  prompt cost about 83,000 input tokens and 110 s with the default setup, about 10,300 and 22 s
  with these flags. `--restricted` also confines reads to the working folder plus each `--add-dir`.
- Models are the aliases `sonnet`, `opus`, `fable`, `haiku`; the tool resolves each to its newest
  version. Never pin a dated id (the fable probe uses a fixed id only to check liveness).
- The prompt is a one-line pointer to the brief's absolute path. Long prompts on stdin or in argv
  made Claude return a false green or fail with `Argument list too long` (measured 2026-08-21).
- **Plan files.** In plan mode a Claude seat sometimes writes its real report to
  a `<name>.md` file in Claude Code's plans folder and prints a short summary. consult recovers such a file only if it
  was written after the run began and contains that seat's own token.
- **Login.** Liveness is `claude auth status`, which makes no model call, so a seat starts as
  "auth-checked only" until it answers a real brief. The shipped default (`policy.claude_auth:
  "any"`) accepts any login the `claude` tool accepts. Setting it to `"subscription"` (see
  [`examples/strict.json`](../examples/strict.json)) accepts only a subscription login and refuses
  an API key, an auth token, or a base URL that is not Anthropic's.
- **Environment.** A seat starts with an allow-list of your environment, not a copy, so keys for
  unrelated services never reach it. `pass_env` in `seats.json` names what each tool needs;
  `env.allow` and `env.strip` in your config adjust it.
- **Windows token trap.** `claude setup-token` stores `CLAUDE_CODE_OAUTH_TOKEN` at user scope; a
  shell opened before that does not see it and `claude` answers 401. If PowerShell sees the
  variable and your shell does not, restart the shell. It is not an expired token.
- **Effort.** consult adds `--effort <level>`: `low`, `medium`, `high`, `xhigh` or `max`
  (claude 2.1.348, measured 2026-12-19). `claude` ignores an unknown level with only a warning
  and exit 0, so consult checks the level itself before running. The answer does not echo the
  level back, so ROUND.json records the level consult passed, not one the tool confirmed.

## OpenAI: the `codex` tool

```
codex exec --sandbox read-only --skip-git-repo-check -m <model> -   < brief
```

- `--sandbox read-only` is required. A user's `~/.codex/config.toml` may grant full write access,
  and a bare `codex exec` would then be able to change files.
- `--skip-git-repo-check` is required outside a git repository; otherwise Codex prints `Not inside
  a trusted directory` and exits 0.
- **The brief goes on stdin** (the trailing `-`). Measured 2026-08-22: Codex refused a brief file
  outside its workspace, and `--add-dir` did not help (it grants write access, not read access).
  This is the one seat that takes the brief on stdin.
- Model ids are pinned, in `seats.json` only. `scripts/model_drift.py` reports when a newer
  one exists; an account without access gets HTTP 400 "model is not supported". Its live
  `--probe-next` check sends a short prompt to each Codex seat, so it asks for the same consent
  as a round, resolves the CLI the way a round does and starts it through the same launcher.
- Sol and Luna share one account quota, so swapping one for the other changes the model, not the
  wall you hit.
- **Effort.** consult adds `-c model_reasoning_effort=<level>`: `low`, `medium`, `high`, `xhigh`
  or `max` (codex-cli 0.179.0, measured 2026-12-19; an unknown level fails with exit 1; the
  tool's own default is `medium`). Codex prints the model and effort it ran at on stderr;
  consult records both and warns when they differ from what it asked for.
- On Windows Codex can garble accented characters when it opens a file and then report every one as
  a finding. Say in the brief that files are UTF-8 and that garbled text is its own decode error.

## Free models: the `opencode` tool

The `free` seat runs `opencode run --agent plan` with a free model. It is **named-only**: never in a
default roster, tier or fallback list. Free models change often and are rate-limited per network.
OpenCode reads anywhere, and takes its folder from `$PWD`, which consult sets to an empty temporary
folder: a project's own `opencode.json` or `.opencode` could send the brief elsewhere, so the seat
never starts inside the project; its copy of the brief names the project folder. When `--caller` is
the seat's own model, it uses the next one in `free_models` (`seats.json`) and asks for consent for it. Its provider is
"varies", so it earns no independence slot. Measured 2026-10-05; re-probe before relying on it. consult cannot set its effort, so it takes
only `default` (for example `--effort high,free=default`).

## What consult will not drive

- **Google's command-line tools** (`agy`, `gemini`, `antigravity`). Google's terms forbid
  third-party software from using those logins, so `seats.json` marks them forbidden and any seat
  on them refuses to load.
- **A Claude model through another tool's gateway** (for example Claude via OpenCode): the gateway
  bills it. Use the `claude` seats.

## Probing

`consult.py probe --seats sonnet,sol` asks each seat for a random token and requires it back.
A reply proves the tool answers; it does not prove the seat can read your files. Only a token
planted inside the brief and echoed back, plus quoted lines from the files, proves that
([false-greens.md](false-greens.md)). Probe before a long round rather than finding a dead seat
at the end.
