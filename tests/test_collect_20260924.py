"""`python -m pytest -q` -- the command SKILL.md documents as "all of the above at once" -- must
actually collect every suite.

THE DEFECT (2026-09-24): test_blockedsince_20260827.py ran its checks and called `sys.exit()`
at MODULE scope. pytest imports a module to collect it, so the exit fired during collection
and the whole run died with INTERNALERROR / "no tests ran" -- the documented all-suites command
had not run one test since 2026-08-27. A module that exits on import also turns pytest's
failure reporting off for itself: its `check()` helper only printed, so even a collected
function would have passed with a failing check inside it.

Run: python -m pytest -q test_collect_20260924.py
"""
import glob
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def test_the_documented_pytest_command_collects_every_suite():
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q",
                        "-p", "no:cacheprovider"], cwd=HERE, capture_output=True, text=True,
                       timeout=300)
    out = r.stdout + r.stderr
    assert r.returncode == 0, out[-3000:]
    assert "INTERNALERROR" not in out and "error" not in out.lower().split("collected")[-1], out[-3000:]
    for path in sorted(glob.glob(os.path.join(HERE, "test_*.py"))):
        name = os.path.basename(path)
        assert name + "::" in out, "%s contributed no collected test" % name


def test_no_suite_exits_at_import_time():
    """The narrower statement of the same rule, so the failure names the file."""
    for path in sorted(glob.glob(os.path.join(HERE, "test_*.py"))):
        src = open(path, encoding="utf-8").read()
        for line in src.splitlines():
            if line.startswith("sys.exit(") or line.startswith("raise SystemExit"):
                raise AssertionError("%s exits at module scope: %s" % (os.path.basename(path), line))
