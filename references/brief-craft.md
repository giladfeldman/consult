# Writing the brief

## Contents
<!-- md-toc: generated from this file's headings; edit the headings, not this list -->
- Ask for the risk, not the file
- Brief the class, not only the fix
- Ask whether the thing should exist
- Unanimity is not evidence on facts nobody can observe
- Scope the whole surface, and say so
- Freeze the tree, pin the commit
- Captured data: date it and say what the system was doing
- Structure that works
- Evidence, not opinion: how each finding is labelled
- After the answers come back

The brief is most of the yield. The same seats on the same code return noise or nineteen
reproducible defects depending on what you ask.

## Ask for the risk, not the file

Not "review this code". Ask the question whose wrong answer is expensive: *can this return a WRONG
number rather than no number?* Five repairs sent to two seats with that question (2026-08-20) gave 14
and 9 findings, nineteen distinct defects in code with 74 passing tests, all reproduced locally.

Other framings that earn their tokens:

- "What did these fixes BREAK, or leave HALF-DONE?" (aimed at a round of repairs)
- "Try to REFUTE this conclusion. Default to refuted if uncertain."
- "Which claim in this document is false about what the code actually does?" (for docs and handoffs)
- A different lens per seat (correctness, security, does it reproduce) when a finding can fail in more
  than one way.

## Brief the class, not only the fix

State the mechanism of a bug in one general sentence ("a separator is read as part of the number"),
list the cases found so far and what they vary on (field, input shape, code path, output), and ask:
"Before judging the fix, find OTHER members of this class; say which you searched and which you did
not." A brief framed around the reported instance gets the instance back: in one project seventeen
rounds briefed on "borrowed sample sizes" all passed, while the same mechanism still bound a p-value
from an earlier clause of the same sentence. Briefed with the mechanism, the next round found five
mechanisms and about 40 sites. consult prints a `CLASS` reminder when a fix brief lacks this.

## Ask whether the thing should exist

A consult inherits the brief's premises. Three providers once produced a careful protocol and none
asked whether it should exist, because the brief did not invite the question. No gate can see this:
nothing was false. For any brief asking for a plan, design or recommendation, include:

```markdown
Before answering the questions below: should this thing exist at all? "Do nothing" and "delete it"
are allowed answers. If the premise is wrong, say so and stop.
```

That clause is not enough alone: seats can answer "yes, it should" while standing inside your frame.
Also invite an attack on the brief:

```markdown
What question should I have asked instead? Name the assumptions this brief treats as settled, and
say which of them you would attack. If both options are wrong, say so.
```

consult appends this second clause to the seats' copy of any design-style brief that lacks it, and
never edits your original (`--no-reframe` skips it).

## Unanimity is not evidence on facts nobody can observe

When all seats recommend the same mechanism, check whether they could verify it in your environment.
Agreement on a reasoning question is evidence; agreement on whether something runs on your machine is
shared training data. Add:

```markdown
For every mechanism you recommend, name the ONE measurement that would show it does not work in this
environment, and say whether you were able to make it. If not, mark it UNVERIFIED.
```

Before dispatch, consult prints an advisory checklist of the clauses a brief lacks (`--no-brief-check`
silences it); it never blocks a round.

## Scope the whole surface, and say so

A priority list is a licence to stop. A prompt that named about ten files and deprioritised the rest
left nine tools unreviewed. Prefer several scoped consults (one per stage or module) over one prompt
with a priority list, and re-run after fixes land: anything fixed after a consult is unreviewed.

## Freeze the tree, pin the commit

Commit first and change nothing while the round runs. Say `FROZEN, read-only` in the first line,
give the absolute root, and put the commit (`git rev-parse --short HEAD`) in the brief. Then:

```markdown
For every finding, quote the LINE YOU ARE CITING verbatim, immediately under the `file:line`. A
finding whose quotation does not match the file at that commit is discarded.
```

In a measured 34-claim round, both refuted claims were a seat quoting superseded text as current.
The quotation makes each claim checkable against the file.

## Captured data: date it and say what the system was doing

If the brief includes telemetry, a log excerpt, a config dump or an API response, state when it was
captured, what the system was doing, and what triggers a capture. A seat once correctly reported a
null field and correctly said it was unsure; the inference "never populated" was wrong because the
sample came from a session that had not yet done anything. A null in a sample is a fact about the
sample; whether it is a fact about the system depends on provenance only you can supply.

## Structure that works

