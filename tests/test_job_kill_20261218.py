"""v1.1 (d-4cbf3f): on Windows a timed-out seat's tree is stopped through a job object.

`taskkill /T` measured 13-14 s per call on the maintainer's laptop, so a 3 s timeout returned
after 25-36 s. These tests pin the job path (no taskkill on a timeout of a child that
_run_proc started), and that a child which cannot be resumed is reported, never left hanging.
"""
import os
import subprocess
import sys
import tempfile
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import consult as C  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows job objects")


def _grandchild_cmd(pidf):
    return ("import subprocess,sys,time;"
            "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
            "open(%r,'w').write(str(p.pid));print('partial',flush=True);time.sleep(60)" % pidf)


def _alive(pid):
    r = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid], capture_output=True, text=True,
                       creationflags=0x08000000)
    return str(pid) in r.stdout


def test_a_timeout_stops_the_tree_through_the_job_not_taskkill(monkeypatch):
    calls = []
    real_run = C.subprocess.run

    def spy(argv, *a, **kw):
        calls.append(list(argv))
        return real_run(argv, *a, **kw)
    monkeypatch.setattr(C.subprocess, "run", spy)
    d = tempfile.mkdtemp(prefix="consult-job-")
    pidf = os.path.join(d, "pid")
    t0 = time.time()
    out, _e, rc, timed_out = C._run_proc([sys.executable, "-c", _grandchild_cmd(pidf)], d, 3,
                                         dict(os.environ))
    took = time.time() - t0
    assert timed_out and rc == 124 and "partial" in out
    assert not [c for c in calls if c and c[0] == "taskkill"], calls
    time.sleep(0.5)
    assert not _alive(int(open(pidf).read())), "the grandchild survived the job termination"
    assert took < 12, took


def test_a_normal_exit_returns_output_and_closes_the_job():
    out, _e, rc, timed_out = C._run_proc([sys.executable, "-c", "print('hello')"], ".", 60,
                                         dict(os.environ))
    assert rc == 0 and not timed_out and "hello" in out


def test_a_child_that_cannot_be_resumed_is_a_start_failure_not_a_hang(monkeypatch):
    def boom(proc):
        raise OSError("resume refused")
    monkeypatch.setattr(C, "_win_attach_job_and_resume", boom)
    t0 = time.time()
    out, err, rc, timed_out = C._run_proc([sys.executable, "-c", "print('x')"], ".", 60,
                                          dict(os.environ))
    assert rc == 127 and not timed_out and "resume refused" in err, (rc, err)
    assert time.time() - t0 < 20


def test_without_a_job_the_taskkill_fallback_still_runs(monkeypatch):
    """A process consult did not start through _run_proc has no job: the old path stays."""
    calls = []
    real_run = C.subprocess.run
    monkeypatch.setattr(C.subprocess, "run", lambda argv, **kw: calls.append(argv) or real_run(
        [sys.executable, "-c", "pass"], capture_output=True))
    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        C._kill_tree(live)
        assert calls and calls[0][0] == "taskkill", calls
    finally:
        live.kill()
        live.wait()
