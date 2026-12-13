"""Google CLI seats are forbidden (rule of 2026-11-12).

Google's terms forbid third-party software (Claude Code named) accessing an Antigravity/Gemini CLI
login; an account was suspended for the agy consult seat. Class: "a seat drives a CLI login
whose terms forbid automation". Members: (1) agy seat present, (2) flash seat present, (3) any seat on
the agy/gemini/antigravity CLI for ANY model, (4) a ladder that still substitutes into them,
(5) an effort table that still accepts the agy CLI.
"""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C

CFG = C.load_seats()


def test_no_google_seat_is_registered():
    assert not [n for n, s in CFG["seats"].items() if s.get("cli") in ("agy", "gemini", "antigravity")]
    assert "agy" not in CFG["seats"] and "flash" not in CFG["seats"]


def test_no_ladder_substitutes_into_a_google_seat():
    for k, ladder in CFG["substitution"].items():
        if k.startswith("_"):
            continue
        assert not set(ladder) & {"agy", "flash"}, (k, ladder)


@pytest.mark.parametrize("cli,model", [("agy", "gemini-4-argon"), ("agy", "gemini-3.8-flash"),
                                       ("gemini", "gemini-2.5-pro"), ("antigravity", ""),
                                       ("agy", "gpt-oss-120b")])
def test_re_adding_a_google_seat_is_refused(cli, model):
    cfg = copy.deepcopy(CFG)
    argv = [cli] + (["--model", model] if model else []) + ["-p"]
    cfg["seats"]["readded"] = {"cli": cli, "argv": argv, "provider": "google"}
    assert "google-cli-login" in C.forbidden_seat_reason(cfg, "readded")


def test_effort_for_agy_cli_is_refused():
    with pytest.raises(ValueError):
        C.effort_argv({"cli": "agy"}, "x", spec="x=high")


def test_claude_seat_effort_unchanged():
    assert C.effort_argv({"cli": "claude"}, "sonnet", spec="sonnet=xhigh") == ["--effort", "xhigh"]


@pytest.mark.parametrize("cli,argv0", [("bash", "agy"), ("AGY", "agy"), ("agy.exe", "agy.exe"),
                                       ("x", r"C:\Users\o\AppData\Local\agy\bin\agy.exe"),
                                       ("x", "/usr/bin/gemini"), ("x", "antigravity.cmd")])
def test_google_cli_refused_by_binary_not_only_by_cli_label(cli, argv0):
    """The guard keyed on seat['cli'] alone: a re-added seat labelled 'bash' or 'agy.exe' whose argv
    still runs the agy binary loaded clean. Match the argv[0] binary name too."""
    cfg = copy.deepcopy(CFG)
    cfg["seats"]["readded"] = {"cli": cli, "argv": [argv0, "-p"], "provider": "google"}
    assert "google-cli-login" in C.forbidden_seat_reason(cfg, "readded")


def test_claude_and_codex_seats_not_falsely_refused():
    for n in CFG["seats"]:
        assert C.forbidden_seat_reason(CFG, n) == "", n
