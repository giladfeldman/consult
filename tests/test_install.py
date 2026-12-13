"""Both installers, into a throw-away home folder: copy, SKILL_DIR line, a different
same-name skill is never touched without --replace, update of an earlier install with
backup, a folder that cannot be moved leaves everything unchanged, idempotent re-run,
interrupted run."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _bash():
    if sys.platform == "win32":
        git_bash = r"C:\Program Files\Git\bin\bash.exe"
        return git_bash if os.path.exists(git_bash) else None
    return shutil.which("bash")


def _powershell():
    return shutil.which("pwsh") or shutil.which("powershell")


def run_installer(kind, home, appdata, agents, *, replace=False, expect=0, **extra_env):
    env = dict(os.environ, APPDATA=str(appdata), XDG_CONFIG_HOME=str(appdata), **extra_env)
    if kind == "sh":
        exe = _bash()
        flag = " --replace" if replace else ""
        cmd = [exe, str(ROOT / "install.sh"), "--agents", agents, "--home", str(home)] + (["--replace"] if replace else [])
        if sys.platform == "win32":   # Git Bash wants /c/... style for its own paths
            cmd = [exe, "-c", f'"$(cygpath -u "$0")" --agents {agents} --home "$(cygpath -u "$1")"{flag}',
                   str(ROOT / "install.sh"), str(home)]
    else:
        exe = _powershell()
        cmd = [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "install.ps1"),
               "-Agents", agents, "-HomeDir", str(home)] + (["-Replace"] if replace else [])
    # generous timeout: a loaded machine once pushed the bash installer past 180 s
    proc = subprocess.run(cmd, capture_output=True, env=env, timeout=600, check=False)
    out = proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == expect, out
    return out


KINDS = [pytest.param("sh", marks=pytest.mark.skipif(_bash() is None, reason="no bash")),
         pytest.param("ps1", marks=pytest.mark.skipif(_powershell() is None, reason="no PowerShell"))]


def _tree(path):
    return sorted((str(f.relative_to(path)), f.read_bytes()) for f in path.rglob("*") if f.is_file())


def _foreign_skill(home):
    existing = home / ".claude" / "skills" / "consult"
    existing.mkdir(parents=True)
    (existing / "SKILL.md").write_text("---\nname: consult\n---\nsomeone else's\n", encoding="utf-8")
    (existing / ".env").write_text("SECRET=keep-me\n", encoding="utf-8")
    return existing


@pytest.mark.parametrize("kind", KINDS)
def test_foreign_skill_is_never_touched_without_replace(kind, tmp_path):
    home = tmp_path / "home ü"
    existing = _foreign_skill(home)
    before = _tree(existing)
    out = run_installer(kind, home, tmp_path / "appdata", "claude,codex", expect=1)
    assert "NOT INSTALLED" in out and "Nothing was changed" in out
    assert _tree(existing) == before
    assert not (home / ".claude" / "consult-backups").exists()
    # the other agent still gets its copy
    assert (home / ".agents" / "skills" / "consult" / "scripts" / "consult.py").is_file()


@pytest.mark.parametrize("kind", KINDS)
def test_replace_moves_foreign_skill_to_backup_and_installs(kind, tmp_path):
    home = tmp_path / "home ü"
    before = _tree(_foreign_skill(home))
    out = run_installer(kind, home, tmp_path / "appdata", "claude,codex,opencode", replace=True)
    assert "previous consult was moved to" in out
    backups = list((home / ".claude" / "consult-backups").glob("claude-code-*/consult"))
    assert len(backups) == 1 and _tree(backups[0]) == before

    for skills in (home / ".claude" / "skills", home / ".agents" / "skills"):
        target = skills / "consult"
        text = (target / "SKILL.md").read_text(encoding="utf-8")
        line = next(ln for ln in text.splitlines() if ln.startswith("SKILL_DIR: "))
        recorded = line[len("SKILL_DIR: "):].strip()
        assert os.path.normcase(os.path.abspath(recorded)) == os.path.normcase(str(target))
        assert (target / "scripts" / "consult.py").is_file()
        assert (target / ".consult-install").is_file()
        assert not (target / "tests").exists()
        assert not list(target.rglob("__pycache__"))
    assert not (home / ".config" / "opencode" / "skills" / "consult").exists()
    assert "opencode: uses the copy above" in out

    # re-run: nothing changes, nothing is backed up again
    out = run_installer(kind, home, tmp_path / "appdata", "claude")
    assert "already up to date" in out
    assert len(list((home / ".claude" / "consult-backups").iterdir())) == 1


@pytest.mark.parametrize("kind", KINDS)
def test_update_of_own_install_keeps_old_copy(kind, tmp_path):
    home = tmp_path / "home"
    run_installer(kind, home, tmp_path / "appdata", "claude")
    target = home / ".claude" / "skills" / "consult"
    (target / "my-notes.txt").write_text("edited by the user", encoding="utf-8")
    out = run_installer(kind, home, tmp_path / "appdata", "claude")
    assert "previous consult was moved to" in out
    kept = list((home / ".claude" / "consult-backups").glob("claude-code-*/consult/my-notes.txt"))
    assert kept and kept[0].read_text(encoding="utf-8") == "edited by the user"
    assert not (target / "my-notes.txt").exists()


@pytest.mark.parametrize("kind", KINDS)
def test_python_cache_from_use_is_not_a_change(kind, tmp_path):
    # Running the skill makes Python write __pycache__ inside the installed copy. A re-run of
    # the installer must not count that as a change and pile up a backup each time.
    home = tmp_path / "home"
    run_installer(kind, home, tmp_path / "appdata", "claude")
    target = home / ".claude" / "skills" / "consult"
    cache = target / "scripts" / "__pycache__"
    cache.mkdir()
    (cache / "af_config.cpython-311.pyc").write_bytes(b"\x00compiled")
    out = run_installer(kind, home, tmp_path / "appdata", "claude")
    assert "already up to date" in out
    assert not (home / ".claude" / "consult-backups").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="an open file blocks a folder move only on Windows")
@pytest.mark.parametrize("kind", KINDS)
def test_folder_in_use_is_left_whole(kind, tmp_path):
    home = tmp_path / "home"
    existing = _foreign_skill(home)
    sub = existing / "worktree"
    sub.mkdir()
    (sub / "data.txt").write_text("in use", encoding="utf-8")
    before = _tree(existing)
    with open(sub / "data.txt", "rb"):   # an open handle, as a running program would hold
        out = run_installer(kind, home, tmp_path / "appdata", "claude", replace=True, expect=1)
    assert "NOT INSTALLED" in out and "Nothing was deleted" in out
    assert _tree(existing) == before


STAGE_MARKER = ".consult-staging"   # written by both installers into their staging folder


def _staging(parent, name, *, marker_age_s=None):
    """A staging-named folder; with marker_age_s, it carries the installer's marker that old."""
    d = parent / name
    d.mkdir(parents=True)
    (d / "half-copied.txt").write_text("x", encoding="utf-8")
    if marker_age_s is not None:
        m = d / STAGE_MARKER
        m.write_text("staging folder of an consult installer run", encoding="utf-8")
        t = time.time() - marker_age_s
        os.utime(m, (t, t))
    return d


