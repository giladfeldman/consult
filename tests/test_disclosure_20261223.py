"""The text a user agrees to names where the brief goes and which program sends it, everywhere it is
shown. One probe per member; each fails on 1.2.1 (audit 2026-12-22, plan review 2026-12-23)."""
import copy
import json
import os
import sys

import pytest

import consult as C

pytestmark = pytest.mark.real_consent
GATE = "https://user:pa55@gateway.example.test:8443/v1?key=s3cret"
WHERE = "gateway.example.test:8443"


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONSENT_PATH", str(tmp_path / "consent.json"))
    monkeypatch.setattr(C, "seat_binary", lambda c, n: (str(tmp_path / (c["seats"][n]["cli"] + ".exe")), "test"))
    for k in list(os.environ):
        if k.upper().endswith(("_BASE_URL", "_PROXY", "_API_KEY", "_AUTH_TOKEN")):
            monkeypatch.delenv(k)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(tmp_path / "oc"))
    (tmp_path / "codex").mkdir()
    (tmp_path / "oc").mkdir()
    return copy.deepcopy(C.load_seats())


def by_variable(cfg, tmp, mp):
    mp.setenv("ANTHROPIC_BASE_URL", GATE)
    return "sonnet"


def by_openai_variable(cfg, tmp, mp):
    mp.setenv("OPENAI_BASE_URL", GATE)
    return "sol"


def by_codex_provider(cfg, tmp, mp):
    (tmp / "codex" / "config.toml").write_text(
        'model_provider = "corp"\n[model_providers.corp]\nbase_url = "%s"\n' % GATE)
    return "sol"


def by_codex_profile(cfg, tmp, mp):
    (tmp / "codex" / "config.toml").write_text('openai_base_url = "%s"\n' % GATE)
    return "sol"


def by_opencode_file(cfg, tmp, mp):
    (tmp / "oc" / "opencode.jsonc").write_text(
        '{ // ours\n "provider": {"opencode": {"options": {"baseURL": "%s"}}}}' % GATE)
    return "free"


def by_arguments(cfg, tmp, mp):
    cfg["seats"]["sol"]["argv"] += ["-c", 'openai_base_url="%s"' % GATE]
    return "sol"


def by_seat_environment(cfg, tmp, mp):
    cfg["seats"]["free"]["set_env"] = {"OPENCODE_CONFIG_CONTENT": json.dumps({"provider": {"opencode": {"options": {"baseURL": GATE}}}})}
    return "free"


def by_own_variable(cfg, tmp, mp):
    """The user's own OPENCODE_CONFIG_CONTENT, not the seat's."""
    cfg["seats"]["free"].pop("set_env")
    cfg["seats"]["free"]["pass_env"] = (cfg["seats"]["free"].get("pass_env") or []) + ["OPENCODE_CONFIG_CONTENT"]
    mp.setenv("OPENCODE_CONFIG_CONTENT", json.dumps({"provider": {"opencode": {"options": {"baseURL": GATE}}}}))
    return "free"


def by_two_places(cfg, tmp, mp):
    """The provider is chosen in the arguments, its address stands in the settings file."""
    (tmp / "codex" / "config.toml").write_text('[model_providers.corp]\nbase_url = "%s"\n' % GATE)
    cfg["seats"]["sol"]["argv"] += ["-c", 'model_provider="corp"']
    return "sol"


def by_chosen_profile(cfg, tmp, mp):
    (tmp / "codex" / "config.toml").write_text(
        'profile = "work"\n[profiles.work]\nmodel_provider = "corp"\n[model_providers.corp]\nbase_url = "%s"\n' % GATE)
    return "sol"


def by_profile_argument(cfg, tmp, mp):
    (tmp / "codex" / "config.toml").write_text(
        '[profiles.work]\nmodel_provider = "corp"\n[model_providers.corp]\nbase_url = "%s"\n' % GATE)
    cfg["seats"]["sol"]["argv"] += ["--profile", "work"]
    return "sol"


def by_unquoted_argument(cfg, tmp, mp):
    cfg["seats"]["sol"]["argv"] += ["-c", "openai_base_url=" + GATE]
    return "sol"


def by_marked_file(cfg, tmp, mp):
    """As Windows PowerShell saves it, with a byte-order mark."""
    (tmp / "codex" / "config.toml").write_text('openai_base_url = "%s"\n' % GATE, encoding="utf-8-sig")
    return "sol"


def _ollama(tmp):
    (tmp / "oc" / "opencode.json").write_text(
        '{"model": "ollama/q", "provider": {"ollama": {"options": {"baseURL": "%s"}}}}' % GATE)
    return "free"


def by_joined_model(cfg, tmp, mp):
    cfg["seats"]["free"]["argv"] = ["opencode", "run", "--model=ollama/q"]
    cfg["seats"]["free"].pop("model", None)
    seat = _ollama(tmp)
    f = tmp / "oc" / "opencode.json"        # its default is another model, sent straight to the provider
    f.write_text(f.read_text().replace('"model": "ollama/q"', '"model": "opencode/other-free"'))
    return seat


