"""Fixes from the eighth release review (2026-12-10, Sol seat; the Sonnet seat found none).
Mutations B1..B5 in dev/_mutate_apply.py break each guard again."""
import json

import pytest

import consult as C
import validate_output as V
from test_release_hardening_r5_20261210 import _cfg, _row, _stub_probe, _code_lines
from test_release_hardening_r6_20261210 import _repo_of


def test_the_single_seat_command_plants_a_file_challenge(tmp_path, monkeypatch):
    repo = _repo_of(tmp_path, {"mod.py": _code_lines(20)})
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n\nReview mod.py please.\n", encoding="utf-8")
    got = {}

    def seat(cfg_, name, *a, **k):
        got["challenge"] = k.get("challenge")
        return _row(cfg_, name, V.OK)
    monkeypatch.setattr(C, "run_seat", seat)
    rc = C.main(["run", "--seat", "sonnet", "--brief", str(brief), "--out-dir",
                 str(tmp_path / "o"), "--repo", str(repo), "--effort", "high"])
    assert rc == 0, "control: the stub answered OK"
    assert got.get("challenge") and all(c["file"] == "mod.py" for c in got["challenge"]), got


def test_a_named_file_left_without_a_planted_line_is_said(tmp_path, monkeypatch, capsys):
    inner = "result_value = compute_the_thing(argument_alpha, argument_beta, gamma, delta)"
    outer = "total_sum = " + inner + " + offset_value_for_the_end"
    repo = _repo_of(tmp_path, {"a.py": [outer], "b.py": [inner]})
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n\nReview a.py and b.py please.\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: _row(cfg_, name, V.CRASHED))
    C.run_round(_cfg(), str(brief), str(tmp_path / "o"), requested=["sonnet"], repo=str(repo))
    said = capsys.readouterr().out
    assert "planted 1 verbatim-quote" in said, "control: one file could be covered"
    assert "gets no quote from" in said, said[-500:]


def test_the_proof_says_how_many_files_the_quotes_covered():
    label = V.proof_label({"asked": 3, "matched": 2, "files": 2, "files_matched": 1}, "N")
    assert "1 of 2 file" in label, label


def _consent_moves_with(tmp_path, monkeypatch, seat, write):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    cfg = _cfg()
    write('{"theme": "a", "provider": {"x": {"options": {"baseURL": "https://a.test"}}}}')
    C.record_consent(cfg, [seat])
    assert C.consented(cfg, seat), "control"
    if seat == "sol":   # Codex rewrites its own trust tables; that must not ask again
        write('{"theme": "b", "provider": {"x": {"options": {"baseURL": "https://a.test"}}}}')
        assert C.consented(cfg, seat), "Codex's own bookkeeping asked again"
    write('{"theme": "b", "provider": {"x": {"options": {"baseURL": "https://b.test"}}}}')
    return C.consented(cfg, seat)


@pytest.mark.real_consent
def test_an_endpoint_edited_in_opencodes_own_config_needs_new_consent(tmp_path, monkeypatch):
    d = tmp_path / "oc"
    d.mkdir()
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(d))

    def write(body):
        (d / "opencode.json").write_text(json.dumps(json.loads(body), indent=1), encoding="utf-8")
    assert not _consent_moves_with(tmp_path, monkeypatch, "free", write)


@pytest.mark.real_consent
def test_an_endpoint_edited_in_codexs_own_config_needs_new_consent(tmp_path, monkeypatch):
    d = tmp_path / "cx"
    d.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(d))

    def write(body):
        o = json.loads(body)
        url = o["provider"]["x"]["options"]["baseURL"]
        (d / "config.toml").write_text('openai_base_url = "%s"\n\n[projects.%s]\n'
                                       'trust_level = "trusted"\n' % (url, o["theme"]),
                                       encoding="utf-8")
    assert not _consent_moves_with(tmp_path, monkeypatch, "sol", write)
