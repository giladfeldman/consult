---
name: consult
description: Get a second opinion from another AI model on risky work (a change, a plan, a claim, an analysis) and bring back what it actually found. Use when the user says consult, second opinion, cross-check, verify with another model, ask another AI, or names Sonnet, Opus, Fable, Haiku, Sol, Luna, Codex or OpenCode. Runs the other model's own command-line tool read-only, proves it read the material, and reports seats that could not run instead of hiding them.
license: AGPL-3.0-only
---

# consult

SKILL_DIR: (not set by an installer; use the folder that contains this SKILL.md)

Every command below starts with `SKILL_DIR`. Replace it with the path on the `SKILL_DIR:` line
above (quote it; it may contain spaces). Use `python3` (or `python` on Windows), Python 3.9+.
No packages are needed.

## What this skill is for

It sends a written brief to one or more **other** models through their own command-line tools
(`claude`, `codex`, `opencode`), each in a read-only mode, and checks every answer before it counts:
a model tool can exit successfully having done nothing, which looks exactly like "reviewed
everything, found nothing". An answer counts only if the seat echoed a token planted in the brief
and, when you pass `--repo`, quoted lines from the files under review that it could not have guessed.

What leaves the computer: the brief, and the content of any file a seat opens, go to that seat's
provider under the user's own login with that tool, or to the gateway the user's own settings name.
The first time a seat would receive a brief,
consult stops and prints exactly that (exit 5). **Show the user the printed text and ask; only
re-run with `--allow-seat <name>` after the user agrees** (`--yes` also approves every substitute:
only when the user agreed to those too). Consent is remembered per seat.

## Rules that always hold

- **Consent comes from the user, in words, for the seat named.** A request for a second opinion is not consent:
  the user has not yet seen what would be sent and to whom.
- **If you cannot ask** (no question tool, a one-shot run such as `opencode run` or `claude -p`, or
  the question was cancelled), stop there: show the printed text, say what the user can reply, and
  never pass `--allow-seat` or `--yes` yourself.
- **If a seat is refused or stopped, report why**; never copy the files somewhere else to get past it,
  and never present your own review as the second opinion.

## Tiers (the calling agent counts as one model)

| tier | seats | when |
|---|---|---|
| **2** (default) | one other model, chosen from yours | every consult unless the user asks for more |
| **3** | two other models | the user asks for it, or a published number rides on the answer (offer it; do not run it unasked) |

Tell consult which model you are: `--caller opus` (or `sonnet`, `fable`, `haiku`, `sol`, `luna`, or a
model id). In OpenCode give your full model id, for example `--caller opencode/deepseek-v4.1-flash-free`:
the `free` seat then uses a different free model. Without it consult detects only the family (Claude Code or Codex) and labels the round
`CALLER-UNKNOWN`; a round where a seat is your own model is labelled `SAME-MODEL`, and one where every
seat is your own provider `SAME-FAMILY`. Report those labels to the user as given. Two seats from one
provider are "a second model", never "independent vendors".

## How to run one

1. **Write the brief to a NEW file for every round** (for example `brief-<topic>-2.md` for the
   second), never to a path an earlier round used: if that write does not land, consult sends the
   earlier brief and nothing says so. Say what to review, name the files by path, ask for each finding as
   `file:line` with the line quoted, and say "findings: 0" is a fine answer. The brief is most of the
   yield: [references/brief-craft.md](references/brief-craft.md).
