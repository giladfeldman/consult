"""consult under student conditions: a free model as the caller, a course folder with its own
opencode.json, and runs where nobody can be asked for consent (all three failed 2026-12-20).

Run: python -m pytest -q tests/test_student_conditions_20261222.py
"""
import copy
import io
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import consult as C  # noqa: E402

DEEPSEEK = "opencode/deepseek-v4.1-flash-free"


@pytest.fixture
def cfg():
    return copy.deepcopy(C.load_seats())


# --- a project with its own opencode.json --------------------------------------------------

@pytest.fixture
def launched(monkeypatch):
    calls = []

    def fake(argv, cwd, timeout, env, stdin_text=""):
        with io.open(_brief_of(argv), encoding="utf-8") as fh:
            brief = fh.read()
        calls.append({"cwd": cwd, "pwd": env.get("PWD"), "brief": brief,
                      "listing": os.listdir(cwd), "prompt": argv[-1]})
        return "", "429 rate limit exceeded", 1, False

    def _brief_of(argv):
        return argv[-1].split("Read the file at ")[1].split(" in full")[0]

    monkeypatch.setattr(C, "launch_seat", fake)
    monkeypatch.setattr(C, "seat_binary", lambda *_a: ("opencode", "test"))
    monkeypatch.setattr(C, "consented", lambda *a, **k: True)
    monkeypatch.setattr(C, "record_health", lambda *a, **k: None)
    return calls


@pytest.mark.parametrize("name", ["opencode.json", "opencode.jsonc", ".opencode/agent/plan.md"])
def test_the_free_seat_runs_on_a_course_folder_with_its_own_settings(cfg, launched, tmp_path, name):
    course = tmp_path / "Zoë (course) & more"
    target = course / name
    target.parent.mkdir(parents=True)
    target.write_text("{}", encoding="utf-8")
    brief = tmp_path / "brief.md"
    brief.write_text("Review analysis.py.", encoding="utf-8")
    assert C.project_config_files(cfg["seats"]["free"], str(course)), "control: it is a settings file"
    C.run_seat(cfg, "free", str(brief), "CONSULT-ABC", repo=str(course), max_attempts=1)
    assert launched, "the seat was refused"
    call = launched[0]
    assert call["listing"] == [] and os.path.abspath(call["cwd"]) == call["pwd"]
    assert not C.project_config_files(cfg["seats"]["free"], call["cwd"])
    assert "`%s`" % os.path.realpath(str(course)) in call["brief"], call["brief"][:400]
    assert str(course) not in call["prompt"], "a path a .cmd wrapper could re-parse stays out of argv"


def test_a_settings_file_above_the_empty_folder_still_refuses(cfg, launched, tmp_path, monkeypatch):
    (tmp_path / "opencode.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(C.tempfile, "mkdtemp", lambda **k: str(_mk(tmp_path / "scratch")))
    with pytest.raises(C.ProjectConfigRefused):
        C.dispatch(cfg, "free", "x", repo=str(tmp_path))
    assert launched == []


def _mk(p):
    p.mkdir(exist_ok=True)
    return p


def test_other_seats_get_no_project_folder_line(cfg, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(C, "consented", lambda *a, **k: True)
    monkeypatch.setattr(C, "name_project_folder", lambda *a: seen.append(a))

    def stop(*_a, **_k):
        raise RuntimeError("stop before sending")
    monkeypatch.setattr(C, "dispatch", stop)
    (tmp_path / "b.md").write_text("x", encoding="utf-8")
    for name in ("sonnet", "sol"):
        with pytest.raises(RuntimeError):
            C.run_seat(cfg, name, str(tmp_path / "b.md"), "N", repo=str(tmp_path))
    assert seen == []


# --- never the caller's own free model -----------------------------------------------------

@pytest.mark.parametrize("caller", [DEEPSEEK, "deepseek-v4.1-flash-free",
                                    "openrouter/deepseek/deepseek-v4.1-flash:free",
                                    "opencode/mimo-v2.6-flash-free",
                                    "opencode/nemotron-3.5-lightning-free"])
def test_the_free_seat_is_never_the_callers_model(cfg, caller):
    C.avoid_caller_model(cfg, caller)
    free = cfg["seats"]["free"]
    assert C.model_id_key(C.seat_model(free)) != C.model_id_key(caller)
    probe = free["probe_argv"]
    assert probe[probe.index("--model") + 1] == C.seat_model(free), "probe and round ask one model"


@pytest.mark.parametrize("caller", ["", None, "opus", "opencode/some-other-model-2-free"])
def test_another_caller_leaves_the_seat_alone(cfg, caller):
    before = copy.deepcopy(cfg["seats"])
    C.avoid_caller_model(cfg, caller)
    assert cfg["seats"] == before


def test_a_changed_model_needs_its_own_consent(cfg):
    before = C.consent_fingerprint(cfg["seats"]["free"], cfg)
    C.avoid_caller_model(cfg, C.seat_model(cfg["seats"]["free"]))
    assert C.consent_fingerprint(cfg["seats"]["free"], cfg) != before


def test_labels_compare_the_callers_model_id(cfg):
    current = C.seat_model(cfg["seats"]["free"])
    cfg["_caller"] = {"key": "unknown", "model": current}
    assert any(x.startswith("SAME-MODEL") for x in C.same_model_label(cfg, "unknown", ["free"]))
    cfg["_caller"]["model"] = next(m for m in cfg["seats"]["free"]["free_models"] if m != current)
    assert C.same_model_label(cfg, "unknown", ["free"]) == [], "another model consult lists"
    for vague in ("", "unknown", "my model"):
        cfg["_caller"]["model"] = vague
        assert "CALLER-UNKNOWN" in C.same_model_label(cfg, "unknown", ["free"])[0], vague


def test_main_applies_the_callers_model(monkeypatch, capsys):
    model = C.seat_model(C.load_seats()["seats"]["free"])
    seen = {}
    monkeypatch.setattr(C, "build_roster", lambda cfg, *a, **k: (
        seen.update(m=C.seat_model(cfg["seats"]["free"])) or [], {}))
    monkeypatch.setattr(C, "_print_roster", lambda *a: None)
    C.main(["roster", "--no-probe", "--seats", "free", "--caller", model])
    assert seen["m"] != model


# --- consent is the user's ------------------------------------------------------------------

def test_the_consent_stop_tells_the_agent_to_ask_or_end(cfg, capsys):
    C._print_consent_needed(cfg, ["free"], "out")
    out = capsys.readouterr().out
    assert "STOP AND ASK THE USER" in out and "cannot ask in this run, end it here" in out
    assert out.index("STOP AND ASK") < out.index("--allow-seat free")
    assert "to agree, re-run" not in out
    assert C.seat_model(cfg["seats"]["free"]) in out, "the free model is named"


def test_skill_md_says_a_request_is_not_consent():
    with io.open(os.path.join(ROOT, "SKILL.md"), encoding="utf-8") as fh:
        text = " ".join(fh.read().split())
    assert "A request for a second opinion is not consent" in text
    assert "cannot ask" in text and "never pass `--allow-seat` or `--yes` yourself" in text
    assert "never copy the files somewhere else" in text
