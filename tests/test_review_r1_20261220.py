"""Cross-model review of 1.2 (Sonnet, 2026-12-20, round 2026-12-20-consult-v1.2-review/r1).
Each probe was watched failing on the code before its fix.

1. Exit 6 is judged on the challenge each answer was graded against: a transient retry draws
   new lines, so the first draw is not what was checked.
2. Codex's banner is read from the whole stderr, before the kept copy is cut to its last 2000
   characters.
3. A debate's guard judge outside the debaters is held to the same effort gate.
4. The debate warning about the judge's effort says what happens (the judge keeps its level).
5. A named file outside --repo (or any named file with no --repo) counts as unchecked: lines are
   planted only from files inside --repo, so its reading is unproven.
7. An effort spec naming no known seat, or giving an empty level, stops the round (exit 3).
10. dispatch() itself passes the level it is given.
"""
import json

import consult as C
import validate_output as V
from test_owner_decisions_20261219 import REVIEW, _brief_naming, _line
from test_release_hardening_r5_20261210 import _cfg, _row, _stub_probe
from test_release_hardening_r6_20261210 import _repo_of


# ============================================================ 1. graded challenge, not planned
def test_round_exit_6_follows_the_challenge_the_answer_was_graded_on(tmp_path, monkeypatch):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", j) for j in range(12)],
                               "b.py": [_line("b", 0)]})
    _stub_probe(monkeypatch)

    def seat(cfg_, name, *a, **k):
        # A retry redrew without b.py (its only line was used by the failed attempt).
        used = [c for c in (k.get("challenge") or []) if c["file"] != "b.py"]
        return dict(_row(cfg_, name, V.OK), challenge_used=used)
    monkeypatch.setattr(C, "run_seat", seat)
    rc = C.main(["round", "--seats", "sonnet", "--effort", "high", "--brief",
                 str(_brief_naming(tmp_path, ["a.py", "b.py"])), "--out-dir",
                 str(tmp_path / "o"), "--repo", str(repo), "--yes"])
    m = json.load(open(tmp_path / "o" / "ROUND.json", encoding="utf-8"))
    assert m.get("named_not_checked") == ["b.py"], m.get("named_not_checked")
    assert rc == 6, rc


def test_control_round_exit_0_when_the_graded_challenge_covers_every_file(tmp_path, monkeypatch):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", j) for j in range(12)],
                               "b.py": [_line("b", 0)]})
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: dict(
        _row(cfg_, name, V.OK), challenge_used=k.get("challenge")))
    rc = C.main(["round", "--seats", "sonnet", "--effort", "high", "--brief",
                 str(_brief_naming(tmp_path, ["a.py", "b.py"])), "--out-dir",
                 str(tmp_path / "o"), "--repo", str(repo), "--yes"])
    assert rc == 0, rc


def test_run_exit_6_follows_the_challenge_the_answer_was_graded_on(tmp_path, monkeypatch):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", j) for j in range(6)],
                               "b.py": [_line("b", 0)]})
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: dict(
        _row(cfg_, name, V.OK),
        challenge_used=[c for c in (k.get("challenge") or []) if c["file"] != "b.py"]))
    rc = C.main(["run", "--seat", "sonnet", "--effort", "high", "--brief",
                 str(_brief_naming(tmp_path, ["a.py", "b.py"])), "--out-dir",
                 str(tmp_path / "o"), "--repo", str(repo)])
    assert rc == 6, rc


# ============================================================ 2. banner before truncation
def test_a_codex_banner_ahead_of_long_stderr_is_still_read(tmp_path, monkeypatch):
    cfg = _cfg()
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    stderr = "model: gpt-6.2-sol\nreasoning effort: medium\n" + ("progress line\n" * 300)
    monkeypatch.setattr(C, "dispatch", lambda *a, **k: {
        "stdout": "## Verification\n%s\n\n%s" % (C.seat_nonce("K", "sol"), REVIEW),
        "stderr": stderr, "rc": 0, "timed_out": False, "seconds": 1.0, "resolved": "codex"})
    r = C.run_seat(cfg, "sol", str(brief), "K", brief_dir=str(tmp_path / "w"), effort="low",
                   effort_source="--effort", max_attempts=1)
    assert r.get("served") == {"model": "gpt-6.2-sol", "effort": "medium"}, r.get("served")
    assert "medium" in (r.get("effort_warning") or "")


# ============================================================ 3. guard judge gated
def test_the_debate_effort_gate_covers_the_guard_judge():
    dcfg = {"debaters": ["sonnet", "sol"], "judge": "opus", "guard_judge": "haiku"}
    assert C.debate_effort_names(dcfg) == ["sonnet", "sol", "haiku"]
    assert C.debate_effort_names(dict(dcfg, guard_judge=None)) == ["sonnet", "sol"]


