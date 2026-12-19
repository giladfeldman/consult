"""model_drift --probe-next honours the config's forbidden rules (d-71581f, 2026-12-19).

Every other path that contacts a seat (a round, `probe`) refuses a seat a `forbidden` rule
names. The drift probe read the config without that check, so it could send a prompt through a
route the user had forbidden. Probes: a forbidden codex seat is not contacted and is named; the
same seat without the rule is contacted (control).
"""
import copy
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import consult_config  # noqa: E402
import model_drift as MD  # noqa: E402


def _cfg():
    env = dict(os.environ)
    env.pop("CONSULT_CONFIG", None)
    env["APPDATA"] = env["XDG_CONFIG_HOME"] = os.path.join(HERE, "no-such-config-dir")
    return consult_config.load(env)[0]


def _probe(cfg):
    ran = []

    def runner(argv, prompt, timeout=300):
        ran.append(list(argv))
        return 1, "", "model not supported"
    probs, _lines = MD.probe_next(cfg, runner, consented=lambda c, n: True)
    return ran, probs


def test_a_forbidden_seat_is_not_contacted_by_the_drift_probe():
    cfg = copy.deepcopy(_cfg())
    cfg["forbidden"] = dict(cfg.get("forbidden") or {}, **{"test-every-codex": {"via": ["codex"], "match": [""]}})
    ran, probs = _probe(cfg)
    assert ran == [], "the drift probe contacted a seat a forbidden rule names"
    assert any("forbidden" in p for p in probs), probs


def test_control_the_same_seat_without_the_rule_is_contacted():
    ran, _probs = _probe(copy.deepcopy(_cfg()))
    assert ran, "control: with consent and no rule the probe should run"
