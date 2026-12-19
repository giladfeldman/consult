"""What a .cmd or .ps1 seat shim receives (debts d-9cbe3e, d-e4802b, d-7a4f60; 2026-12-19).

The class: text consult hands a script shim (stdin or an argument) arrives altered, silently.
Members, one probe each:
- stdin through a .cmd shim: Windows PowerShell's pipeline turned LF into CRLF and added a newline
- stdin through a .ps1 shim: same
- an argument with % & ^ | < >, a double quote or a line break through a .cmd shim: cmd.exe re-parses it
  (a path such as C:\\Users\\A&B\\... ran as "A"); it cannot be passed intact, so it is refused
  before anything starts, naming the character
- an argument with a double quote through a .ps1 shim: WinPS 5.1 drops it on the shim's call to
  its native program; refused the same way
- controls: % & ^ through a .ps1 shim arrive intact (measured), and every character reaches an
  .exe intact
Windows only: these are Windows launchers.
"""
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import consult as C  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows script shims")

STUB = r'''import json, os, sys
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ran.txt"), "a").write("x")
data = sys.stdin.buffer.read()
print(json.dumps({"args": sys.argv[1:], "stdin": data.hex()}))
'''
STDIN = "brief line 1\ncafé ü 张 line 2\n"


@pytest.fixture
def stubs(tmp_path):
    (tmp_path / "stub.py").write_text(STUB, encoding="utf-8")
    py = sys.executable
    (tmp_path / "seat.cmd").write_bytes(
        ('@echo off\r\n"%s" "%%~dp0stub.py" %%*\r\n' % py).encode("utf-8"))
    (tmp_path / "seat.ps1").write_bytes((
        'if ($MyInvocation.ExpectingInput) { $input | & "%s" "$PSScriptRoot\\stub.py" $args }'
        ' else { & "%s" "$PSScriptRoot\\stub.py" $args }\r\nexit $LASTEXITCODE\r\n' % (py, py)
    ).encode("utf-8"))
    return tmp_path


def _run(stubs, name, args, stdin=None):
    exe = name if os.path.isabs(name) else str(stubs / name)
    out, err, rc, _to = C.launch_seat([exe] + args, str(stubs), 120, dict(os.environ),
                                      stdin_text=stdin)
    return out, err, rc


def _ran(stubs):
    return (stubs / "ran.txt").exists()


@pytest.mark.parametrize("shim", ["seat.cmd", "seat.ps1"])
def test_stdin_reaches_a_shim_byte_for_byte(stubs, shim):
    out, err, rc = _run(stubs, shim, ["x"], stdin=STDIN)
    assert rc == 0, (out, err)
    got = bytes.fromhex(json.loads(out.strip().splitlines()[-1])["stdin"])
    assert got == STDIN.encode("utf-8"), got


@pytest.mark.parametrize("ch", ["%", "&", "^", "|", "<", ">", '"', "\n"])
def test_a_cmd_shim_argument_it_cannot_pass_intact_is_refused(stubs, ch):
    out, err, rc = _run(stubs, "seat.cmd", ["a%sb" % ch])
    assert rc != 0
    assert "cannot pass" in err and repr(ch) in err, err
    assert not _ran(stubs), "the shim was started anyway"


def test_a_ps1_shim_argument_with_a_double_quote_is_refused(stubs):
    out, err, rc = _run(stubs, "seat.ps1", ['say "hi"'])
    assert rc != 0 and "cannot pass" in err, err
    assert not _ran(stubs)


def test_control_percent_ampersand_caret_reach_a_ps1_shim_intact(stubs):
    args = ["100% done %PATH%", "a&b", "x^y"]
    out, err, rc = _run(stubs, "seat.ps1", args)
    assert rc == 0, err
    assert json.loads(out.strip().splitlines()[-1])["args"] == args


def test_control_every_character_reaches_an_exe_intact(stubs):
    args = ["100% done %PATH%", "a&b", "x^y", 'say "hi"', "p|q<r>s"]
    out, err, rc = _run(stubs, sys.executable, [str(stubs / "stub.py")] + args)
    assert rc == 0, err
    assert json.loads(out.strip().splitlines()[-1])["args"] == args


def test_control_a_plain_argument_reaches_a_cmd_shim(stubs):
    out, err, rc = _run(stubs, "seat.cmd", ["two words", "café ü 张"])
    assert rc == 0, err
    assert json.loads(out.strip().splitlines()[-1])["args"] == ["two words", "café ü 张"]