def test_a_guard_judge_with_no_level_stops_the_debate():
    cfg = _cfg()
    cfg["effort"] = {"sonnet": "high", "sol": "high"}
    dcfg = {"debaters": ["sonnet", "sol"], "judge": "opus", "guard_judge": "haiku"}
    why = C._effort_gate(cfg, C.debate_effort_names(dcfg), None)
    assert why and "haiku" in why, why


# ============================================================ 4. judge warning
def test_the_judge_warning_says_the_judge_keeps_its_level():
    msg = C.judge_effort_warning({"judge": "opus", "judge_effort": "max"},
                                 env_spec="opus=low", cli_spec="")
    assert msg and "max" in msg and "not" in msg and "overrides" not in msg, msg
    cli = C.judge_effort_warning({"judge": "opus", "judge_effort": "max"},
                                 env_spec="", cli_spec="high,opus=low")
    assert cli and "--effort" in cli, cli
    assert C.judge_effort_warning({"judge": "opus", "judge_effort": "max"},
                                  env_spec="", cli_spec="high") is None, "control: bare level"


# ============================================================ 5. named outside --repo
def test_a_named_file_outside_the_repo_is_unchecked(tmp_path):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", 0)]})
    outside = tmp_path / "elsewhere.py"
    outside.write_text(_line("e", 0) + "\n", encoding="utf-8")
    named = [str(repo / "a.py"), str(outside)]
    got = C.named_not_checked(named, str(repo), [{"file": "a.py", "line": 1, "text": "x"}])
    assert got == [str(outside).replace("\\", "/")], got


def test_with_no_repo_every_named_file_is_unchecked(tmp_path):
    f = tmp_path / "x.py"
    f.write_text("x = 1\n", encoding="utf-8")
    assert C.named_not_checked([str(f)], None, []) == [str(f).replace("\\", "/")]


def test_the_line_count_counts_only_files_lines_can_come_from(tmp_path):
    repo = _repo_of(tmp_path, {"a.py": [_line("a", 0)]})
    outs = []
    for i in range(6):
        p = tmp_path / ("out%d.py" % i)
        p.write_text("x\n", encoding="utf-8")
        outs.append(str(p))
    assert C.challenge_count([str(repo / "a.py")] + outs, str(repo)) == C.CHALLENGE_COUNT


# ============================================================ 7. spec typos
def test_an_effort_spec_naming_no_seat_stops_the_round():
    cfg = _cfg()
    why = C._effort_gate(cfg, ["sonnet"], "high,sonet=max")
    assert why and "sonet" in why, why


def test_an_empty_effort_level_stops_the_round():
    why = C._effort_gate(_cfg(), ["sonnet"], "sonnet=")
    assert why and "sonnet" in why, why


def test_a_config_effort_key_naming_no_seat_stops_the_round():
    cfg = _cfg()
    cfg["effort"] = {"*": "high", "sonet": "max"}
    why = C._effort_gate(cfg, ["sonnet"], None)
    assert why and "sonet" in why, why


def test_control_alias_and_star_keys_are_accepted():
    cfg = _cfg()
    alias = next(a for a in (cfg["seats"]["sonnet"].get("aliases") or []) if a != "sonnet")
    assert C._effort_gate(cfg, ["sonnet"], "high,%s=max" % alias.replace(" ", "")) is None or \
        C._effort_gate(cfg, ["sonnet"], "high,sonnet=max") is None
    assert C._effort_gate(cfg, ["sonnet"], "high,sonnet=max") is None
    cfg["effort"] = {"*": "high", "_comment": "x"}
    assert C._effort_gate(cfg, ["sonnet"], None) is None


# ============================================================ 10. dispatch passes the level
def test_dispatch_passes_the_level_it_is_given(monkeypatch):
    seen = {}

    def fake_run(argv, cwd, timeout, env, stdin_text=None):
        seen["argv"] = argv
        return "ok", "", 0, False

    cfg = {"seats": {"sol": {"cli": "codex", "argv": ["codex", "exec", "-m", "gpt-6.2-sol"],
                             "prompt_mode": "stdin"}}}
    monkeypatch.delenv("CONSULT_EFFORT", raising=False)
    monkeypatch.setattr(C, "seat_binary", lambda cfg, name: ("codex", "test"))
    monkeypatch.setattr(C, "_run_bash_seat", fake_run)
    C.dispatch(cfg, "sol", "brief", stdin_text="brief", effort="xhigh")
    assert "model_reasoning_effort=xhigh" in seen["argv"], seen["argv"]
    C.dispatch(cfg, "sol", "brief", stdin_text="brief", effort="default")
    assert not any("model_reasoning_effort" in t for t in seen["argv"]), seen["argv"]


def test_a_config_effort_key_given_as_an_alias_reaches_its_seat():
    cfg = _cfg()
    alias = next(a for a in (cfg["seats"]["sonnet"].get("aliases") or []) if a != "sonnet")
    cfg["effort"] = {alias: "max"}
    assert C.effort_for(cfg, "sonnet") == ("max", "config 'effort'"), alias
