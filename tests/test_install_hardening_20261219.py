"""Installer hardening (1.2): the second release review's installer findings.

Every failure is injected from the TEST side, never by a hook in the shipped installers:
- install.sh: bash imports a function named `mv` from the environment (BASH_FUNC_mv%%), which
  wraps the real `mv` and acts only on the move of the staged copy into place;
- install.ps1: a copy of the installer, with one line inserted before a named anchor, runs from
  a copy of the source tree in the test's own temporary folder.

Classes covered (one probe per member):
  A. activation after the old copy was moved to the backups: the move into place fails
     (rollback), the name is taken at the move (no nesting at any moment, backup path named),
     the backup name is taken between check and create (PowerShell aborted);
  B. the shipped test hook is gone (no environment variable changes what an installer does);
  C. the OpenCode "uses the copy above" line only after a shared copy really landed;
  D. Python missing is a nonzero exit (3), and the closing "Restart the agent" line is not shown;
  E. the two installers agree: agent names in any case, separated by commas or spaces, a glob
     is never expanded, a relative --home is made absolute, an empty folder or a hidden file in
     the installed copy is a change, a dangling link at the target is a foreign skill.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_install import KINDS, ROOT, _bash, _foreign_skill, _powershell, run_installer  # noqa: E402

PAYLOAD_FILES = ("SKILL.md", "README.md", "LICENSE", "CHANGELOG.md", "seats.json")
PAYLOAD_DIRS = ("scripts", "references", "examples")
PS_FINAL_MOVE = "[System.IO.Directory]::Move($stage, $target)"
PS_BACKUP_MKDIR = "New-Item -ItemType Directory -Path $backup"
CLAUDE_SKILLS = (".claude", "skills", "consult")


def _patched_ps1(tmp_path, anchor, inject):
    """A copy of the source tree whose install.ps1 runs `inject` just before `anchor`."""
    src = tmp_path / "src copy"
    src.mkdir()
    for f in PAYLOAD_FILES:
        shutil.copy2(ROOT / f, src / f)
    for d in PAYLOAD_DIRS:
        shutil.copytree(ROOT / d, src / d, ignore=shutil.ignore_patterns("__pycache__"))
    text = (ROOT / "install.ps1").read_text(encoding="utf-8")
    assert text.count(anchor) == 1, "anchor %r must occur exactly once in install.ps1" % anchor
    (src / "install.ps1").write_text(text.replace(anchor, inject + "\n" + anchor), encoding="utf-8")
    return src


def run_ps1_copy(src, home, appdata, agents, *, expect=0, replace=False):
    env = dict(os.environ, APPDATA=str(appdata), XDG_CONFIG_HOME=str(appdata))
    cmd = [_powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(src / "install.ps1"),
           "-Agents", agents, "-HomeDir", str(home)] + (["-Replace"] if replace else [])
    proc = subprocess.run(cmd, capture_output=True, env=env, timeout=600, check=False)
    out = proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == expect, out
    return out


def _mv_wrapper(action, log):
    """A bash `mv` that acts once, on the move of a staging folder INTO the install name.
    action: 'fail' (refuse the move) or 'take' (another program makes the folder first).
    After the real move it records what the install folder held at that moment."""
    take = ('t="${@: -1}"; mkdir -p "$t"; echo "made by a test" > "$t/taken-by-test.txt"; '
            if action == "take" else "")
    act = ('echo "mv: injected failure" >&2; return 1; ' if action == "fail" else take)
    return ("() { local last=\"${@: -1}\" src=\"${@: -2:1}\"; "
            "if [ ! -e %(flag)s ] && [ \"${last##*/}\" = consult ] && "
            "case \"$src\" in *.consult-staging-*) true ;; *) false ;; esac; then "
            ": > %(flag)s; %(act)s"
            "command mv \"$@\"; rc=$?; ls -A \"$last\" > %(log)s 2>&1; return $rc; fi; "
            "command mv \"$@\"; }") % {"flag": _q(str(log) + ".once"), "act": act, "log": _q(str(log))}


def _q(p):
    if sys.platform == "win32":
        p = p.replace("\\", "/")
        p = "/" + p[0].lower() + p[2:] if len(p) > 1 and p[1] == ":" else p
    return "'" + p + "'"


def _install_with(kind, tmp_path, home, action, *, expect, agents="claude", replace=False):
    if kind == "sh":
        log = tmp_path / "mv-log.txt"
        out = run_installer("sh", home, tmp_path / "appdata", agents, replace=replace, expect=expect,
                            **{"BASH_FUNC_mv%%": _mv_wrapper(action, log)})
        return out, (log.read_text(encoding="utf-8", errors="replace") if log.exists() else None)
    inject = {"fail": "throw 'injected failure'",
              "take": "New-Item -ItemType Directory -Force -Path $target | Out-Null; "
                      "Set-Content -LiteralPath (Join-Path $target 'taken-by-test.txt') -Value 'made by a test'"}[action]
    src = _patched_ps1(tmp_path, PS_FINAL_MOVE, inject)
    return run_ps1_copy(src, home, tmp_path / "appdata", agents, expect=expect, replace=replace), None


def _own_install(kind, tmp_path, home):
    run_installer(kind, home, tmp_path / "appdata", "claude")
    target = home.joinpath(*CLAUDE_SKILLS)
    (target / "my-notes.txt").write_text("edited by the user", encoding="utf-8")
    return target


# ---- A. activation after the backup ---------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_failed_move_into_place_puts_the_previous_copy_back(kind, tmp_path):
    """The old copy went to the backups, then the move of the new copy failed: the user was
    left with NO consult installed and told 'left as it is'."""
    home = tmp_path / "home"
    target = _own_install(kind, tmp_path, home)
    out, _ = _install_with(kind, tmp_path, home, "fail", expect=1)
    assert "NOT INSTALLED" in out, out
    assert (target / "my-notes.txt").read_text(encoding="utf-8") == "edited by the user", out
    assert "previous copy was put back" in out, out
    assert "injected failure" in out, "the real reason is not printed: " + out
    assert not list((home / ".claude" / "consult-backups").glob("claude-code-*/consult")), out


@pytest.mark.parametrize("kind", KINDS)
def test_name_taken_at_the_move_keeps_the_backup_and_names_it(kind, tmp_path):
    home = tmp_path / "home"
    target = _own_install(kind, tmp_path, home)
    out, _ = _install_with(kind, tmp_path, home, "take", expect=1)
    assert "NOT INSTALLED" in out, out
    assert [p.name for p in target.iterdir()] == ["taken-by-test.txt"], out
    kept = list((home / ".claude" / "consult-backups").glob("claude-code-*/consult/my-notes.txt"))
    assert len(kept) == 1, out
    assert "previous copy is kept at" in out and "consult-backups" in out, out


def _unmarked_staging(parent):
    return [d for d in parent.glob(".consult-staging-*") if not (d / ".consult-staging").is_file()]


@pytest.mark.parametrize("kind", KINDS)
def test_name_taken_at_the_move_of_a_fresh_install_is_left_alone(kind, tmp_path):
    """Control (moved from test_install.py): no earlier copy, the name is taken at the move."""
    home = tmp_path / "home"
    out, _ = _install_with(kind, tmp_path, home, "take", expect=1)
    assert "NOT INSTALLED" in out, out
    target = home.joinpath(*CLAUDE_SKILLS)
    assert [p.name for p in target.iterdir()] == ["taken-by-test.txt"], out
    assert _unmarked_staging(home / ".claude") == []
    assert not (home / ".claude" / "consult-backups").exists(), out


@pytest.mark.skipif(_bash() is None, reason="no bash")
def test_sh_move_onto_a_taken_name_never_nests_even_for_a_moment(tmp_path):
    """bash 'mv' onto an existing folder moves the copy INTO it; the old installer noticed
    afterwards and moved it back out, so the other program's folder was modified meanwhile."""
    home = tmp_path / "home"
    out, listing = _install_with("sh", tmp_path, home, "take", expect=1)
    assert "NOT INSTALLED" in out, out
    assert listing is not None, "the injected mv never ran: " + out
    assert listing.split() == ["taken-by-test.txt"], "the copy was nested inside it: %r" % listing


