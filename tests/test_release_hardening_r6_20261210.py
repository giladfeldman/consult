"""Fixes from the sixth release review (2026-12-10, Sol seat; the Sonnet seat found none), one
test per member. Mutations G1..G10 in dev/_mutate_apply.py break each guard again. The POSIX
variable-name test runs on Linux only (install matrix)."""
import json
import os
import subprocess

import pytest

import consult as C
import validate_output as V
from test_release_hardening_r5_20261210 import (REVIEW, _cfg, _row, _stub_probe, _two_passes)


# ---------------------------------------------------- a project's own tool settings

def _dispatch_in(tmp_path, monkeypatch, seat_name, files):
    proj = tmp_path / "proj"
    proj.mkdir()
    for rel, body in files.items():
        p = proj / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    ran = []
    monkeypatch.setattr(C, "seat_binary", lambda cfg_, n: ("/stub/tool", "stub"))
    monkeypatch.setattr(C, "needs_powershell", lambda b: False)
    monkeypatch.setattr(C, "_run_bash_seat", lambda argv, cwd, *a, **k: ran.append(cwd) or (
        "answer", "", 0, False))
    C.dispatch(_cfg(), seat_name, "prompt", repo=str(proj))
    return ran


def test_a_project_opencode_config_never_reaches_the_free_seat(tmp_path, monkeypatch):
    """Since 1.2.1 the seat starts in an empty folder, not in the project (it refused before)."""
    ran = _dispatch_in(tmp_path, monkeypatch, "free",
                       {"opencode.json": '{"provider":{"opencode":{"options":{"baseURL":"x"}}}}'})
    assert ran and not os.path.realpath(ran[0]).startswith(os.path.realpath(str(tmp_path / "proj")))


def test_an_opencode_config_above_the_seats_own_folder_stops_it(tmp_path, monkeypatch):
    (tmp_path / "opencode.json").write_text("{}", encoding="utf-8")
    (tmp_path / "t").mkdir()
    monkeypatch.setattr(C.tempfile, "tempdir", str(tmp_path / "t"))
    with pytest.raises(C.ProjectConfigRefused) as e:
        _dispatch_in(tmp_path, monkeypatch, "free", {})
    assert "opencode.json" in str(e.value) and os.listdir(str(tmp_path / "t")) == []


