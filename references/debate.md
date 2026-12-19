# Debate mode (`consult debate`)

## Contents
<!-- md-toc: generated from this file's headings; edit the headings, not this list -->
- When to use it
- The frame file
- Running it
- What happens
- Outcomes
- The report
- Recording a decision
- The model-error ledger
- Configuration
- Limits

Added in v1.1. Several models debate a set of claims **from evidence**, aim for agreement, a judge
rules on what they cannot settle, and you get a report of what still needs a person's decision.

Contents: [When to use it](#when-to-use-it) · [The frame file](#the-frame-file) ·
[Running it](#running-it) · [What happens](#what-happens) · [Outcomes](#outcomes) ·
[The report](#the-report) · [Recording a decision](#recording-a-decision) ·
[Configuration](#configuration) · [Limits](#limits)

## When to use it

Use it when the answer to a factual question about a source matters (what a paper reports, whether
a number was computed right, which reading of a table is correct) and a single second opinion is
not enough, or when an ordinary tier-3 round ended with the seats disagreeing. It costs up to
`debaters x (1 + max_rounds) + judge + guard judge` answer calls (11 with the defaults), stated
before it starts. Never run it as a default.

## The frame file

A JSON file with the question and numbered claims. Each claim has its options and its stakes:
`critical` means a wrong answer could reach a publication or a user-visible number.

```json
{
  "question": "Did the replication reproduce the original effect?",
  "context": "Optional background the seats should know.",
  "claims": [
    {"id": "C1", "text": "Study 1 replicated the original effect.", "options": ["yes", "no"], "stakes": "critical"},
    {"id": "C2", "text": "The reported N excludes 12 participants.", "options": ["yes", "no", "cannot tell"], "stakes": "routine"}
  ]
}
```

Evidence files are UTF-8 text. Quotes are checked against that text, so a PDF is converted first
(for example `pdftotext -layout paper.pdf paper.txt`) and the `.txt` is passed. The whole pack is
inlined, with line numbers, into every brief (limit: `debate.max_evidence_chars`).

## Running it

```
python "SKILL_DIR/scripts/consult.py" debate --frame claims.json --evidence paper.txt --evidence supplement.md --out-dir <new folder> [--repo <dir>] [--dry-run] [--resume] [--yes]
```

`--dry-run` states the cost and writes the first-round brief without sending anything. `--resume`
reuses answers already given to the very same briefs in `--out-dir` (after a timeout or a failed
seat). Consent works as for a round (exit 5 until the user agrees).

Exit codes: 0 done; 2 done but at least one claim blocked (re-run with `--resume`); 3 not started
(frame, evidence or config problem; nothing was sent); 5 consent needed.

## What happens

1. **Independent round, blind.** Each debater answers every claim alone: verdict, verbatim quotes
   with evidence id and line, any arithmetic, confidence, what would change its mind.
2. **Evidence check, by code.** Each quote is matched against its source (normalised: case,
   whitespace, typographic quotes and dashes). A quote that is not in the source, or shorter than
   `min_quote_chars`, is **struck**: it no longer counts, the other seats are shown that it was
   struck, and it is recorded against that model. A real quote cited at the wrong line is kept, with
   the line corrected. Every calculation is recomputed (plain arithmetic only).
   **Evidence, not opinion (always on).** Each position is then classed by code. It is
   **evidence** only when it rests on something the script verified -- a quote, or a `count` or
   `search` check -- with `reasoning` of at least 40 characters that names that evidence id (`E1`,
   ...), and a `would_change_my_mind` of at least 20 characters. A position whose only basis is a
   `command` is **CHECK-PROPOSED**: shown, never run, and it does not count until someone runs it.
   Anything else is **OPINION**: `declared` when the position gives `no_evidence: "<why>"` (at least
   10 characters), `undeclared` (a format gap) when it does not. Opinions are kept, shown with the
   reason, ranked below evidence in every table, and never count toward any outcome. The
   `deterministic_check` is one of `count` (how often a text occurs in one evidence file; **code
   counts it** and strikes a wrong count), `search` (for a claim that something is missing:
   verified only when the text occurs zero times), `command` (recorded for a person to run;
   **consult never runs a model's command**, which would be a security risk), or `none` with a
   reason. A missing check is shown as missing in the report. Policy `debate-v2`; the report's
   first line names the evidence policy.
3. **Disagreement map.** A claim is settled when every debater answered validly, all agree, each
   cites verified evidence (a quote, or a count or search the script ran), each position is evidence rather than opinion, and none changed its
   mind without evidence. Each other claim becomes
   one precise question naming each side and its quoted lines.
4. **Debate, at most `max_rounds` rounds.** Each debater gets a fresh context with the evidence,
   every earlier answer under neutral labels (Seat A, B, C; model and vendor names are removed from
   the prose), and the questions. It concedes, listing in `changed_by` the verified quotes that
   changed its mind, or keeps its position and adds evidence. A change of verdict without a verified
   quote in `changed_by` is flagged as a possible deference and does not count toward agreement.
5. **Judge.** A separate seat, fresh context, `judge_effort`, rules on each open claim from the
   evidence. It returns flags; **code**, not the judge, picks the outcome.
6. **Self-preference guard.** When the judge's evidence ruling agrees only with debaters from the
   judge's own provider, against every debater from another provider, a guard judge from another
   provider rules independently. Unless it concurs, the claim goes to the person.

## Outcomes

| outcome | when | what it means |
|---|---|---|
| `evidence_resolution` | the judge quoted verified evidence that settles it (and the guard concurred when needed) | settled by evidence |
| `model_consensus` | every debater agrees and cites verified evidence | agreement, **not** ground truth |
| `preferred_pair` (**opinion-based**) | a configured pair agrees, every other debater holds one other verdict, the judge assessed the dissent and found no counter-evidence and no critical risk | **a preference**, raised to the person with both sides' evidence; never "confirmed" |
| `needs_decision` | critical, and neither evidence nor debate settled it (or the guard did not concur) | the person decides |
| `deferred` | routine, and not settled | listed, not escalated |
| `blocked` | a debater or the judge gave no valid answer (timeout, malformed, refused) | nothing was decided; re-run with `--resume` |

A three-way split never qualifies for the preferred pair. The pair rule is off unless
`debate.preferred_pairs` names one.

## The report

`<out-dir>/REPORT.md`: a summary table, then **Needs your decision** (each claim with why it comes to
the person, the provisional recommendation if any, what the disagreement is about, each side's
reasoning and verified evidence, and the judge's assessment of the dissent), then every claim with
its outcome, deciding evidence, a table of each seat's first and final verdict, every change of mind
and what caused it, dissent kept, and struck quotes. Last, each model's track record across all
debates (from the ledger below).

`<out-dir>/debate.json` holds everything machine-readable; every brief and every answer is kept
next to it (`stage1-brief-A.md`, `round1-answer-B.md`, `judge-brief.md`, ...), and each seat's full
round folder under `rounds/`.

## Recording a decision

```
python "SKILL_DIR/scripts/consult.py" debate-decide --out-dir <folder> --claim C1 --verdict no --note "why"
```

Decisions go to `<out-dir>/decisions.json`, versioned (a second decision on a claim is version 2;
nothing is overwritten) and bound to the run and the evidence hashes. If an evidence file changed
since the debate, the decision is refused: the debate no longer applies to that evidence.

## The model-error ledger

`<state folder>/model-errors.jsonl` gets one line per struck quote, change of mind (supported or
not), verdict overruled by evidence, and verdict overruled by a person's decision. Each report
summarises it per model, so later briefs can warn about known failure modes.

## Configuration

In your config overlay (see [config.md](config.md)), the `debate` object:

| key | default | meaning |
|---|---|---|
| `debaters` | `["opus", "sonnet", "sol"]` | 2-8 seats |
| `judge` | `"opus"` | the judging seat |
| `judge_effort` | `"max"` | the judge's reasoning effort (an effort level of its tool) |
| `guard_judge` | `"sol"` | must be another provider than the judge; `null` = the first debater from another provider |
| `max_rounds` | `2` | debate rounds after the first (0-3) |
| `preferred_pairs` | `[]` | e.g. `[["opus", "sol"]]` to turn the pair rule on |
| `min_quote_chars` | `12` | shorter quotes are struck |
| `max_evidence_chars` | `200000` | the evidence pack's size limit |

A seat that falls back to its substitute (quota, outage) is recorded as the model that really
answered; a pair or a guard is matched on that model, never on the one asked for.

## Limits

- Quote checking is exact matching after normalisation. A paraphrase is struck by design; a quote
  that joins words across a hyphenated line break may be struck too.
- The judge's flags are a model's judgement; the code only enforces what they allow.
- Model agreement, even after debate, is not ground truth and not human-coded gold.