@pytest.mark.skipif(_powershell() is None, reason="no PowerShell")
def test_ps1_backup_name_taken_between_check_and_create_is_not_an_abort(tmp_path):
    """A backup name made by someone else after Test-Path and before New-Item stopped the
    whole PowerShell installer with an error."""
    home = tmp_path / "home"
    target = _own_install("ps1", tmp_path, home)
    inject = ("if (-not $script:csl_taken) { $script:csl_taken = $true; "
              "New-Item -ItemType Directory -Force -Path $backup | Out-Null }")
    src = _patched_ps1(tmp_path, PS_BACKUP_MKDIR, inject)
    out = run_ps1_copy(src, home, tmp_path / "appdata", "claude")
    assert "previous consult was moved to" in out, out
    assert (target / "SKILL.md").is_file() and not (target / "my-notes.txt").exists()
    kept = list((home / ".claude" / "consult-backups").glob("claude-code-*/consult/my-notes.txt"))
    assert len(kept) == 1, out


# ---- B. no test hook in the shipped installers -----------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_no_environment_variable_changes_what_the_installer_does(kind, tmp_path):
    name = "install.sh" if kind == "sh" else "install.ps1"
    assert "CONSULT_TEST" not in (ROOT / name).read_text(encoding="utf-8")
    home = tmp_path / "home"
    out = run_installer(kind, home, tmp_path / "appdata", "claude", CONSULT_TEST_TAKE_TARGET="1")
    target = home.joinpath(*CLAUDE_SKILLS)
    assert "installed to" in out and not (target / "taken-by-test.txt").exists(), out


