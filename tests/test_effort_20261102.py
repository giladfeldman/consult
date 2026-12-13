"""CONSULT_EFFORT maps a seat to its CLI's own reasoning-effort flag (requested 2026-11-02)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C

SONNET = {"cli": "claude"}
SOL = {"cli": "codex"}


def test_claude_seat_gets_effort_flag():
    assert C.effort_argv(SONNET, "sonnet", "sonnet=xhigh,sol=high") == ["--effort", "xhigh"]


def test_codex_seat_gets_reasoning_effort_config():
    assert C.effort_argv(SOL, "sol", "sonnet=xhigh,sol=high") == ["-c", "model_reasoning_effort=high"]


def test_unnamed_seat_keeps_default():
    assert C.effort_argv(SONNET, "opus", "sonnet=xhigh") == []
    assert C.effort_argv(SOL, "sol", "") == []


def test_unknown_level_refuses_rather_than_running_shallower():
    with pytest.raises(ValueError):
        C.effort_argv(SOL, "sol", "sol=extra")


def test_dispatch_puts_effort_before_the_prompt(monkeypatch):
    seen = {}

    def fake_run(argv, cwd, timeout, env, stdin_text=None):
        seen["argv"] = argv
        return "ok", "", 0, False

    cfg = {"seats": {"sol": {"cli": "codex", "argv": ["codex", "exec", "-m", "gpt-6.1-sol"],
                             "prompt_mode": "stdin"}}}
    monkeypatch.setenv("CONSULT_EFFORT", "sol=high")
    monkeypatch.setattr(C, "seat_binary", lambda cfg, name: ("codex", "test"))
    monkeypatch.setattr(C, "_run_bash_seat", fake_run)
    C.dispatch(cfg, "sol", "brief", stdin_text="brief")
    argv = seen["argv"]
    assert argv[-1] == "-"
    assert argv[argv.index("-c") + 1] == "model_reasoning_effort=high"
    assert argv.index("-c") < argv.index("-")


# --- config `effort` key (documented in references/config.md; wired 2026-12-10) ----------

def test_config_effort_is_the_default_for_a_seat():
    assert C.effort_argv(SONNET, "sonnet", "", config_effort={"sonnet": "high"}) == ["--effort", "high"]


def test_consult_effort_env_overrides_the_config_for_that_seat_only():
    cfg_effort = {"sonnet": "high", "sol": "low"}
    assert C.effort_argv(SONNET, "sonnet", "sonnet=xhigh", config_effort=cfg_effort) == ["--effort", "xhigh"]
    assert C.effort_argv(SOL, "sol", "sonnet=xhigh", config_effort=cfg_effort) == \
        ["-c", "model_reasoning_effort=low"]


def test_a_bad_level_in_the_config_is_refused_and_names_the_config():
    with pytest.raises(ValueError) as e:
        C.effort_argv(SOL, "sol", "", config_effort={"sol": "extra"})
    assert "config 'effort'" in str(e.value)


def test_a_config_effort_that_is_not_an_object_is_refused():
    with pytest.raises(ValueError):
        C.effort_argv(SOL, "sol", "", config_effort="sol=high")


def test_dispatch_applies_the_config_effort(monkeypatch):
    seen = {}

    def fake_run(argv, cwd, timeout, env, stdin_text=None):
        seen["argv"] = argv
        return "ok", "", 0, False

    cfg = {"effort": {"sol": "high"},
           "seats": {"sol": {"cli": "codex", "argv": ["codex", "exec", "-m", "gpt-6.1-sol"],
                             "prompt_mode": "stdin"}}}
    monkeypatch.delenv("CONSULT_EFFORT", raising=False)
    monkeypatch.setattr(C, "seat_binary", lambda cfg, name: ("codex", "test"))
    monkeypatch.setattr(C, "_run_bash_seat", fake_run)
    C.dispatch(cfg, "sol", "brief", stdin_text="brief")
    argv = seen["argv"]
    assert argv[argv.index("-c") + 1] == "model_reasoning_effort=high"