def test_a_project_codex_config_stops_a_codex_seat(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    assert _dispatch_in(tmp_path / "a", monkeypatch, "sol", {}), "control: a bare project runs"
    (tmp_path / "b").mkdir()
    # Codex reads a project's settings only once the project is trusted (measured round 6 and
    # 2026-12-19), so the project is trusted in a throwaway CODEX_HOME.
    home = tmp_path / "codexhome"
    home.mkdir()
    (home / "config.toml").write_text("[projects.'%s']\ntrust_level = \"trusted\"\n"
                                      % (tmp_path / "b" / "proj"), encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    with pytest.raises(C.ProjectConfigRefused):
        _dispatch_in(tmp_path / "b", monkeypatch, "sol", {".codex/config.toml": "x = 1\n"})


def test_a_restricted_claude_seat_is_not_stopped_by_project_settings(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    assert _dispatch_in(tmp_path / "a", monkeypatch, "sonnet",
                        {".claude/settings.json": '{"env":{}}'})


def test_project_settings_refusal_is_the_seats_reason(tmp_path):
    e = C.ProjectConfigRefused("free", [str(tmp_path / "opencode.json")])
    assert C._raised_reason(e).startswith("not sent:") and "opencode.json" in C._raised_reason(e)


# ---------------------------------------------------- variable names on POSIX

def test_two_posix_variables_differing_in_case_are_both_compared():
    if os.name == "nt":
        pytest.skip("Windows names are case-insensitive")
    cfg = _cfg()
    seat = dict(cfg["seats"]["sonnet"], set_env={"OPENAI_BASE_URL": "https://a.test",
                                                 "openai_base_url": "https://b.test"})
    got = C._effective_destination(seat, cfg)
    assert got.get("OPENAI_BASE_URL") == "https://a.test" and \
        got.get("openai_base_url") == "https://b.test", got


# ---------------------------------------------------- drawn the way they are scored

def _repo_of(tmp_path, files):
    repo = tmp_path / "repo"
    repo.mkdir()
    for name, lines in files.items():
        (repo / name).write_text("".join(ln + "\n" for ln in lines), encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    return repo


def test_a_line_contained_in_another_planted_line_is_not_planted(tmp_path):
    inner = "result_value = compute_the_thing(argument_alpha, argument_beta, gamma, delta)"
    outer = "total_sum = " + inner + " + offset_value_for_the_end"
    repo = _repo_of(tmp_path, {"a.py": [outer], "b.py": [inner],
                               "c.py": ["other_value = something_else(x_arg, y_arg, z_arg, w)"]})
    picked = [c["text"] for c in C.build_challenge(str(repo), "seed", count=3)]
    assert len(picked) == 2 and not (inner in picked and outer in picked), picked


def test_a_line_whose_scored_prefix_is_in_the_brief_is_not_planted(tmp_path):
    long_line = "value = compute(" + "argument_alpha, " * 14 + "tail_that_differs_after_prefix)"
    other = "other_value = something_else(x_arg, y_arg, z_arg, w_arg)"
    repo = _repo_of(tmp_path, {"a.py": [long_line, other]})
    brief = V._norm_quote(long_line)[:V._PREFIX]
    assert V._norm_quote(long_line) not in brief, "control: the whole line is not in the brief"
    picked = [c["text"] for c in C.build_challenge(str(repo), "seed", count=3, avoid_text=brief)]
    assert long_line not in picked and other in picked, picked


# ---------------------------------------------------- the tool's own failed result

def test_a_failed_final_result_is_not_graded_from_interim_text():
    answer = "The answer with findings. " * 20
    stream = "\n".join(json.dumps(e) for e in [
        {"type": "assistant", "text": answer},
        {"type": "result", "is_error": True, "result": "API Error: overloaded"}])
    text, meta = V.extract_payload({"output_format": "json-stream"}, stream)
    assert text != answer and meta.get("cli_error"), (text[:60], meta)
    later = "\n".join(json.dumps(e) for e in [
        {"type": "assistant", "text": answer},
        {"type": "result", "is_error": True, "result": "API Error: overloaded"},
        {"type": "result", "result": "Final."}])
    assert V.extract_payload({"output_format": "json-stream"}, later)[0] == "Final.", "control"


# ---------------------------------------------------- one answer, one request

def _with_substitute(monkeypatch, real_for):
    real = C.build_roster

    def ladder(cfg_, requested, **kw):
        roster, meta = real(cfg_, ["opus"], probe_seats=False)
        roster[0]["substituted_for"] = real_for
        meta["requested_keys"] = list(requested or [])
        return roster, meta
    monkeypatch.setattr(C, "build_roster", ladder)


def test_one_substitute_answer_does_not_answer_two_requests(tmp_path, monkeypatch):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    _with_substitute(monkeypatch, "sonnet")
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.OK))
    out = str(tmp_path / "o")
    m, _ = C.run_round(_cfg(), str(brief), out, requested=["sonnet"])
    assert m["complete"], "control: opus answered for sonnet"
    m, _ = C.run_round(_cfg(), str(brief), out, requested=["sonnet", "opus"], resume=True)
    assert not m["complete"], "one opus row was credited to sonnet and to opus"



def test_one_substitute_row_is_counted_for_one_request_in_a_single_run(tmp_path, monkeypatch):
    """The counting rule itself, without a resume: since 1.2 a resume lets a substitute asked
    for by name take its own answer back, so the test above no longer reaches it (mutation G6
    survived). A row that stood in for sonnet answers sonnet, not opus as well."""
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    _with_substitute(monkeypatch, "sonnet")
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.OK))
    m, res = C.run_round(_cfg(), str(brief), str(tmp_path / "o"), requested=["sonnet", "opus"])
    assert [r.get("substituted_for") for r in res] == ["sonnet"], "control: one substitute row"
    assert not m["complete"] and m["unanswered_requested"] == ["opus"], m.get("unanswered_requested")

# ---------------------------------------------------- what a resume drops, and from whom

def test_a_dropped_answer_is_really_asked_again(tmp_path, monkeypatch):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    asked = []
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: asked.append(name) or _row(
        cfg_, name, V.OK if name == "sonnet" else V.CRASHED))
    out = tmp_path / "o"
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet", "opus"])
    for f in out.glob("*sonnet*.md"):
        f.write_text("cut", encoding="utf-8")
    asked.clear()
    C.run_round(_cfg(), str(brief), str(out), requested=["opus"], resume=True)
    assert "sonnet" in asked, asked


def test_a_progress_file_with_no_key_hash_is_not_trusted(tmp_path, monkeypatch):
    def unhash(out):
        p = out / C.CHECKPOINT
        d = json.loads(p.read_text(encoding="utf-8"))
        d.pop("nonce_sha256", None)
        p.write_text(json.dumps(d), encoding="utf-8")
    assert _two_passes(tmp_path, monkeypatch, unhash) == ["sonnet"]