# ---- C. OpenCode line -------------------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_opencode_is_not_told_to_use_a_copy_that_failed(kind, tmp_path):
    home = tmp_path / "home"
    _foreign_skill(home)
    out = run_installer(kind, home, tmp_path / "appdata", "claude,opencode", expect=1)
    assert "uses the copy above" not in out, out
    assert "opencode: NOT INSTALLED" in out, out


@pytest.mark.parametrize("kind", KINDS)
def test_opencode_uses_a_common_copy_that_did_land(kind, tmp_path):
    """Control: claude failed, codex landed, so OpenCode reads the codex copy."""
    home = tmp_path / "home"
    _foreign_skill(home)
    out = run_installer(kind, home, tmp_path / "appdata", "claude,codex,opencode", expect=1)
    assert "opencode: uses the copy above" in out, out


# ---- D. Python missing ------------------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_missing_python_is_a_nonzero_exit(kind, tmp_path):
    out = run_installer(kind, tmp_path / "home", tmp_path / "appdata", "claude", expect=3,
                        CONSULT_PYTHON="python-that-does-not-exist-csl")
    assert "Python 3.9 or newer was not found" in out
    assert "Restart the agent" not in out, out
    assert (tmp_path / "home").joinpath(*CLAUDE_SKILLS, "SKILL.md").is_file()


# ---- E. both installers behave alike ----------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_agent_names_in_any_case_are_accepted(kind, tmp_path):
    home = tmp_path / "home"
    run_installer(kind, home, tmp_path / "appdata", "Claude")
    assert home.joinpath(*CLAUDE_SKILLS, "SKILL.md").is_file()


@pytest.mark.skipif(_powershell() is None, reason="no PowerShell")
def test_ps1_agents_separated_by_spaces_install_every_named_agent(tmp_path):
    home = tmp_path / "home"
    run_installer("ps1", home, tmp_path / "appdata", "claude codex")
    for skills in (home / ".claude" / "skills", home / ".agents" / "skills"):
        assert (skills / "consult" / "SKILL.md").is_file(), skills


@pytest.mark.skipif(_bash() is None, reason="no bash")
def test_sh_a_glob_in_agents_is_never_expanded(tmp_path):
    """`--agents '*'` expanded against the current folder: a file called `claude` there made it
    install for Claude without anyone naming it."""
    home = tmp_path / "home"
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    (cwd / "claude").write_text("x", encoding="utf-8")
    exe = _bash()
    cmd = [exe, "-c", '"$(cygpath -u "$0" 2>/dev/null || echo "$0")" --agents "*" --home "$1"',
           str(ROOT / "install.sh"), str(home)]
    proc = subprocess.run(cmd, capture_output=True, cwd=str(cwd), timeout=600, check=False)
    out = (proc.stdout + proc.stderr).decode("utf-8", "replace")
    assert proc.returncode == 2 and "unknown agent '*'" in out, out
    assert not (home / ".claude").exists()


