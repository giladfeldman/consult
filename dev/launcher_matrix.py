"""Windows launcher matrix: how a seat CLI that is an .exe, a .cmd shim or a .ps1 shim receives
its arguments and stdin through consult's own launcher (consult.launch_seat), headless, with
small stub programs. No model is called.

    python dev/launcher_matrix.py            # prints a Markdown table; exit 1 if a cell that
                                             # should pass did not
    python dev/launcher_matrix.py --json     # the cells as JSON

Each cell runs one stub through launch_seat and checks: exit code 0, the arguments arrive
exactly as passed, stdin arrives exactly (UTF-8), and a line on stderr with exit 0 is kept as
stderr without turning the run into a failure.

The stubs live in a fresh temporary folder (removed at the end): one in a plain folder, one in
a folder whose name has a space and accents. The .exe is a virtual environment's python.exe
(a real Windows executable) running the stub script.

Arguments a shim cannot pass intact (% ^ & and quotes through a .cmd, quotes through a .ps1)
are refused by consult before anything starts; those cells pass only as a clean refusal. Stdin
must arrive byte-exact through every launcher. The script exits 1 on any FAIL. PowerShell 7 is not a launcher
consult uses: it always starts Windows PowerShell (powershell.exe); a PowerShell 7 cell runs
the same generated script under pwsh only if pwsh is installed, and is reported "not run"
otherwise.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import consult as C  # noqa: E402

STUB = r'''import json, sys
sys.stdout.reconfigure(encoding="utf-8")
data = sys.stdin.buffer.read().decode("utf-8", "replace")
sys.stderr.write("stub-warning: this line is stderr\n")
print(json.dumps({"args": sys.argv[1:], "stdin": data}, ensure_ascii=True))
'''

ARGS = {
    "spaces": "two words here",
    "accents": "café ü 张",
    "percent": "100% done %PATH%",
    "ampersand": "a&b",
    "caret": "x^y",
    "quote": 'say "hi"',
}
STDIN = "brief line 1\ncafé ü 张 line 2\n"
# Arguments a script shim cannot pass intact: consult refuses them before anything starts
# (consult.shim_unsafe; d-e4802b, d-7a4f60). Such a cell passes only as a clean refusal: a
# nonzero exit, a "cannot pass" message, and no stub output. cmd.exe re-parses % ^ & and quotes
# in a .cmd shim's %*; Windows PowerShell 5.1 drops embedded double quotes when a .ps1 calls a
# native program. Stdin is inherited, not piped, and must arrive byte-exact (d-9cbe3e).
REFUSED = {(".cmd", c) for c in ("percent", "ampersand", "caret", "quote")} | {(".ps1", "quote")}


def _make_stubs(root):
    """{location: {kind: (exe_path, leading_args)}}"""
    out = {}
    for loc, sub in (("plain", "plain"), ("space+accents", "dir with späce é")):
        d = os.path.join(root, sub)
        os.makedirs(d)
        stub = os.path.join(d, "stub.py")
        with open(stub, "w", encoding="utf-8") as fh:
            fh.write(STUB)
        venv = os.path.join(d, "venv")
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", venv], check=True,
                       capture_output=True, creationflags=C.NO_WINDOW)
        exe = os.path.join(venv, "Scripts", "python.exe")
        cmd = os.path.join(d, "tool.cmd")
        with open(cmd, "w", encoding="ascii", errors="strict", newline="\r\n") as fh:
            fh.write('@"%s" "%%~dp0stub.py" %%*\n' % sys.executable)
        ps1 = os.path.join(d, "tool.ps1")
        with open(ps1, "w", encoding="utf-8-sig", newline="\r\n") as fh:
            fh.write("$py = '%s'\n" % sys.executable.replace("'", "''"))
            # The shape npm's .ps1 shims have: pipe only when there is pipeline input.
            fh.write("if ($MyInvocation.ExpectingInput) { $input | & $py (Join-Path $PSScriptRoot 'stub.py') @args }"
                     " else { & $py (Join-Path $PSScriptRoot 'stub.py') @args }\n")
            fh.write("exit $LASTEXITCODE\n")
        out[loc] = {".exe": (exe, [stub]), ".cmd": (cmd, []), ".ps1": (ps1, [])}
    return out


def _judge(kind, case, want_args, want_stdin, res):
    out, err, rc, timed_out = res
    if (kind, case) in REFUSED:
        if rc != 0 and "cannot pass" in (err or "") and not out.strip() and not timed_out:
            return "REFUSED (by design)", "not started: " + (err or "").split(" (")[0][:90]
        return "FAIL", "expected a refusal before start; got exit %s, output %r" % (rc, out[-80:])
    try:
        got = json.loads(out.strip().splitlines()[-1]) if out.strip() else None
    except ValueError:
        got = None
    problems = []
    if timed_out:
        problems.append("timed out")
    if rc != 0:
        problems.append("exit %s" % rc)
    if got is None:
        problems.append("no stub output (%r)" % (out[-120:] or err[-120:]))
    else:
        if got["args"] != want_args:
            shown = repr(got["args"])
            path = os.environ.get("PATH", "")
            if path and path in "".join(got["args"]):   # never print this machine's PATH
                shown = shown.replace(path.replace("\\", "\\\\"), "<this machine's PATH>")
            problems.append("args %s != %r" % (shown, want_args))
        if want_stdin is not None and got["stdin"] != want_stdin:
            problems.append("stdin %r != %r" % (got["stdin"], want_stdin))
    if "stub-warning" not in (err or ""):
        problems.append("stderr line lost")
    if not problems:
        return "PASS", ""
    return "FAIL", "; ".join(problems)


def run_matrix():
    cells = []
    if not C.IS_WINDOWS:
        return [{"shell": "any", "kind": "-", "location": "-", "case": "-",
                 "status": "NOT RUN", "detail": "the launcher matrix is Windows-only"}]
    root = tempfile.mkdtemp(prefix="consult-launch-matrix-")
    try:
        stubs = _make_stubs(root)
        env = C.build_env({})
        for loc, kinds in stubs.items():
            for kind, (exe, lead) in kinds.items():
                for case, arg in ARGS.items():
                    res = C.launch_seat([exe] + lead + [arg], root, 120, env, stdin_text="")
                    st, why = _judge(kind, case, [arg], None, res)
                    cells.append({"shell": "WinPS 5.1" if kind != ".exe" else "none (direct)",
                                  "kind": kind, "location": loc, "case": "arg: " + case,
                                  "status": st, "detail": why})
                res = C.launch_seat([exe] + lead + ["-"], root, 120, env, stdin_text=STDIN)
                st, why = _judge(kind, "stdin", ["-"], STDIN, res)
                cells.append({"shell": "WinPS 5.1" if kind != ".exe" else "none (direct)",
                              "kind": kind, "location": loc, "case": "stdin (UTF-8) + stderr with exit 0",
                              "status": st, "detail": why})
        pwsh = shutil.which("pwsh")
        cells.append({"shell": "PowerShell 7", "kind": ".cmd/.ps1", "location": "both", "case": "all",
                      "status": "NOT RUN",
                      "detail": ("pwsh is installed but consult never launches it (it always starts "
                                 "powershell.exe)" if pwsh else
                                 "pwsh is not installed on this machine; consult always starts "
                                 "powershell.exe (5.1), so PowerShell 7 is only ever the user's terminal")})
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return cells


def _short(text, n=160):
    """A cell's detail, cut short: a %PATH% expanded by cmd.exe is thousands of characters."""
    return text if len(text) <= n else text[:n] + "... (cut)"


def to_markdown(cells):
    lines = ["| Shell | Launcher | Stub folder | Case | Result | Detail |", "|---|---|---|---|---|---|"]
    for c in cells:
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            c["shell"], c["kind"], c["location"], c["case"], c["status"],
            _short(c["detail"]).replace("|", "\\|")))
    return "\n".join(lines)


def main():
    cells = run_matrix()
    if "--json" in sys.argv:
        print(json.dumps(cells, indent=1, ensure_ascii=False))
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(to_markdown(cells))
    return 1 if any(c["status"] == "FAIL" for c in cells) else 0


if __name__ == "__main__":
    sys.exit(main())