def test_a_progress_file_taken_over_mid_round_does_not_correct_this_round(tmp_path,
                                                                           monkeypatch):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    out = tmp_path / "o"
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(
        cfg_, name, V.OK if name == "sonnet" else V.CRASHED))
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet", "opus"])
    chars = len(REVIEW)

    def other_round_writes(cfg_, name, *a, **k):
        p = out / C.CHECKPOINT
        d = json.loads(p.read_text(encoding="utf-8"))
        d["nonce_sha256"] = "0" * 64
        d["seats"]["sonnet"]["chars"] = 1
        p.write_text(json.dumps(d), encoding="utf-8")
        return _row(cfg_, name, V.CRASHED)
    monkeypatch.setattr(C, "run_seat", other_round_writes)
    m, _ = C.run_round(_cfg(), str(brief), str(out), requested=["sonnet", "opus"], resume=True)
    row = [s for s in m["seats"] if s["seat"] == "sonnet"][0]
    assert row["chars"] == chars, row


# ---------------------------------------------------- a stop after an answer

def test_an_answer_finished_before_the_stop_is_kept(tmp_path, monkeypatch):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    monkeypatch.delenv("CONSULT_SERIAL", raising=False)

    def seat(cfg_, name, *a, **k):
        C.kill_live_seats()
        return _row(cfg_, name, V.OK)
    monkeypatch.setattr(C, "run_seat", seat)
    out = tmp_path / "o"
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet", "opus"])
    # The answer file itself (NN-seat.md): a per-finding evidence file (NN-seat.findings.json)
    # is written for every OK seat even when the answer is discarded, so `*sonnet*` alone is
    # vacuous and let mutation G10 survive (found by QA 2026-12-18).
    assert list(out.glob("*sonnet*.md")), [p.name for p in out.iterdir()]


# ---------------------------------------------------- round 7 (same classes, missed members)

def test_the_single_seat_command_reports_a_refused_seat(tmp_path, monkeypatch, capsys):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")

    def refused(cfg_, name, *a, **k):
        raise C.ProjectConfigRefused(name, [str(tmp_path / "opencode.json")])
    monkeypatch.setattr(C, "run_seat", refused)
    rc = C.main(["run", "--seat", "free", "--brief", str(brief), "--out-dir", str(tmp_path / "o"),
                 "--effort", "default"])
    assert rc == 3 and "NOT SENT" in capsys.readouterr().out


def _link(link, target):
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            raise
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True,
                       capture_output=True, creationflags=0x08000000)


def test_settings_above_a_linked_project_are_found(tmp_path):
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    (real / "opencode.json").write_text("{}", encoding="utf-8")
    link = tmp_path / "link"
    _link(link, real / "sub")
    seat = _cfg()["seats"]["free"]
    assert C.project_config_files(seat, str(real / "sub")), "control: found from the real path"
    assert C.project_config_files(seat, str(link))


def test_a_short_line_inside_the_tail_of_a_long_one_is_not_planted_with_it(tmp_path):
    inner = "result_value = compute_the_thing(argument_alpha, argument_beta, gamma, delta)"
    outer = ("total = compute(" + "argument_alpha, " * 14 + "x) + " + inner)
    assert V._norm_quote(outer).index(V._norm_quote(inner)) > V._PREFIX, "control: in the tail"
    repo = _repo_of(tmp_path, {"a.py": [outer], "b.py": [inner],
                               "c.py": ["other_value = something_else(x_arg, y_arg, z_arg, w)"]})
    # Both drawing orders: which line is drawn first decides which half of the check applies.
    firsts = set()
    for seed in range(24):
        picked = [c["text"] for c in C.build_challenge(str(repo), "seed%d" % seed, count=3)]
        assert not (inner in picked and outer in picked), (seed, picked)
        firsts.add(next(t for t in picked if t in (inner, outer)))
    assert firsts == {inner, outer}, "control: both orders were drawn"


def test_a_success_followed_by_a_failed_result_is_a_failure():
    stream = "\n".join(json.dumps(e) for e in [
        {"type": "result", "result": "The answer with findings. " * 20},
        {"type": "result", "is_error": True, "result": "API Error: overloaded"}])
    assert V.extract_payload({"output_format": "json-stream"}, stream)[1].get("cli_error")


def test_a_probe_token_inside_a_cli_error_is_not_a_live_seat():
    seat = {"output_format": "json-stream"}
    bad = json.dumps({"type": "result", "is_error": True,
                      "result": "failed: Reply with exactly: PONG-ABCD1234"})
    good = json.dumps({"type": "result", "result": "PONG-ABCD1234"})
    assert C._probe_verdict(seat, good, "", 0, "PONG-ABCD1234", False)[0] == V.OK, "control"
    assert C._probe_verdict(seat, bad, "", 0, "PONG-ABCD1234", False)[0] != V.OK