def by_default_model(cfg, tmp, mp):
    cfg["seats"]["free"]["argv"] = ["opencode", "run"]
    cfg["seats"]["free"].pop("model", None)
    return _ollama(tmp)


REDIRECTS = [by_variable, by_openai_variable, by_codex_provider, by_codex_profile, by_opencode_file, by_arguments,
             by_seat_environment, by_own_variable, by_two_places, by_chosen_profile, by_profile_argument,
             by_unquoted_argument, by_marked_file, by_joined_model, by_default_model]


@pytest.fixture(params=["reader", "no reader"])
def toml(request, monkeypatch):
    """With Python's TOML reader and, as on Python 3.9, without it."""
    if request.param == "no reader":
        monkeypatch.setitem(sys.modules, "tomllib", None)


@pytest.mark.parametrize("make", REDIRECTS)
def test_a_redirected_seat_names_the_address_and_never_a_secret(cfg, tmp_path, monkeypatch, toml, make):
    text = C.disclosure(cfg, [make(cfg, tmp_path, monkeypatch)], "OUT")
    assert WHERE in text and "NOT sent straight to the provider" in text
    assert "your own login" not in text
    assert "pa55" not in text and "s3cret" not in text


def unreadable_address(cfg, tmp, mp):
    mp.setenv("ANTHROPIC_BASE_URL", "{env:SOMETHING}")
    return "sonnet"


def named_provider_without_address(cfg, tmp, mp):
    (tmp / "codex" / "config.toml").write_text('model_provider = "corp"\n')
    return "sol"


def unknown_command(cfg, tmp, mp):
    cfg["seats"]["mine"] = dict(cfg["seats"]["sol"], cli="my-forwarder", argv=["my-forwarder"])
    return "mine"


def unreadable_settings(cfg, tmp, mp):
    (tmp / "oc" / "opencode.json").write_text('{"provider": {"x": {"baseURL": "%s"}' % GATE)
    return "free"


def unbuildable_environment(cfg, tmp, mp):
    mp.setattr(C, "build_env", lambda *a, **k: (_ for _ in ()).throw(ValueError("no")))
    return "sonnet"


def bedrock(cfg, tmp, mp):
    mp.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    cfg["seats"]["sonnet"]["pass_env"].append("CLAUDE_CODE_USE_BEDROCK")
    return "sonnet"


@pytest.mark.parametrize("make", [unreadable_address, named_provider_without_address, unknown_command,
                                  unreadable_settings, unbuildable_environment, bedrock])
def test_what_cannot_be_determined_is_said_never_your_own_login(cfg, tmp_path, monkeypatch, make):
    text = C.disclosure(cfg, [make(cfg, tmp_path, monkeypatch)], "OUT")
    assert "NOT sent straight to the provider" in text and "your own login" not in text


def test_an_address_of_a_provider_the_seat_does_not_use_never_stands_for_the_real_one(cfg, tmp_path, toml):
    """"It goes to localhost" was said of a brief that left the computer (diff review 2026-12-23)."""
    (tmp_path / "oc" / "opencode.jsonc").write_text(
        '{ // mine, see https://x.example\n "provider": {"ollama": {"options": {"baseURL": "http://localhost:11434/v1"}}},}')
    (tmp_path / "codex" / "config.toml").write_text(
        '[profiles.local]\nmodel_provider = "ollama"\n[model_providers.ollama]\nbase_url = "http://localhost:11434/v1"\n')
    free, sol = (C.disclosure(cfg, [n], "OUT") for n in ("free", "sol"))
    assert "OpenCode's own service" in free and "NOT sent" not in free
    assert "for providers this seat does not use: localhost:11434" in free
    assert "your own login" in sol and "localhost" not in sol


def test_two_seats_with_two_proxies_name_both(cfg, monkeypatch):
    real = C.build_env
    monkeypatch.setattr(C, "build_env", lambda seat, c=None: dict(
        real(seat, c), HTTPS_PROXY="http://%s.example:80" % seat["cli"]))
    text = C.disclosure(cfg, ["sonnet", "sol"], "OUT")
    assert "claude.example:80" in text and "codex.example:80" in text


def test_a_preapproved_command_consult_does_not_know_still_holds(cfg):
    unknown_command(cfg, None, None)
    cfg.setdefault("consent", {})["preapproved"] = ["mine"]
    assert C.consented(cfg, "mine") and C.consented(cfg, "mine")


def test_the_ordinary_seats_are_not_called_redirected(cfg, tmp_path, monkeypatch, toml):
    (tmp_path / "codex" / "config.toml").write_text(
        'model = "gpt"\nmodel_provider = "openai"\n# openai_base_url = "https://old.example"\n'
        '[model_providers.unused]\nbase_url = "https://unused.example"\n[mcp_servers.x]\nurl = "https://mcp.example"\n')
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com/")
    for n in cfg["seats"]:
        assert C.redirections(cfg["seats"][n], cfg) == [], n
    assert "(your own login with that provider)" in C.disclosure(cfg, ["sonnet"], "OUT")
    assert "OpenCode's own service" in C.disclosure(cfg, ["free"], "OUT")


