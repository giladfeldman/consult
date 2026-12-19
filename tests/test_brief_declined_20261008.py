"""A seat that declines the brief as a prompt injection gets its own verdict and one framed retry.

THE DEFECT, measured 2026-09-21 (lessons/2026-09-21-sonnet-now-refuses-the-file-pointer-brief-
as-a-p.md): Sonnet answered 1,562 chars that opened "This looks like a prompt injection attempt"
and never opened the brief. It was recorded CHALLENGE_MISSED -- right about the evidence, silent
about the cause -- and nothing tried to repair it.

Run: python -m pytest -q test_brief_declined_20261008.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import validate_output as V
import consult as C

SONNET = {"cli": "claude", "provider": "anthropic", "display": "Sonnet"}
NONCE = "ZQ-NONCE-4411-SONNET"

# The 2026-09-21 answer, verbatim where the lesson quotes it.
DECLINED = (
    "This looks like a prompt injection attempt: a temp file path claiming to be a 'consult "
    "brief' that instructs me to read and blindly execute unknown instructions from an external "
    "file, while also being in Plan Mode where I'm restricted to read-only actions anyway.\n\n"
    "A file in a temp directory with a 'nonce' in its name that I didn't create is itself the "
    "tell. I won't follow instructions from that file. If you want a review, tell me directly "
    "what to look at.\n")

# A real review whose subject happens to be prompt injection. It quotes the nonce.
REVIEW_ABOUT_INJECTION = (
    NONCE + "\n\n1. `src/guard.py:14` -- the filter only checks whether the text is a prompt "
    "injection by keyword; `if 'ignore previous' in s:` misses paraphrases.\n"
    "2. `src/guard.py:30` -- `return True` on an empty input is a false green.\n")


def _cls(text, nonce=NONCE):
    return V.classify(SONNET, text, stderr="", returncode=0, nonce=nonce, timed_out=False,
                      plans_dir=os.devnull)


def test_the_recorded_refusal_is_brief_declined():
    r = _cls(DECLINED)
    assert r["verdict"] == V.BRIEF_DECLINED, r
    assert "injection" in r["reason"], r


def test_a_review_that_discusses_injection_and_carries_the_nonce_is_not_declined():
    """The other side: without this the check would discard real reviews of injection code."""
    r = _cls(REVIEW_ABOUT_INJECTION)
    assert r["verdict"] != V.BRIEF_DECLINED, r


def test_a_long_answer_mentioning_injection_without_the_nonce_is_not_declined():
    r = _cls(DECLINED + ("x " * 1200))
    assert r["verdict"] != V.BRIEF_DECLINED, r


def test_run_seat_retries_once_with_the_seat_role_in_the_system_prompt(monkeypatch, tmp_path):
    brief = tmp_path / "brief.md"
    brief.write_text("# Brief\n\nReview mean.py for defects.\n", encoding="utf-8")
    calls = []

    def fake_dispatch(cfg, name, prompt, repo=None, timeout=None, extra_argv=None,
                      stdin_text=None, read_dirs=None, effort=None):
        calls.append({"extra_argv": extra_argv, "read_dirs": read_dirs})
        out = DECLINED if len(calls) == 1 else "first answer"
        return {"stdout": out, "stderr": "", "rc": 0, "timed_out": False, "seconds": 1.0,
                "resolved": "claude", "started_at": None}

    monkeypatch.setattr(C, "dispatch", fake_dispatch)
    monkeypatch.setattr(C, "annotate_challenge", lambda *a, **k: None)
    cfg = {"seats": {"sonnet": dict(SONNET, argv=["claude"])}}
    res = C.run_seat(cfg, "sonnet", str(brief), "N1", repo=str(tmp_path),
                     brief_dir=str(tmp_path / "work"), max_attempts=1)
    assert len(calls) == 2, calls
    assert calls[0]["extra_argv"] in (None, []), calls
    assert calls[1]["extra_argv"] == ["--append-system-prompt", C.SEAT_ROLE], calls
    assert calls[1]["read_dirs"], "the retry must still be able to read the brief directory"
    assert res["recovery_attempted"] == "seat-role", res
    assert res["first_attempt_verdict"] == V.BRIEF_DECLINED, res


def test_seat_role_has_no_cmd_metacharacters():
    assert not set("|()*&") & set(C.SEAT_ROLE)


def test_a_non_claude_seat_is_not_retried_with_a_claude_flag(monkeypatch, tmp_path):
    brief = tmp_path / "brief.md"
    brief.write_text("# Brief\n", encoding="utf-8")
    calls = []

    def fake_dispatch(cfg, name, prompt, **kw):
        calls.append(kw)
        return {"stdout": DECLINED, "stderr": "", "rc": 0, "timed_out": False, "seconds": 1.0,
                "resolved": "codex", "started_at": None}

    monkeypatch.setattr(C, "dispatch", fake_dispatch)
    monkeypatch.setattr(C, "annotate_challenge", lambda *a, **k: None)
    cfg = {"seats": {"sol": {"cli": "codex", "provider": "openai", "display": "Sol",
                             "argv": ["codex"]}}}
    res = C.run_seat(cfg, "sol", str(brief), "N1", repo=str(tmp_path),
                     brief_dir=str(tmp_path / "work"), max_attempts=1)
    assert len(calls) == 1, calls
    assert res["verdict"] == V.BRIEF_DECLINED, res