@pytest.mark.parametrize("kind", KINDS)
def test_relative_home_is_recorded_as_an_absolute_skill_dir(kind, tmp_path):
    exe = _bash() if kind == "sh" else _powershell()
    if kind == "sh":
        cmd = [exe, "-c", '"$(cygpath -u "$0" 2>/dev/null || echo "$0")" --agents claude --home "rel home"',
               str(ROOT / "install.sh")]
    else:
        cmd = [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "install.ps1"),
               "-Agents", "claude", "-HomeDir", "rel home"]
    proc = subprocess.run(cmd, capture_output=True, cwd=str(tmp_path), timeout=600, check=False,
                          env=dict(os.environ, APPDATA=str(tmp_path / "appdata")))
    out = (proc.stdout + proc.stderr).decode("utf-8", "replace")
    assert proc.returncode == 0, out
    target = tmp_path / "rel home" / ".claude" / "skills" / "consult"
    line = next(ln for ln in (target / "SKILL.md").read_text(encoding="utf-8").splitlines()
                if ln.startswith("SKILL_DIR: "))
    recorded = line[len("SKILL_DIR: "):].strip()
    assert os.path.isabs(recorded), recorded
    assert os.path.normcase(os.path.abspath(recorded)) == os.path.normcase(str(target)), recorded


@pytest.mark.parametrize("kind", KINDS)
def test_an_empty_folder_added_to_the_install_is_a_change(kind, tmp_path):
    home = tmp_path / "home"
    run_installer(kind, home, tmp_path / "appdata", "claude")
    (home.joinpath(*CLAUDE_SKILLS) / "my-empty-folder").mkdir()
    out = run_installer(kind, home, tmp_path / "appdata", "claude")
    assert "previous consult was moved to" in out, out
    assert list((home / ".claude" / "consult-backups").glob("claude-code-*/consult/my-empty-folder"))


@pytest.mark.skipif(sys.platform != "win32", reason="the hidden attribute is Windows-only")
@pytest.mark.parametrize("kind", KINDS)
def test_a_hidden_file_added_to_the_install_is_a_change(kind, tmp_path):
    home = tmp_path / "home"
    run_installer(kind, home, tmp_path / "appdata", "claude")
    f = home.joinpath(*CLAUDE_SKILLS) / "notes.txt"
    f.write_text("mine", encoding="utf-8")
    subprocess.run(["attrib", "+h", str(f)], check=True, capture_output=True, creationflags=0x08000000)
    out = run_installer(kind, home, tmp_path / "appdata", "claude")
    assert "previous consult was moved to" in out, out


@pytest.mark.skipif(_bash() is None, reason="no bash")
def test_sh_dangling_link_at_the_target_is_a_foreign_skill_not_a_race(tmp_path):
    home = tmp_path / "home"
    skills = home / ".claude" / "skills"
    skills.mkdir(parents=True)
    try:
        os.symlink(str(tmp_path / "gone"), str(skills / "consult"), target_is_directory=True)
    except (OSError, NotImplementedError) as e:
        pytest.skip("cannot create a symbolic link here: %s" % e)
    out = run_installer("sh", home, tmp_path / "appdata", "claude", expect=1)
    assert "different skill called consult" in out, out
    assert "appeared while installing" not in out, out


# ---- F. the clean-install matrix: a reused brief path sent the previous round's brief ------------

def test_skill_md_tells_the_agent_to_write_each_rounds_brief_to_a_new_file():
    """In the Linux clean-install cell the agent reused round 1's brief path for round 2, the write
    did not land, and round 1's brief was sent again. SKILL.md is what the agent reads."""
    import re
    skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    step = re.search(r"^1\. \*\*Write the brief.*?(?=^2\. )", skill, re.S | re.M)
    assert step, "step 1 of 'How to run one' not found"
    text = " ".join(step.group(0).split())
    assert "NEW file for every round" in text and "earlier round" in text, text
    running = (ROOT / "references" / "running.md").read_text(encoding="utf-8")
    assert "new file for every round" in running.lower()
