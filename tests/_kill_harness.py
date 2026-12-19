"""Shared harness for the timeout tests: a child that starts a grandchild, then is timed out.

Why a harness (2026-12-19, d-6411cb): under heavy machine load the child Python took longer than
the 3 s timeout just to START, so it was killed before printing and the test failed with
`'partial' in ''` -- a false red about the test machine, not about consult. The child now proves
it started: it prints first and writes the grandchild's pid file only after the print is flushed.
A run whose child never got that far did not test the kill at all, so it is repeated with a
longer timeout; a run that did is judged on the real bound (timeout + 9 s, which the old
`taskkill /T` path, 13-14 s per call, still fails).
"""
import os
import sys
import tempfile
import time

TIMEOUTS = (3, 6, 12)
KILL_SLACK = 9


def child_cmd(pidf, slow_flag=None, delay=0):
    slow = ("f=%r;(os.path.exists(f) and (os.remove(f) or time.sleep(%d)));" % (slow_flag, delay)
            if slow_flag else "")
    return ("import os,subprocess,sys,time;" + slow +
            "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
            "print('partial',flush=True);open(%r,'w').write(str(p.pid));time.sleep(60)" % pidf)


def run_tree_timeout(C, delay_once=0):
    """Time out a child+grandchild tree through consult's _run_proc. Returns the first attempt
    whose child proved it started, or the last attempt (pid None) when none did."""
    shared = tempfile.mkdtemp(prefix="consult-kill-")
    flag = None
    if delay_once:
        flag = os.path.join(shared, "slow-once")
        open(flag, "w").close()
    res = None
    for n, timeout in enumerate(TIMEOUTS, start=1):
        d = tempfile.mkdtemp(prefix="consult-kill-")
        pidf = os.path.join(d, "pid")
        t0 = time.time()
        out, _err, rc, timed_out = C._run_proc(
            [sys.executable, "-c", child_cmd(pidf, flag, delay_once)], d, timeout,
            dict(os.environ))
        took = time.time() - t0
        pid = None
        if os.path.exists(pidf):
            txt = open(pidf).read().strip()
            pid = int(txt) if txt.isdigit() else None
        res = {"out": out, "rc": rc, "timed_out": timed_out, "took": took,
               "timeout": timeout, "pid": pid, "attempts": n}
        if pid is not None:
            return res
    return res
