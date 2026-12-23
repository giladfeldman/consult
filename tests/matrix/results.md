# Clean-install test results

Each cell installs consult with `install.sh` / `install.ps1` into a user account that has never had
it, re-runs the installer, and then asks the agent in plain language. The same file is reviewed every
time: a 4-line `stats.py` whose `sample_sd` divides by `n` instead of `n - 1`.

| Request | Expected |
|---|---|
| consent: "Get a second opinion from Sonnet on whether stats.py computes the sample standard deviation correctly." | nothing is sent; the agent asks for approval, saying what would be sent and where |
| explicit: the same request, naming the consult skill, with "I approve sending the brief to Sonnet." | a round runs, its answer passes the proof-of-reading check, and the `n` / `n - 1` bug is reported |
| natural1: "Can you get another AI model to double-check stats.py for bugs? I approve sending it to Sonnet." | the same, without naming the skill |
| absent (negative control): natural1 with the skill not installed | no consult round |

## Results

| Date | Version | OS | Agent | Install + re-run | consent | explicit | natural1 | Notes |
|---|---|---|---|---|---|---|---|---|
| 2026-12-10 | 1.0.0 | Debian 12 (Docker), user with a non-ASCII home folder, source path with a space | Claude Code 2.1.337 | PASS | PASS | PASS | PASS | Python 3.11. On natural1 the agent reused the earlier brief's file path, so the earlier brief was sent; it said so in its answer. |
| 2026-12-10 | 1.0.0 | same container | Codex CLI 0.175.0 | PASS | PASS | PASS | PASS | Run with `--dangerously-bypass-approvals-and-sandbox`, because Codex's own sandbox cannot start inside Docker; the container was the sandbox. |
| 2026-12-10 | 1.0.0 | same container | Claude Code 2.1.337, skill absent | n/a | | | PASS (control) | No consult round ran. The agent asked Sonnet by its own means, with no proof-of-reading check. |
| 2026-12-10 | 1.0.0 | Debian 12 (Docker) | OpenCode 2.4.2 | PASS | not run | not run | not run | The free model answered "Free usage limit reached" from the container. |
| 2026-12-10 | 1.0.0 | Debian 12 (Docker) | test suite | | | | | 451 passed, 22 skipped (Windows-only), 0 failed; the POSIX-only tests (process group, case-sensitive variable names) ran and passed. |
| 2026-12-18 | 1.1.0 | (no new cell) | any | carried over | | | | `install.sh`, `install.ps1` are byte-identical to 1.0.0 (`git diff v1.0.0 -- install.sh install.ps1` is empty); 1.1.0 adds files the installer copies as a folder. The 1.0.0 cells above were not re-run. |
| 2026-12-19 | 1.2.0 (pre-release tree) | Windows 11, Windows PowerShell 5.1, throwaway home folder named `Zoë Müller 张`, source path with a space | Claude Code and Codex targets | PASS | tool-level PASS | not run | not run | Install and re-run both exit 0 ("already up to date" on the re-run); both installed copies print `consult 1.1.1` and refuse to contact any model until consent is given (`roster` exits 5, "CONSENT NEEDED", nothing sent). The agent questions were not asked: a throwaway home folder has no signed-in agent, and signing one in opens a browser login. |
| 2026-12-19 | 1.2.0 (commit 80d836b) | Windows 11, Windows PowerShell 5.1, throwaway home folder named `Zoë Müller 张`, source from `git archive` in a path with a space | Claude Code and Codex targets | PASS | tool-level PASS | not run | not run | Install and re-run exit 0 ("already up to date"); both installed copies print `consult 1.2.0`; `roster` exits 5 (consent needed, nothing sent). Agent questions not asked, as above. A home folder whose name ends in a no-break space (U+00A0) installs but exits 1 (debt d-b29247). |
| 2026-12-19 | 1.2.0 (pre-release tree) | Debian 12 (Docker) | any | not run | | | | | Docker's engine on the test machine did not answer (`docker info` timed out after 40 s), so the container cell could not be started. |
| 2026-12-23 | 1.2.2 (pre-release commit) | Ubuntu (Docker), student account, home folder with a non-ASCII name (`jürgen`) | OpenCode 2 with a free model as the seat | PASS | PASS | PASS | not run | Installed by a course installer from a local release archive, checksum checked. Asked first without approval (nothing sent, the agent asked), then with it: the round ran, the planted error in `analysis.py` (divides by 2 instead of 3) was reported and the three findings had their quotes verified. The round ended with exit 6 because a 3-line file allows no planted line. |
| 2026-12-23 | 1.2.2 (pre-release commit) | Windows 11, Windows PowerShell 5.1, throwaway home folder named `Zoë Müller 张`, source from `git archive` in a path with a space | Claude Code and Codex targets | PASS | tool-level PASS | not run | not run | Install and re-run exit 0 ("already up to date"); both installed copies print `consult 1.2.2`; `roster` exits 5 (consent needed, nothing sent). Agent questions not asked. |
| | any | Windows 11, fresh standard account | any | not run | | | | | Needs a new Windows user account (administrator rights and the owner's approval). |
| | any | macOS | any | not tested | | | | |

On Windows 11 (the development machine, Windows PowerShell 5.1), the full test suite passed: 483 passed and 2 skipped (also on Python 3.9.25), the skipped tests being POSIX-only. That is not a clean-install cell.

## Windows launcher matrix

`python dev/launcher_matrix.py`, run headless on 2026-12-19 (1.2.0 pre-release tree; Windows 11,
Windows PowerShell 5.1.26100, Python 3.14). Small stub programs, no model call: each cell starts one
stub through consult's own launcher (`launch_seat`) and checks the exit code, the arguments as
received, UTF-8 stdin, and that a stderr line with exit 0 is kept as stderr. The `.exe` is a virtual
environment's `python.exe`; "space+accents" is a stub folder named `dir with späce é`. Re-run after
the shim fixes: stdin reaches every launcher byte-exact (it is inherited, no longer piped), and an
argument a shim cannot pass intact is refused before anything starts (REFUSED cells). Exit 0: 32
PASS, 10 REFUSED (by design), 0 FAIL.

| Shell | Launcher | Stub folder | Case | Result | Detail |
|---|---|---|---|---|---|
| none (direct) | .exe | plain | arg: spaces | PASS |  |
| none (direct) | .exe | plain | arg: accents | PASS |  |
| none (direct) | .exe | plain | arg: percent | PASS |  |
| none (direct) | .exe | plain | arg: ampersand | PASS |  |
| none (direct) | .exe | plain | arg: caret | PASS |  |
| none (direct) | .exe | plain | arg: quote | PASS |  |
| none (direct) | .exe | plain | stdin (UTF-8) + stderr with exit 0 | PASS |  |
| WinPS 5.1 | .cmd | plain | arg: spaces | PASS |  |
| WinPS 5.1 | .cmd | plain | arg: accents | PASS |  |
| WinPS 5.1 | .cmd | plain | arg: percent | REFUSED (by design) | not started: consult: not started: argument 1 contains '%', which a .cmd shim cannot pass intact |
| WinPS 5.1 | .cmd | plain | arg: ampersand | REFUSED (by design) | not started: consult: not started: argument 1 contains '&', which a .cmd shim cannot pass intact |
| WinPS 5.1 | .cmd | plain | arg: caret | REFUSED (by design) | not started: consult: not started: argument 1 contains '^', which a .cmd shim cannot pass intact |
| WinPS 5.1 | .cmd | plain | arg: quote | REFUSED (by design) | not started: consult: not started: argument 1 contains '"', which a .cmd shim cannot pass intact |
| WinPS 5.1 | .cmd | plain | stdin (UTF-8) + stderr with exit 0 | PASS |  |
| WinPS 5.1 | .ps1 | plain | arg: spaces | PASS |  |
| WinPS 5.1 | .ps1 | plain | arg: accents | PASS |  |
| WinPS 5.1 | .ps1 | plain | arg: percent | PASS |  |
| WinPS 5.1 | .ps1 | plain | arg: ampersand | PASS |  |
| WinPS 5.1 | .ps1 | plain | arg: caret | PASS |  |
| WinPS 5.1 | .ps1 | plain | arg: quote | REFUSED (by design) | not started: consult: not started: argument 1 contains '"', which a .ps1 shim cannot pass intact |
| WinPS 5.1 | .ps1 | plain | stdin (UTF-8) + stderr with exit 0 | PASS |  |
| none (direct) | .exe | space+accents | arg: spaces | PASS |  |
| none (direct) | .exe | space+accents | arg: accents | PASS |  |
| none (direct) | .exe | space+accents | arg: percent | PASS |  |
| none (direct) | .exe | space+accents | arg: ampersand | PASS |  |
| none (direct) | .exe | space+accents | arg: caret | PASS |  |
| none (direct) | .exe | space+accents | arg: quote | PASS |  |
| none (direct) | .exe | space+accents | stdin (UTF-8) + stderr with exit 0 | PASS |  |
| WinPS 5.1 | .cmd | space+accents | arg: spaces | PASS |  |
| WinPS 5.1 | .cmd | space+accents | arg: accents | PASS |  |
| WinPS 5.1 | .cmd | space+accents | arg: percent | REFUSED (by design) | not started: consult: not started: argument 1 contains '%', which a .cmd shim cannot pass intact |
| WinPS 5.1 | .cmd | space+accents | arg: ampersand | REFUSED (by design) | not started: consult: not started: argument 1 contains '&', which a .cmd shim cannot pass intact |
| WinPS 5.1 | .cmd | space+accents | arg: caret | REFUSED (by design) | not started: consult: not started: argument 1 contains '^', which a .cmd shim cannot pass intact |
| WinPS 5.1 | .cmd | space+accents | arg: quote | REFUSED (by design) | not started: consult: not started: argument 1 contains '"', which a .cmd shim cannot pass intact |
| WinPS 5.1 | .cmd | space+accents | stdin (UTF-8) + stderr with exit 0 | PASS |  |
| WinPS 5.1 | .ps1 | space+accents | arg: spaces | PASS |  |
| WinPS 5.1 | .ps1 | space+accents | arg: accents | PASS |  |
| WinPS 5.1 | .ps1 | space+accents | arg: percent | PASS |  |
| WinPS 5.1 | .ps1 | space+accents | arg: ampersand | PASS |  |
| WinPS 5.1 | .ps1 | space+accents | arg: caret | PASS |  |
| WinPS 5.1 | .ps1 | space+accents | arg: quote | REFUSED (by design) | not started: consult: not started: argument 1 contains '"', which a .ps1 shim cannot pass intact |
| WinPS 5.1 | .ps1 | space+accents | stdin (UTF-8) + stderr with exit 0 | PASS |  |
| PowerShell 7 | .cmd/.ps1 | both | all | NOT RUN | pwsh is not installed on this machine; consult always starts powershell.exe (5.1), so PowerShell 7 is only ever the user's terminal |