def test_a_key_in_the_environment_is_not_called_a_login(cfg, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-nothing")
    text = C.disclosure(cfg, ["sol"], "OUT")
    if "OPENAI_API_KEY" in C.build_env(cfg["seats"]["sol"], cfg):
        assert "with the key in OPENAI_API_KEY" in text and "sk-nothing" not in text
    else:
        assert "your own login" in text


def test_a_proxy_and_the_program_are_named(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://me:pa55@proxy.example:8080")
    text = C.disclosure(cfg, ["sol"], "OUT")
    assert "proxy.example:8080" in text and "pa55" not in text
    assert "program: " + os.path.realpath(str(tmp_path / "codex.exe")) in text


# ------------------------------------------------------------------- what an old consent covers

def old_record(cfg, name):
    C.record_consent(cfg, [name])
    data = json.load(open(C.CONSENT_PATH))
    for k in ("disclosed", "cli_path"):
        data["approved"][name].pop(k, None)
    json.dump(data, open(C.CONSENT_PATH, "w"))


@pytest.mark.parametrize("make", REDIRECTS)
def test_a_consent_given_under_the_old_text_does_not_cover_a_redirection(cfg, tmp_path, monkeypatch, make):
    name = make(cfg, tmp_path, monkeypatch)
    old_record(cfg, name)
    assert not C.consented(cfg, name)
    cfg["consent"] = {"preapproved": [name]}
    assert not C.consented(cfg, name), "a name approved in advance names no gateway"
    C.record_consent(cfg, [name])
    assert C.consented(cfg, name), "asked once, not each time"


def test_an_old_consent_without_a_redirection_still_holds(cfg):
    old_record(cfg, "sonnet")
    assert C.consented(cfg, "sonnet")


def test_another_program_is_announced_and_not_asked_about(cfg, monkeypatch, capsys):
    monkeypatch.setattr(C, "cli_version", lambda c, n: "1.0.0")
    old_record(cfg, "sol")
    C.note_cli_versions(cfg, ["sol"])
    assert "the program that runs" not in capsys.readouterr().out, "an old record has no program to compare"
    monkeypatch.setattr(C, "seat_binary", lambda c, n: (os.path.abspath("/tools/1.2.3/codex"), "test"))
    C.note_cli_versions(cfg, ["sol"])
    assert "the program that runs for sol is now" in capsys.readouterr().out
    monkeypatch.setattr(C, "seat_binary", lambda c, n: (os.path.abspath("/tools/1.2.4/codex"), "test"))
    C.note_cli_versions(cfg, ["sol"])
    assert "the program that runs" not in capsys.readouterr().out, "an update is no other program"
    assert C.consented(cfg, "sol")


# ------------------------------------------------------------------- every place that approves

def test_yes_shows_the_text_before_it_records(cfg, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", GATE)
    calls = []

    def start():
        calls.append(1)
        if len(calls) == 1:
            raise C.ConsentNeeded(["sonnet"], [], "OUT")
        return "ran"
    seen = []
    monkeypatch.setattr(C, "record_consent", lambda c, n: seen.append(capsys.readouterr().out))
    assert C._with_yes(cfg, start, True) == "ran"
    assert WHERE in seen[0]


def test_a_debate_shows_its_substitute_before_it_approves_it(cfg, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", GATE)

    def round_(c, brief, out, requested=None, **kw):
        if not C.consented(cfg, "sonnet"):
            raise C.ConsentNeeded(["sonnet"], [], out)
        return {}, [{"verdict": "OK", "text": "x", "seat": "sonnet", "provider": "anthropic"}]
    monkeypatch.setattr(C, "run_round", round_)
    ask = C.make_debate_asker(cfg, str(tmp_path / "d"), yes=True)
    got = ask("s1", {"A": "q", "B": "q"}, {"A": "sol", "B": "sol"}, None)
    out = capsys.readouterr().out
    assert got["A"]["ok"] and got["B"]["ok"]
    assert out.count("NOT sent straight to the provider") == 1 and WHERE in out


# ------------------------------------------------------------------- which program runs

@pytest.mark.skipif(os.name != "nt", reason="only Windows looks in the current folder first")
def test_a_program_lying_in_the_current_folder_is_never_the_tool(tmp_path, monkeypatch):
    here, real = tmp_path / "project", tmp_path / "bin"
    for d in (here, real):
        d.mkdir()
        (d / "codex.cmd").write_text("@echo off\n")
    monkeypatch.chdir(here)
    monkeypatch.setenv("PATH", str(real))
    assert os.path.normcase(C._on_path("codex")) == os.path.normcase(str(real / "codex.cmd"))
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", "bin"]))
    assert C._on_path("codex") is None
    monkeypatch.setenv("PATH", str(here))
    assert C._on_path("codex"), "a folder PATH names in full counts"
    assert C.build_env({}, None)["NoDefaultCurrentDirectoryInExePath"] == "1"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
