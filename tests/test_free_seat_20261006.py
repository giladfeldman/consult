"""The free seat runs opencode's read-only `plan` agent, able to read the brief and the project
(since 1.2.1 from an empty folder: see test_student_conditions_20261222.py).

THE MEASUREMENT (2026-10-05; wired 2026-10-06). opencode 1.18.11 with
`--agent plan --model opencode/nemotron-3-ultra-free` read two planted files headless -- one
inside its folder, one outside -- changed nothing when told to, and found a planted
pooled-SD bug with its line number. Two conditions were needed, and neither is in argv:

  1. PWD=<repo>. opencode takes its folder from $PWD, not the process cwd, and a subprocess
     inherits the CALLER's PWD -- so `subprocess.run(cwd=repo)` alone leaves it in whatever
     folder consult was launched from.
  2. OPENCODE_CONFIG_CONTENT={"permission":{"external_directory":"allow"}}. The default
     refuses reads outside the folder, and consult plants the brief OUTSIDE the repo.

A config that DENIES tools gets HTTP 403 FreeTierError, so read-only rests on `--agent plan`.

Run: python -m pytest -q test_free_seat_20261006.py     Mutations: bash mutate.sh --free
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C

CFG = C.load_seats()
FREE = CFG["seats"]["free"]


def _model(argv):
    return argv[argv.index("--model") + 1]


class _Capture(object):
    """Stands in for the subprocess layer and records what it was handed."""

    def __init__(self):
        self.calls = []

    def __call__(self, argv, cwd, timeout, env, stdin_text=""):
        self.calls.append({"argv": list(argv), "cwd": cwd, "env": dict(env)})
        return "", "429 rate limit exceeded", 1, False   # non-transient: one probe attempt


def _with_fake_subprocess(fn):
    """Run `fn` with the subprocess layer stubbed and the CALLER's PWD set to a folder that is
    neither the repo nor a scratch dir, so an inherited PWD cannot pass for the right one."""
    cap = _Capture()
    saved = (C._run_bash_seat, C._run_powershell_seat, C.seat_binary, C.record_health)
    saved_pwd = os.environ.get("PWD")
    os.environ["PWD"] = "/the/caller/folder"
    try:
        C._run_bash_seat = cap
        C._run_powershell_seat = lambda argv, cwd, timeout, env: cap(argv, cwd, timeout, env)
        C.seat_binary = lambda _cfg, _name: ("C:\\fake\\opencode.exe", "test")
        C.record_health = lambda *a, **k: None      # never touch the live health file from a test
        fn()
    finally:
        (C._run_bash_seat, C._run_powershell_seat, C.seat_binary, C.record_health) = saved
        if saved_pwd is None:
            os.environ.pop("PWD", None)
        else:
            os.environ["PWD"] = saved_pwd
    return cap


# --- the registry -------------------------------------------------------------------------

def test_free_seat_runs_the_read_only_plan_agent_on_a_free_model():
    for key in ("argv", "probe_argv"):
        argv = FREE[key]
        assert argv[argv.index("--agent") + 1] == "plan", (key, argv)
        model = _model(argv)
        assert model.endswith("-free") or model.endswith(":free"), (key, model)
        # 2026-12-10: nemotron-3-ultra-free answered provider.no-route; deepseek-v4.1-flash-free
        # answered and read the planted files in a real round the same day.
        # 2026-12-22: mimo-v2.6-flash-free, so a caller on deepseek (a common free default) that
        # does not say its model still gets another one; it passed two real rounds that day.
        assert model == "opencode/mimo-v2.6-flash-free", (key, model)
    assert C.forbidden_seat_reason(CFG, "free") == ""
    assert C.served_provider_for(FREE) == "xiaomi"


def test_free_seat_env_allows_reading_outside_its_folder():
    env = C.build_env(FREE)
    conf = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert conf == {"permission": {"external_directory": "allow"}}, conf




# --- PWD follows the seat's cwd -----------------------------------------------------------

def test_env_for_cwd_sets_pwd_only_for_seats_that_read_it():
    base = {"PWD": "/somewhere/else"}
    repo = tempfile.mkdtemp(prefix="free-seat-")
    assert C.env_for_cwd(FREE, base, repo)["PWD"] == os.path.abspath(repo)
    assert base["PWD"] == "/somewhere/else", "the caller's env must not be mutated"
    other = CFG["seats"]["sonnet"]
    assert C.env_for_cwd(other, base, repo)["PWD"] == "/somewhere/else", \
        "the control: a seat without pwd_from_cwd keeps the caller's PWD"


def test_a_free_run_starts_in_an_empty_folder_never_the_project():
    repo = tempfile.mkdtemp(prefix="free-seat-repo-")
    cap = _with_fake_subprocess(lambda: C.dispatch(CFG, "free", "read the brief", repo=repo))
    assert len(cap.calls) == 1, cap.calls
    call = cap.calls[0]
    # 1.2.1: the project's own opencode.json could reroute the brief, so the seat never starts there
    assert os.path.realpath(call["cwd"]) != os.path.realpath(repo), call["cwd"]
    assert call["env"]["PWD"] == os.path.abspath(call["cwd"]), call["env"].get("PWD")
    assert "OPENCODE_CONFIG_CONTENT" in call["env"]
    assert call["argv"][-1] == "read the brief", "the prompt must stay the LAST argument"
    assert "--agent" in call["argv"] and "plan" in call["argv"], call["argv"]


def test_a_free_probe_points_pwd_at_its_own_scratch_cwd():
    cap =_with_fake_subprocess(lambda: C.probe(CFG, "free"))
    assert cap.calls, "the probe never reached the subprocess layer"
    for call in cap.calls:
        assert call["env"]["PWD"] == os.path.abspath(call["cwd"]), \
            (call["cwd"], call["env"].get("PWD"))
        assert "OPENCODE_CONFIG_CONTENT" in call["env"]


# --- the free model's host is overloaded --------------------------------------------------
# Captured verbatim 2026-10-06 from `opencode run --format json --agent plan --model
# opencode/nemotron-3-ultra-free "Reply with exactly: PONG-TEST1234"`: exit 1, 489 chars.
OVERLOADED_503 = (
    '{"type":"step_start","timestamp":1791278065458,"sessionID":"ses_eef81eef0ffe0nSOMBGMXP04SF",'
    '"part":{"id":"prt_1107e27130017pprbeKuB952Xl","messageID":"msg_1107e1b65002Ke7ENTf6hZv2BZ",'
    '"sessionID":"ses_eef81eef0ffe0nSOMBGMXP04SF","type":"step-start"}}\n'
    '{"type":"error","timestamp":1791278065458,"sessionID":"ses_eef81eef0ffe0nSOMBGMXP04SF",'
    '"error":{"name":"UnknownError","data":{"message":"\\"Streaming response failed: [503] '
    'Upstream error from Nvidia: Service temporarily overloaded\\""}}}\n')


def test_an_error_event_is_surfaced_as_the_clis_reason_not_graded_as_prose():
    import validate_output as V
    assert len(OVERLOADED_503) > 480, "the sample must clear the failed-process length bar"
    text, meta = V.extract_payload(FREE, OVERLOADED_503)
    assert "Service temporarily overloaded" in text, text
    assert meta.get("cli_error") is True, meta
    r = V.classify(FREE, OVERLOADED_503, "", 1, timed_out=False, plans_dir=os.devnull,
                   min_chars=1)
    assert r["verdict"] == V.CRASHED, r
    assert r["verdict"] in V.TRANSIENT, "an overloaded host is worth the one retry"
    assert "overloaded" in r["reason"].lower(), r["reason"]


# A REAL successful stream, captured 2026-10-06 from the same command with "PONG-TEST5678" (ids
# shortened). The answer is in part.text of a "text" event -- not a top-level key.
REAL_OK = (
    '{"type":"step_start","timestamp":1,"sessionID":"ses_a","part":{"id":"prt_1","messageID":"msg_1",'
    '"sessionID":"ses_a","type":"step-start"}}\n'
    '{"type":"text","timestamp":2,"sessionID":"ses_a","part":{"id":"prt_2","messageID":"msg_1",'
    '"sessionID":"ses_a","type":"text","text":"PONG-TEST5678","time":{"start":2,"end":2}}}\n'
    '{"type":"step_finish","timestamp":3,"sessionID":"ses_a","part":{"id":"prt_3","messageID":"msg_1",'
    '"sessionID":"ses_a","type":"step-finish","reason":"stop","cost":0,"tokens":{"input":9,"output":5}}}\n')


def test_a_real_opencode_answer_is_read_from_part_text():
    """The control, on the REAL shape: the answer comes back as the answer, not the raw stream."""
    import validate_output as V
    text, meta = V.extract_payload(FREE, REAL_OK)
    assert text == "PONG-TEST5678", text
    assert "cli_error" not in meta, meta


def test_an_error_after_a_real_answer_keeps_the_answer():
    """A late error event must not throw away an answer that arrived: it is recorded, and the
    usual length / nonce / exit-code gates judge the answer."""
    import validate_output as V
    late = REAL_OK + OVERLOADED_503.splitlines()[1] + "\n"
    text, meta = V.extract_payload(FREE, late)
    assert text == "PONG-TEST5678", text
    assert "cli_error" not in meta, meta
    assert any("overloaded" in e for e in meta.get("stream_errors", [])), meta


def test_an_error_event_with_no_message_is_still_the_clis_failure():
    import validate_output as V
    bare = OVERLOADED_503.splitlines()[0] + "\n" + '{"type":"error","error":{}}\n' + " " * 500 + "\n"
    text, meta = V.extract_payload(FREE, bare)
    assert meta.get("cli_error") is True, meta
    r = V.classify(FREE, bare, "", 1, timed_out=False, plans_dir=os.devnull, min_chars=1)
    assert r["verdict"] == V.CRASHED, r


if __name__ == "__main__":
    fails = 0
    for _name, _fn in sorted(list(globals().items())):
        if not _name.startswith("test_") or not callable(_fn):
            continue
        try:
            _fn()
        except Exception as _e:
            fails += 1
            print("FAIL %s: %s" % (_name, _e))
    print("%d failure(s)" % fails)
    sys.exit(1 if fails else 0)
