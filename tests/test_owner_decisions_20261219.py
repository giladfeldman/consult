"""The owner's v1.2 decisions (2026-12-19), each probe watched failing on the code before them.

1. Quote check, stricter: a correct quote from EVERY planted file (it was "at least two files");
   one line planted per named file, up to CHALLENGE_MAX; a named file that gets no planted line
   ends `run` and `round` with exit 6 (the answer is kept; reading that file is unproven).
   d-bece16, d-f5c97c (stays strict), d-af1a95.
2. A stdin seat's token proves delivery, not reading: its proof label says so. d-8a1c1a.
3. A preapproved seat is pinned on first use: its fingerprint is recorded, and a changed
   destination asks again. d-8b390c (a).
4. Effort is explicit: every seat a round contacts runs at a stated effort (a level, or
   `default` for the tool's own), from --effort, CONSULT_EFFORT or the config; a round with a
   seat at no stated effort is not started (exit 3). The level is passed to the tool, recorded
   in ROUND.json with the model, and Codex's own banner is checked against it.
"""
import json
import os

import pytest

import consult as C
import validate_output as V
from test_release_hardening_r5_20261210 import _cfg, _row, _stub_probe
from test_release_hardening_r6_20261210 import _repo_of

CODEX = {"cli": "codex", "provider": "openai", "display": "Sol", "prompt_mode": "stdin"}
CLAUDE = {"cli": "claude", "provider": "anthropic", "display": "Sonnet"}
NONCE = "CONSULT-OWNER-1219"
REVIEW = ("## Findings\n\n1. `a.py:1` -- the total is computed before the guard, so an empty "
          "list divides by zero. Evidence quoted below.\n" + "Detail line. " * 40)


def _line(tag, i):
    return "%s_%02d = compute_something_long(argument_%02d, other_value, and_more_here)" % (tag, i, i)


def _ch(files):
    """files: {name: n_lines} -> a challenge with that many lines from each file."""
    return [{"file": f, "line": i + 1, "text": _line(f[0], i)}
            for f, n in files.items() for i in range(n)]


def _answer(quoted):
    return "## Verification\n%s\n\n%s\n\n%s" % (
        NONCE, "\n".join("> %s" % c["text"] for c in quoted), REVIEW)


# ===================================================================== 1. every planted file

def test_three_files_quoted_from_two_is_not_a_proof_of_reading():
    ch = _ch({"a.py": 1, "b.py": 1, "c.py": 1})
    r = V.classify(CLAUDE, _answer(ch[:2]), nonce=NONCE, challenge=ch, plans_dir=os.devnull)
    assert r["verdict"] == V.CHALLENGE_MISSED, (r["verdict"], r["reason"])


def test_control_three_files_each_quoted_passes():
    ch = _ch({"a.py": 1, "b.py": 1, "c.py": 1})
    r = V.classify(CLAUDE, _answer(ch), nonce=NONCE, challenge=ch, plans_dir=os.devnull)
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


def test_control_one_file_tolerates_one_misquote():
    ch = _ch({"a.py": 3})
    r = V.classify(CLAUDE, _answer(ch[:2]), nonce=NONCE, challenge=ch, plans_dir=os.devnull)
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


def test_control_two_files_with_the_single_line_misquoted_stays_missed():
    """d-f5c97c, decided strict: b.py's only line misquoted means b.py is unproven."""
    ch = _ch({"a.py": 2, "b.py": 1})
    r = V.classify(CLAUDE, _answer(ch[:2]), nonce=NONCE, challenge=ch, plans_dir=os.devnull)
    assert r["verdict"] == V.CHALLENGE_MISSED, (r["verdict"], r["reason"])


def _brief_naming(tmp_path, names):
    b = tmp_path / "brief.md"
    b.write_text("# brief\n\nReview %s please.\n" % ", ".join(names), encoding="utf-8")
    return b


def test_every_named_file_gets_a_planted_line(tmp_path, monkeypatch):
    files = {"f%d.py" % i: [_line("f%d" % i, j) for j in range(4)] for i in range(5)}
    repo = _repo_of(tmp_path, files)
    got = {}

    def seat(cfg_, name, *a, **k):
        got["ch"] = k.get("challenge")
        return _row(cfg_, name, V.OK)
    monkeypatch.setattr(C, "run_seat", seat)
    rc = C.main(["run", "--seat", "sonnet", "--effort", "high", "--brief",
                 str(_brief_naming(tmp_path, sorted(files))), "--out-dir", str(tmp_path / "o"),
                 "--repo", str(repo)])
    assert rc == 0, rc
    assert {c["file"] for c in got["ch"]} == set(files), got["ch"]


def test_run_exits_6_when_a_named_file_has_no_quotable_line(tmp_path, monkeypatch, capsys):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", j) for j in range(4)], "short.py": ["x = 1"]})
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.OK))
    rc = C.main(["run", "--seat", "sonnet", "--effort", "high", "--brief",
                 str(_brief_naming(tmp_path, ["a.py", "short.py"])),
                 "--out-dir", str(tmp_path / "o"), "--repo", str(repo)])
    assert rc == 6, rc
    assert "short.py" in capsys.readouterr().out
    assert (tmp_path / "o" / "sonnet.md").is_file(), "the answer is kept"


