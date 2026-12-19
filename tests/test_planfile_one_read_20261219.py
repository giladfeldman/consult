"""Plan-file recovery reads the chosen file ONCE, and the session-resume recovery is graded
against the token its own session was given (consult 1.2, batch B found-in-passing).

d-c4be0d  The plan file was opened to check this seat's token and opened again to adopt it, so
          what was adopted was not necessarily what was checked. Members: a path the seat named,
          a file found by scanning the plans folder, the choice between two of the seat's own
          files (sized on disk before, on the text read now).
d-4fe493  The token and the quotes may come from two places (stdout and the plan file). Both are
          this seat's own: the plan file is adopted only when it carries this seat's token. The
          controls below pin that a plan file without it never supplies quotes, whatever stdout
          carries.
d-e136df  The session-resume recovery continues the SAME session, which was given the first
          brief, so its answer is graded against that brief's token and challenge. The seat-role
          recovery is a new session and gets a new token (pinned elsewhere).
"""
import io
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

import consult as C  # noqa: E402
import validate_output as V  # noqa: E402

CLAUDE = {"cli": "claude", "provider": "anthropic", "display": "Sonnet"}
NONCE = "CONSULT-ONEREAD-7f3a"
LINE = "def settle(ledger, amount):  # the planted line"
CHALLENGE = [{"file": "ledger.py", "line": 12, "text": LINE}]
BODY = ("## Verification\n\n`%s`\n\n> %s\n\n## Findings\n\n"
        "1. `ledger.py:12` -- settle() never checks the sign of amount, so a negative "
        "transfer credits the payer. Quoted above.\n"
        "2. `ledger.py:40` -- the rounding mode differs from the one in refund().\n"
        % (NONCE, LINE)) + ("Detail. " * 60)
STDOUT = "Done. The full report is in the plan file."


class _OpenSpy:
    """Counts opens of files inside the plans folder and can change a file's content after
    its first read -- the window d-c4be0d names."""

    def __init__(self, monkeypatch, plans, swap_to=None):
        self.plans = os.path.realpath(str(plans))
        self.count = 0
        self.swap_to = swap_to
        real = io.open

        def spy(path, *a, **kw):
            p = os.path.realpath(str(path)) if isinstance(path, (str, os.PathLike)) else ""
            if p.startswith(self.plans) and p.endswith(".md") and "r" in (a[0] if a else kw.get("mode", "r")):
                self.count += 1
                if self.swap_to is not None and self.count == 2:
                    with real(p, "w", encoding="utf-8") as fh:
                        fh.write(self.swap_to)
            return real(path, *a, **kw)

        monkeypatch.setattr(V.io, "open", spy)


def _classify(plans, stdout=STDOUT, nonce=NONCE):
    return V.classify(CLAUDE, stdout, "", returncode=0, nonce=nonce,
                      started_at=time.time() - 300, plans_dir=str(plans), challenge=CHALLENGE)


# ================================================= d-c4be0d: one read per member

def test_a_plan_file_found_by_scanning_is_read_once(tmp_path, monkeypatch):
    (tmp_path / "p.md").write_text(BODY, encoding="utf-8")
    spy = _OpenSpy(monkeypatch, tmp_path)
    r = _classify(tmp_path)
    assert r["plan_file"] and r["verdict"] == V.OK, (r["verdict"], r["reason"])
    assert spy.count == 1, "the plan file was opened %d times" % spy.count


def test_a_plan_file_the_seat_named_is_read_once(tmp_path, monkeypatch):
    p = tmp_path / "named.md"
    p.write_text(BODY, encoding="utf-8")
    spy = _OpenSpy(monkeypatch, tmp_path)
    r = _classify(tmp_path, stdout="Done. Report: %s" % p)
    assert r["plan_file"] and r["verdict"] == V.OK, (r["verdict"], r["reason"])
    assert spy.count == 1, "the plan file was opened %d times" % spy.count


