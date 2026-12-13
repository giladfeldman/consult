"""Engine tests: alias resolution, the substitution ladder, and the encoding trap.

Like test_validate_output.py, every case here was watched FAIL against the unfixed code
before being recorded. The mutations are listed at the bottom.

Run: python test_consult.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult as C
import validate_output as V

CFG = C.load_seats()


# --- THE ENCODING TRAP THIS SKILL FOUND IN ITSELF (2026-08-22) ------------------------
# WinPS 5.1 writes `1>` redirected output as UTF-16LE with a BOM. Read as UTF-8, Grok's (a
# Cursor-routed seat, removed 2026-10-03; the PowerShell runner is generic and stays)
# correct `{"result":"PONG-TESTX1"}` came back as NUL-separated mojibake and a LIVE seat was
# scored "did not echo the probe token". A working seat reported dead is the same defect as
# a dead seat reported working: both are a claim about a run that did not happen.

def _tmpfile(data_bytes):
    fd, p = tempfile.mkstemp(prefix="consult-enc-")
    with os.fdopen(fd, "wb") as fh:
        fh.write(data_bytes)
    return p


PAYLOAD = '{"type":"result","result":"PONG-TESTX1","session_id":"abc"}'

#: A JSON-emitting PowerShell seat, shaped like the Cursor seats that found the encoding trap.
#: Synthetic since 2026-10-03, when every cursor-agent seat left seats.json.
JSON_PS_SEAT = {"cli": "example-cli", "provider": "example", "display": "example",
                "shell": "powershell", "output_format": "json",
                "json_result_field": "result", "json_session_field": "session_id",
                "argv": ["example-cli", "-p", "--model", "example-model"]}


def test_utf16le_with_bom_is_decoded():
    p = _tmpfile(bytes([0xFF, 0xFE]) + PAYLOAD.encode("utf-16-le"))
    assert C._read_ps_redirect(p) == PAYLOAD
    os.unlink(p)


def test_a_decoded_bom_does_not_survive_into_the_text():
    """Decoding with an EXPLICIT endianness keeps the BOM as a leading U+FEFF, which then
    sits in front of the JSON and breaks json.loads -- a live seat reported as garbage."""
    import json as _j
    p = _tmpfile(bytes([0xFF, 0xFE]) + PAYLOAD.encode("utf-16-le"))
    text = C._read_ps_redirect(p)
    assert not text.startswith("﻿"), repr(text[:6])
    assert _j.loads(text)["result"] == "PONG-TESTX1"
    os.unlink(p)


def test_utf16be_with_bom_is_decoded():
    p = _tmpfile(bytes([0xFE, 0xFF]) + PAYLOAD.encode("utf-16-be"))
    assert C._read_ps_redirect(p) == PAYLOAD
    os.unlink(p)


def test_utf8_with_bom_is_decoded():
    p = _tmpfile(bytes([0xEF, 0xBB, 0xBF]) + PAYLOAD.encode("utf-8"))
    assert C._read_ps_redirect(p) == PAYLOAD
    os.unlink(p)


def test_plain_utf8_is_decoded():
    p = _tmpfile(PAYLOAD.encode("utf-8"))
    assert C._read_ps_redirect(p) == PAYLOAD
    os.unlink(p)


def test_bomless_utf16le_is_still_decoded():
    """Some hosts drop the BOM. Interleaved NULs are the tell."""
    p = _tmpfile(PAYLOAD.encode("utf-16-le"))
    assert C._read_ps_redirect(p) == PAYLOAD
    os.unlink(p)


def test_a_utf16_payload_survives_end_to_end_probing():
    """The regression that actually bit: decode must happen BEFORE the probe is judged, or a
    live seat is recorded as dead.

    Asserted against `_probe_verdict`, which is the real call site for a payload of this
    shape. The first draft ran it through `classify(min_chars=1)` — the review gate — and an
    11-char `PONG` is correctly not a review, so once the structure requirement landed the
    test failed for a reason that had nothing to do with the encoding it was pinning."""
    p = _tmpfile(bytes([0xFF, 0xFE]) + PAYLOAD.encode("utf-16-le"))
    text = C._read_ps_redirect(p)
    v, reason = C._probe_verdict(JSON_PS_SEAT, text, "", 0, "PONG-TESTX1", False)
    assert v == V.OK, (v, reason)
    os.unlink(p)


def test_a_generated_ps1_carries_a_bom_so_a_non_ascii_path_survives(monkeypatch, tmp_path):
    """WinPS 5.1 reads a BOM-less .ps1 as ANSI, so a non-ASCII char in a string literal kills
    the whole script. The temp folder's own path is the one text that reaches the .ps1, and a
    Windows account with an accented name has such a path: the script is written UTF-8 WITH a
    BOM, so the path is read back exactly (refusing it refused every seat on that account)."""
    bad = tmp_path / "témp"
    bad.mkdir()
    monkeypatch.setattr(C.tempfile, "mkdtemp", lambda prefix="": str(bad))
    seen = {}

    def fake_run(argv, cwd, timeout, env, stdin_text=None):
        seen["ps1"] = (bad / "run.ps1").read_bytes()
        return "", "", 0, False
    monkeypatch.setattr(C, "_run_proc", fake_run)
    C._run_powershell_seat(["example-cli", "--model", "x"], os.getcwd(), 5, {})
    raw = seen["ps1"]
    assert raw.startswith(b"\xef\xbb\xbf"), raw[:10]
    assert str(bad) in raw.decode("utf-8-sig"), "the path was not written intact"


# --- alias resolution: the phrasing the user actually types ----------------------------

def test_the_phrases_from_real_sessions_resolve():
    cases = {
        "sonnet 5": "sonnet",
        "codex cli chatgpt sol 5.6": "sol",
        "fable 5.2": "fable",
        "opus 5.5": "opus",
        "chatgpt sol 6": "sol",
        "luna": "luna",
        "claude cli sonnet 5": "sonnet",
    }
    for phrase, expect in cases.items():
        got = C.resolve_alias(CFG, phrase)
        assert got == expect, "%r -> %r (wanted %r)" % (phrase, got, expect)


def test_an_unknown_model_resolves_to_none_not_to_a_wrong_seat():
    """Silently mapping an unknown name onto some seat would report a consult with a model
    the user never asked for."""
    # grok / cursor: those seats were removed 2026-10-03 and must not land on a survivor.
    for junk in ("nonsense-model", "gpt-9", "", None, "zzz", "grok", "grok 4.7",
                 "cursor cli", "grok 4.6 (through cursor cli)", "kimi", "glm",
                 # Google seats removed 2026-11-12 (ToS): must not land on a survivor.
                 "antigravity", "agy", "argon 4", "gemini 4 argon", "flash", "gemini cli"):
        assert C.resolve_alias(CFG, junk) is None, junk


# --- the roster contract ---------------------------------------------------------------







def test_every_substitution_target_exists():
    for key, chain in CFG["substitution"].items():
        if key.startswith("_"):
            continue
        assert key in CFG["seats"], key
        for cand in chain:
            assert cand in CFG["seats"], "%s -> %s" % (key, cand)




def test_a_non_anthropic_substitute_is_preferred_over_opus():
    """Among the seats after Fable, a third-party seat (Luna) still comes before Opus.
    (2026-11-19: Fable was put first, knowing a Fable stand-in is one provider.)"""
    for key in ("sol",):
        chain = CFG["substitution"][key]
        first_non_anthropic = next(
            (c for c in chain if CFG["seats"][c]["provider"] != "anthropic"), None)
        assert first_non_anthropic is not None, key
        assert chain.index(first_non_anthropic) < chain.index("opus"), key


def test_roster_label_says_degraded_when_one_provider_answered():
    """Three Claude models is ONE seat with three names. A round that prints '3 seats' when
    one vendor answered is the false green wearing a suit."""
    lbl = C.roster_label({"seat_count": 2, "provider_count": 1, "providers": ["anthropic"],
                          "requested_providers": 3})
    assert "DEGRADED" in lbl, lbl
    lbl3 = C.roster_label({"seat_count": 3, "provider_count": 3,
                           "providers": ["anthropic", "openai", "xai"],
                           "requested_providers": 3})
    assert "DEGRADED" not in lbl3, lbl3


def test_a_deliberate_one_seat_consult_is_not_labelled_degraded():
    """The false-RED twin of the false green. If the user asks for one model, delivering one
    model is success. A warning that fires on every healthy run is a warning nobody reads."""
    roster, meta = _roster_with_dead(set())
    assert meta["requested_providers"] == 2          # tier 3: sonnet + sol
    roster1, meta1 = C.build_roster(CFG, ["haiku"], probe_seats=False)
    assert meta1["requested_providers"] == 1, meta1
    meta1["providers"] = ["anthropic"]
    meta1["provider_count"] = 1
    assert "DEGRADED" not in C.roster_label(meta1), C.roster_label(meta1)


def test_a_two_provider_request_that_delivers_one_is_degraded():
    # agy (google) sits in the sol ladder since 2026-11-12, so all three must be dead to degrade
    roster, meta = _roster_with_dead({"sol", "luna", "agy"})
    assert meta["requested_providers"] == 2, meta
    assert meta["provider_count"] == 1, meta
    assert "DEGRADED" in C.roster_label(meta), C.roster_label(meta)


def _roster_with_dead(dead, verdict="QUOTA", requested=None):
    """Run the real build_roster with a stubbed probe so the ladder can be exercised without
    burning quota. Only `probe` is replaced -- the ladder logic under test is the real one."""
    real = C.probe

    def fake(cfg, name):
        seat = cfg["seats"][name]
        ok = name not in dead
        return {"seat": name, "provider": seat["provider"], "display": seat["display"],
                "verdict": "OK" if ok else verdict, "ok": ok, "seconds": 0.1,
                "reason": "stub", "resolved": "stub", "resolved_how": "stub"}
    C.probe = fake
    try:
        # Tier 3 (Sonnet + Sol): the sol ladder only exists above the default.
        return C.build_roster(CFG, requested or C.roster_for_tier(CFG, 3))
    finally:
        C.probe = real


def test_every_openai_seat_out_degrades_to_opus_and_says_so():
    """The stated requirement, end to end: with every third-party seat spent, the round falls to
    Opus AND is labelled 1 provider DEGRADED -- never '2 seats' as if two vendors answered."""
    # 2026-11-19: Fable is the first rung now; Opus is reached only when Fable is out too.
    dead = {"sol", "fable", "luna", "agy"}
    roster, meta = _roster_with_dead(dead)
    seats = [r["seat"] for r in roster]
    assert "sonnet" in seats, seats
    assert "opus" in seats, seats
    assert meta["provider_count"] == 1, meta
    assert "DEGRADED" in C.roster_label(meta), C.roster_label(meta)
    subs = {r["seat"]: r.get("substituted_for") for r in roster if r.get("substituted_for")}
    assert subs, "a substitution must be recorded, not silently applied"






def test_a_ladder_that_is_entirely_dead_is_reported_not_silently_dropped():
    dead = set(CFG["seats"])          # everything is out
    roster, meta = _roster_with_dead(dead)
    assert roster == [], roster
    assert any(p.get("status") == "NO_LIVE_SEAT" for p in meta["probes"]), meta["probes"]


def test_substitution_never_reuses_a_seat_already_in_the_roster():
    roster, meta = C.build_roster(CFG, ["sonnet", "opus"], probe_seats=False)
    seats = [r["seat"] for r in roster]
    assert len(seats) == len(set(seats)), seats


# --- the fixed rules encoded in the registry --------------------------------------------

def test_forbidden_block_is_enforced_not_decorative():
    """2026-09-24: the `forbidden` block was read by nothing. A gateway seat (Cursor then,
    opencode now) pointed at a Claude model must make the registry refuse to load; the live
    registry must load clean."""
    import copy
    assert all(C.forbidden_seat_reason(CFG, n) == "" for n in CFG["seats"])
    bad = copy.deepcopy(CFG)
    argv = bad["seats"]["free"]["argv"]
    argv[argv.index("--model") + 1] = "opencode/claude-opus-5-5-high"
    assert "free" in C.forbidden_seat_reason(bad, "free")
    argv[argv.index("--model") + 1] = "opencode/claude-sonnet-6-xhigh"
    assert C.forbidden_seat_reason(bad, "free"), "a FUTURE Claude id must be caught too"
    argv[argv.index("--model") + 1] = "opencode/nemotron-3.5-lightning-free"
    assert C.forbidden_seat_reason(bad, "free") == "", "the negative control must stay clean"

def test_no_seat_reaches_a_claude_model_through_a_metered_cli():
    """A gateway's Claude models bill that gateway, not a subscription. Rule:
    Claude models go through the `claude` CLI only."""
    for name, seat in CFG["seats"].items():
        if seat["cli"] == "claude":
            continue
        joined = " ".join(seat["argv"]).lower()
        assert "claude-" not in joined, (name, joined)




def test_the_api_key_scrub_does_not_depend_on_a_seat_listing_it():
    """`seats.json` lists ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN in every claude seat's
    scrub_env, but the global backstop is the base allow-list: a new seat, or a hand-edited
    registry with an incomplete scrub_env, must still never carry the paid-API path into a
    subprocess. Tested against a seat that lists nothing (mutation E5 adds the keys to the
    allow-list)."""
    bare = {"cli": "claude", "provider": "anthropic", "argv": ["claude"], "scrub_env": []}
    os.environ["ANTHROPIC_API_KEY"] = "sk-must-not-propagate"  # hard-rule-ok: fixture, checks the key is stripped
    os.environ["ANTHROPIC_AUTH_TOKEN"] = "must-not-propagate"
    try:
        env = C.build_env(bare)
        assert "ANTHROPIC_API_KEY" not in env
        assert "ANTHROPIC_AUTH_TOKEN" not in env
    finally:
        os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)




def test_the_default_anthropic_host_is_not_reported_as_a_gateway():
    """Claude Code injects ANTHROPIC_BASE_URL=https://api.anthropic.com into every Bash-tool
    subprocess. A PRESENCE check therefore fires on every healthy in-session run -- a false
    red that once flagged a perfectly good machine. Judge the VALUE."""
    assert C.gateway_warning({"ANTHROPIC_BASE_URL": "https://api.anthropic.com"}) == ""
    assert C.gateway_warning({}) == ""


def test_a_real_gateway_is_reported():
    for env in ({"ANTHROPIC_BASE_URL": "https://opencode.ai/zen"},
                {"ANTHROPIC_AUTH_TOKEN": "x"},
                {"ANTHROPIC_API_KEY": "sk-x"}):  # hard-rule-ok: fixture
        assert C.gateway_warning(env), env


def test_codex_seats_are_sandboxed_read_only():
    """~/.codex/config.toml on this machine sets sandbox_mode = danger-full-access, so a
    bare `codex exec` has FULL WRITE ACCESS. --sandbox read-only is not optional."""
    for name, seat in CFG["seats"].items():
        if seat["cli"] != "codex":
            continue
        argv = seat["argv"]
        assert "--sandbox" in argv and argv[argv.index("--sandbox") + 1] == "read-only", name
        assert "--skip-git-repo-check" in argv, name


def test_claude_seats_use_plan_mode():
    """Without --permission-mode plan the model's file reads are blocked and --print returns
    an EMPTY string with exit 0 -- indistinguishable from 'found nothing'."""
    for name, seat in CFG["seats"].items():
        if seat["cli"] != "claude":
            continue
        assert "plan" in seat["argv"], name


def test_the_pointer_prompt_has_no_cmd_metacharacters():
    """A .cmd wrapper re-parses argv; a brief containing | ( ) * came back as a single
    newline after several minutes. The prompt we send must be inert."""
    p = C.pointer_prompt(r"C:\some\path\brief.md", "CONSULT-ABC123")
    for ch in "|()&<>^":
        assert ch not in p, (ch, p)


def test_every_seat_carries_a_measured_date():
    for name, seat in CFG["seats"].items():
        assert seat.get("measured_on"), name
        assert seat.get("provider"), name


# --- MUTATIONS WATCHED RED (2026-08-22) -----------------------------------------------
#   E1  _read_ps_redirect decodes utf-8 unconditionally  -> 5 failed (the original bug)
#   E2  drop the ASCII assertion in _run_powershell_seat -> 1 failed
#   E3  resolve_alias loose-matches any alias substring   -> 2 failed
#   E4  roster_label never appends DEGRADED              -> 3 failed
#   E5  build_env keeps ANTHROPIC_API_KEY               -> 1 failed
# Reproduce with: bash mutate.sh --engine

if __name__ == "__main__":
    # The runner must survive printing a mutant's mojibake. Without this, a
    # UnicodeEncodeError under cp1252 kills the run and the suite reports NOTHING --
    # which reads exactly like a pass to any caller checking only the exit code.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    fails = 0
    mod = sys.modules[__name__]
    for name in sorted(dir(mod)):
        if not name.startswith("test_"):
            continue
        try:
            getattr(mod, name)()
            print("ok   %s" % name)
        except AssertionError as e:
            fails += 1
            print("FAIL %s\n     %s" % (name, str(e)[:400]))
        except Exception as e:
            fails += 1
            print("ERR  %s\n     %r" % (name, e))
    print("\n%d failure(s)" % fails)
    sys.exit(1 if fails else 0)


def test_no_google_seat_is_reached_when_openai_is_dead():
    # 2026-11-12 (c): agy/flash removed (Google ToS). With Sol and Luna dead the ladder lands on
    # Opus -- one provider, labelled DEGRADED -- never on a Google CLI.
    roster, meta = _roster_with_dead({"sol", "luna"})
    assert "google" not in meta["providers"], meta
    assert meta["provider_count"] == 1, meta
    assert "DEGRADED" in C.roster_label(meta), C.roster_label(meta)


# Class: a seat asked for BY NAME is never taken as another ask's substitute (2026-11-12).
# One test per ladder, so every ladder that can reach a named seat is covered.
def test_a_named_seat_is_not_taken_as_the_sol_substitute():
    # Opus is the last rung of the sol ladder; asked by name it must not double as sol's stand-in,
    # and sol's empty ladder is REPORTED, not dropped.
    roster, meta = _roster_with_dead({"sol", "fable", "luna"}, verdict="TIMEOUT",
                                     requested=["sonnet", "sol", "opus"])
    seats = [r["seat"] for r in roster]
    assert seats.count("opus") == 1, roster
    assert not [r for r in roster if r.get("substituted_for") == "sol"], roster
    assert [r for r in meta["probes"] if r.get("status") == "NO_LIVE_SEAT"], meta["probes"]


def test_a_named_seat_is_not_taken_as_the_sonnet_substitute():
    # Pin the ladder order (opus first, as in seats.json): the health file may reorder the
    # fallbacks on this machine, which would hide the defect behind haiku.
    real_order = C.order_by_health
    C.order_by_health = lambda cfg, chain: list(chain)
    try:
        roster, meta = _roster_with_dead({"sonnet"}, verdict="TIMEOUT",
                                         requested=["sonnet", "opus"])
    finally:
        C.order_by_health = real_order
    seats = [r["seat"] for r in roster]
    assert seats.count("opus") == 1 and "haiku" in seats, roster
    assert [r for r in roster if r["seat"] == "haiku"][0]["substituted_for"] == "sonnet", roster
    assert not [r for r in meta["probes"] if r.get("status") == "NO_LIVE_SEAT"], meta["probes"]


