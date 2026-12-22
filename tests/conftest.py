"""Shared test setup: put scripts/ on sys.path."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

# Isolate every test from the real user's configuration and state: the engine reads
# CONSULT_STATE / CONSULT_CONFIG / the user config folder at import time.
import tempfile  # noqa: E402

_ISO = tempfile.mkdtemp(prefix="consult-test-home-")
os.environ["CONSULT_STATE"] = os.path.join(_ISO, "state")
os.environ.pop("CONSULT_CONFIG", None)
os.environ["XDG_CONFIG_HOME"] = os.path.join(_ISO, "xdg")
# The project-settings guard reads Codex's trust table from the child's CODEX_HOME; a test must
# never depend on which folders the real user trusted.
os.environ["CODEX_HOME"] = os.path.join(_ISO, "codex")
if os.name == "nt":
    os.environ["APPDATA"] = os.path.join(_ISO, "appdata")


import pytest  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "real_consent: run with the real consent check")
    config.addinivalue_line("markers", "real_cli_version: run with the real tool-version check")


@pytest.fixture(autouse=True)
def _round_not_stopping():
    """A test that interrupts a round leaves the stop flag set, which would refuse every later
    test's seat processes."""
    import consult
    consult._STOPPED_ROUNDS.clear()
    yield
    consult._STOPPED_ROUNDS.clear()


@pytest.fixture(autouse=True)
def _consent_granted(request, monkeypatch):
    """Round tests are about rounds, not about the first-run consent prompt, which has its
    own tests (marked real_consent)."""
    if request.node.get_closest_marker("real_consent"):
        yield
        return
    import consult
    monkeypatch.setattr(consult, "consented", lambda cfg, name, **kw: True)
    yield


@pytest.fixture(autouse=True)
def _no_real_cli_version(request, monkeypatch):
    """No test starts this machine's real model tools to ask their version."""
    import consult
    if not request.node.get_closest_marker("real_cli_version"):
        monkeypatch.setattr(consult, "cli_version", lambda cfg, name: None, raising=False)
    yield