@pytest.mark.parametrize("kind", KINDS)
def test_interrupted_install_reruns_cleanly(kind, tmp_path):
    home = tmp_path / "home"
    appdata = tmp_path / "appdata"
    stale = _staging(home / ".config" / "opencode", ".consult-staging-99999", marker_age_s=2 * 3600)
    out = run_installer(kind, home, appdata, "opencode")
    assert "installed to" in out
    assert not stale.exists()
    target = home / ".config" / "opencode" / "skills" / "consult"
    assert (target / "SKILL.md").is_file()
    assert not (target / STAGE_MARKER).exists()     # the marker never reaches the install


@pytest.mark.parametrize("kind", KINDS)
def test_staging_cleanup_leaves_unmarked_and_recent_folders_alone(kind, tmp_path):
    """Only a leftover that carries the installer's marker AND is over an hour old is
    removed: a folder that merely has the name, or one a concurrent run is still
    filling, stays untouched."""
    home = tmp_path / "home"
    parent = home / ".claude"
    unmarked = _staging(parent, ".consult-staging-11111")
    os.utime(unmarked, (time.time() - 5 * 3600,) * 2)
    in_use = _staging(parent, ".consult-staging-22222", marker_age_s=60)
    old = _staging(parent, ".consult-staging-33333", marker_age_s=3 * 3600)
    out = run_installer(kind, home, tmp_path / "appdata", "claude")
    assert "installed to" in out
    assert (unmarked / "half-copied.txt").is_file()
    assert (in_use / "half-copied.txt").is_file() and (in_use / STAGE_MARKER).is_file()
    assert not old.exists()
    # re-running reports "already up to date": the marker is not part of the comparison
    assert "already up to date" in run_installer(kind, home, tmp_path / "appdata", "claude")


@pytest.mark.parametrize("kind", KINDS)
def test_missing_python_is_said_loudly(kind, tmp_path):
    out = run_installer(kind, tmp_path / "home", tmp_path / "appdata", "claude",
                        CONSULT_PYTHON="python-that-does-not-exist-csl")
    assert "WARNING: Python 3.9 or newer was not found" in out and "python.org" in out
    assert (tmp_path / "home" / ".claude" / "skills" / "consult" / "SKILL.md").is_file()


@pytest.mark.parametrize("kind", KINDS)
def test_no_python_warning_when_python_is_present(kind, tmp_path):
    if not (shutil.which("python") or shutil.which("python3")):
        pytest.skip("no python on PATH for the installer to find")
    out = run_installer(kind, tmp_path / "home", tmp_path / "appdata", "claude")
    assert "Python 3.9 or newer was not found" not in out


