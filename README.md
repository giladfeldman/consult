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
your computer, under your own accounts:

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

It finds which agents you have, copies the skill to each, and lists the model tools it found.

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
   own token and its own lines to quote, and must reproduce more than half of them.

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

## Debate mode (new in 1.1)

When models disagree about what a source says, `consult debate` makes them argue **from the
evidence**: each answers a set of numbered claims alone, a script checks every quote against the
source text and strikes invented ones, they debate for up to two rounds under neutral labels (no
model names), and a judge model rules on what is still open. You get a report: what was settled
by evidence, what the models agreed on (never presented as ground truth), and the claims that need
your decision, each with both sides' evidence. Guide: [references/debate.md](references/debate.md).

> "Have Opus, Sonnet and Sol debate whether Table 2 supports the claim in the abstract."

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
  provider address, or a trusted project's `.codex/config.toml`). Your consent does not cover
  those files, so a seat whose tool would read one in the reviewed folder (or a folder above it,
  up to your home folder) is not sent, and its row names the file.
- Nothing else is sent anywhere. consult has no server and collects nothing.
- Your consent is asked once per model and stored in consult's state folder (`config` command shows
  where). Round files stay in the folder you name until you delete them.

## Using it from a terminal

You do not need this to use the skill through your agent. From inside the `consult` folder:

```bash
python scripts/consult.py round --brief brief.md --out-dir rounds/r1 --repo . --caller opus
python scripts/consult.py roster --caller opus         # who would run (a one-line test to each)
python scripts/consult.py probe --seats sonnet,sol     # is each tool signed in and answering
python scripts/consult.py config                       # which config files are in force
python scripts/consult.py debate --frame claims.json --evidence paper.txt --out-dir debates/d1 --dry-run
```

Exit codes: 0 complete; 2 incomplete (fewer providers answered than asked); 3 not started (a
precondition, named); 4 not started (a requested model is not signed in); 5 not started (consent
needed). Other commands exit 0 on success and nonzero otherwise. Details: [SKILL.md](SKILL.md).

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

> Feldman, G. (2026). *consult: cross-model second opinions with proof of reading for AI coding agents* (Version 1.1.0) [Computer software]. https://github.com/giladfeldman/consult

<!-- license-citation:end -->