def test_control_run_exits_0_when_every_named_file_is_quoted(tmp_path, monkeypatch):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", j) for j in range(4)], "short.py": ["x = 1"]})
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.OK))
    rc = C.main(["run", "--seat", "sonnet", "--effort", "high", "--brief",
                 str(_brief_naming(tmp_path, ["a.py"])), "--out-dir", str(tmp_path / "o"),
                 "--repo", str(repo)])
    assert rc == 0, rc


def test_round_exits_6_when_a_named_file_has_no_quotable_line(tmp_path, monkeypatch):
    # Enough lines in a.py for three seats' own lines, so only short.py goes unchecked.
    repo = _repo_of(tmp_path, {"a.py": [_line("a", j) for j in range(12)], "short.py": ["x = 1"]})
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.OK))
    rc = C.main(["round", "--seats", "sonnet,sol,fable", "--effort", "high", "--brief",
                 str(_brief_naming(tmp_path, ["a.py", "short.py"])),
                 "--out-dir", str(tmp_path / "o"), "--repo", str(repo), "--yes"])
    m = json.load(open(tmp_path / "o" / "ROUND.json", encoding="utf-8"))
    assert m.get("named_not_checked") == ["short.py"], m.get("named_not_checked")
    assert rc == 6, rc


# ===================================================================== 2. stdin token

def test_a_stdin_seats_token_is_labelled_delivered_not_read():
    text = "## Verification\n%s\n\n%s" % (NONCE, REVIEW)
    r = V.classify(CODEX, text, nonce=NONCE, plans_dir=os.devnull)
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])
    assert "delivered, not read" in r["proof"], r["proof"]


def test_control_a_pointer_seats_token_shows_the_brief_was_opened():
    text = "## Verification\n%s\n\n%s" % (NONCE, REVIEW)
    r = V.classify(CLAUDE, text, nonce=NONCE, plans_dir=os.devnull)
    assert "delivered, not read" not in r["proof"] and "brief token only" in r["proof"], r["proof"]


# ===================================================================== 3. preapproved, pinned

