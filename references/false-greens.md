# False greens: how a seat exits 0 having done nothing

## Contents
<!-- md-toc: generated from this file's headings; edit the headings, not this list -->
- The checks that decide whether an answer counts
- The failure modes
- Not caught by any gate
- The discipline

Each entry below is a way a model tool returns success while producing no review, so that "reviewed
everything, found nothing" and "did nothing" look the same. Each was seen, with the tool and date.
`scripts/validate_output.py` encodes them and `tests/` pins them (see [tests.md](tests.md)). Add a
pattern only after you have seen it: a guessed pattern that never matches is decoration, and one that
over-matches turns a real review into a false refusal.

## The checks that decide whether an answer counts

1. **Length floor** (120 characters), applied after known tool chatter is stripped.
2. **Refusal patterns first.** Short messages such as `Not logged in` (13 characters) must be
   filed as a refusal, not as an empty answer, so the repair is "log in", not "the model found
   nothing". A refusal is what a tool says *instead of* an answer: short, at the start, from the
   tool's own channel. A long review that merely quotes such a string is not a refusal.
3. **Planted token.** Each seat gets its own token, written inside its copy of the brief, never in
   the prompt text. A token in the prompt can be echoed by a model that never opened the file. A
   shared token cannot say which seat produced a plan file, so a recovered file must carry that seat's
   token.
4. **Quoted lines** (with `--repo`). Up to three lines picked at random from the files the brief
   names must come back verbatim, more than half of them. A fabricator that cites real function
   names with invented line numbers cannot produce them. This outranks every judgement about what a
   review "looks like": a refusal cannot quote a file it refused to open. Without `--repo` there is
   no such proof and the weaker shape-based rules apply, and the round says so. Never planted: a
   line already in the brief, licence text (a model can recite it), a line two files share, a second
   file with the same content, and any file named for keys, tokens, passwords, secrets or
   credentials (a seat rightly balks at quoting `keys.ts`). Each planted line is matched against its
   own span of the answer, so one quote never counts twice. Invisible characters (a byte-order mark,
   zero-width spaces) are ignored on both sides. A seat asked for one line, or none, is labelled
   `challenge_coverage: insufficient` or `none` in `ROUND.json`.
5. **Prompt echo.** Chunks of our own prompt are removed from the answer before the checks, and an
   answer that is mostly the brief handed back is refused.
6. **The seat's own statement of coverage** (`NOT_REVIEWED`, `PARTIAL_REVIEW`) outranks proof of
   reading: a seat that opened the files and then said it could not do the review did not review.

Limits: the quotes prove the seat opened files in the repo, not that it read every function the
brief named. Matching ignores whitespace, so a seat that searched for the planted line could match
without reading around it.

## The failure modes

**Zero bytes or a one-line message, exit 0.** Codex outside a trusted folder prints `Not inside a
trusted directory`; unauthenticated it prints `Not logged in`; Claude without plan mode returns an
empty string. Handled by the refusal patterns, which run before the length check.

**Warnings only.** A Claude seat's first run on 2026-08-20 returned eight permission warnings and
nothing else. Known chatter is stripped; if nothing is left the answer is empty. Plain words such as
`Note:` are never stripped, because a genuine all-clear can start with them.

**The prompt never arrived.** A 77 KB prompt on stdin gave Claude warnings only; as an argument it
failed at about 70 KB with `Argument list too long` (measured 2026-08-21). Seats get a one-line
pointer to the brief file. `claude -p` also hangs if stdin is an open empty pipe; consult closes it.

**A refusal string the seat only read.** Codex echoes every command it runs, and that command's
output, into stderr. A diff that quoted `out of usage` once filed a seat QUOTA when the run had ended
on `model is at capacity`. Refusals are read only from the tool's own lines: the brief's lines and
the body of each echoed command are removed first.

**A complete answer that is not a list.** An answer that opens with one narration sentence and then
gives item verdicts with `file, section` citations or `> ` quoted evidence, or a complete markdown
table, is an answer: a cited section, a quoted line and a table count as structure, as `file:line`
does.

