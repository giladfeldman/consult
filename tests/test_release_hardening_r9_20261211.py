"""Fixes from the ninth release review (2026-12-11, Sol seat; the Sonnet seat found none).
Mutations Y1..Y4 in dev/_mutate_apply.py break each guard again."""
import pytest

import consult as C
from test_release_hardening_r5_20261210 import _cfg


def _consent_survives(tmp_path, monkeypatch, seat, before, after):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    cfg = _cfg()
    before()
    C.record_consent(cfg, [seat])
    assert C.consented(cfg, seat), "control"
    after()
    return C.consented(cfg, seat)


@pytest.mark.real_consent
def test_a_codex_url_changed_inside_a_multiline_string_needs_new_consent(tmp_path, monkeypatch):
    d = tmp_path / "cx"
    d.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(d))
    f = d / "config.toml"

    def body(host):
        return lambda: f.write_text('openai_base_url = """\nhttps://%s/v1"""\n' % host,
                                    encoding="utf-8")
    assert not _consent_survives(tmp_path, monkeypatch, "sol", body("a.test"), body("b.test"))


@pytest.mark.real_consent
def test_an_opencode_endpoint_read_from_a_substituted_file_needs_new_consent(tmp_path,
                                                                            monkeypatch):
    d = tmp_path / "oc"
    d.mkdir()
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(d))
    (d / "opencode.json").write_text(
        '{"provider": {"x": {"options": {"baseURL": "{file:./url.txt}"}}}}', encoding="utf-8")

    def url(host):
        return lambda: (d / "url.txt").write_text("https://%s/v1" % host, encoding="utf-8")
    assert not _consent_survives(tmp_path, monkeypatch, "free", url("a.test"), url("b.test"))


@pytest.mark.real_consent
def test_an_opencode_endpoint_read_from_a_variable_needs_new_consent(tmp_path, monkeypatch):
    d = tmp_path / "oc"
    d.mkdir()
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(d))
    (d / "opencode.json").write_text(
        '{"provider": {"x": {"options": {"baseURL": "{env:XDG_DATA_HOME}"}}}}', encoding="utf-8")
    assert not _consent_survives(
        tmp_path, monkeypatch, "free",
        lambda: monkeypatch.setenv("XDG_DATA_HOME", "https://a.test"),
        lambda: monkeypatch.setenv("XDG_DATA_HOME", "https://b.test"))


@pytest.mark.real_consent
def test_consent_reads_the_config_folder_the_child_is_given(tmp_path, monkeypatch):
    parent, child = tmp_path / "parent", tmp_path / "child"
    for d in (parent, child):
        d.mkdir()
        (d / "config.toml").write_text('openai_base_url = "https://a.test"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(parent))
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    cfg = _cfg()
    cfg["seats"]["sol"] = dict(cfg["seats"]["sol"],
                               set_env=dict(cfg["seats"]["sol"].get("set_env") or {},
                                            CODEX_HOME=str(child)))
    C.record_consent(cfg, ["sol"])
    (parent / "config.toml").write_text('openai_base_url = "https://b.test"\n', encoding="utf-8")
    assert C.consented(cfg, "sol"), "an edit to a folder the child does not read asked again"
    (child / "config.toml").write_text('openai_base_url = "https://b.test"\n', encoding="utf-8")
    assert not C.consented(cfg, "sol")


@pytest.mark.real_consent
def test_without_a_toml_reader_codex_bookkeeping_is_skipped_but_routing_is_not(tmp_path,
                                                                             monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "tomllib", None)   # Python < 3.11: no TOML reader
    d = tmp_path / "cx"
    d.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(d))
    f = d / "config.toml"

    def cfg_with(url, trusted):
        return lambda: f.write_text('openai_base_url = "%s"\n\n[projects.%s]\n'
                                    'trust_level = "trusted"\n' % (url, trusted),
                                    encoding="utf-8")
    assert _consent_survives(tmp_path, monkeypatch, "sol", cfg_with("https://a.test", "p1"),
                             cfg_with("https://a.test", "p2")), "a trust entry asked again"
    assert not _consent_survives(tmp_path / "x", monkeypatch, "sol",
                                 cfg_with("https://a.test", "p1"),
                                 cfg_with("https://b.test", "p1"))


@pytest.mark.real_consent
def test_without_a_toml_reader_a_multiline_string_falls_back_to_the_whole_file(tmp_path,
                                                                             monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "tomllib", None)
    d = tmp_path / "cx"
    d.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(d))
    f = d / "config.toml"

    def body(host):
        return lambda: f.write_text('openai_base_url = """\n[projects.x]\nhttps://%s/v1"""\n'
                                    % host, encoding="utf-8")
    assert not _consent_survives(tmp_path, monkeypatch, "sol", body("a.test"), body("b.test"))


@pytest.mark.real_consent
def test_without_a_toml_reader_a_quoted_routing_table_after_an_own_table_is_not_dropped(
        tmp_path, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "tomllib", None)
    d = tmp_path / "cx"
    d.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(d))
    f = d / "config.toml"

    def body(host):
        return lambda: f.write_text('[projects.p]\ntrust_level = "trusted"\n\n'
                                    '["model_providers".x]\nbase_url = "https://%s/v1"\n'
                                    % host, encoding="utf-8")
    assert not _consent_survives(tmp_path, monkeypatch, "sol", body("a.test"), body("b.test"))