def test_two_of_the_seats_own_files_are_each_read_once(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text(BODY, encoding="utf-8")
    (tmp_path / "b.md").write_text(BODY + "More. " * 40, encoding="utf-8")
    spy = _OpenSpy(monkeypatch, tmp_path)
    r = _classify(tmp_path)
    assert r["plan_file"].endswith("b.md"), r["plan_file"]
    assert spy.count == 2, "two candidates were opened %d times in all" % spy.count


def test_the_adopted_text_is_the_text_that_carried_the_token(tmp_path, monkeypatch):
    """The file changes after the token check: what is adopted must be what was checked."""
    (tmp_path / "p.md").write_text(BODY, encoding="utf-8")
    _OpenSpy(monkeypatch, tmp_path, swap_to="REPLACED after the check\n" * 30)
    r = _classify(tmp_path)
    assert r.get("plan_file"), (r["verdict"], r["reason"])
    assert "REPLACED" not in r["text"], "adopted text read after the token check"
    assert NONCE in r["text"]


def test_find_plan_file_still_returns_a_path(tmp_path):
    """Control: the public helper keeps its contract (an absolute path or None)."""
    (tmp_path / "p.md").write_text(BODY, encoding="utf-8")
    got = V.find_plan_file(STDOUT, time.time() - 300, plans_dir=str(tmp_path), nonce=NONCE)
    assert got == os.path.abspath(str(tmp_path / "p.md"))
    assert V.find_plan_file(STDOUT, time.time() - 300, plans_dir=os.devnull, nonce=NONCE) is None


# ================================================= d-4fe493: controls, both sources are the seat's

def test_control_stdout_with_the_token_does_not_let_a_tokenless_plan_file_supply_quotes(tmp_path):
    (tmp_path / "p.md").write_text(BODY.replace(NONCE, "no token here"), encoding="utf-8")
    r = _classify(tmp_path, stdout="## Verification\n%s\n\n%s" % (NONCE, STDOUT))
    assert not r.get("plan_file"), "a plan file without this seat's token was adopted"
    assert r["challenge"] == {"asked": 1, "matched": 0}, r["challenge"]


def test_control_another_seats_token_in_the_plan_file_supplies_nothing(tmp_path):
    (tmp_path / "p.md").write_text(BODY.replace(NONCE, "CONSULT-OTHERSEAT"), encoding="utf-8")
    r = _classify(tmp_path, stdout="## Verification\n%s\n\n%s" % (NONCE, STDOUT))
    assert not r.get("plan_file")
    assert r["challenge"] == {"asked": 1, "matched": 0}, r["challenge"]


# ================================================= d-e136df: resume graded on its own session's token

def test_the_session_resume_is_graded_against_the_first_briefs_token(tmp_path, monkeypatch):
    brief = tmp_path / "brief.md"
    brief.write_text("# brief\nReview ledger.py.\n", encoding="utf-8")
    cfg = {"seats": {"cur": {"cli": "cursor-agent", "provider": "cursor", "display": "Cursor",
                             "argv": ["cursor-agent"]}}}
    monkeypatch.setattr(C, "consented", lambda *a, **k: True)
    calls = []

    def dispatch(cfg_, name, prompt, **kw):
        calls.append({"prompt": prompt, "extra": kw.get("extra_argv")})
        return {"stdout": "x", "stderr": "", "rc": 0, "timed_out": False,
                "started_at": time.time(), "seconds": 1.0, "resolved": "cursor-agent"}

    graded = []

    def classify(seat, stdout, stderr="", returncode=0, nonce=None, challenge=None, **kw):
        graded.append({"nonce": nonce, "challenge": challenge})
        if len(graded) == 1:
            return {"verdict": V.NARRATION_ONLY, "reason": "trace only", "chars": 1,
                    "resumable": True, "session_id": "sess-1", "text": ""}
        return {"verdict": V.OK, "reason": "", "chars": 900, "text": "answer"}

    monkeypatch.setattr(C, "dispatch", dispatch)
    monkeypatch.setattr(C.V, "classify", classify)
    res = C.run_seat(cfg, "cur", str(brief), "ROUNDKEY", brief_dir=str(tmp_path / "w"),
                     challenge=CHALLENGE, max_attempts=1)
    assert res.get("recovery_attempted") == "resume" and res["verdict"] == V.OK, res
    assert calls[1]["extra"] == ["--resume", "sess-1"], calls
    assert len(graded) == 2
    assert graded[1]["nonce"] == graded[0]["nonce"] == C.seat_nonce("ROUNDKEY", "cur")
    assert graded[1]["challenge"] == graded[0]["challenge"] == CHALLENGE
