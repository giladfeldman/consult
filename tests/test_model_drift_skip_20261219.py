"""model_drift --scan honours a configured skip list (private d-55e7ad, 2026-12-19).

The owner's skills folder holds history (lessons, LEARNINGS, handoffs, run folders) that names old
model ids on purpose. A skip list in the config ("model_drift": {"skip": [globs]}) keeps the scan
useful there. Each member of the class is probed: a skipped file, a skipped folder, a file the
skip does not match (control), a malformed list (refused, never ignored), and the key accepted by
the config loader.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult_config  # noqa: E402
import model_drift as MD  # noqa: E402

OLD = "claude-sonnet-4-5-20250929"


def _tree(tmp_path):
    (tmp_path / "skill" / "lessons").mkdir(parents=True)
    (tmp_path / "skill" / "lessons" / "2026-01-01-x.md").write_text("used %s\n" % OLD, encoding="utf-8")
    (tmp_path / "skill" / "LEARNINGS.md").write_text("was %s\n" % OLD, encoding="utf-8")
    (tmp_path / "skill" / "SKILL.md").write_text("run %s\n" % OLD, encoding="utf-8")
    return tmp_path


def _files(hits):
    return sorted({f for f, _n, _m in hits})


def test_without_a_skip_list_every_file_is_reported(tmp_path):
    root = _tree(tmp_path)
    assert _files(MD.scan_skills(str(root))) == [
        "skill/LEARNINGS.md", "skill/SKILL.md", "skill/lessons/2026-01-01-x.md"]


def test_a_skip_glob_drops_a_file_by_name(tmp_path):
    root = _tree(tmp_path)
    got = _files(MD.scan_skills(str(root), skip=["*/LEARNINGS.md"]))
    assert "skill/LEARNINGS.md" not in got
    assert "skill/SKILL.md" in got, "control: a live file is still reported"


def test_a_skip_glob_drops_a_whole_folder(tmp_path):
    root = _tree(tmp_path)
    got = _files(MD.scan_skills(str(root), skip=["*/lessons"]))
    assert got == ["skill/LEARNINGS.md", "skill/SKILL.md"]


def test_a_skipped_folder_is_not_even_walked(tmp_path, monkeypatch):
    """Run folders can hold thousands of files: a skipped folder is pruned, not listed and filtered."""
    root = _tree(tmp_path)
    (tmp_path / "skill" / "lessons" / "deep").mkdir()
    visited = []
    real = MD.os.walk

    def spy(top, *a, **k):
        for dp, dns, fns in real(top, *a, **k):
            visited.append(dp.replace("\\", "/"))
            yield dp, dns, fns
    monkeypatch.setattr(MD.os, "walk", spy)
    MD.scan_skills(str(root), skip=["*/lessons"])
    assert visited and not any("/lessons/deep" in p for p in visited), visited


def test_main_reads_the_skip_list_from_the_config(tmp_path, monkeypatch, capsys):
    root = _tree(tmp_path)
    cfg = {"seats": {"x": {"argv": ["claude", "--print"]}},
           "model_drift": {"skip": ["*/lessons", "*/LEARNINGS.md"]}}
    monkeypatch.setattr(consult_config, "load", lambda *a, **k: (cfg, ["test"]))
    monkeypatch.setattr(MD, "codex_models", lambda *a, **k: [])
    monkeypatch.setattr(MD, "check_seats", lambda c, cat: ([], []))
    monkeypatch.setattr(sys, "argv", ["model_drift.py", "--scan", str(root)])
    rc = MD.main()
    out = capsys.readouterr().out
    assert "1 pinned model id(s)" in out and "SKILL.md" in out and "LEARNINGS" not in out
    assert rc == 1


@pytest.mark.parametrize("bad", ["*/lessons", [1, 2], {"a": 1}])
def test_a_malformed_skip_list_is_refused_not_ignored(tmp_path, monkeypatch, capsys, bad):
    root = _tree(tmp_path)
    cfg = {"seats": {"x": {"argv": ["claude"]}}, "model_drift": {"skip": bad}}
    monkeypatch.setattr(consult_config, "load", lambda *a, **k: (cfg, ["test"]))
    monkeypatch.setattr(MD, "codex_models", lambda *a, **k: [])
    monkeypatch.setattr(MD, "check_seats", lambda c, cat: ([], []))
    monkeypatch.setattr(sys, "argv", ["model_drift.py", "--scan", str(root)])
    assert MD.main() == 2
    assert "model_drift.skip" in capsys.readouterr().out


def test_the_config_loader_accepts_the_key():
    assert "model_drift" in consult_config.KNOWN_KEYS
