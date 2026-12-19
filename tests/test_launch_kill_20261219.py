"""1.2 launcher and process-control fixes (second and fourth release reviews).

Class 1 -- a seat's CLI started outside the one launcher. A CLI that resolved to a .cmd/.ps1/.bat
shim runs only through PowerShell; a call site that hands the shim straight to the OS either
fails (.ps1) or skips the shim handling. Members: the round's dispatch and the PONG probe
(already routed; controls), the Claude auth-status probe, model_drift's codex runner (which also
resolved the CLI on its own, not as a seat).

Class 2 -- model_drift --probe-next contacting a provider without consent: the default runner
(control) and a caller-supplied runner.

Class 3 -- what a timed-out seat had written is lost: the post-kill drain timing out (a
process still holds the pipe) discarded every byte.

Class 4 -- a Windows tree kill that is assumed, never confirmed: the job path (terminate
reported success, processes still in the job), the taskkill path (taskkill failed), and the
report when something could not be stopped.
"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import consult as C  # noqa: E402
import _kill_harness as H  # noqa: E402

WIN = os.name == "nt"
SIGNED_IN = '{"loggedIn": true, "authMethod": "claude.ai", "apiProvider": "firstParty"}'


def _cfg():
    import consult_config as CFGMOD
    env = dict(os.environ)
    env.pop("CONSULT_CONFIG", None)
    return CFGMOD.load(env)[0]


def _alive(pid):
    if WIN:
        r = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid], capture_output=True, text=True,
                           creationflags=0x08000000)
        return str(pid) in r.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _reap(pid):
    """Stop a test-owned grandchild that a probe left behind (never anything else)."""
    if pid and _alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def _launch_spies(monkeypatch, ps_result, direct_result):
    calls = []
    monkeypatch.setattr(C, "IS_WINDOWS", True)
    monkeypatch.setattr(C, "_run_powershell_seat",
                        lambda argv, cwd, timeout, env, stdin_text=None:
                        calls.append(("powershell", list(argv), stdin_text)) or ps_result)
    monkeypatch.setattr(C, "_run_bash_seat",
                        lambda argv, cwd, timeout, env, stdin_text=None:
                        calls.append(("direct", list(argv), stdin_text)) or direct_result)
    monkeypatch.setattr(C, "record_health", lambda *a, **k: None)
    return calls


# ---- class 1: every seat launch goes through the one launcher ----------------------------------

@pytest.mark.parametrize("ext", [".cmd", ".ps1", ".bat"])
def test_auth_status_of_a_shim_goes_through_the_powershell_launcher(monkeypatch, ext):
    calls = _launch_spies(monkeypatch, (SIGNED_IN, "", 0, False), ("", "cannot execute", 127, False))
    seat = {"provider": "anthropic", "display": "Sonnet"}
    r = C._probe_auth_status(seat, "sonnet", "C:/tools/claude" + ext, {}, policy="any")
    assert [c[0] for c in calls] == ["powershell"], calls
    assert calls[0][1] == ["C:/tools/claude" + ext, "auth", "status"]
    assert r["ok"], r


def test_auth_status_of_an_exe_is_launched_directly(monkeypatch):
    """Control: an .exe never needs PowerShell."""
    calls = _launch_spies(monkeypatch, ("", "", 1, False), (SIGNED_IN, "", 0, False))
    r = C._probe_auth_status({"provider": "anthropic", "display": "S"}, "sonnet",
                             "C:/tools/claude.exe", {}, policy="any")
    assert [c[0] for c in calls] == ["direct"] and r["ok"], calls


@pytest.mark.parametrize("ext", [".cmd", ".exe"])
def test_dispatch_and_pong_probe_route_by_extension(monkeypatch, ext):
    """Controls: the round's own launch and the PONG probe were already routed."""
    want = "powershell" if ext == ".cmd" else "direct"
    calls = _launch_spies(monkeypatch, ("PONG", "", 0, False), ("PONG", "", 0, False))
    cfg = _cfg()
    name = next(n for n, s in cfg["seats"].items() if s.get("cli") == "codex")
    monkeypatch.setattr(C, "seat_binary", lambda cfg_, n: ("C:/tools/codex" + ext, "path_hint"))
    monkeypatch.setattr(C, "project_config_files", lambda seat, cwd: [])
    C.dispatch(cfg, name, "prompt", repo=tempfile.gettempdir(), stdin_text="brief text")
    assert calls and calls[-1][0] == want, calls
    cfg["seats"][name]["probe_mode"] = "pong"
    C.probe(cfg, name)
    assert calls[-1][0] == want, calls


@pytest.mark.skipif(not WIN, reason="PowerShell script shims are Windows-only")
def test_a_real_ps1_claude_shim_answers_its_auth_status_probe(tmp_path):
    shim = tmp_path / "bin dir" / "claude.ps1"
    shim.parent.mkdir()
    shim.write_text("Write-Output '%s'\n" % SIGNED_IN, encoding="utf-8-sig")
    seat = {"provider": "anthropic", "display": "Sonnet"}
    r = C._probe_auth_status(seat, "sonnet", str(shim), C.build_env({}), policy="any")
    assert r["ok"], r


def test_drift_probe_resolves_codex_as_a_seat_and_uses_the_shim_launcher(monkeypatch):
    import model_drift as MD
    calls = _launch_spies(monkeypatch, ("", "error: model not supported", 1, False),
                          ("", "error: model not supported", 1, False))
    monkeypatch.setattr(C, "seat_binary", lambda cfg_, n: ("C:/tools/codex.ps1", "path_hint"))
    monkeypatch.setattr(shutil, "which", lambda n: None)        # the drift tool's own resolver
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("launched outside the launcher"))
    MD.probe_next(_cfg())
    assert calls, "codex was never started through the seat launcher"
    assert all(c[0] == "powershell" and c[1][0] == "C:/tools/codex.ps1" for c in calls), calls
    assert all(c[1][-1] == "-" and "Reply with exactly" in (c[2] or "") for c in calls), calls


