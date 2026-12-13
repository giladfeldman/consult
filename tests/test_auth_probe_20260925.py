"""A Claude seat's auth-status probe: `oauth_token` is a subscription login ONLY when the seat injected it.

THE INCIDENT, 2026-09-24 (a real round, probe-{sonnet,opus,haiku}.REFUSAL.txt): the new
zero-token probe (`claude auth status`) passed a Claude seat only on `authMethod == "claude.ai"`.
But every Claude seat deliberately injects CLAUDE_CODE_OAUTH_TOKEN (seats.json `needs_env`,
read from the User scope by `claude_oauth_token()`), a `claude setup-token` subscription token
-- and with it injected, `auth status` reports `"authMethod": "oauth_token"` and no
subscriptionType. All three Claude seats were refused `AUTH ... not claude.ai -- that is not
a subscription login` before the round started: a false red on seats that had answered OK 429 times on
that same token.

The first repair (bec8d9b, 2026-09-25) overcorrected: it accepted ANY `oauth_token`, including
one the seat never injected, and ignored an API key sitting in the probe's env. The rule now:
  * `claude.ai`                       -> OK (interactive subscription login)
  * `oauth_token` AND the probe's env carries the seat's own injected setup-token
    (`sk-ant-oat...`) AND no ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN -> OK
  * anything else (apiKey, an oauth_token nobody injected, a key beside the token) -> AUTH.
Subscription-only is a fixed rule of this tool; the metered API path must never pass.

Run: python -m pytest -q test_auth_probe_20260925.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C

CFG = C.load_seats()
# These tests exercise the strict auth policy, which a user config turns on.
CFG["policy"] = {"claude_auth": "subscription"}
SETUP_TOKEN = "sk-ant-oat01-TEST-not-a-real-token"
OAUTH_STATUS = '{"loggedIn": true, "authMethod": "oauth_token", "apiProvider": "firstParty"}'


def _probe(payload, token=SETUP_TOKEN, extra_env=None, seat="sonnet"):
    """Probe `seat` with `auth status` answering `payload`, and the User-scope token = `token`.
    Returns (result, env the CLI was actually started with)."""
    seen = {}

    def fake(argv, cwd, timeout, env, stdin_text=None):
        seen["env"] = dict(env)
        seen["argv"] = list(argv)
        return payload, "", 0, False

    real_run, real_cache = C._run_bash_seat, dict(C._oauth_cache)
    saved = {k: os.environ.get(k) for k in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY",
                                            "ANTHROPIC_AUTH_TOKEN")}
    try:
        C._run_bash_seat = fake
        C._oauth_cache.clear()
        C._oauth_cache["t"] = token
        for k in saved:
            os.environ.pop(k, None)
        real_build = C.build_env
        if extra_env:
            # Simulate a key surviving into the probe's env (a scrub list edited away, or a
            # seat without one) -- build_env's own scrub would otherwise hide the case.
            C.build_env = lambda s, *a, **k: dict(real_build(s, *a, **k), **extra_env)
        try:
            res = C.probe(CFG, seat)
        finally:
            C.build_env = real_build
        return res, seen.get("env", {})
    finally:
        C._run_bash_seat = real_run
        C._oauth_cache.clear()
        C._oauth_cache.update(real_cache)
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def test_the_2026_09_24_seats_pass_with_their_own_injected_setup_token():
    """THE INCIDENT. Every Claude seat, its setup-token injected, auth status `oauth_token`:
    this must be OK -- it was refused as 'not claude.ai' on all three seats."""
    for seat in ("sonnet", "opus", "haiku"):
        res, env = _probe(OAUTH_STATUS, seat=seat)
        assert env.get("CLAUDE_CODE_OAUTH_TOKEN") == SETUP_TOKEN, "the seat must inject it"
        assert res["ok"], (seat, res["reason"])
        assert "oauth_token" in res["reason"], res["reason"]


def test_the_control_an_interactive_claude_ai_login_still_passes():
    res, _ = _probe('{"loggedIn": true, "authMethod": "claude.ai", "subscriptionType": "max"}',
                    token="")
    assert res["ok"], res["reason"]


def test_an_oauth_token_the_seat_did_not_inject_is_refused():
    """No User-scope token, so build_env injected nothing -- yet the CLI reports oauth_token.
    The token came from somewhere we did not put it, so nothing says it is a subscription login."""
    res, env = _probe(OAUTH_STATUS, token="")
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env, env.keys()
    assert not res["ok"], res
    assert res["verdict"] == "AUTH", res


def test_an_api_key_smuggled_into_the_oauth_variable_is_refused():
    """A metered API key (`sk-ant-api...`) stored as CLAUDE_CODE_OAUTH_TOKEN is not a
    setup-token; the seat injected it, but it is still not a subscription login."""
    res, _ = _probe(OAUTH_STATUS, token="sk-ant-api03-TEST-not-a-real-key")
    assert not res["ok"], res
    assert res["verdict"] == "AUTH", res


def test_an_api_key_beside_the_injected_token_is_refused():
    """ANTHROPIC_API_KEY outranks the OAuth token in the CLI, so a key in the probe's env means
    the real run may bill the API whatever auth status says about this one call."""
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        res, env = _probe(OAUTH_STATUS, extra_env={var: "sk-ant-api03-TEST"})
        assert env.get(var), "the harness must actually put the key in the probe env"
        assert not res["ok"], (var, res)
        assert res["verdict"] == "AUTH", (var, res)


def test_an_api_key_that_auth_status_reports_only_as_apikeysource_is_refused():
    """MEASURED 2026-09-25 (claude CLI, real `auth status`, fake key): with ANTHROPIC_API_KEY set
    the CLI still says authMethod `claude.ai` (no token) or `oauth_token` (token injected); the
    ONLY trace of the key is `"apiKeySource": "ANTHROPIC_API_KEY"`. An apiKeyHelper in
    settings.json reaches the CLI without passing through our env scrub at all, so the field
    itself must refuse -- on both methods."""
    for method, token in (("claude.ai", ""), ("oauth_token", SETUP_TOKEN)):
        payload = ('{"loggedIn": true, "authMethod": "%s", "apiProvider": "firstParty", '
                   '"subscriptionType": null, "apiKeySource": "ANTHROPIC_API_KEY"}' % method)
        res, _ = _probe(payload, token=token)
        assert not res["ok"], (method, res)
        assert res["verdict"] == "AUTH", (method, res)


def test_an_api_key_login_is_refused():
    for method in ("apiKey", "api_key", "console"):
        res, _ = _probe('{"loggedIn": true, "authMethod": "%s"}' % method)
        assert not res["ok"], (method, res)
        assert res["verdict"] == "AUTH", (method, res)


def test_a_third_party_provider_is_refused_even_with_the_token():
    res, _ = _probe('{"loggedIn": true, "authMethod": "oauth_token", "apiProvider": "bedrock"}')
    assert not res["ok"], res


def test_not_signed_in_is_refused():
    res, _ = _probe('{"loggedIn": false}')
    assert not res["ok"] and res["verdict"] == "AUTH", res


if __name__ == "__main__":
    fails = 0
    for _name, _fn in sorted(list(globals().items())):
        if not _name.startswith("test_") or not callable(_fn):
            continue
        try:
            _fn()
        except Exception as _e:
            fails += 1
            print("FAIL %s: %s" % (_name, _e))
    print("%d failure(s)" % fails)
    sys.exit(1 if fails else 0)