2. **Do not change the files while it runs.** A moving tree is reviewing code that no longer exists.
3. **Run the round in the foreground** (a round takes minutes; seats run in parallel):
   ```
   python "SKILL_DIR/scripts/consult.py" round --brief <brief file> --out-dir <new folder> --repo <project root> --caller <your model> --effort <level> [--tier 3 | --seats a,b]
   ```
   **Effort is required.** `--effort` is `low`, `medium`, `high`, `xhigh`, `max`, or `default` (each
   tool's own), for every seat, or per seat: `--effort sonnet=xhigh,sol=high`. It changes how hard
   each model thinks, and so what it finds and what it costs. If the user did not say which level,
   **ask them before running** (one question; recommend `high` for a review, `xhigh` when a
   published number rides on it). Without a stated level consult does not start (exit 3).
   If it was interrupted, run the same command with `--resume`; answers to the same brief are kept.
4. **Read every answer in full** (`<out-dir>/01-<seat>.md` ...) and `ROUND.json`.
5. **Report what each seat found, including nothing, and every seat that could not run** (its reason
   is in `ROUND.json` and in a `.REFUSAL.txt` file). **Name each seat's model and effort level** as
   consult printed them (`ran: model sonnet, effort high (from --effort)`; for Codex also what the
   tool itself reported). Every finding is a claim to check against the code, not a fact.
6. **Evidence, not opinion (always on, every consult).** consult labels each finding by script
   (`<out-dir>/NN-<seat>.findings.json`): `QUOTE-VERIFIED` (a quote matched the file),
   `SEARCH-VERIFIED` (a `Searched:` line found nothing: an absence confirmed), `CHECK-PROPOSED` (a
   `Check:` step, which consult never runs, or a search it could not finish, `NOT SEARCHED: ...`: run
   it yourself before relying on it) or `OPINION`
   (`declared` with the model's reason, or `undeclared`, a format gap). Report each finding with
   its label; never present an OPINION or an unrun check as established, and never drop one
   either. There is no off switch: when you want an opinion, ask for it; the answer will say
   plainly that it is one.

Other commands: `roster` (who would run; sends each candidate a one-line connection test, or
nothing with `--no-probe`), `probe --seats a,b` (is each
tool signed in and answering), `run --seat s --brief f --out-dir d --effort <level>` (one seat), `health`, `config`
(which config files are in force), `--version`.

## Debate mode (when seats disagree on a factual claim)

`consult debate --frame <claims.json> --evidence <text file> [--evidence ...] --out-dir <new folder>`:
debaters (default Opus, Sonnet, Sol) answer numbered claims alone, a script checks every quote
against the evidence and strikes invented ones, they debate up to two rounds under neutral labels,
and a judge rules on what is still open. Offer it (do not run it unasked) when a tier-3 round on a
factual claim ends with seats disagreeing; state its cost first (`--dry-run` prints it, up to 11
calls by default). Then read `<out-dir>/REPORT.md`, present each claim under **Needs your decision**
to the user as one question with its options and the report's evidence, and record the answer with
`debate-decide`. Never present model consensus as ground truth, nor a position labelled OPINION
(no verified quote, thin reasoning, or no falsifier) as evidence. Full guide:
[references/debate.md](references/debate.md).

## Exit codes

| code | meaning | what to do |
|---|---|---|
| 0 | complete: every requested seat answered and passed the checks (each row's `proof` says what that rests on) | report |
| 2 | incomplete: fewer providers answered than asked | report what came back and what did not |
| 3 | not started: a precondition (missing or empty brief, no effort level stated, a file the brief names that a seat cannot read) | fix the cause it names; for effort, ask the user which level |
| 4 | not started: a requested seat is not signed in | tell the user the one login command; `--substitute-auth` uses the fallback instead |
| 5 | not started: consent needed for a seat | show the printed disclosure and ask; re-run with `--allow-seat` only after a yes; if you cannot ask, stop |
| 6 | complete, but a file the brief names got no planted line, so its reading is unproven (every answer is kept) | report it with the file names; findings about those files rest on no proof of reading |

## Rules

- **Exit 0 of a model tool is not evidence**; consult checks length, the planted token, the quoted
  lines and the tool's own error flags. Never report a seat as having reviewed something it did not.
- **A seat that could not run is reported, never skipped**, with its verbatim reason.
- **Read-only is enforced by each tool's flags** in `seats.json`, not by asking the model.
- If a seat is out of quota or crashed, consult substitutes the next seat on its ladder and says so;
  the round is labelled `DEGRADED` when that leaves fewer providers.

Details: seats and what each one can read: [references/seats.md](references/seats.md); answers that
look like a pass but are not: [references/false-greens.md](references/false-greens.md); refusal
verdicts: [references/refusals.md](references/refusals.md); flags and recovery:
[references/running.md](references/running.md); your own config file (seat choice, stricter
login rules, environment): [references/config.md](references/config.md).
