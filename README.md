# consult

An agent skill that gets a **second opinion from another AI model** on work your agent just did
(a code change, an analysis plan, a calculation, a claim) and brings back what that model actually
found. It works in **Claude Code**, **Codex** and **OpenCode** (one copy, the Agent Skills format).

Why a skill for this: the other model's command-line tool can finish "successfully" having read
nothing and reviewed nothing, which looks exactly like "checked everything, found no problems".
consult only counts an answer when the other model proves it read the material: it must repeat a
random token hidden in the request and quote lines from the files under review that it could not
have guessed. A model that could not run is reported with its reason, never silently skipped.

## Quick start

**1. Check you have Python 3.9 or newer.** Open a terminal (on Windows: PowerShell) and type
`python --version` (`python3 --version` on macOS). If it is missing or older, install it from
[python.org](https://www.python.org/downloads/).

**2. Have at least one other model's command-line tool, signed in.** consult calls these tools on
your computer, under your own accounts. The first time, it shows you where the brief goes and which
program sends it, and waits for your yes; if your settings send it to another address (a company
gateway, say), the text names that address:

| tool | models | get it |
|---|---|---|
| `claude` (Claude Code) | Sonnet, Opus, Fable, Haiku | [Claude Code](https://code.claude.com/docs) |
| `codex` (Codex CLI) | Sol, Luna | [Codex](https://developers.openai.com/codex) |
| `opencode` | a free model, only when you ask for it by name | [OpenCode](https://opencode.ai) |

"Other" matters: if you work in Claude Code with Opus, consult asks a model from another company
when you have its tool (Sol, through Codex), and otherwise Sonnet; ask for two opinions and it asks
both. If you work in Codex, it asks a Claude model.

**3. Get consult.** Click **Code → Download ZIP** on this page and unzip it, or, if you use git:

```bash
git clone https://github.com/giladfeldman/consult.git
```

**4. Run the installer** from inside the `consult` folder. Windows (PowerShell):

```powershell
cd consult
powershell -ExecutionPolicy Bypass -File install.ps1
```

macOS or Linux:

```bash
cd consult
bash install.sh
```

It finds which agents you have, copies the skill to each, and lists the model tools it found. It
exits 0 when everything is in place, 1 when an agent's copy could not be installed (it says why;
an earlier copy is put back or its backup folder is named), and 3 when the skill is installed but
Python 3.9 or newer was not found.

**5. Restart your agent** and ask, for example:

> Consult another model on the change you just made to the analysis script.

The first time a model would receive a request, consult stops and the agent shows you exactly what
would be sent where (see [What leaves your computer](#what-leaves-your-computer)). Say yes, and it
runs; your answer is remembered for that model.

## What you can ask

- "Get a second opinion on this function before I commit it."
- "Ask two other models to check the power analysis in `analysis/power.R`." (two opinions = tier 3)
- "Have Sol review the plan in `plan.md`; tell me what it found, including nothing."
- "Cross-check the numbers in Table 2 against `results.csv` with another model."

The agent writes a short request (the "brief") naming the files, runs consult, reads every answer,
and reports what each model found and which could not run. Treat each finding as a claim to check,
not as a fact: models are often wrong in both directions.

## What it does

1. Picks the other model(s) from the one you work in (you can change the choice: [references/config.md](references/config.md)).
2. Checks each tool is installed and signed in, without spending a model call on Claude seats.
3. Runs each model's own tool in its read-only mode, with the brief and a hidden token, in parallel.
4. Checks every answer: not empty, not a refusal or a usage-limit message, the token repeated, and
   (with `--repo`) quotes of lines from the reviewed files that match the files. Each model gets its
   own token and its own lines to quote, and must reproduce more than half of them. A retried seat
   gets a new token and new lines. The planted brief names the engine version that graded it.

   **What `OK` means.** An `OK` answer passed these checks; it does not mean the review is right.
   Each answer's `proof` field in `ROUND.json` says what the `OK` rests on: quoted lines from the
   reviewed files, or (when the brief names no file inside `--repo`) the token only, which shows
   the model opened the brief but not that it read the code. When the quotes come from more than
   one file, they must be reproduced from more than one. Known limit: the answer key sits in
   consult's state folder, so a model that can read any file your account can read (Codex,
   OpenCode; see below) could in principle find it there. The proof shows a model had the files'
   text; it cannot show where the model got it.
5. If a model is out of quota or crashed, uses the next one on its list and says so; the round is
   marked `DEGRADED` when that leaves fewer independent providers than you asked for.
6. Saves every answer, every refusal (word for word) and a `ROUND.json` summary in the folder you name.

## Evidence, not opinion (always on since 1.2)

A model's review is only useful when you can check it. consult therefore asks every model for
evidence, in every consult (a review, a design question, a request for an opinion), and then
**labels each finding by script**, not by asking another model. There is no off switch: an
opinion is welcome, but it says so, and it is shown as one.

- Each finding cites `file:line` and gives at least one kind of evidence: the line(s) it rests on,
  quoted verbatim (on lines starting `> `); for something that is **missing** (a missing check, test
  or report), a search: `Searched: "<exact text>" in <file or folder>`; or a check anyone can rerun
  (`Check:`). It says why (`Why:`) and what would show it wrong (`Wrong if:`). When a model has no
  evidence, it writes `No evidence available: <why>`. consult adds this request to every model's
  copy of the brief.
- The script labels each finding with what it could check:

  | Label | What the script established |
  |---|---|
  | `QUOTE-VERIFIED` | the quoted text is in the cited file |
  | `SEARCH-VERIFIED` | the script ran the search over every file of the project (hidden folders included, files git ignores not) and found nothing, so the absence is confirmed |
  | `CHECK-PROPOSED` | a check was given; consult never runs it, so it is not verified until someone does. Also a search consult could not finish: the summary then says `NOT SEARCHED` and names what was left out (a very large file, say). Compressed files (PDF, Office, zip) are never searched; the summary counts them |
  | `OPINION (declared)` | the model said it has no evidence, and why |
  | `OPINION (undeclared)` | no evidence and no statement: a format gap |

  Invented quotes are struck; a search that finds the text it says is missing is struck. Missing
  reasoning or a missing "wrong if" is flagged. Findings are labelled, never dropped, and the
  labels never change whether the model's answer counted.
- In a debate (below), the same rule decides what counts: a position counts only when it rests on
  a verified quote or a count or search the script ran, names that evidence in reasoning of at
  least 40 characters, and says what would change its mind. Otherwise it is **OPINION** (declared
  or undeclared) or CHECK-PROPOSED, shown below the evidence-backed positions, and it **never
  counts** toward any outcome.
- **consult can miss a finding in an unusual layout, and tells you when the numbers do not agree.**
  Each model is asked to end with `findings: <how many it reports>`; if consult counted a different
  number, the summary says `COUNT MISMATCH`. If it recognised no finding at all, it says `findings
  NOT COUNTED`. If the numbers agree but counted items stand outside the findings section and lines
  in it were left out, it says that too, but only when the section is headed `Findings`, `Issues` or
  `Blockers`; a lost point directly under a counted finding stays silent when other numbered items
  make the numbers agree. For an answer that gives no count, it reports lines that look like part of
  a finding and were not counted (`unplaced` in `findings.json`). That last check is a net with
  holes: it came up on 54 of 98 past answers, not sorted into false alarms and real ones, and it
  cannot see a lost line with no file line, severity, number or field label. Read the answers
  themselves for anything that matters.
- Every `ROUND.json`, every `findings.json` and the first line of every report name the rule that
  labelled it (`Evidence policy evidence-v2 (always on)`), so an old round can be read correctly.

```mermaid
flowchart LR
    A[Your agent writes a brief] --> B[consult adds a hidden token,<br/>lines to quote, and the<br/>evidence request]
    B --> C1[Model 1, read-only]
    B --> C2[Model 2, read-only]
    C1 --> D[Script checks each answer:<br/>token, quoted lines, refusals]
    C2 --> D
    D --> E[Script labels each finding:<br/>QUOTE-VERIFIED / SEARCH-VERIFIED /<br/>CHECK-PROPOSED / OPINION]
    E --> F[ROUND.json + every answer<br/>+ findings.json per model]
    F --> G[Your agent reports;<br/>you decide]
```

**What the script can and cannot do.** It checks only what code can check without judgement:
that a quoted text appears in the cited file (exact match after normalising case, spacing and
typographic quotes, so a paraphrase does not count), that a searched text appears nowhere in the
named files inside the repository, and, in a debate, that a stated count of a text in the evidence
is right. It never runs a command a model proposes: running a model's command on your computer is
a security risk, so those are listed for you or your agent to run. A matching quote shows the line
exists, not that the reasoning about it is right; a search that finds nothing shows the exact text
is absent, not that nothing equivalent is there. A real insight the model did not back is labelled
opinion: read those too. The label says what was checked, not what is true.

### Example: one ordinary round, with and without the evidence request

A real round from 2026-12-18: Sonnet reviewed consult's own new `scripts/findings.py`. Both
answers found the same real defect (a finding written as a heading, `### 1. Title`, was silently
dropped); it has since been fixed and tested. Without the evidence request, the finding was:

```text
8. **Heading-style findings are never labelled.** `findings.py:81-85`.
   - A heading also resets `cur` to None, so text after it is dropped until the next list item.
```

Label (1.2 names): `OPINION (undeclared)`, no falsifier. The claim was right, but nothing in it
could be checked by script. With the evidence request:

```text
4. **Whole findings are dropped when they use a heading style such as `### 1. Title`.** `scripts/findings.py:76-85`
   > if not in_fence and rx.match(ln):
   > if not in_fence and HEADING.match(ln):
   > cur = None
   Why: `ITEM_NUM` requires the line to start with a digit, so `### 1. ...` fails it and hits
   `HEADING`. That sets `cur = None`, and the finding's body is discarded, so it is never labelled.
   Check: `split_findings("### 1. foo\n> quote\n### 2. bar")` should return `[]`.
```

Label: `QUOTE-VERIFIED` (lines 76 and 81 verified; `cur = None` struck as too short to identify), flagged
`no_falsifier`. Across the whole answer, measured on the same brief, same model:

| | without the request | with it |
|---|---|---|
| findings | 12 | 8 |
| backed by a verified quote | 3 | 8 |
| opinion (no verified quote or check) | 9 | 0 |
| missing a "wrong if" | 12 | 5 |
| answer length | 5,562 characters | 6,031 characters |

That was one run of one model on one brief, measured in 1.1. It shows the models followed the
format; it does not show the findings got better, and it does not show whether the 4 fewer
findings were real ones lost.

### What the rule costs: a seeded-defect test (measured for 1.2)

To check whether the evidence rule makes a model miss defects, we planted defects in two small
Python files with a written specification, and had Sonnet review each file many times. Half the
runs had the rule's request in the brief; in the other half it was removed. The two kinds of run
alternated. The harness, the files and the answer keys are in `dev/measure/`.

- **Easy file:** 8 defects (4 of them omissions: something the specification requires that the code
  never does). 3 runs with the rule, 3 without.
- **Hard file:** 7 subtler defects (2 omissions), plus 5 pieces of correct code that look suspicious,
  to catch false alarms. 5 runs with the rule, 5 without.

| | with the rule | without it |
|---|---|---|
| planted defects found, easy file | 24 of 24 | 24 of 24 |
| planted defects found, hard file | 35 of 35 | 35 of 35 |
| omissions found (both files) | 22 of 22 | 22 of 22 |
| findings that flagged correct code | 0 | 0 |
| findings backed by a quote the script verified | 60 of 63 (95%) | 21 of 73 (29%) |
| findings with no evidence and no "No evidence available" line | 2 | 52 |
| average answer length | 3,898 characters | 2,603 characters (with is 50% longer) |
| average seat time | 48 seconds | 47 seconds |

The request adds 921 characters to each brief. In this test the rule cost no defects and
created no false alarms. What it changed was whether a reader can check each finding: with the
rule, almost every finding came with a verified line from the file; without it, most did not.

Limits: one model (Sonnet), two small files, 16 runs in all. Both kinds of run found every
planted defect, so the test could not show a smaller loss than that. The automatic scorer missed
one finding that cited a line range without the file name; it was matched by hand and is counted
above. Seven findings matched no planted defect. Read by hand, none flagged correct code: three
said that a refund adding an audit entry is not in the specification (a real ambiguity in it), three
were notes saying a method complies, and one followed from a planted defect. The test also found
a bug in the labeller itself: a quote wrapped in backticks was treated as not found. It was fixed
before the numbers above were computed (each run's original label file is kept).

## Debate mode (new in 1.1)

When models disagree about what a source says, `consult debate` makes them argue **from the
evidence**: each answers a set of numbered claims alone, a script checks every quote against the
source text and strikes invented ones, they debate for up to two rounds under neutral labels (no
model names), and a judge model rules on what is still open. You get a report: what was settled
by evidence, what the models agreed on (never presented as ground truth), and the claims that need
your decision, each with both sides' evidence. Guide: [references/debate.md](references/debate.md).

> "Have Opus, Sonnet and Sol debate whether Table 2 supports the claim in the abstract."

```mermaid
flowchart TD
    A[Claims + evidence text files] --> B[Blind round: each model<br/>answers every claim alone]
    B --> C[Code checks every quote<br/>and count; labels each<br/>position evidence or OPINION]
    C -->|all agree, all evidence| S[Settled / model consensus]
    C -->|still open| D[Debate rounds, up to 2:<br/>neutral labels, no model names;<br/>a change of mind must cite evidence]
    D --> C2[Code checks again]
    C2 -->|agree| S
    C2 -->|still open| J[Judge model rules;<br/>a second judge must concur when<br/>the judge sides with its own provider]
    J --> R[Code routes each claim:<br/>evidence / consensus / preferred pair /<br/>your decision / deferred / blocked]
    S --> R
    R --> P[REPORT.md: both sides'<br/>reasoning and evidence for<br/>every claim you must decide]
    P --> H[You decide:<br/>consult debate-decide]
    H --> L[Learning log: which model was<br/>wrong, against your decision]
```

A configured "preferred pair" of models agreeing is reported as **an opinion-based
recommendation, not evidence**, and always goes to you to decide.

### Example: a small debate

Two synthetic text files (a five-line preregistration and a six-line analysis log, written for this
example) and two claims. Excerpt of the real `REPORT.md` (2026-12-18; two columns trimmed):

```text
### C2 [routine] -- Is the final sample size consistent with the exclusions reported in the log?

- Outcome: Model consensus (all debaters agree, each citing verified evidence) -- `consistent`

| Seat | Model  | First      | Final      | Basis    | Verified quotes | Deterministic check |
|------|--------|------------|------------|----------|-----------------|---------------------|
| A    | sonnet | consistent | consistent | evidence | 4 | count verified (2 x 'Excluded:' in E2) |
| B    | opus   | consistent | consistent | evidence | 5 | count verified (1 x 'Final sample: 168 participants.' in E2) |
| C    | sol    | consistent | consistent | evidence | 4 | proposed, not run: `python -c "assert 200 - 23 - 9 == 168"` |
```

On claim C1 all three found the exclusion the preregistration did not allow (participants removed
for finishing in under 120 seconds), each with verified quotes and a count the script confirmed.
Model consensus is still reported as agreement, not as ground truth: you can check it in the two
files in seconds, which is the point.

## What leaves your computer

- The brief, and the content of any file a model opens, go to that model's provider (Anthropic for
  `claude`, OpenAI for `codex`, the model's host for `opencode`) under **your** login with that tool.
  The provider's own terms and data settings apply.
- What each model can open: Claude models only the project folder you give (`--repo`), the brief's
  folder, and the folder holding each file the brief names outside `--repo` (the whole folder, not
  only that file); Codex models and the OpenCode model can read other files on your computer that
  your user account can read. Do not run consult on a computer holding data you may not share with
  those providers.
- Before a round, each model it will use gets a one-line connection test ("reply with this
  token"), and only after you approved that model; `probe` and `roster` ask for the same approval.
  `roster --no-probe` sends nothing at all.
- A project's own tool settings can send a brief somewhere else (an `opencode.json` with its own
  provider address, a `.opencode` folder whose agent picks another model, or a trusted project's
  `.codex/config.toml`). Your consent does not cover those files, so a seat whose tool would read
  one is not sent, and its row names the file. The `free` seat (OpenCode) therefore starts in an
  empty temporary folder and opens the project's files by path; only a settings file above that
  folder (your home folder, the drive root) still stops it. For Codex consult looks in
  only the trusted folders between the project root (the folder holding `.git`) and the reviewed
  one. The connection test is held to the same rule.
- Answers are kept in consult's state folder while the round runs and moved into the round folder
  when it ends, so a seat still working cannot read another seat's finished answer. The state folder
  also holds each round's answer key; consult warns when it sits inside a folder the seats are given.
- Nothing else is sent anywhere. consult has no server and collects nothing.
- Your consent is asked once per seat (and again when the `free` seat changes its model) and stored in consult's state folder (`config` command shows
  where). The record also keeps the version of each tool. An update of a tool does not ask you again;
  consult prints one line that says so. A changed provider, command or argument does ask again.
- Round files stay in the folder you name until you delete them.

## Using it from a terminal

You do not need this to use the skill through your agent. From inside the `consult` folder:

```bash
python scripts/consult.py round --brief brief.md --out-dir rounds/r1 --repo . --caller opus --effort high
python scripts/consult.py roster --caller opus         # who would run (a one-line test to each)
python scripts/consult.py probe --seats sonnet,sol     # is each tool signed in and answering
python scripts/consult.py config                       # which config files are in force
python scripts/consult.py debate --frame claims.json --evidence paper.txt --out-dir debates/d1 --dry-run
```

Exit codes: 0 complete; 2 incomplete (fewer providers answered than asked); 3 not started (a
precondition, named, such as no effort level); 4 not started (a requested model is not signed in);
5 not started (consent needed); 6 complete, but a file the brief names got no planted line (for
example a file outside `--repo`), so its reading is unproven. Other commands exit 0 on success and nonzero otherwise. Details: [SKILL.md](SKILL.md).

## Updating and removing

**Update:** get the new version (download the ZIP again, or `git pull` in the folder) and run the
installer again. Your config and consent records are kept; the previous copy of the skill is moved
to a `consult-backups` folder (the installer prints where).

**Remove:** delete the skill folder(s) the installer printed and restart your agent. Your config
and consent records are in `%APPDATA%\consult` (Windows) or `~/.config/consult` (macOS, Linux);
delete that too if you no longer want them.

## If something goes wrong

| What you see | What to do |
|---|---|
| The agent does not seem to know the skill | Restart the agent after installing. Check the installer printed a folder for your agent; if it found none, run it with `--agents claude` (or `codex`, `opencode`; on Windows `-Agents claude`). |
| `running scripts is disabled on this system` (Windows) | Run the installer exactly as shown above, with `powershell -ExecutionPolicy Bypass -File install.ps1`. |
| "LOGIN NEEDED" (exit 4) | Sign in to that tool in a terminal (`claude auth login`, or `codex login`), then ask again. |
| "CONSENT NEEDED" (exit 5) | Expected the first time. Read what will be sent where; if you agree, tell the agent to go ahead. |
| "ROUND INCOMPLETE" | Some model could not answer (quota, outage, refusal). Its reason is in the round folder. Try again later or accept the partial result. |
| `CALLER-UNKNOWN` | consult could not tell which model you work in, so the "other" model might be the same one. Tell the agent which model it is. |
| `python` is "not recognized" / "not found" | Install it (Quick start, step 1), then open a **new** terminal and restart the agent. |

## Not supported

- Calling models through paid APIs or gateways directly: consult runs the providers' own
  command-line tools under your login.
- Google's command-line tools (Gemini, Antigravity): their terms forbid third-party software using
  those logins, so consult refuses them.
- macOS has not been tested yet.

## Tested

Clean installs and test runs are recorded in [tests/matrix/results.md](tests/matrix/results.md).

Developers: `python -m pytest -q` runs the test suite. It calls no model and makes no network requests.

## Support

Best effort; issues and pull requests are welcome.

<!-- license-citation:start -->
## License and citation

Copyright (C) 2026 Gilad Feldman.

This software is licensed under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0-only). You may use, study, modify and share it, including for commercial purposes, provided that the complete source code of any modified version is published under the same licence - including when the modified version is offered as a hosted online service.

**Commercial licences** without these conditions are available from the author: Gilad Feldman (https://orcid.org/0000-0003-2812-6599).

**How to cite.** If you use this software in research, please cite it. GitHub's *Cite this repository* button (from [CITATION.cff](CITATION.cff)) gives APA and BibTeX. In APA style:

> Feldman, G. (2026). *consult: cross-model second opinions with proof of reading for AI coding agents* (Version 1.2.2) [Computer software]. https://github.com/giladfeldman/consult

<!-- license-citation:end -->