```markdown
# Review: <one line: what this code decides and who is hurt by a wrong answer>

READ-ONLY. Do not edit, create or delete any file. Your final message IS the deliverable.

## What this does and why a wrong result is expensive
<2-4 sentences. Name the user-visible artifact a wrong value would reach.>

## The risk I care about
<the single question>

## The defect class   (any brief about a fix or a bug)
<the mechanism in one general sentence, members found so far, and the axes they vary on>

## Files to read
<absolute paths; say the files are UTF-8>

## Answer these, in order
1. ...

## How to answer
- Findings only; no summary of what the code does.
- Each finding, numbered: `file:line`; the line(s) it rests on, verbatim, on lines starting `> `;
  `Why:` the reasoning from that quote; `Wrong if:` what would show it wrong; `Check:` a command or
  test anyone can rerun, when one exists. A CONCRETE failure scenario (inputs -> wrong output).
- Treat comments and docstrings as claims to check against the code.
- "Findings: 0" is a legitimate answer. Say which sections you read and what you looked for.
- Rank by severity. Be concise.
- Another consultant is answering the same brief independently and you will not see their answer; do
  not soften toward a presumed consensus.
```

Do not write the verification token yourself; consult adds it to each seat's copy.

## Evidence, not opinion: how each finding is labelled

consult appends an "Evidence, not opinion" clause to every seat's copy of the brief and labels
every numbered finding **by script, not by a model**. It is always on, for every kind of consult
(owner's rule, 2026-12-19): `--no-evidence-clause` and a config `evidence_clause` key are refused
with the reason. Asking for an opinion is fine; the answer then says plainly that it is one.

| Label | What the script found |
|---|---|
| `QUOTE-VERIFIED` | at least one `> ` quote that matches the cited file (same normalised exact match as debate mode; a hit more than 3 lines from the cited line is flagged `quote_far_from_cited_line`) |
| `SEARCH-VERIFIED` | for a finding about something **missing**: every `Searched: "<exact text>" in <file or folder>` line was run by the script over the files inside `--repo` (or files and folders the brief names) and found nothing. In a git project a folder means its tracked and new files, hidden folders included; what git ignores is left out unless the line names it. A search that finds its text is struck (`search_found_hits`); a path outside the repository, through `..` or a link too, is never read |
| `CHECK-PROPOSED` | no verified quote or search, but a `Check:` / `Reproduce:` / `Test:` line with a real step (or a bare `Check:` followed by a fenced block; `none` or `n/a` is not a step). consult **never runs it**: running a model's command is a security risk. You or your agent run it. Also a `Searched:` line consult could not finish (`search_incomplete`): something in it was compressed, unreadable or too large, and the summary names it |
| `OPINION (declared)` | none of these, and the finding says `No evidence available: <why>` (at least 10 characters) |
| `OPINION (undeclared)` | none of these and no statement: flagged `format_gap` |

Opinions are kept and shown, never dropped. Flags on any finding: `struck_quote` (a `> ` quote not
found in the cited file; the finding can still be QUOTE-VERIFIED by another quote, and the round
line counts these), `search_found_hits`, `search_struck` (malformed, too short, or a path that does
not resolve), `quote_far_from_cited_line`, `no_reasoning` (no `Why:` of 40+ characters and little
prose), `no_falsifier` (no `Wrong if:`), `format_gap`. The labels go to `NN-seat.findings.json`
(with the policy) and to each seat's `evidence` row in `ROUND.json`; `ROUND.json` also carries
`evidence_policy` (its name, version, rules, and whether the clause was appended). They never
change a seat's verdict.

Text inside a fenced block is neither checked nor counted: put quotes on `> ` lines and searches on
their own `Searched:` line. Numbered items (`1.`, `### 1.`) are findings; without any, top-level
bullets are.

Limits, stated plainly: the match is exact after normalising case, spacing and typographic quotes,
so a paraphrase does not count; a quote only shows the line exists, not that the reasoning about it
is right; a search that finds nothing shows that exact text is absent, not that nothing equivalent
is there; and a real insight the model did not back is labelled OPINION. Read those too: the label
says what was checked, not what is true.

## After the answers come back

1. Read every answer in full ([running.md](running.md)).
2. Every finding is a hypothesis until reproduced, whether you would accept or reject it. Models
   are confidently wrong in both directions: a flagged bug reproduced exactly, while a model called a
   working option "questionable" and was simply wrong.
3. Never adjudicate a tool's defect with that same tool. "The tool cannot see it" is not "it is not
   there"; go to the primary source.
4. When two seats disagree, neither wins by authority. Reproduce the disputed claim. If it cannot be
   reproduced either way, make the behaviour explicit instead of picking a side.
5. Two models agreeing is evidence. Two models agreeing with you is weaker: they saw your framing.
6. Give every confirmed defect a regression test you watched fail first, and keep the brief and every
   answer with the change.