@pytest.mark.parametrize("kind", KINDS)
def test_missing_model_tools_are_said_loudly(kind, tmp_path):
    out = run_installer(kind, tmp_path / "home", tmp_path / "appdata", "claude",
                        CONSULT_CLIS="no-such-cli-csl-1 no-such-cli-csl-2")
    assert "none of the model command-line tools" in out and "NOT the agent you work in" in out


@pytest.mark.parametrize("kind", KINDS)
def test_unknown_agent_name_is_an_error_not_a_silent_success(kind, tmp_path):
    """A typo such as 'cloude' must not print 'Restart the agent' after installing nothing."""
    home = tmp_path / "home"
    out = run_installer(kind, home, tmp_path / "appdata", "cloude", expect=2)
    assert "cloude" in out and "claude, codex, opencode" in out
    assert not (home / ".claude").exists() and not (home / ".agents").exists()


@pytest.mark.skipif(_bash() is None, reason="no bash")
def test_sh_agents_list_with_spaces_installs_every_named_agent(tmp_path):
    """A review found: 'claude codex' passed validation, then matched nothing and the
    installer exited 0 having installed nothing."""
    home = tmp_path / "home"
    quoted = '"claude codex"' if sys.platform == "win32" else "claude codex"
    run_installer("sh", home, tmp_path / "appdata", quoted)
    for skills in (home / ".claude" / "skills", home / ".agents" / "skills"):
        assert (skills / "consult" / "SKILL.md").is_file(), skills


@pytest.mark.skipif(_bash() is None, reason="no bash")
def test_sh_empty_agents_list_is_an_error(tmp_path):
    home = tmp_path / "home"
    out = run_installer("sh", home, tmp_path / "appdata", '","', expect=2)
    assert "claude, codex, opencode" in out
    assert not (home / ".claude").exists() and not (home / ".agents").exists()


def _unmarked_staging(parent):
    return [d for d in parent.glob(".consult-staging-*") if not (d / STAGE_MARKER).is_file()]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("update", [False, True], ids=["fresh", "update"])
def test_target_taken_at_final_move_fails_loudly_without_nesting(kind, update, tmp_path):
    """If the install folder exists when the staged copy is moved into place
    (another run or program made it after the old copy went to the backups), the
    installer stops with exit 1: bash 'mv' must not nest the copy inside it, the
    folder's contents stay untouched, and no unmarked staging folder is left behind
    (the marker stays until the move succeeded, so a later run can clean it up)."""
    home = tmp_path / "home"
    if update:
        run_installer(kind, home, tmp_path / "appdata", "claude")
        target = home / ".claude" / "skills" / "consult"
        (target / "my-notes.txt").write_text("edited by the user", encoding="utf-8")
    out = run_installer(kind, home, tmp_path / "appdata", "claude", expect=1,
                        CONSULT_TEST_TAKE_TARGET="1")
    assert "NOT INSTALLED" in out, out
    target = home / ".claude" / "skills" / "consult"
    assert [p.name for p in target.iterdir()] == ["taken-by-test.txt"], out
    assert _unmarked_staging(home / ".claude") == []
    if update:   # the earlier install is safe in the backups
        kept = list((home / ".claude" / "consult-backups").glob("claude-code-*/consult/my-notes.txt"))
        assert len(kept) == 1, out


@pytest.mark.parametrize("kind", KINDS)
def test_backup_name_already_taken_is_never_merged_into(kind, tmp_path):
    """Same class as the final-move case: the backup folder is named to the second, so a re-run in
    the same second found it already there; bash 'mv' then nested the install inside the
    earlier backup and PowerShell refused to update. Each backup gets a folder of its own."""
    home = tmp_path / "home"
    run_installer(kind, home, tmp_path / "appdata", "claude")
    target = home / ".claude" / "skills" / "consult"
    (target / "my-notes.txt").write_text("edited by the user", encoding="utf-8")
    backups = home / ".claude" / "consult-backups"
    now = time.time()
    taken = []
    for s in range(-2, 400):   # every name the run could pick in the next few minutes
        d = backups / ("claude-code-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(now + s))) / "consult"
        d.mkdir(parents=True)
        (d / "earlier.txt").write_text("an earlier backup", encoding="utf-8")
        taken.append(d)
    out = run_installer(kind, home, tmp_path / "appdata", "claude")
    assert "previous consult was moved to" in out
    for d in taken:
        assert [p.name for p in d.iterdir()] == ["earlier.txt"], d
    kept = list(backups.glob("claude-code-*/consult/my-notes.txt"))
    assert len(kept) == 1 and kept[0].parent.parent not in [t.parent for t in taken], out
    assert (target / "SKILL.md").is_file() and not (target / "my-notes.txt").exists()
