"""Where consult reads its settings and keeps its state.

Two layers, both plain JSON (no code is ever loaded from configuration):

  1. `seats.json` beside this skill: the shipped seat registry (measured CLI incantations).
  2. An optional user overlay: `$CONSULT_CONFIG`, else `config.json` in the user config
     folder (`%APPDATA%\\consult` on Windows, `$XDG_CONFIG_HOME/consult` or
     `~/.config/consult` elsewhere).

Merge rule (one rule, everywhere): objects merge key by key, a list or a scalar in the
overlay replaces the shipped value, and `null` removes the key (so `"seats": {"free": null}`
removes a seat). Unknown top-level keys in the overlay are an error, so a typo cannot
silently do nothing.

State (the advisory seat-health ledger, the consent record, the event log) lives in
`$CONSULT_STATE`, else `<user config folder>/state` -- never inside the install folder,
so an update or a re-install keeps it.
"""
import hashlib
import io
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
SHIPPED = os.path.join(SKILL_ROOT, "seats.json")

# Every key the engine reads. An overlay key outside this set is rejected.
KNOWN_KEYS = {
    "_comment", "schema_version", "measured_on", "min_review_chars", "default_roster",
    "substitution", "seats", "forbidden", "tiers", "caller_map", "named_only", "env",
    "policy", "consent", "effort", "debate", "model_drift",
}


class ConfigError(Exception):
    """The configuration cannot be used. Reported before any seat is contacted."""


def user_config_dir(environ=None):
    env = os.environ if environ is None else environ
    if os.name == "nt":
        base = env.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
        return os.path.join(base, "consult")
    base = env.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "consult")


def overlay_path(environ=None):
    """The overlay file to read, or None. An explicit CONSULT_CONFIG that does not exist is an
    error: the user asked for a file, and silently running without it would drop their rules."""
    env = os.environ if environ is None else environ
    explicit = env.get("CONSULT_CONFIG")
    if explicit:
        if not os.path.isfile(explicit):
            raise ConfigError("CONSULT_CONFIG points at %s, which does not exist" % explicit)
        return explicit
    cand = os.path.join(user_config_dir(env), "config.json")
    return cand if os.path.isfile(cand) else None


def state_dir(environ=None):
    env = os.environ if environ is None else environ
    return env.get("CONSULT_STATE") or os.path.join(user_config_dir(env), "state")


def read_json_file(path):
    """Read JSON, accepting a UTF-8 byte-order mark. Raises ConfigError with the path on any
    failure: a configuration file that cannot be read is never treated as empty."""
    try:
        with io.open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        raise ConfigError("cannot read %s: %s" % (path, e)) from e


def merge(base, over):
    """The overlay merge rule (module docstring). Returns a new object; inputs untouched."""
    if not isinstance(base, dict) or not isinstance(over, dict):
        return json.loads(json.dumps(over))
    out = json.loads(json.dumps(base))
    for k, v in over.items():
        if v is None:
            out.pop(k, None)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        else:
            out[k] = json.loads(json.dumps(v))
    return out


def load(environ=None, shipped=SHIPPED):
    """Return (config, sources). `sources` lists the files that were merged, in order."""
    cfg = read_json_file(shipped)
    sources = [shipped]
    path = overlay_path(environ)
    if path:
        over = read_json_file(path)
        if not isinstance(over, dict):
            raise ConfigError("%s must hold a JSON object" % path)
        unknown = sorted(k for k in over if k not in KNOWN_KEYS and not k.startswith("_"))
        if "evidence_clause" in unknown:
            raise ConfigError("%s: \"evidence_clause\" cannot be set: the evidence rule is always on "
                              "for every consult (removed as a setting in 1.2). Each finding gives "
                              "evidence or says 'No evidence available: <why>' and is flagged "
                              "OPINION. Remove the key." % path)
        if unknown:
            raise ConfigError("%s: unknown setting(s) %s (known: %s)"
                              % (path, ", ".join(unknown), ", ".join(sorted(KNOWN_KEYS))))
        cfg = merge(cfg, over)
        sources.append(path)
    if not isinstance(cfg.get("seats"), dict) or not cfg["seats"]:
        raise ConfigError("no seats are configured (sources: %s)" % ", ".join(sources))
    cfg["_sources"] = sources
    cfg["_hash"] = config_hash(cfg)
    return cfg, sources


def config_hash(cfg):
    """A short fingerprint of the effective configuration, for binding a resumed round."""
    clean = {k: v for k, v in cfg.items() if not k.startswith("_")}
    blob = json.dumps(clean, sort_keys=True, ensure_ascii=True).encode("ascii")
    return hashlib.sha256(blob).hexdigest()[:16]