def _preapproved(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    cfg = _cfg()
    cfg["consent"] = {"preapproved": ["sonnet"]}
    return cfg


@pytest.mark.real_consent
def test_a_preapproved_seat_is_pinned_on_first_use(tmp_path, monkeypatch):
    cfg = _preapproved(tmp_path, monkeypatch)
    assert C.consented(cfg, "sonnet"), "control: preapproved"
    rec = (C._load_consent().get("approved") or {}).get("sonnet") or {}
    assert rec.get("fingerprint") == C.consent_fingerprint(cfg["seats"]["sonnet"], cfg), rec
    assert rec.get("pinned") == "preapproved", rec


@pytest.mark.real_consent
def test_a_preapproved_seat_whose_destination_changed_asks_again(tmp_path, monkeypatch):
    cfg = _preapproved(tmp_path, monkeypatch)
    assert C.consented(cfg, "sonnet")
    cfg["seats"]["sonnet"] = dict(cfg["seats"]["sonnet"], argv=["claude", "--print", "--model",
                                                                 "elsewhere"])
    assert not C.consented(cfg, "sonnet"), "a changed preapproved seat ran unasked"


@pytest.mark.real_consent
def test_control_an_unchanged_preapproved_seat_runs(tmp_path, monkeypatch):
    cfg = _preapproved(tmp_path, monkeypatch)
    assert C.consented(cfg, "sonnet") and C.consented(cfg, "sonnet")


# ===================================================================== 4. effort, explicit

def test_effort_levels_are_the_measured_ones():
    """claude 2.1.348 and codex-cli 0.179.0 (gpt-6.2-sol, gpt-6-luna), measured 2026-12-19."""
    assert C.EFFORT_LEVELS["claude"] == ("low", "medium", "high", "xhigh", "max")
    assert C.EFFORT_LEVELS["codex"] == ("low", "medium", "high", "xhigh", "max")


@pytest.mark.parametrize("spec,want", [
    ("high", {"sonnet": "high", "sol": "high"}),
    ("sonnet=xhigh,sol=low", {"sonnet": "xhigh", "sol": "low"}),
    ("default", {"sonnet": "default", "sol": "default"}),
])
def test_the_effort_option_sets_each_seat(spec, want):
    cfg = _cfg()
    got = {n: C.effort_for(cfg, n, cli_spec=spec)[0] for n in want}
    assert got == want


def test_a_seat_with_no_stated_effort_is_found(monkeypatch):
    monkeypatch.delenv("CONSULT_EFFORT", raising=False)
    cfg = _cfg()
    cfg["effort"] = {"sonnet": "high"}
    assert C.missing_effort(cfg, ["sonnet", "sol"], cli_spec=None) == ["sol"]
    assert C.missing_effort(cfg, ["sonnet", "sol"], cli_spec="sol=low") == []


def test_round_with_no_effort_is_not_started(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("CONSULT_EFFORT", raising=False)
    sent = []
    monkeypatch.setattr(C, "run_seat", lambda *a, **k: sent.append(a) or {})
    rc = C.main(["round", "--seats", "sonnet", "--brief", str(_brief_naming(tmp_path, ["x"])),
                 "--out-dir", str(tmp_path / "o"), "--yes"])
    out = capsys.readouterr().out
    assert rc == 3 and not sent, (rc, out[-400:])
    assert "--effort" in out and "sonnet" in out


def test_run_with_no_effort_is_not_started(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("CONSULT_EFFORT", raising=False)
    sent = []
    monkeypatch.setattr(C, "run_seat", lambda *a, **k: sent.append(a) or {})
    rc = C.main(["run", "--seat", "sonnet", "--brief", str(_brief_naming(tmp_path, ["x"])),
                 "--out-dir", str(tmp_path / "o")])
    assert rc == 3 and not sent, rc


def test_the_level_reaches_the_tool_and_default_adds_no_flag():
    cfg = _cfg()
    assert C.effort_argv(cfg["seats"]["sonnet"], "sonnet", level="max") == ["--effort", "max"]
    assert C.effort_argv(cfg["seats"]["sol"], "sol", level="xhigh") == [
        "-c", "model_reasoning_effort=xhigh"]
    assert C.effort_argv(cfg["seats"]["sonnet"], "sonnet", level="default") == []
    with pytest.raises(ValueError):
        C.effort_argv(cfg["seats"]["sonnet"], "sonnet", level="minimal")


def test_a_substitute_runs_at_the_effort_of_the_request_it_stands_in_for():
    cfg = _cfg()
    assert C.effort_for(cfg, "opus", cli_spec="sonnet=xhigh", stands_in_for="sonnet")[0] == "xhigh"


def test_codex_banner_is_read_and_checked():
    err = ("workdir: C:\\x\nmodel: gpt-6.2-sol\nprovider: openai\n"
           "reasoning effort: low\nreasoning summaries: none\n")
    assert C.served_by_banner(err) == {"model": "gpt-6.2-sol", "effort": "low"}
    assert C.served_by_banner("no banner here") == {}


def test_round_json_records_model_and_effort_per_seat(tmp_path, monkeypatch):
    _stub_probe(monkeypatch)
    seen = {}

    def seat(cfg_, name, *a, **k):
        seen[name] = k.get("effort")
        return dict(_row(cfg_, name, V.OK), effort={"level": k.get("effort"), "source": "--effort"},
                    model="sonnet")
    monkeypatch.setattr(C, "run_seat", seat)
    rc = C.main(["round", "--seats", "sonnet", "--effort", "xhigh", "--brief",
                 str(_brief_naming(tmp_path, ["x"])), "--out-dir", str(tmp_path / "o"), "--yes"])
    m = json.load(open(tmp_path / "o" / "ROUND.json", encoding="utf-8"))
    row = m["seats"][0]
    assert seen.get("sonnet") == "xhigh", seen
    assert row.get("effort", {}).get("level") == "xhigh" and row.get("model") == "sonnet", row
    assert rc in (0, 2), rc


def test_a_codex_banner_that_disagrees_with_the_level_is_a_warning(tmp_path, monkeypatch):
    cfg = _cfg()
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    banner = "model: gpt-6.2-sol\nreasoning effort: medium\n"
    monkeypatch.setattr(C, "dispatch", lambda *a, **k: {
        "stdout": "## Verification\n%s\n\n%s" % (C.seat_nonce("K", "sol"), REVIEW),
        "stderr": banner, "rc": 0, "timed_out": False, "seconds": 1.0, "resolved": "codex"})
    r = C.run_seat(cfg, "sol", str(brief), "K", brief_dir=str(tmp_path / "w"), effort="low",
                   effort_source="--effort", max_attempts=1)
    assert r["served"] == {"model": "gpt-6.2-sol", "effort": "medium"}, r.get("served")
    assert "medium" in (r.get("effort_warning") or ""), r.get("effort_warning")
    ok = C.run_seat(cfg, "sol", str(brief), "K", brief_dir=str(tmp_path / "w2"), effort="medium",
                    effort_source="--effort", max_attempts=1)
    assert not ok.get("effort_warning"), "control: matching level, no warning"


def test_the_judges_own_level_outranks_a_bare_effort(tmp_path, monkeypatch):
    _stub_probe(monkeypatch)
    seen = {}
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: seen.update(
        {name: k.get("effort")}) or _row(cfg_, name, V.OK))
    cfg = _cfg()
    cfg["_effort_spec"] = "low"
    cfg["_effort_override"] = {"opus": "max"}
    brief = _brief_naming(tmp_path, ["x"])
    C.run_round(cfg, str(brief), str(tmp_path / "o"), requested=["opus"])
    assert seen.get("opus") == "max", seen