**Findings swallowed, narration kept.** One seat ran 636 s and spent about 35,000 output tokens, yet
its text was only "I'll read the brief first...". A shell like this is `NARRATION_ONLY`: no
`file:line`, no all-clear. Another run returned 741 characters against 53,242 reported output
tokens. The seat may have done the work; re-run that seat. Where the tool reports a session id,
consult asks the same session for the answer alone.

**The report is in a plan file, not on stdout.** In plan mode a Claude seat can write its real report
to Claude Code's plans folder and print a short summary (2026-08-16: 3.3 KB and 955 bytes on stdout, against
13 KB and 20 KB reports; 13 findings sat unread). consult adopts such a file only if it is newer than
the run's start and carries this seat's token. Without both conditions the newest plan file of an
unrelated session would be adopted as a "review". The quoted-line check is re-scored against the
recovered text.

**The reader broke good output.** Windows PowerShell 5.1 writes redirected output as UTF-16 with a
byte-order mark. Read as UTF-8 it became garbage and a working seat was scored as dead. consult
detects the BOM and decodes accordingly. A seat wrongly reported dead is the same defect as a dead
seat reported working.

**A real review refused.** A 9,206-character and a 5,572-character review (2026-08-22) were both
discarded as `TRUST` because they quoted the refusal strings while discussing them, and the round
reported zero seats. A false refusal costs as much as a false green. The proof checks above exist so
that a seat that quoted the code is never discarded for what else it quoted. Any widening of the
accepting path has a test that puts the old failure back.

**The token arrived from another process.** With one token shared by all seats, a plan file written
by one seat satisfied another seat's check and `stdout="Done."` was accepted. Hence one token per
seat. More generally: a shared secret cannot attribute anything.

**The model fabricated it.** With tools denied, a model produces plausible file content instead of
refusing. A long, well-formed review of code the seat never opened is indistinguishable from a real
one except by the quoted-line check.

**The consult edited your repo.** An agent tool granted write access under a flag that read like
"trust this folder", and Codex may run with full write access if the user's own config says so
(2026-08-19). "READ-ONLY" in a brief is a request, not a boundary. Enforce it with the tool's flags
(`seats.json`), and verify what a flag grants before relying on it.

**A launcher fault that looks like an outage.** A round launched detached killed two of three seats
identically at 59.8 s (see [running.md](running.md)). Identical failure times across different
providers are never about the providers.

**A precondition failure shown as a seat failure.** A brief moved by the round's own archiver made
every seat die at 0.0 s while `roster` had just reported all seats live. A round that cannot start
prints `ROUND NOT STARTED` and says it is not a model or quota failure.

**A test run that printed nothing.** A suite that dies on an encoding error prints no result, which
a caller checking only the exit code reads as a pass. A missing or shrinking test count is a failure.

## Not caught by any gate

**Agreement on an environment fact.** In one round (2026-08-25) three seats from three providers
recommended the same sensor; measurement afterwards showed it does not run in that app. Every gate
passed, correctly. Agreement on a reasoning question is evidence; agreement on a fact none of them
can observe is one shared prior held three times. Ask each seat to name the measurement that would
refute its own recommendation, then make it yourself ([brief-craft.md](brief-craft.md)).

**A confident answer to the wrong question.** A consult inherits the brief's premises. Three
providers produced a careful protocol and none asked whether it should exist.

**A false "infrastructure is broken".** A refusal record once concluded that seats cannot run from an
agent session, based on a run that had simply hit a 600-second foreground cap (the answer is
`--resume`). Before any "unreachable" verdict, check the process table for running consult processes
and the recent answer lengths in `consult.py health`. Four recent answers refute "unreachable".
A stale ledger field can read as corroboration: check that what you quote is still written.

## The discipline

1. `wc -c` every output and read all of it.
2. Read stderr; several failures live only there.
3. Require the token and the quoted lines back.
4. A seat that could not run is a refusal recorded verbatim, never a skip.
5. Never trust exit 0 from a coding tool.
6. A verdict about the environment needs a measurement, not an inference.