# ---- class 2: model_drift contacts a seat only with consent ---------------------------------------

@pytest.mark.real_consent
def test_drift_probe_with_a_custom_runner_still_needs_consent(tmp_path, monkeypatch):
    import model_drift as MD
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    ran = []

    def runner(argv, prompt, timeout=300):
        ran.append(argv)
        return 1, "", "model not supported"
    probs, _l = MD.probe_next(_cfg(), runner)
    assert ran == [], "a caller-supplied runner contacted a seat nobody approved"
    assert any("consent" in p for p in probs), probs


def test_drift_self_test_still_runs_its_offline_fakes():
    """Control: the self-test's fake runners send nothing and need no consent."""
    import model_drift as MD
    assert MD.self_test() == 0


# ---- class 3: output written before a timeout is kept --------------------------------------------

def test_output_is_kept_when_the_post_kill_drain_times_out(monkeypatch, tmp_path):
    """A grandchild that survives the kill keeps the pipe open; the second communicate timed out
    and every byte the seat had written was thrown away."""
    monkeypatch.setattr(C, "POST_KILL_DRAIN_S", 2, raising=False)
    monkeypatch.setattr(C, "_kill_tree", lambda proc: proc.kill())   # the grandchild survives
    pidf = tmp_path / "gc.pid"
    child = ("import subprocess,sys,time;print('partial',flush=True);"
             "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(40)'],stdout=1,stderr=2);"
             "open(%r,'w').write(str(p.pid));time.sleep(60)" % str(pidf))
    pid = None
    try:
        t0 = time.time()
        out, err, rc, timed_out = C._run_proc([sys.executable, "-c", child], str(tmp_path), 4,
                                              dict(os.environ))
        took = time.time() - t0
        if pidf.exists():
            pid = int(pidf.read_text().strip() or 0)
        assert pid, "the child never started its grandchild: %r" % ((out, err),)
        assert timed_out and rc == 124
        assert "partial" in out, (out, err)
        assert took < 4 + 2 + 15, took
    finally:
        _reap(pid)


# ---- class 4: a Windows tree kill is confirmed -----------------------------------------------------

class _FakeK32:
    """kernel32 with TerminateJobObject reporting success without terminating anything."""
    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        return getattr(self._real, name)

    def TerminateJobObject(self, job, code):  # the Win32 name
        return 1


@pytest.mark.skipif(not WIN, reason="Windows job objects")
def test_a_job_kill_that_left_processes_running_is_finished(monkeypatch):
    real_api = C._win_api
    monkeypatch.setattr(C, "_win_api", lambda: (_FakeK32(real_api()[0]), real_api()[1]))
    r = None
    try:
        r = H.run_tree_timeout(C)
        assert r["pid"] is not None, r
        time.sleep(0.5)
        assert not _alive(r["pid"]), "the grandchild survived a job kill nobody checked"
    finally:
        _reap(r and r["pid"])


@pytest.mark.skipif(not WIN, reason="Windows taskkill fallback")
def test_a_failed_taskkill_is_noticed_and_the_tree_still_stopped(monkeypatch):
    real_attach = C._win_attach_job_and_resume

    def no_job(proc):   # the child runs, but outside any job consult can terminate
        job = real_attach(proc)
        if job:
            C._win_api()[0].CloseHandle(job)
        return None
    monkeypatch.setattr(C, "_win_attach_job_and_resume", no_job)
    real_run = C.subprocess.run

    def failing_taskkill(argv, *a, **kw):
        if argv and argv[0] == "taskkill":
            return subprocess.CompletedProcess(argv, 1, b"", b"ERROR: injected failure")
        return real_run(argv, *a, **kw)
    monkeypatch.setattr(C.subprocess, "run", failing_taskkill)
    r = None
    try:
        r = H.run_tree_timeout(C)
        assert r["pid"] is not None, r
        time.sleep(0.5)
        assert not _alive(r["pid"]), "taskkill failed and the grandchild was left running"
    finally:
        _reap(r and r["pid"])


@pytest.mark.skipif(not WIN, reason="Windows taskkill fallback")
def test_a_working_taskkill_without_a_job_stops_the_tree(monkeypatch):
    """Control: the fallback itself works when taskkill does."""
    real_attach = C._win_attach_job_and_resume

    def no_job(proc):
        job = real_attach(proc)
        if job:
            C._win_api()[0].CloseHandle(job)
        return None
    monkeypatch.setattr(C, "_win_attach_job_and_resume", no_job)
    r = None
    try:
        r = H.run_tree_timeout(C)
        assert r["pid"] is not None, r
        time.sleep(0.5)
        assert not _alive(r["pid"])
    finally:
        _reap(r and r["pid"])


def test_processes_left_running_after_a_kill_are_reported(monkeypatch, tmp_path):
    def kill_but_report(proc):
        proc.kill()
        return ["pid 4242 (still running)"]
    monkeypatch.setattr(C, "_kill_tree", kill_but_report)
    out, err, rc, timed_out = C._run_proc(
        [sys.executable, "-c", "import time;print('x',flush=True);time.sleep(30)"],
        str(tmp_path), 3, dict(os.environ))
    assert timed_out and rc == 124
    assert "could not be stopped" in err and "4242" in err, err
