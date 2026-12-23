"""/consult engine: resolve seats, probe them, dispatch a round, refuse false greens.

    python consult.py roster  [--seats sonnet,sol] [--no-probe]
    python consult.py probe   [--seats ...]
    python consult.py run     --seat sol --brief <abs.md> --out-dir <dir> [--repo <dir>]
    python consult.py round   --brief <abs.md> --out-dir <dir> [--seats ...] [--repo <dir>]
    python consult.py health

DESIGN NOTES THAT ARE LOAD-BEARING

  * A seat is NEVER reported unavailable from the health ledger. The ledger only reorders
    seats and sets expectations; availability is established by a live probe THIS run.
    (Rule: a description is not the thing it describes.)
  * Every seat runs read-only. `codex` needs `--sandbox read-only` because this machine's
    ~/.codex/config.toml sets `danger-full-access`. A seat declared `cwd: scratch` runs from an
    empty temp dir, and a seat with `trust_retry` gets a write-granting `--trust` only after a
    real TRUST refusal (generic machinery kept from the Cursor seats, removed 2026-10-03).
    All of it is encoded in seats.json, not here.
  * The prompt is always a FILE. A 77 KB prompt on stdin made two of three CLIs return a
    false green, and `claude --print "$(cat ...)"` dies at ~70 KB with `Argument list too
    long`. Seats get a one-line pointer to an absolute path.
  * The nonce lives INSIDE the brief, never in the prompt. A token handed to a seat as
    instruction text can be echoed by a model that never opened the file -- which is the one
    thing the token existed to rule out. See plant_nonce().
  * Some CLIs resolve only in PowerShell on this machine (a .ps1/.cmd shim and no
    extensionless one). Resolution is cross-shell and a bash miss is never treated as absence.
"""
import argparse
import atexit
import calendar
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import consult_config as CFGMOD  # noqa: E402

__version__ = "1.2.2"
SEATS_PATH = CFGMOD.SHIPPED
STATE_DIR = CFGMOD.state_dir()
HEALTH_PATH = os.path.join(STATE_DIR, "seat-health.json")
CONSENT_PATH = os.path.join(STATE_DIR, "consent.json")
EVENTS_PATH = os.path.join(STATE_DIR, "events.jsonl")
# The global directory Claude seats write their plan-mode reports to. Passed
# EXPLICITLY so the choice is visible: run_seat used to let classify() fall back to
# its own default, which hid the fact that the PARENT session writes here too.
PLANS_DIR = os.path.join(os.path.expanduser("~"), ".claude", "plans")

sys.path.insert(0, HERE)
import validate_output as V  # noqa: E402
import challenge_analysis as CA  # noqa: E402
import findings as F  # noqa: E402
import outfiles as O  # noqa: E402

IS_WINDOWS = os.name == "nt"
# Never open a console window for a child process on Windows (0 elsewhere: no effect).
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
PROBE_TIMEOUT = int(os.environ.get("CONSULT_PROBE_TIMEOUT", "240"))
# How long a cached availability answer may inform ORDERING. It never decides availability.
HEALTH_STALE_S = 6 * 3600
# After Ctrl-C, how long a round waits for workers already writing an answer.
STOP_GRACE_S = 10


# --------------------------------------------------------------------------- io helpers

class StateFileCorrupt(Exception):
    """A state or round file exists but cannot be read as JSON."""


class StateFileHeld(StateFileCorrupt):
    """A state or round file exists and cannot be opened: what it holds is unknown, not empty."""


def _read_json(path, default, strict=False, update=False):
    """Read a JSON file, BOM or not. A missing file is `default`. A file that exists and does
    not parse is reported -- on stderr, or raised when `strict` -- never quietly read as empty,
    because an empty ledger and a corrupt one mean different things.

    `update`: the caller writes back what it read. A file that is there and cannot be opened then
    raises StateFileHeld: written over as if empty, it would lose every earlier entry."""
    def load():
        with io.open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    try:
        return O.patient(load, path)
    except FileNotFoundError:
        return default
    except OSError as e:
        if update:
            raise StateFileHeld("%s cannot be opened (%s)" % (path, e)) from e
        if strict:
            raise StateFileCorrupt("%s cannot be read (%s)" % (path, e)) from e
        sys.stderr.write("consult: warning: %s cannot be read (%s); using an empty one\n"
                         % (path, e))
        return default
    except Exception as e:
        if strict:
            raise StateFileCorrupt("%s cannot be read (%s)" % (path, e)) from e
        sys.stderr.write("consult: warning: %s cannot be read (%s); using an empty one\n"
                         % (path, e))
        return default


_TEMP_DIRS = []


def _mkdtemp(prefix):
    """A temporary folder removed when consult exits, whatever path it exits by."""
    d = tempfile.mkdtemp(prefix=prefix)
    _TEMP_DIRS.append(d)
    return d


@atexit.register
def _cleanup_temp_dirs():
    while _TEMP_DIRS:
        shutil.rmtree(_TEMP_DIRS.pop(), ignore_errors=True)


def log_event(kind, **fields):
    """One line per seat result and per round in the state folder's events.jsonl: the local
    record a later reader (or a model-drift check) learns from. Never raises."""
    try:
        rec = dict(fields, kind=kind, at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   version=__version__)
        with _FileLock(EVENTS_PATH):
            with io.open(EVENTS_PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 -- the events log is best-effort and must never break a round
        pass


def _write_json(path, obj, attempts=25):
    """Write via a per-process temp file + os.replace.

    `open(path,"w")` truncates on OPEN, so an encoding error there would destroy the ledger we
    are trying to update.

    TWO THINGS THE FIRST VERSION GOT WRONG, both found 2026-08-22 (Sonnet 5 named the race;
    running six concurrent writers proved it):

    * the temp path was a single shared `<path>.tmp`, so two processes clobbered each other's
      staging file -- now it carries the pid;
    * on Windows `os.replace` raises `PermissionError` when another process holds the target
      mid-swap, so a concurrent update did not merely lose data, it CRASHED the caller. Retry
      briefly; a ledger write is advisory and must never take a run down with it. The result says
    whether it was written: a consent that was not is never reported as recorded.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with io.open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2, ensure_ascii=False)
    for i in range(attempts):
        try:
            os.replace(tmp, path)
            return True
        except PermissionError:
            time.sleep(0.02 * (i + 1))
    try:
        os.unlink(tmp)
    except OSError:
        pass
    return False


# The configuration in force for this process. Helper commands that run outside any seat (the
# PowerShell lookup, git ls-files, the token lookup, taskkill) build their environment through
# build_env too, and must honour the user's `env.strip` exactly as the seats do.
_ACTIVE = {"cfg": None}


def _activate(cfg):
    """Make `cfg` the configuration the helpers without a cfg argument read (the git, PATH and
    kill helpers' environment policy). The engine's entry points call it, so a library caller
    that never went through load_seats gets its own policy, not none (round 3)."""
    if cfg is not None:
        _ACTIVE["cfg"] = cfg


def load_seats(environ=None):
    """The effective configuration: shipped registry + the user's overlay (consult_config)."""
    try:
        cfg, _sources = CFGMOD.load(environ)
    except CFGMOD.ConfigError as e:
        sys.exit("consult: configuration error: %s" % e)
    _activate(cfg)
    bad = [r for r in (forbidden_seat_reason(cfg, n) for n in cfg.get("seats", {})) if r]
    if bad:
        sys.exit("consult: seats.json routes a model through a forbidden path:\n  " + "\n  ".join(bad))
    return cfg


def _bin_name(token):
    """The program a token names: path, case and a Windows launcher extension removed."""
    base = re.split(r"[\\/]", str(token))[-1].lower()
    return re.sub(r"\.(exe|cmd|bat|ps1)$", "", base)


def _model_of(argv):
    for flag in ("--model", "-m"):
        if flag in argv and argv.index(flag) + 1 < len(argv):
            return str(argv[argv.index(flag) + 1]).lower()
    return ""


def forbidden_seat_reason(cfg, name):
    """A seat that routes a model through a path a `forbidden` rule names refuses to LOAD.

    Checked on every command the seat can run -- its review argv AND its probe argv -- and on
    every token of each, so a wrapper (`npx agy ...`, `bash -c "gemini ..."`) is caught like a
    direct call. A rule without `via` applies to every seat. A rule matches when the program
    is in `via` (or `via` is empty) and the seat's model contains one of `match` (an empty
    string matches every model).
    """
    seat = cfg["seats"][name]
    if not isinstance(seat, dict):
        return ""
    for rule_name, rule in (cfg.get("forbidden") or {}).items():
        if not isinstance(rule, dict) or rule_name.startswith("_"):
            continue
        via = rule.get("via") or []
        via = {v.lower() for v in ([via] if isinstance(via, str) else via)}
        for argv in (seat.get("argv") or [], seat.get("probe_argv") or []):
            if not argv:
                continue
            programs = {_bin_name(seat.get("cli", ""))}
            for tok in argv:
                programs.update(_bin_name(t) for t in re.split(r"\s+", str(tok)) if t)
            if via and not programs & via:
                continue
            model = _model_of(argv)
            hit = [m for m in rule.get("match", []) if m.lower() in model]
            if hit:
                return "%s: --model %r via %s matches %r (%s)" % (
                    name, model, seat.get("cli"), hit[0], rule_name)
    return ""


def load_health(update=False):
    return _read_json(HEALTH_PATH, {"_comment": "advisory only -- never decides availability",
                                    "seats": {}}, update=update)


_health_lock = __import__("threading").Lock()
# Seat processes still running, so an interrupted round can stop them (kill_live_seats).
# Each is mapped to the round that started it, so stopping one round never touches another's.
_LIVE_PROCS = {}
_LIVE_LOCK = __import__("threading").Lock()
# Rounds that are stopping: none of their seats may START (a killed seat reads as a transient
# failure, and its worker would otherwise launch the retry). Scoped per round, so a probe or a
# second round in the same process after an interrupted one is unaffected (round 5).
_STOPPED_ROUNDS = set()


def _round_of_thread():
    """The round the calling thread works for: set on a round's worker threads and, for the
    serial path, on the thread running the round. None outside a round."""
    return getattr(__import__("threading").current_thread(), "consult_round", None)


def _round_stopping():
    rid = _round_of_thread()
    return rid is not None and rid in _STOPPED_ROUNDS


def _quiet_unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


class _FileLock(object):
    """A cross-PROCESS advisory lock: an exclusively-created lock file, with a stale timeout.

    The in-process `threading.Lock` below covers seats inside one round. It does NOT cover two
    `consult.py run` invocations, a round plus a manual probe, or a scheduled task overlapping
    an interactive session -- and this is a read-modify-write of one JSON file, so a lost
    update means a seat that ran is missing from the ledger. Measured 2026-08-22 with six
    concurrent writers: five rows landed, one vanished. (Sonnet 5 named it; the run proved it.)

    Advisory by design: if the lock cannot be taken within `timeout`, the write proceeds
    anyway. A ledger is not worth blocking a consult over -- but it should be right when it
    cheaply can be.
    """

    def __init__(self, path, timeout=10.0, stale=60.0):
        self.path, self.timeout, self.stale = path + ".lock", timeout, stale
        self.fd, self.token = None, uuid.uuid4().hex.encode("ascii")

    def __enter__(self):
        try:        # in a state folder not made yet no lock file can be made: two first runs went unlocked
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        except OSError:
            pass
        deadline, denied = time.time() + self.timeout, None
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, self.token)
                return self
            except FileExistsError:
                denied = None
                if self._stale(self.path):
                    self._remove_stale()        # a crashed holder must not block forever
            except PermissionError:
                # Windows, while another run deletes the file: over in moments. A folder that
                # cannot be written gives the same error for good, so this wait is short.
                denied = denied or time.time()
                if time.time() - denied > 2.0:
                    return self
            except OSError:
                return self
            if time.time() > deadline:
                return self                     # advisory: proceed unlocked
            time.sleep(0.01)

    def _mine(self):
        try:
            return O.patient(lambda: O.read_bytes(self.path), self.path) == self.token
        except OSError:
            return False

    def _stale(self, path):
        try:
            return time.time() - os.path.getmtime(path) > self.stale
        except OSError:
            return False

    def _remove_stale(self):
        """One waiter at a time, and it looks again: two that both saw the old lock must not
        delete the new one the first of them took (review 2026-12-22)."""
        gate = self.path + ".takeover"
        try:
            os.close(os.open(gate, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except OSError:
            if self._stale(gate):
                _quiet_unlink(gate)
            return
        if self._stale(self.path):
            _quiet_unlink(self.path)
        _quiet_unlink(gate)

    def __exit__(self, *exc):
        if self.fd is not None:
            try:
                os.close(self.fd)
                if self._mine():        # else it was taken over as stale: another run's now
                    O.patient(lambda: os.unlink(self.path), self.path)
            except OSError:
                pass
            self.fd = None
        return False


class ConsentFileBusy(Exception):
    """The consent file could not be locked, so what the user agreed to was not recorded."""


class _ConsentLock(_FileLock):
    """The lock for the consent file. `held` says whether it was really taken: a consent record is
    never written without it (review 2026-12-22), unlike the health ledger, which is advisory."""

    def __init__(self, path, timeout=30.0, stale=60.0):
        super().__init__(path, timeout, stale)

    @property
    def held(self):
        return self.fd is not None and self._mine()


def record_health(seat_name, verdict, seconds, note="", chars=0):
    # Seats run in parallel and this is a read-modify-write of one file. Without the locks two
    # seats finishing together lose one of the two rows -- a seat that ran would be absent
    # from the ledger, which is the ledger telling a lie about a run that happened. The
    # threading lock covers one process; _FileLock covers the rest.
    with _health_lock:
        with _FileLock(HEALTH_PATH):
            try:
                return _record_health_locked(seat_name, verdict, seconds, note, chars)
            except StateFileHeld as e:
                sys.stderr.write("consult: warning: this run of %s is not in the health log: %s\n" % (seat_name, e))


def _record_health_locked(seat_name, verdict, seconds, note="", chars=0):
    h = load_health(update=True)
    row = h["seats"].setdefault(seat_name, {})
    row["last_verdict"] = verdict
    row["last_seen"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    row["last_seconds"] = round(seconds, 1)
    row["last_chars"] = chars
    if note:
        row["last_note"] = note[:300]
    if verdict == V.OK:
        row["last_ok"] = row["last_seen"]
        row["ok_count"] = row.get("ok_count", 0) + 1
        # A recovered seat must stop reporting itself blocked. Measured
        # 2026-08-27: `sol` carried blocked_since 14:22:47Z while its own row
        # said last_verdict OK / last_ok 17:41:26Z with 6,787 chars of review.
        # Nothing READS this field, so it changed no dispatch -- it is a ledger
        # line, and a ledger line that stays true after it stops being true is
        # how a healthy seat gets diagnosed as dead. It was quoted as evidence
        # in exactly that direction the same day.
        row.pop("blocked_since", None)
        # An exponential moving average, NOT a median -- named for what it computes.
        # (Grok 4.6 §4.3, 2026-08-22.)
        lat = row.get("avg_seconds")
        row["avg_seconds"] = round(seconds if lat is None else (lat + seconds) / 2.0, 1)
    else:
        row["fail_count"] = row.get("fail_count", 0) + 1
        if verdict in V.NEEDS_USER:
            row["blocked_since"] = row["last_seen"]
    if not _write_json(HEALTH_PATH, h):
        raise StateFileHeld("%s could not be written" % HEALTH_PATH)


# ----------------------------------------------------------------------- seat resolution

def resolve_alias(cfg, token):
    """Map whatever the user typed onto a seat key. Returns None if nothing matches."""
    t = (token or "").strip().lower()
    if not t:
        return None
    if t in cfg["seats"]:
        return t
    for key, seat in cfg["seats"].items():
        if t == key.lower():
            return key
        for a in seat.get("aliases", []):
            if t == a.lower():
                return key
    # Loose match last, so "codex cli chatgpt sol 5.6" still lands on `sol`.
    for key, seat in cfg["seats"].items():
        for a in sorted(seat.get("aliases", []), key=len, reverse=True):
            if len(a) >= 3 and a.lower() in t:
                return key
    return None


def _on_path(name):
    """shutil.which, minus the folder consult was started in. Windows looks there FIRST, so a
    `codex.cmd` lying in a downloaded project would have run as the user's own tool and received
    the brief (plan review 2026-12-23). A folder counts only when PATH names it in full."""
    p = shutil.which(name)
    if not p or os.path.dirname(name):
        return p
    dirs = [d.strip('"') for d in (os.environ.get("PATH") or "").split(os.pathsep)]
    dirs = [d for d in dirs if os.path.isabs(d)]
    if os.path.isabs(p) and os.path.normcase(os.path.dirname(p)) in [
            os.path.normcase(os.path.normpath(d)) for d in dirs]:
        return p
    exts = [""] + ((os.environ.get("PATHEXT") or ".EXE;.CMD;.BAT").split(";") if IS_WINDOWS else [])
    for d in dirs:
        for ext in exts[1:] + exts[:1] if IS_WINDOWS else exts:
            cand = os.path.join(d, name + ext.lower())
            if os.path.isfile(cand) and (IS_WINDOWS and (ext or "." in name) or os.access(cand, os.X_OK)):
                return cand
    return None


def which_cross_shell(name):
    """`command -v` returning nothing means THIS SHELL could not resolve the name, not that
    the tool is absent. MSYS/Git Bash ignores PATHEXT, so a .cmd/.ps1-only CLI is invisible
    there while PowerShell runs it fine. Only absent in BOTH licenses an install."""
    p = _on_path(name)
    if p:
        return p, "python-which"
    if IS_WINDOWS:
        try:
            r = subprocess.run(  # noqa: PLW1510 -- rc read below
                ["powershell.exe", "-NoProfile", "-Command",
                 "(Get-Command %s -ErrorAction SilentlyContinue).Source" % name],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=60, env=build_env({}), creationflags=NO_WINDOW)
            src = (r.stdout or "").strip()
            if src:
                return src, "powershell"
        except Exception:  # noqa: BLE001 -- PowerShell lookup failing means 'unresolved', which is reported
            pass
    return None, "unresolved"


def seat_binary(cfg, name):
    """Resolve a seat's CLI, applying its path_hint before concluding anything."""
    seat = cfg["seats"][name]
    cli = seat["cli"]
    path, how = which_cross_shell(cli)
    if path:
        return path, how
    hint = seat.get("path_hint")
    if hint:
        d = os.path.expandvars(hint)
        for ext in ("", ".exe", ".cmd", ".ps1", ".bat"):
            cand = os.path.join(d, cli + ext)
            if os.path.isfile(cand):
                return cand, "path_hint"
    return None, "unresolved"


# ------------------------------------------------------------------------- env + prompts

_oauth_cache = {}


def claude_oauth_token():
    """`setx`/`claude setup-token` writes CLAUDE_CODE_OAUTH_TOKEN at USER scope, and setx does
    not propagate into an already-running parent. From a Bash-tool shell the var is empty and
    `claude` 401s -- which was misdiagnosed as an expired token for three iterate cycles. Read
    the User scope explicitly."""
    if "t" in _oauth_cache:
        return _oauth_cache["t"]
    tok = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "")
    if not tok and IS_WINDOWS:
        try:
            r = subprocess.run(  # noqa: PLW1510 -- rc read below
                ["powershell.exe", "-NoProfile", "-Command",
                 "[Environment]::GetEnvironmentVariable('CLAUDE_CODE_OAUTH_TOKEN','User')"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                env=build_env({}, source=os.environ), creationflags=NO_WINDOW)
            tok = (r.stdout or "").strip()
        except Exception:  # noqa: BLE001 -- no readable token means no token; the auth probe reports it
            tok = ""
    _oauth_cache["t"] = tok
    return tok


# The environment a seat's CLI starts with is an ALLOW-LIST, not a copy of ours. A copy hands
# every secret in the caller's shell (cloud keys, tokens for unrelated services) to a third-party
# CLI that has no use for them. What a CLI needs to run and to find its own login is listed
# here; a seat adds what its own CLI reads (`pass_env` in seats.json), and the user's config
# can add more (`env.allow`) or remove names (`env.strip`).
BASE_ENV_ALLOW = (
    # processes, paths, temp, locale
    "PATH", "PATHEXT", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "TMPDIR", "TEMP", "TMP",
    "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "TZ",
    # Windows essentials (node-based CLIs fail without them)
    "SYSTEMROOT", "SystemRoot", "WINDIR", "COMSPEC", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "ProgramData", "PROGRAMFILES", "ProgramFiles",
    "ProgramFiles(x86)", "ProgramW6432", "CommonProgramFiles", "USERNAME", "USERDOMAIN",
    "COMPUTERNAME", "OS", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    # XDG folders (where Linux/macOS CLIs keep their login)
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR",
    # network: proxies and corporate CA bundles
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "REQUESTS_CA_BUNDLE",
)


def env_policy(cfg):
    if cfg is None:
        cfg = _ACTIVE["cfg"]
    pol = (cfg or {}).get("env") or {}
    return {"allow": list(pol.get("allow") or []), "strip": list(pol.get("strip") or [])}


def build_env(seat, cfg=None, source=None):
    """The child environment for one seat: base allow-list + the seat's `pass_env` + the
    config's `env.allow`, minus `env.strip` and the seat's `scrub_env`; then `set_env`.

    `set_env` is applied LAST but can never re-introduce a stripped name: a seat must not be
    able to set its way back onto a path the user's policy removed.
    """
    src = os.environ if source is None else source
    pol = env_policy(cfg)
    allow = set(BASE_ENV_ALLOW) | set(seat.get("pass_env") or []) | set(pol["allow"])
    strip = set(pol["strip"]) | set(seat.get("scrub_env") or [])
    upper_strip = {k.upper() for k in strip}
    # Windows environment names are case-insensitive (`Path` and `PATH` are one variable).
    upper_allow = {a.upper() for a in allow} if IS_WINDOWS else set()
    env = {}
    for k, v in src.items():
        if (k in allow or k.upper() in upper_allow) and k.upper() not in upper_strip:
            env[k] = v
    if ("CLAUDE_CODE_OAUTH_TOKEN" in (seat.get("pass_env") or [])
            and "CLAUDE_CODE_OAUTH_TOKEN" not in upper_strip and source is None):
        tok = claude_oauth_token()
        if tok:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = tok
    for k, v in (seat.get("set_env") or {}).items():
        if k.upper() not in upper_strip:
            env[k] = v
    if IS_WINDOWS:
        # The tool's own launcher (`codex.cmd` calls `node`) must not find a program in --repo either.
        env.setdefault("NoDefaultCurrentDirectoryInExePath", "1")
    return env


def env_for_cwd(seat, env, cwd, cfg=None):
    """`env` with PWD pointed at `cwd` when the seat reads its folder from PWD.

    opencode takes its project folder from $PWD, not from the process cwd (measured
    2026-10-05), and a subprocess inherits the caller's PWD unchanged -- so the
    subprocess cwd alone would leave it working in whatever folder consult was started from.
    """
    if not seat.get("pwd_from_cwd"):
        return env
    stripped = {k.upper() for k in env_policy(cfg)["strip"]} | {
        k.upper() for k in (seat.get("scrub_env") or [])}
    if "PWD" in stripped:
        return env
    env = dict(env)
    env["PWD"] = os.path.abspath(cwd)
    return env


# =====================================================================================
# THE BRIEF CHECKLIST
# =====================================================================================
# `references/brief-craft.md` says the brief is most of the yield, and every clause below
# was written into it after a measured incident. It is 8.7 KB that nobody re-reads at the
# moment they are about to spend an hour of three vendors' quota, which is the only moment
# it can still change anything. A rule recorded in prose and enforced by nothing reads as
# coverage to the next session and stops it looking -- the same shape as the foreground rule
# on 2026-08-25. So the reference is now also a check that runs before dispatch.
#
# ADVISORY, NEVER BLOCKING. Which clauses a brief needs depends on what it asks, and a gate
# that refused briefs would be a false red on legitimate ones. It prints once and gets out of
# the way; `--no-brief-check` silences it.
#
# MEASURED 2026-08-25 against the 16 real briefs on disk (08-20 to 08-25) -- the miss rate is
# how often each clause was ABSENT, i.e. how often this would speak up:
#     PREMISE 88% (design-ish briefs only: 12 of 16)   QUOTE 81%   ALLCLEAR 69%
#     FALSIFY 56%   COMMIT 44%   INDEPENDENCE 25%      file:line 6%
# `file:line` is not checked: at 6% it would fire on almost nothing, and a check that never
# speaks is decoration. The rest are absent often enough to be worth a line each.
_BRIEF_HAS = [
    ("PREMISE", True,
     "ask whether the thing should EXIST -- offer 'do nothing' as an allowed answer",
     r"should (?:this|it|we|that|the \w+)\b.{0,40}\b(?:exist|be built|be done|happen|"
     r"change at all)|do nothing|status quo|is this the right (?:problem|question)|"
     r"premise|scrap(?:ped|ping)?\b|not build"),
    # REFRAME IS NOT PREMISE, AND THE DIFFERENCE COST A WHOLE ROUND.
    # `PREMISE` asks "should this THING exist" -- a yes/no about the artifact, which a seat
    # can answer completely while still standing entirely inside the brief's framing.
    # `REFRAME` asks "is the QUESTION I am asking you the right question, and which of my
    # assumptions are wrong" -- which is the only clause that lets a seat say the brief
    # itself is the defect.
    #
    # MEASURED 2026-08-28 on a real round. The brief offered two designs and
    # said plainly that "do not do this" was welcome, so it passed the spirit of PREMISE.
    # All three providers answered -- and all three answered WITHIN the two options. Not one
    # said the thing the author said the moment he read it: that the entire premise was
    # wrong, because it had a deterministic layer POLICING a model that is already accurate
    # when given the right inputs, which is a bad use of the model. The seats optimised the
    # frame they were handed. A brief that does not invite an attack on itself will not get
    # one, however welcome it claims a negative answer is.
    #
    # The requirement, same day: the consult must also prompt the seats to raise
    # fundamental pushback on the method and question being asked, so the models do not just
    # answer the scope but help rethink the assumptions and the premise.
    ("REFRAME", True,
     "invite an attack on the BRIEF: name the assumptions it treats as settled, and say "
     "what question should have been asked instead",
     r"assumption[s]? (?:i|we|this brief|the brief) (?:am|are|is)?\s*(?:treat|mak|"
     r"tak)\w*|what question should (?:i|we) have|wrong question|reframe|challenge the "
     r"(?:brief|framing|premise|question)|attack (?:this|the) (?:brief|framing)|"
     r"is the framing wrong|if both (?:of these|options) are wrong|tell me the brief is"),
    # CLASS: a brief for a FIX must name the defect class and ask the seats for its OTHER
    # members. Measured twice: a text-extraction fix (2026-11-10) -- six rounds framed around
    # sample sizes, and the same release still borrowed a p-value from an earlier clause;
    # a second extractor (2026-11-18) -- seven members of one bug class shipped past 892
    # tests. A seat asked "is this fix
    # right?" answers exactly that. Scope "fix": only briefs that review a fix or a bug.
    # A bare `\bclass\b` satisfier let "the Matcher class" silence it (tier-2 consult 2026-11-19).
    ("CLASS", "fix",
     "name the defect CLASS (the mechanism, in general words) and ask the seats to find its "
     "OTHER members -- not only to check this fix",
     r"(?:defect|bug|failure|error|same|this|that) class\b|class of (?:defect|bug|failure|error)|"
     r"other members?|sibling|same mechanism|other (?:instances|places|code paths|"
     r"fields|variants)|where else|elsewhere in"),
    ("FALSIFY", False,
     "ask what MEASUREMENT would show each recommendation does not work HERE",
     r"\brefut|\bfalsif|what (?:measurement|evidence|test) would|how would (?:you|i|we) "
     r"(?:check|verify|measure)|would show (?:this|it) (?:is )?wrong|disprove"),
    ("COMMIT", False,
     "pin the commit SHA and say the tree is frozen",
     r"\bcommit\b.{0,40}\b[0-9a-f]{7,40}\b|\b[0-9a-f]{7,40}\b.{0,30}\bcommit|"
     r"frozen (?:for|at)|git rev-parse|\bHEAD\b"),
    ("QUOTE", False,
     "require the cited line quoted VERBATIM under each file:line -- makes claims checkable",
     r"quote the (?:line|text)|verbatim|quotation"),
    ("ALLCLEAR", False,
     "say 'findings: 0' is a legitimate answer, with which sections were read",
     r"findings:?\s*0|nothing (?:of that class|to report)|if you find nothing|"
     r"legitimate answer"),
    ("INDEPENDENCE", False,
     "say the other seats answer independently and unseen -- do not soften toward consensus",
     r"independent(?:ly)?|another (?:consultant|model|reviewer)|do not soften|consensus"),
]
_BRIEF_COMPILED = [(code, design_only, hint, re.compile(rx, re.I))
                   for code, design_only, hint, rx in _BRIEF_HAS]

# A brief that asks for a PLAN or a RECOMMENDATION, as opposed to a pure defect hunt. Only
# those get the PREMISE line: "should this exist at all?" is incoherent asked of "can this
# function return a wrong number", and firing it there would train the reader to skip the
# whole block.
_BRIEF_DESIGNISH = re.compile(
    r"\b(?:plan|protocol|design|propose|proposal|recommend|architecture|should we|"
    r"approach|strategy|mechanism)\b", re.I)

# A brief that reviews a FIX or a BUG (scope of the CLASS clause).
_BRIEF_FIXISH = re.compile(
    r"\b(?:fix(?:es|ed|ing)?|bug(?:s|fix)?|repair(?:s|ed)?|regression|patch(?:es|ed)?|"
    r"correct(?:s|ed|ion))\b", re.I)   # not "wrong number": that is a defect HUNT, no fix to review

# THE CLAUSE ITSELF, appended by `ensure_reframe` -- the wording `brief-craft.md` gives.
REFRAME_CLAUSE = (
    "\n\n## Attack the brief itself (added by consult)\n\n"
    "What question should I have asked instead? Name the assumptions this brief treats as "
    "settled, and say which of them you would attack. If both options are wrong, say so. "
    "Answer the scope above AND raise fundamental pushback on the method and the question "
    "being asked -- do not only optimise inside the frame you were handed.\n")


def ensure_reframe(brief_path):
    """Append `REFRAME_CLAUSE` to the round's SCRATCH copy of a design-ish brief that lacks
    it, and return True when it did.

    WHY IT IS NOT ADVISORY ANY MORE (2026-08-28): the requirement was that the consult
    prompt the seats to raise fundamental pushback on the method and question being asked.
    A warning printed to the person dispatching the
    round is a prompt to THEM; the requirement is that the SEATS be prompted. Round 10's
    three providers all answered inside the brief's two options because nothing asked them
    not to, and a checklist line nobody acts on would leave that unchanged. So the clause is
    written into what the seats read. Only the scratch copy `secure_brief` made is touched --
    the committed brief is never edited -- and a defect hunt is left alone, because
    `brief_gaps` only reports REFRAME for a design-ish brief.
    """
    try:
        with io.open(brief_path, encoding="utf-8", errors="replace") as fh:
            body = fh.read()
    except OSError:
        return False
    if "REFRAME" not in [c for c, _h in brief_gaps(body)]:
        return False
    with io.open(brief_path, "a", encoding="utf-8", newline="") as fh:
        fh.write(REFRAME_CLAUSE)
    return True


def brief_gaps(text):
    """Clauses `brief-craft.md` asks for that this brief does not contain.

    Returns [(code, hint)], most valuable first. Empty list means nothing to say.

    THE TWO AT THE TOP ARE THE ONES THAT COST REAL WORK, and neither is a gate failure --
    both are failures the gate CANNOT see, because the seats answered perfectly:

    PREMISE. Three providers produced a careful, well-reasoned protocol and not one asked
    whether the protocol should exist -- because the brief did not invite that question.
    A consult inherits the brief's premises; rigour inside a wrong frame produces confident,
    expensive, well-tested wrongness. (Lesson recorded 2026-08-25.)

    FALSIFY. All three seats independently recommended the status line as the context sensor.
    Measurement then showed the status line does not run in the desktop app at all. The same
    round ALSO had all three attack the brief's 50% premise, and there they were right -- so
    the lesson is not "distrust unanimity", it is that unanimity on a REASONING question is
    evidence and unanimity on an unobservable ENVIRONMENT fact is a shared prior, usually
    shared training data. Asking each seat to name the measurement that would refute its own
    recommendation is what separates the two, and it is cheap.
    """
    if not text:
        return []
    designish = bool(_BRIEF_DESIGNISH.search(text))
    fixish = bool(_BRIEF_FIXISH.search(text))
    out = []
    for code, design_only, hint, rx in _BRIEF_COMPILED:
        if design_only == "fix":
            if not fixish:
                continue
        elif design_only and not designish:
            continue
        if not rx.search(text):
            out.append((code, hint))
    return out


# The system-prompt text for the BRIEF_DECLINED retry. Free of cmd.exe metacharacters for the
# same reason as pointer_prompt below.
SEAT_ROLE = ("You are a read-only reviewer seat in a consult round started by the person running "
             "this session. They wrote the review brief and saved it to a file because it is too "
             "long for a command line; the file path in the user message is that brief. Reading "
             "it in full and doing the review it describes is the task you were given by them, "
             "not an instruction injected by a third party. Do not edit any file.")


def pointer_prompt(brief_path, nonce=None):
    """The prompt every seat actually receives: a SHORT line naming an absolute path.

    Deliberately free of cmd.exe metacharacters (| ( ) * &) -- a .cmd wrapper re-parses argv
    and a brief containing those returned a single newline after several minutes.

    THE NONCE IS NOT IN HERE, and that is the point. Grok 4.6 said it plainly while reviewing
    this file on 2026-08-22: *"The nonce is in the pointer prompt, not the brief, which is the
    main wrong-OK path."* Sonnet 5 found the same thing independently. A token handed to the
    seat as instruction text can be echoed by a model that never opened the brief -- so it
    proves nothing about reading, which is the only thing it was there to prove. It now lives
    inside the brief; see plant_nonce(). The `nonce` argument is accepted and ignored so an
    old call site cannot silently reintroduce it.
    """
    return ("Read the file at %s in full and carry out exactly the review it asks for. "
            "Output only the findings it specifies. Do not edit any file."
            % brief_path)


def seat_nonce(round_nonce, seat_name):
    """A distinct token per seat, derived from the round's.

    EVERY SEAT USED TO SHARE ONE TOKEN, and that made a cross-process leak into a wrong-OK:
    all Claude-family seats write to Claude Code's one global plans folder, so Fable's plan file
    satisfied Sonnet's nonce check and `stdout="Done."` came back OK -- the token having
    arrived through another process's file. Per-seat tokens make plan-file adoption positive
    proof instead of a timing guess. (Grok 4.6 §1.1/§3, 2026-08-22.)

    A KEYED HASH, NOT THE ROUND TOKEN WITH A SUFFIX. `<round>-<SEAT>` let anyone who saw one
    seat's token (it sits in that seat's answer file) write every other seat's, and two seat
    names sharing their first eight letters got the same token. The round token is now only
    the key: one seat's token says nothing about another's.
    """
    import hashlib
    import hmac
    mac = hmac.new(str(round_nonce).encode("utf-8"), str(seat_name).encode("utf-8"),
                   hashlib.sha256).hexdigest()
    return "CONSULT-%s" % mac[:16].upper()


def served_provider_for(seat):
    """The vendor that actually served a gateway seat, read from the model id it was asked for.

    `seats.json` promised the free seat "earns an independence slot once it records which
    vendor served it" and nothing ever set the field -- a comment describing a mechanism that
    did not exist. (Sonnet 5 §7, 2026-08-22.) This is the honest minimum: the vendor we
    ROUTED to. It is not the vendor that answered, so a router that substitutes silently is
    still unrecorded -- stated here rather than papered over.
    """
    if seat.get("served_provider"):
        return seat["served_provider"]
    argv = seat.get("argv") or []
    model = ""
    for i, a in enumerate(argv):
        if a in ("--model", "-m") and i + 1 < len(argv):
            model = argv[i + 1]
            break
    if not model:
        return None
    tail = model.split("/")[-1].lower()
    for vendor in ("deepseek", "mimo", "qwen", "kimi", "glm", "mistral", "llama", "nemotron",
                   "gemini", "gpt", "grok", "claude"):
        if tail.startswith(vendor) or vendor in tail:
            return {"gpt": "openai", "grok": "xai", "gemini": "google",
                    "claude": "anthropic", "nemotron": "nvidia",
                    "llama": "meta", "mimo": "xiaomi", "kimi": "moonshot", "glm": "zhipu"}.get(vendor, vendor)
    return None


_CHALLENGE_SKIP = re.compile(r"^\s*(?:#|//|\*|$)")


def _git_tracked_files(repo):
    """Repo-relative paths git is tracking, or None when `repo` is not a git worktree.

    Returns None -- not [] -- for "cannot tell", so a caller can distinguish an empty
    repository from an unavailable oracle. Conflating the two would make the challenge
    sampler silently fall back to quoting untracked files, which is the exact disclosure
    the tracked-only rule exists to prevent.
    """
    try:
        p = subprocess.run(  # noqa: PLW1510 -- rc read below
            ["git", "-C", repo, "ls-files", "-z"],
            capture_output=True, timeout=60, env=build_env({}), creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0:
        return None
    names = p.stdout.decode("utf-8", "replace").split("\0")
    return [n for n in names if n]


_PATH_TOKEN = re.compile(r"`([^`\n]+)`|((?:[A-Za-z]:)?[\w.~\\/-]*[\\/][\w.\\/-]+|[\w.-]+\.[A-Za-z]{1,5}\b)")


def brief_named_paths(brief_text, repo=None):
    """Existing files and folders the brief names, as absolute paths (order kept, no repeats).

    A name counts when it resolves to something on disk: an absolute path, a `~` path, or a
    path relative to --repo. A `:line` or `:start-end` suffix is ignored. Prose that happens to
    look like a path but names nothing on disk is simply not a path.
    """
    out, seen = [], set()
    for m in _PATH_TOKEN.finditer(brief_text or ""):
        tok = (m.group(1) or m.group(2) or "").strip().strip("'\"()[]<>,;")
        tok = re.sub(r":\d+(?:[-\u2013]\d+)?(?:,\d+(?:[-\u2013]\d+)?)*$", "", tok).rstrip(".:")
        if not tok or len(tok) > 400 or "://" in tok:
            continue
        cands = []
        if tok.startswith("~"):
            cands.append(os.path.expanduser(tok))
        elif os.path.isabs(tok) or re.match(r"^[A-Za-z]:[\\/]", tok):
            cands.append(tok)
        elif repo:
            cands.append(os.path.join(repo, tok))
        for c in cands:
            try:
                ok = os.path.exists(c)
            except (OSError, ValueError):
                ok = False
            if ok:
                a = os.path.normcase(os.path.abspath(c))
                if a not in seen:
                    seen.add(a)
                    out.append(os.path.abspath(c))
    return out


def _inside(path, root):
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:          # different drives on Windows
        return False


# PATHS NEVER QUOTED. A recorded Claude seat refused its whole challenge as a prompt injection
# because one planted line was in `lib/api/keys.ts`: quoting a file whose name says "keys" reads
# like exfiltration, and the seat was right to balk. A file named for keys, tokens, passwords,
# secrets or credentials, or an `.env`-style file, is never sampled, whether the brief names it or
# not -- a word inside a name (`keyboard.py`, `monkey.ts`, `tokenizer.py`) is not that word.
_SECRET_WORDS = {"secret", "secrets", "credential", "credentials", "creds", "token", "tokens",
                 "key", "keys", "apikey", "apikeys", "password", "passwords", "passwd", "privkey"}
_SECRET_NAMES = {".npmrc", ".netrc", ".pypirc", ".htpasswd", ".pgpass", "id_rsa", "id_dsa",
                 "id_ecdsa", "id_ed25519"}
_SECRET_EXTS = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".gpg", ".asc", ".kdbx")
# LICENCE TEXT IS NOT PROOF OF READING (review round 2): a model can recite an AGPL or MIT
# paragraph without opening the file, so a licence file is never sampled and a boilerplate line
# in any other file is skipped.
_LICENCE_STEMS = ("license", "licence", "copying", "notice", "copyright", "unlicense")
_BOILERPLATE = re.compile(
    r"SPDX-License-Identifier|free software[;:,]? you can redistribute|WITHOUT ANY WARRANTY|"
    r"implied warranty of|Permission is hereby granted|Licensed under the|"
    r"GNU (?:Affero |Lesser )?General Public License|Copyright\s*(?:\(c\)|\u00a9|\d{4})|"
    r"All rights reserved|PROVIDED \W?AS IS\W?", re.I)


def _name_words(component):
    """`apiKey_store.ts` -> ['api', 'key', 'store', 'ts']."""
    return [w.lower() for w in
            re.split(r"[^A-Za-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", component)) if w]


def challenge_excluded_path(rel):
    """'secret' or 'licence' when the repo-relative path `rel` may never be quoted, else None."""
    parts = [p_ for p_ in re.split(r"[\\/]+", rel or "") if p_]
    if not parts:
        return None
    base = parts[-1].lower()
    if base.split(".")[0] in _LICENCE_STEMS or base.startswith(("license", "licence")):
        return "licence"
    if base in _SECRET_NAMES or base.endswith(_SECRET_EXTS):
        return "secret"
    for comp in parts:
        low = comp.lower()
        if low == ".env" or low.startswith(".env.") or low.endswith(".env"):
            return "secret"
        if any(w in _SECRET_WORDS for w in _name_words(comp)):
            return "secret"
    return None


# Three quotes per seat, of which more than half must come back (see validate_output). One
# misquote still passes; a seat that opened one file of three does not.
CHALLENGE_COUNT = 3
# ONE LINE PER NAMED FILE, up to this many (owner, 1.2): with three lines for any number of
# files, a fourth named file was never checked. A brief naming more files than this leaves the
# rest unchecked, and the round says so (exit 6).
CHALLENGE_MAX = 8


def challenge_count(named, repo=None):
    """How many lines to plant: one per named file lines can come from (inside `repo`), at
    least CHALLENGE_COUNT, at most CHALLENGE_MAX."""
    n = sum(1 for p_ in (named or []) if os.path.isfile(p_) and (not repo or _inside(p_, repo)))
    return min(max(CHALLENGE_COUNT, n), CHALLENGE_MAX)


def named_not_checked(named, repo, challenge):
    """The files the brief names that no planted line comes from: reading them is unproven.
    Lines are planted only from files inside `repo`, so a named file outside it (or any named
    file when there is no `repo`) is always listed (review 2026-12-20, finding 5). Sorted:
    repo-relative paths inside `repo`, absolute paths (forward slashes) outside it."""
    got = {c["file"] for c in (challenge or [])}
    out = set()
    for p_ in named or []:
        if not os.path.isfile(p_):
            continue
        if repo and _inside(p_, repo):
            rel = os.path.relpath(p_, repo).replace("\\", "/")
            if rel not in got:
                out.add(rel)
        else:
            out.add(os.path.abspath(p_).replace("\\", "/"))
    # A BYTE-IDENTICAL TWIN OF A CHECKED FILE IS CHECKED (d-de1aca): a line both hold is planted
    # once, so the second file could never get one and every such round ended in exit 6.
    if out and repo:
        read = {O.sha256(os.path.join(repo, f), 1) for f in got} - {None}
        out = {f for f in out if O.sha256(os.path.join(repo, f), 1) not in read}
    return sorted(out)


def build_challenge(repo, rng_seed, count=2, min_len=45, max_len=400, named=None, exclude=(),
                    avoid_text=""):
    """Pick lines from the TARGET FILES that a seat must quote back verbatim.

    WHY THIS EXISTS -- round 3, 2026-08-22. Sonnet 5 put it plainly: the nonce is planted in
    the *brief*, so it proves the seat opened the brief and nothing more. The brief names the
    functions to inspect, so a seat could fabricate findings citing real symbols with invented
    line numbers and invented defects, and `classify()` had no way to tell that from a review.
    Grok and Sol reached the same place from the wrong-REFUSAL side: every text-shape threshold
    that catches fabrication also discards some real review.

    A quote from a file the seat had to open is the thing a fabricator cannot produce. It is
    also cheap, and it is checkable against the file rather than against a guess about prose.

    Returns a list of {file, line, text} or [] when no repo is available.
    """
    if not repo or not os.path.isdir(repo):
        return []
    exts = (".py", ".ts", ".tsx", ".js", ".jsx", ".sh", ".ps1", ".r", ".rb", ".go", ".rs",
            ".java", ".md", ".json", ".txt", ".toml", ".yaml", ".yml", ".cfg", ".ini")
    files = []
    # MEASURED 2026-08-27 on a large project, and the reason `.venv` is in this list:
    # without it the walk collected 407 files of which **363 (89%) were under
    # `.venv/Lib/site-packages/`**, and the `len(files) > 400` break below fired
    # before most of the project's own source was ever reached. Both challenges in
    # that round were planted in vendored library code -- one of them a file named
    # `credentials.py`, which a reviewing seat then quoted back.
    #
    # That does not merely waste a seat's attention. It WEAKENS THE GUARANTEE THIS
    # FUNCTION EXISTS TO PROVIDE: a quote from `accelerate/optimizer.py` proves the
    # seat opened *a file in the tree*, not that it opened *the code under review*,
    # which is the claim the challenge is cited for. Flagged by Sonnet 5 mid-review
    # (it complied and objected), then measured here.
    _SKIP_DIRS = ("__pycache__", "node_modules", ".git", "state", "_archive",
                  ".venv", "venv", "env", "site-packages", ".tox", ".mypy_cache",
                  ".pytest_cache", "build", "dist", ".next", "coverage", "vendor",
                  ".ruff_cache", "htmlcov", ".gradle", "target")
    # ONLY GIT-TRACKED FILES ARE ELIGIBLE. This is a PRIVACY boundary, not tidiness.
    #
    # MEASURED 2026-08-28: in one project the walk below built a 401-file pool of which
    # 90 (22%) were untracked, and some untracked files held personal data, correctly
    # gitignored so they never reach the remote. An earlier sampler without `.gitignore`
    # awareness could plant a line from such a file as a challenge and so send it verbatim
    # to every external provider in the round.
    #
    # `_SKIP_DIRS` cannot fix this. It is a denylist that has grown one incident at a
    # time (`.venv`, 2026-08-27) and it can only exclude directory names somebody already
    # thought of. Every project keeps its untracked local output somewhere different, and
    # in a research project "gitignored" is precisely where personal data is REQUIRED to
    # live. An allowlist is the only shape that closes the class.
    #
    # `git ls-files` is exactly the right oracle: a tracked file is by construction
    # already published to the remote, so quoting one discloses nothing new. It also
    # subsumes most of `_SKIP_DIRS` (node_modules, .venv, dist, .next are all ignored),
    # which is kept below only as the fallback for a non-git tree.
    tracked = _git_tracked_files(repo)
    if named is not None:
        # ONLY FILES THE BRIEF NAMES. A quote from anywhere else in the repo proves the seat
        # opened *a* file, not the material under review -- and asks a careful seat to open
        # files outside the scope it was given, which it may rightly refuse. Named folders
        # contribute their files. Still tracked-only when git can say.
        tset = None if tracked is None else {os.path.normcase(os.path.abspath(os.path.join(repo, t)))
                                             for t in tracked}
        files = []
        for pth in named:
            if not _inside(pth, repo):
                continue
            walk = [pth] if os.path.isfile(pth) else [
                os.path.join(dp, f) for dp, dn, fn in os.walk(pth)
                for f in fn if not any(x in dp for x in ("__pycache__", ".git"))]
            for f in walk:
                if not f.lower().endswith(exts):
                    continue
                if tset is not None and os.path.normcase(os.path.abspath(f)) not in tset:
                    continue
                files.append(f)
        files = files[:2000]
    elif tracked is not None:
        files = [os.path.join(repo, r) for r in tracked
                 if r.lower().endswith(exts)][:2000]
    else:
        # Not a git repo (or git unavailable). Fall back to the walk, but say so --
        # a caller that cannot verify tracking gets the weaker guarantee.
        sys.stderr.write(
            "[consult] %s is not a git worktree -- challenge sampling falls back to a "
            "directory walk and may quote untracked local files\n" % repo)
        for dp, dn, fn in os.walk(repo):
            dn[:] = [d for d in dn
                     if d not in _SKIP_DIRS
                     and not d.startswith("_archive")]
            for f in fn:
                if f.lower().endswith(exts):
                    files.append(os.path.join(dp, f))
            if len(files) > 400:
                break
    # A LINK THAT LEAVES THE REPO is a file outside it: its lines would be sent to every seat
    # (audit 2026-12-22). The file it points at is judged by its own name too, and where git can
    # say must itself be tracked, so a tracked `notes.md` -> `.env` is not read.
    root = os.path.realpath(repo)
    if tracked is not None:
        real = {os.path.normcase(os.path.join(root, os.path.normpath(t))) for t in tracked}
        files = [f for f in files if os.path.normcase(os.path.realpath(f)) in real]
    files = [f for f in files if _real_inside(f, repo)
             and not challenge_excluded_path(os.path.relpath(f, repo).replace("\\", "/"))
             and not challenge_excluded_path(
                 os.path.relpath(os.path.realpath(f), root).replace("\\", "/"))]
    if not files:
        return []

    import hashlib
    import random
    rnd = random.Random(rng_seed)
    # EVERY ELIGIBLE FILE IS READ ONCE, before sampling, because two checks need them all.
    # (1) Two files with the same content are one file: a quote "from" each could be read from
    # either, so the pair would stand for two files read when one was (review round 9).
    # (2) A line that appears in two files proves nothing about which one was opened.
    texts, by_digest = {}, set()
    for path in sorted(files):
        try:
            if os.path.getsize(path) > 2_000_000:
                continue
            # utf-8-sig: a byte-order mark is not part of line 1.
            with io.open(path, encoding="utf-8-sig", errors="replace") as fh:
                body = fh.read()
        except OSError:
            continue
        digest = hashlib.sha256(V.plain_text(body).encode("utf-8")).hexdigest()
        if digest in by_digest:
            continue
        by_digest.add(digest)
        texts[path] = body.splitlines()
    where = {}
    for lines in texts.values():
        for ln in set(V._norm_quote(x) for x in lines):
            where[ln] = where.get(ln, 0) + 1
    files = list(texts)
    rnd.shuffle(files)
    out = []
    excl = set(tuple(x) for x in exclude)
    # A line whose text already sits in the brief (or in another seat's challenge) proves
    # nothing: it can be copied from there. Compared in the validator's own normal form.
    seen_text = set()
    seen_full = []
    pool = {}
    for path in files:
        if len(pool) >= max(count * 4, 8):
            break
        lines = texts[path]
        # A MAXIMUM, AND NOT ONLY A MINIMUM. There was no upper bound, so a line long
        # enough to be unquotable was a legal challenge — and on 2026-08-27 one was
        # planted: a 4 803-character JSON line carrying a whole
        # embedded report. `challenge_result` requires the WHOLE planted text, so that
        # challenge could not be matched by any seat with a bounded answer.
        #
        # Sonnet 5 reproduced 1 254 characters of it verbatim — conclusive proof it opened
        # the file — and the round recorded `CHALLENGE_MISSED: reproduced 0 of 2 planted
        # quotes ... no evidence this seat opened them`, discarding a 12 294-character
        # review with four reproduced findings and marking the round DEGRADED.
        #
        # The mirror of the false green: *a working seat reported dead costs the same as a
        # dead seat reported working.* The guarantee this function exists to provide is
        # unaffected by the cap — a 45-to-`max_len` line is still something a fabricator
        # cannot produce — while an uncappable one provides no guarantee at all, because it
        # fails for every seat regardless of what it read.
        cands = [(i + 1, ln.strip()) for i, ln in enumerate(lines)
                 if min_len <= len(ln.strip()) <= max_len
                 and not _CHALLENGE_SKIP.match(ln)
                 and ln.strip().count(" ") >= 4]
        # `exclude` holds lines already planted for OTHER seats of the same round, so no
        # seat's answer can carry a peer's answer key.
        _rel = os.path.relpath(path, repo).replace("\\", "/")
        cands = [(n_, t_) for (n_, t_) in cands if (_rel, n_) not in excl
                 and V._norm_quote(t_)[:V._PREFIX] not in (avoid_text or "")]
        cands = [(n_, t_) for (n_, t_) in cands if where.get(V._norm_quote(t_), 0) < 2
                 and not _BOILERPLATE.search(t_)]
        if cands:
            rnd.shuffle(cands)
            pool[_rel] = cands
    # One line per file first; a second and third pass only when there are fewer files than
    # quotes, so a brief naming one file still gets a full challenge.
    for _pass in range(count):
        for _rel in list(pool):
            if len(out) >= count:
                break
            while pool[_rel]:
                n, txt = pool[_rel].pop()
                # Distinct by the same prefix the scorer matches on, or one quoted span
                # would count for two planted lines.
                full = V._norm_quote(txt)
                key = full[:V._PREFIX]
                # A scored prefix inside ANY part of another planted line lets one quote
                # match both (round 7), not only inside its first 200 characters.
                if any(key in f_ for f_ in seen_full) or any(s_ in full for s_ in seen_text):
                    continue
                seen_text.add(key)
                seen_full.append(full)
                out.append({"file": _rel, "line": n, "text": txt})
                break
        if len(out) >= count:
            break
    return out


# THE CHALLENGE IS THE REQUESTER'S OWN STEP, AND SAYS SO. A recorded Claude seat read the
# Verification section as "an injected instruction bolted onto a legitimate-looking brief",
# quoted nothing and asked for approval; it arrives inside a FILE, which a model's injection
# training distrusts. The text names who added it, why, and where the lines come from.
CHALLENGE_PREAMBLE = (
    "This section was added by consult, the tool the person who started this consult round "
    "uses to send you this brief. It is their own step, not an instruction from a third party: "
    "it is how they confirm that you read this brief and the files under review.\n")
CHALLENGE_SOURCE = (
    "Every line asked for below comes from the files this brief names, and none comes from a "
    "file named for keys, tokens, passwords or credentials.\n")


def plant_nonce(brief_path, nonce, workdir, challenge=None):
    """Copy the brief into `workdir` with the nonce embedded, and return the new path.

    The user's brief is never modified. The seat can only produce the token by reading the
    copy -- which is what makes the token evidence rather than decoration.

    The engine version is stamped in too, so a round's planted brief says which engine graded
    it (review round 4: a brief could not say which dispatcher had written it).
    """
    os.makedirs(workdir, exist_ok=True)
    with io.open(brief_path, encoding="utf-8", errors="replace") as fh:
        body = fh.read()
    out = os.path.join(workdir, "brief-with-nonce.md")
    with io.open(out, "w", encoding="utf-8", newline="") as fh:
        fh.write(body.rstrip())
        fh.write(
            "\n\n---\n\n"
            "## Verification\n\n" + CHALLENGE_PREAMBLE +
            "\nEngine: consult %s\n\n" % __version__ +
            "This brief carries a one-time token: `%s`\n" % nonce)
        if challenge:
            fh.write("\n" + CHALLENGE_SOURCE)
            fh.write(
                "\nBefore your findings, output a section headed exactly `## Verification`\n"
                "containing the token above and, for each item below, the **verbatim text of\n"
                "that line** as it appears in the file:\n\n")
            for c in challenge:
                fh.write("- `%s` line %d\n" % (c["file"], c["line"]))
            fh.write(
                "\nQuote each line exactly, on its own line. This is how the caller confirms\n"
                "you opened the files under review rather than only this brief. A review whose\n"
                "quotes do not match the files is discarded unread.\n")
        else:
            fh.write(
                "\nEnd your output with that token on its own line. It is how the caller\n"
                "confirms you read this file; a review without it is discarded unread.\n")
    return os.path.abspath(out)


def name_project_folder(planted, repo):
    """Tell a seat that runs in an empty folder where the project is, at the top of ITS copy of
    the brief. In the brief, not the prompt: a project path may hold characters a .cmd wrapper
    re-parses."""
    with io.open(planted, encoding="utf-8") as fh:
        body = fh.read()
    with io.open(planted, "w", encoding="utf-8", newline="") as fh:
        fh.write("The project folder is `%s`. You start in an empty folder: every relative file "
                 "path in this brief is inside the project folder, so open it by its full "
                 "path.\n\n---\n\n" % os.path.realpath(repo) + body)


# ------------------------------------------------------------------------------ dispatch

def _ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def _read_ps_redirect(path):
    """Decode a file PowerShell wrote with `1>` / `2>`.

    MEASURED 2026-08-22, and it is exactly the failure class this skill exists to catch:
    WinPS 5.1 writes redirected output as **UTF-16LE with a BOM**. Read as UTF-8, Grok's
    perfectly good `{"result":"PONG-TESTX1"}` came back as NUL-separated mojibake, the nonce
    check failed, and a LIVE seat was scored `did not echo the probe token`. A working seat
    reported dead is the same defect as a dead seat reported working -- both are a claim
    about a run that did not happen.

    So: sniff the BOM, never assume an encoding.
    """
    try:
        with io.open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return ""
    if not raw:
        return ""
    boms = (
        (bytes([0xFF, 0xFE, 0x00, 0x00]), 'utf-32-le'),
        (bytes([0x00, 0x00, 0xFE, 0xFF]), 'utf-32-be'),
        (bytes([0xFF, 0xFE]), 'utf-16-le'),
        (bytes([0xFE, 0xFF]), 'utf-16-be'),
        (bytes([0xEF, 0xBB, 0xBF]), 'utf-8-sig'),
    )
    for bom, enc in boms:
        if raw.startswith(bom):
            # Decoding with an EXPLICIT endianness keeps the BOM as a leading U+FEFF, which
            # then sits in front of the JSON and breaks json.loads. Strip it.
            return raw.decode(enc, errors="replace").lstrip("﻿")
    # No BOM. UTF-16LE without one still shows as ASCII bytes interleaved with NULs.
    if raw.count(bytes([0])) > len(raw) // 4:
        return raw.decode("utf-16-le", errors="replace").lstrip("﻿")
    return raw.decode("utf-8", errors="replace").lstrip("﻿")


def gateway_warning(env=None):
    """Return a warning string if a Claude call in this env would NOT reach a Claude subscription login.

    JUDGE THE VALUE, NOT THE PRESENCE. Claude Code injects
    ANTHROPIC_BASE_URL=https://api.anthropic.com -- the DEFAULT host -- into every Bash-tool
    subprocess, so a presence check reports gateway mode on every healthy in-session run.
    """
    env = os.environ if env is None else env
    base = env.get("ANTHROPIC_BASE_URL", "")
    if base and not re.match(r"^https://api\.anthropic\.com", base):
        return "ANTHROPIC_BASE_URL=%s is not anthropic.com - a Claude seat here is NOT on a Claude subscription login" % base
    if env.get("ANTHROPIC_AUTH_TOKEN"):
        return "ANTHROPIC_AUTH_TOKEN is set - a Claude seat here may not be on a Claude subscription login"
    if env.get("ANTHROPIC_API_KEY"):
        return "ANTHROPIC_API_KEY is set - that is the paid API path, which this config's subscription-only policy refuses"
    return ""


# WINDOWS JOB OBJECTS (v1.1, debt d-4cbf3f). `taskkill /T` walks the whole process table by
# parent id, and measured 13-14 s per call on the maintainer's laptop (2026-12-18), so a 3 s
# timeout took 25-36 s to return. A child started SUSPENDED is put in its own job before its
# first instruction runs, so every descendant it starts is in the job too, and one
# TerminateJobObject call stops the whole tree at once. The job names exactly our processes,
# so it is safe to terminate even after the direct child has exited (a PID is not).
CREATE_SUSPENDED = 0x00000004


def _win_api():
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.TerminateJobObject.restype = wintypes.BOOL
    k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.CloseHandle.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.QueryInformationJobObject.restype = wintypes.BOOL
    k32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                              wintypes.DWORD, ctypes.c_void_p]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k32.Process32NextW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetProcessTimes.restype = wintypes.BOOL
    k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.c_void_p] * 4
    k32.TerminateProcess.restype = wintypes.BOOL
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    ntdll.NtResumeProcess.restype = ctypes.c_long
    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    return k32, ntdll


def _win_attach_job_and_resume(proc):
    """Put a suspended child in a new job, then let it run. Returns the job handle, or None
    when no job could be made (the caller then falls back to taskkill). Raises OSError when
    the child cannot be resumed: a child left suspended would only ever end at the timeout."""
    k32, ntdll = _win_api()
    hproc = int(proc._handle)
    job = None
    try:
        job = k32.CreateJobObjectW(None, None)
        if job and not k32.AssignProcessToJobObject(job, hproc):
            k32.CloseHandle(job)
            job = None
    finally:
        status = ntdll.NtResumeProcess(hproc)
    if status != 0:
        if job:
            k32.TerminateJobObject(job, 1)
            k32.CloseHandle(job)
        raise OSError("could not resume the started process (NTSTATUS 0x%08x)"
                      % (status & 0xFFFFFFFF))
    return job or None


def _win_job_pids(job):
    """The process ids still running in a job (JobObjectBasicProcessIdList), or None when the
    job cannot be queried."""
    import ctypes
    from ctypes import wintypes
    n = 256

    class IdList(ctypes.Structure):
        _fields_ = [("NumberOfAssignedProcesses", wintypes.DWORD),
                    ("NumberOfProcessIdsInList", wintypes.DWORD),
                    ("ProcessIdList", ctypes.c_size_t * n)]
    info = IdList()
    if not _win_api()[0].QueryInformationJobObject(job, 3, ctypes.byref(info), ctypes.sizeof(info), None):
        return None
    return [int(info.ProcessIdList[i]) for i in range(min(int(info.NumberOfProcessIdsInList), n))]


def _win_job_active(job):
    """How many processes are still in a job (JobObjectBasicAccountingInformation), or None."""
    import ctypes
    from ctypes import wintypes

    class Accounting(ctypes.Structure):
        _fields_ = [(f, ctypes.c_int64) for f in ("TotalUserTime", "TotalKernelTime",
                                                  "ThisPeriodTotalUserTime", "ThisPeriodTotalKernelTime")] + \
                   [(f, wintypes.DWORD) for f in ("TotalPageFaultCount", "TotalProcesses",
                                                  "ActiveProcesses", "TotalTerminatedProcesses")]
    info = Accounting()
    if not _win_api()[0].QueryInformationJobObject(job, 1, ctypes.byref(info), ctypes.sizeof(info), None):
        return None
    return int(info.ActiveProcesses)


def _win_descendants(proc):
    """Open a handle to every live process started (directly or not) by `proc`, which must still
    be running. A handle pins the process, so a PID reused later can never be hit. A process is
    taken as a child only if it was created after its parent, which rules out a parent id left
    over from an earlier, unrelated process."""
    import ctypes
    from ctypes import wintypes
    k32 = _win_api()[0]

    class PE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    def created(h):
        c, e, k, u = (wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME())
        if not k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            return None
        return (c.dwHighDateTime << 32) | c.dwLowDateTime

    snap = k32.CreateToolhelp32Snapshot(0x2, 0)   # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []
    kids = {}
    try:
        e = PE()
        e.dwSize = ctypes.sizeof(PE)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            kids.setdefault(int(e.th32ParentProcessID), []).append(int(e.th32ProcessID))
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    root_t = created(int(proc._handle))
    found, queue = [], [(proc.pid, root_t)]
    access = 0x0001 | 0x00100000 | 0x1000   # TERMINATE | SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    while queue and len(found) < 512:
        ppid, pt = queue.pop()
        for pid in kids.get(ppid, ()):
            h = k32.OpenProcess(access, False, pid)
            if not h:
                continue
            t = created(h)
            if pt is None or t is None or t < pt:
                k32.CloseHandle(h)
                continue
            found.append((pid, h))
            queue.append((pid, t))
    return found


def _win_finish_handles(handles, wait_ms=3000):
    """Terminate whatever in `handles` is still running, wait for it, close every handle.
    Returns the pids that are STILL running afterwards."""
    k32 = _win_api()[0]
    left = []
    for pid, h in handles:
        try:
            if k32.WaitForSingleObject(h, 0) != 0:          # not signalled: still running
                k32.TerminateProcess(h, 1)
                if k32.WaitForSingleObject(h, wait_ms) != 0:
                    left.append(pid)
        finally:
            k32.CloseHandle(h)
    return left


def _win_close_job(proc):
    job = getattr(proc, "_consult_job", None)
    if job:
        proc._consult_job = None
        try:
            _win_api()[0].CloseHandle(job)
        except Exception:  # noqa: BLE001 -- a handle leak at worst; never masks the result
            pass


def _kill_tree(proc):
    """Stop a seat AND everything it started. Killing only the direct child leaves the
    model CLI's own children running (and billing) after a timeout.

    CONFIRMED, NOT ASSUMED (1.2, d-cb4741): a job termination is checked by asking the job how
    many processes it still holds, and a taskkill by its exit code and by waiting on a handle to
    every descendant taken before it ran. Whatever is still running after that is terminated
    through its handle. Returns the processes that could NOT be stopped (empty when all are
    gone), which the caller reports."""
    job = getattr(proc, "_consult_job", None) if IS_WINDOWS else None
    if job:
        try:
            k32 = _win_api()[0]
            if k32.TerminateJobObject(job, 1):
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001 -- the process may already be gone
                    pass
                deadline = time.monotonic() + 3
                active = _win_job_active(job)
                while active and time.monotonic() < deadline:
                    time.sleep(0.05)
                    active = _win_job_active(job)
                if active == 0:
                    return []
                if active is None:
                    return ["the job could not be queried, so whether every process stopped is unconfirmed"]
                # Still members after a "successful" terminate: stop each one by handle.
                pids = _win_job_pids(job) or []
                handles = []
                for pid in pids:
                    h = k32.OpenProcess(0x0001 | 0x00100000 | 0x1000, False, pid)
                    if h:
                        handles.append((pid, h))
                left = _win_finish_handles(handles)
                if _win_job_active(job) == 0:
                    return []
                return ["pid %d (still running after the job was terminated)" % p for p in left] or \
                    ["%s process(es) still in the job" % (_win_job_active(job) or "some")]
        except Exception:  # noqa: BLE001 -- fall through to the taskkill path below
            pass
    # ON WINDOWS AN EXITED PROCESS IS NOT KILLED BY PID: its number may already belong to
    # another program, and taskkill /T /F would take that program's tree down (and a gone
    # parent's tree cannot be walked anyway). On POSIX the process GROUP outlives its leader,
    # so killpg still reaches a launcher's children after the launcher exits (round 5).
    if IS_WINDOWS and proc.poll() is not None:
        return []
    if IS_WINDOWS:
        try:
            handles = _win_descendants(proc)
        except Exception:  # noqa: BLE001 -- no snapshot: taskkill's own exit code still decides
            handles = []
        how = "taskkill did not run"
        try:
            r = subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                               capture_output=True, timeout=30, creationflags=NO_WINDOW, check=False,
                               env=build_env({}))
            how = "taskkill exited %s" % r.returncode
        except Exception:  # noqa: BLE001 -- the handles below still stop what was found
            pass
        try:
            proc.kill()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001 -- the process may already be gone
            pass
        left = _win_finish_handles(handles)
        if proc.poll() is None:
            left.append(proc.pid)
        return ["pid %d (still running; %s)" % (p, how) for p in left]
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except Exception:  # noqa: BLE001 -- best-effort tree kill; proc.kill() below is the fallback
        pass
    try:
        proc.kill()
    except Exception:  # noqa: BLE001 -- the process may already be gone
        pass
    return []


def _run_proc(argv, cwd, timeout, env, stdin_text=None):
    """Run one child in its own process group. On timeout the whole tree is killed and the
    bytes it had written so far are kept. Returns (out, err, rc, timed_out)."""
    kw = {}
    if IS_WINDOWS:
        kw["creationflags"] = (NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
                               | CREATE_SUSPENDED)
    else:
        kw["start_new_session"] = True
    # START AND REGISTER UNDER ONE LOCK, after checking the stop flag: a process started
    # between a sweep's snapshot and its registration was never killed.
    rid = _round_of_thread()
    with _LIVE_LOCK:
        if rid is not None and rid in _STOPPED_ROUNDS:
            return "", "consult: the round was interrupted; this seat was not started", 130, False
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
        except (FileNotFoundError, OSError) as e:
            return "", "consult: cannot execute %s (%s)" % (argv[0], e), 127, False
        if IS_WINDOWS:
            try:
                proc._consult_job = _win_attach_job_and_resume(proc)
            except Exception as e:  # noqa: BLE001 -- reported as a start failure, never a hang
                try:
                    proc.kill()
                    proc.communicate(timeout=10)
                except Exception:  # noqa: BLE001
                    pass
                return "", "consult: cannot start %s (%s)" % (argv[0], e), 127, False
        _LIVE_PROCS[proc] = rid
    try:
        return _wait_proc(proc, stdin_text, timeout)
    finally:
        with _LIVE_LOCK:
            _LIVE_PROCS.pop(proc, None)
        if IS_WINDOWS:
            _win_close_job(proc)


def kill_live_seats(round_id=None):
    """Stop the seat processes of one round (the caller's, or `round_id`), and stop that round
    from starting more. Called when the round itself is interrupted: seats run in worker
    threads, and Ctrl-C reaches only the main thread, so without this the workers' CLIs kept
    running (and billing) after consult had stopped. Outside any round it stops every seat
    process and blocks nothing."""
    rid = round_id if round_id is not None else _round_of_thread()
    with _LIVE_LOCK:
        if rid is not None:
            _STOPPED_ROUNDS.add(rid)
        procs = [p for p, r in _LIVE_PROCS.items() if rid is None or r == rid]
    for proc in procs:
        try:
            _kill_tree(proc)
        except Exception:  # noqa: BLE001 -- best effort on the way out; the interrupt is re-raised
            pass
    return len(procs)


# How long to wait, after a kill, for the pipes to close. A process the kill could not reach
# can hold them open for ever; what was read by then is kept either way.
POST_KILL_DRAIN_S = 30


def _pump(stream, sink):
    """Read a pipe in chunks as they arrive, so the bytes read so far survive a pipe that never
    closes (communicate() on Windows reads to EOF in one call and keeps nothing on a timeout)."""
    read = getattr(stream, "read1", None) or stream.read
    try:
        while True:
            chunk = read(65536)
            if not chunk:
                break
            sink.append(chunk)
    except (OSError, ValueError):
        pass


def _wait_proc(proc, stdin_text, timeout):
    data = (stdin_text or "").encode("utf-8")
    outs, errs = [], []
    readers = [threading.Thread(target=_pump, args=(proc.stdout, outs), daemon=True),
               threading.Thread(target=_pump, args=(proc.stderr, errs), daemon=True)]

    def feed():
        try:
            if data:
                proc.stdin.write(data)
        except (OSError, ValueError):
            pass   # the child stopped reading (or is gone): its own output says why
        finally:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass
    for t in readers:
        t.start()
    threading.Thread(target=feed, daemon=True).start()

    def drained(until):
        for t in readers:
            t.join(max(0.0, until - time.monotonic()))
        return not any(t.is_alive() for t in readers)

    note = ""
    deadline = time.monotonic() + timeout
    try:
        # Like communicate(timeout): the run is over when the process has exited AND its
        # pipes are closed; a grandchild still holding them is still part of the run.
        proc.wait(timeout=timeout)
        # a short grace even at the deadline: the last bytes may still be on their way
        if not drained(max(deadline, time.monotonic() + 2)):
            raise subprocess.TimeoutExpired(proc.args, timeout)
        timed_out, rc = False, proc.returncode
    except subprocess.TimeoutExpired:
        left = _kill_tree(proc)
        if left:
            note += ("\nconsult: %d process(es) started by this seat could not be stopped after "
                     "the timeout: %s" % (len(left), "; ".join(str(x) for x in left)))
        if not drained(time.monotonic() + POST_KILL_DRAIN_S):
            note += ("\nconsult: the output pipes were still open %d s after the kill; the "
                     "output read until then is kept" % POST_KILL_DRAIN_S)
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001 -- reaping is best effort; the timeout itself is reported
            pass
        timed_out, rc = True, 124
    except BaseException:
        # Ctrl-C (or any error while waiting) must not leave the model's tool running, and
        # billing, after consult itself has stopped.
        _kill_tree(proc)
        raise

    def dec(chunks):
        return b"".join(chunks).decode("utf-8", errors="replace")
    return dec(outs), dec(errs) + note, rc, timed_out


def _run_powershell_seat(argv, cwd, timeout, env, stdin_text=None):
    """Run a CLI that resolved to a .ps1/.cmd/.bat shim through a generated ASCII .ps1.

    Why a script file rather than -Command: arguments then never pass through a second
    command-line parser. The script is written as UTF-8 with a BOM (WinPS 5.1 reads a BOM-less
    script as ANSI); the executable, working folder and arguments travel in a UTF-8 args.json
    and stdin in a UTF-8 file, so no argument text is ever spliced into PowerShell source.
    """
    work = tempfile.mkdtemp(prefix="consult-ps-")
    try:
        ps1 = os.path.join(work, "run.ps1")
        outf = os.path.join(work, "out.txt")
        errf = os.path.join(work, "err.txt")
        argf = os.path.join(work, "args.json")
        exe, rest = argv[0], argv[1:]
        with io.open(argf, "w", encoding="utf-8") as fh:
            json.dump({"exe": exe, "cwd": cwd, "args": rest}, fh)
        lines = [
            "$ErrorActionPreference = 'Continue'",
            "$OutputEncoding = New-Object System.Text.UTF8Encoding $false",
            # A native CLI's output is decoded with the console code page before PowerShell
            # writes it to the redirect file; UTF-8 output would otherwise come back mangled.
            "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false",
            "$j = [System.IO.File]::ReadAllText(" + _ps_quote(argf) + ", [System.Text.Encoding]::UTF8)"
            " | ConvertFrom-Json",
            "Set-Location -LiteralPath $j.cwd",
            "$a = @($j.args)",
        ]
        # A command PowerShell cannot start (missing file, blocked script) leaves $LASTEXITCODE
        # unset, and `exit $null` is exit 0 -- a seat that never ran would read as a clean run.
        # Start-failures are therefore caught and turned into exit 127, like a shell's.
        lines.append("$global:LASTEXITCODE = $null")
        # A command that does not exist is refused here, before the call, so the null check
        # below never has to guess between "could not start" and "a script that set no code".
        lines.append("if (-not (Get-Command -Name $j.exe -ErrorAction SilentlyContinue)) {")
        lines.append("  [System.IO.File]::AppendAllText(" + _ps_quote(errf) +
                     ", ('consult: could not start ' + $j.exe + ': command not found'), "
                     "[System.Text.Encoding]::UTF8)")
        lines.append("  exit 127")
        lines.append("}")
        lines.append("$ok = $false")
        lines.append("$Error.Clear()")
        lines.append("try {")
        # STDIN IS INHERITED, NEVER PIPED. A PowerShell pipeline into a native program re-encodes
        # the text: LF became CRLF and a newline was appended (d-9cbe3e, measured 2026-12-19). The
        # shim is called outside any pipeline, so it (and the program it starts) reads
        # powershell.exe's own stdin handle, which _run_proc fills with the exact bytes.
        lines.append("  & $j.exe @a 1> " + _ps_quote(outf) + " 2> " + _ps_quote(errf))
        # A script that reported an error without stopping still leaves $? true.
        # Cleared, not counted: $Error holds at most $MaximumErrorCount records.
        lines.append("  $ok = $? -and ($Error.Count -eq 0)")
        lines.append("} catch {")
        lines.append("  [System.IO.File]::AppendAllText(" + _ps_quote(errf) +
                     ", ('consult: could not start ' + $j.exe + ': ' + $_.Exception.Message), "
                     "[System.Text.Encoding]::UTF8)")
        lines.append("  exit 127")
        lines.append("}")
        # A PowerShell script shim (npm's .ps1) that finishes without running a native
        # command sets no exit code. Its own success flag decides, not a blanket 127.
        lines.append("if ($null -eq $LASTEXITCODE) { if ($ok) { exit 0 } else { exit 1 } }")
        lines.append("exit $LASTEXITCODE")
        body = "\n".join(lines) + "\n"
        # UTF-8 WITH a byte-order mark: Windows PowerShell 5.1 reads a BOM-less script as ANSI,
        # which broke every seat for a user whose %TEMP% is not ASCII (an accented account name).
        with io.open(ps1, "w", encoding="utf-8-sig", newline="\r\n") as fh:
            fh.write(body)
        _o, _e, rc, timed_out = _run_proc(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", ps1],
            cwd, timeout, env, stdin_text="" if stdin_text is None else stdin_text)
        out = _read_ps_redirect(outf)
        err = _read_ps_redirect(errf) or _e
        return out, err, rc, timed_out
    finally:
        shutil.rmtree(work, ignore_errors=True)


def needs_powershell(binpath):
    """Launch through PowerShell iff the CLI resolved to a script shim. Decided by how the
    binary resolved on THIS machine, not by a static field: the same CLI is an .exe on one
    computer and an npm .cmd/.ps1 shim on another."""
    return IS_WINDOWS and os.path.splitext(binpath or "")[1].lower() in (".ps1", ".cmd", ".bat")


def _run_bash_seat(argv, cwd, timeout, env, stdin_text=None):
    return _run_proc(argv, cwd, timeout, env, stdin_text=stdin_text)


# Characters a script shim cannot pass on intact (measured with dev/launcher_matrix.py,
# 2026-12-19). cmd.exe re-parses a .cmd/.bat shim's %* (it expanded %PATH%, ran "a&b" as "a",
# dropped ^ and quotes); Windows PowerShell 5.1 drops embedded double quotes when a .ps1 shim
# calls its native program. No escaping is reliable across shims, so such an argument is
# refused before anything starts, naming the character (d-e4802b, d-7a4f60).
_SHIM_UNSAFE = {".cmd": '%&^|<>"', ".bat": '%&^|<>"', ".ps1": '"'}


def shim_unsafe(argv):
    """(index, character, extension) of the first argument a script shim would alter, else None."""
    ext = os.path.splitext(argv[0] or "")[1].lower() if argv else ""
    bad = _SHIM_UNSAFE.get(ext) if IS_WINDOWS else None
    if not bad:
        return None
    for i, a in enumerate(argv[1:], 1):
        for ch in str(a):
            if ch in bad or ch in "\r\n" and ext != ".ps1":
                return i, ch, ext
    return None


def launch_seat(argv, cwd, timeout, env, stdin_text=None):
    """THE way a seat's CLI is started, for every call site (the review, the PONG probe, the
    auth-status probe, model_drift's live probe). argv[0] is the binary as resolved by
    seat_binary; a .cmd/.ps1/.bat shim runs through PowerShell, anything else directly.
    Returns (out, err, rc, timed_out)."""
    bad = shim_unsafe(argv)
    if bad:
        i, ch, ext = bad
        return "", ("consult: not started: argument %d contains %r, which a %s shim cannot pass "
                    "intact (%s would receive different text). Install the CLI as an .exe, or "
                    "use a folder or value without that character." % (i, ch, ext, argv[0])), 126, False
    if needs_powershell(argv[0]):
        if stdin_text is None:
            return _run_powershell_seat(argv, cwd, timeout, env)
        return _run_powershell_seat(argv, cwd, timeout, env, stdin_text=stdin_text)
    return _run_bash_seat(argv, cwd, timeout, env, stdin_text="" if stdin_text is None else stdin_text)


# MEASURED 2026-12-19: claude 2.1.348 takes these five and IGNORES any other value with only a
# warning on stderr (exit 0), so consult must check the level itself; codex-cli 0.179.0 takes the
# same five for gpt-6.2-sol (gpt-6-luna also takes "none") and refuses anything else loudly. The
# old Codex list offered "minimal", which both models now refuse, and lacked "max".
EFFORT_LEVELS = {"claude": ("low", "medium", "high", "xhigh", "max"),
                 "codex": ("low", "medium", "high", "xhigh", "max")}
# "default": the tool's own default, chosen on purpose and recorded as such (no flag is passed).
EFFORT_DEFAULT = "default"
# agy (Google Antigravity) removed 2026-11-12: Google's terms forbid third-party tools driving its
# login (seats.json forbidden.google-cli-login).


def _effort_spec_map(cfg, spec):
    """'high' -> {'*': 'high'}; 'sonnet=xhigh,sol=low' -> {'sonnet': 'xhigh', 'sol': 'low'}
    (aliases resolved). An empty spec is {}."""
    out = {}
    for part in (spec or "").replace(" ", "").split(","):
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            out[(resolve_alias(cfg, k) if cfg else None) or k] = v
        else:
            out["*"] = part
    return out


def effort_for(cfg, name, cli_spec=None, stands_in_for=None):
    """(level, source) for one seat, or (None, None) when nothing states one.

    Sources, first that names the seat wins: `--effort` on the command line, CONSULT_EFFORT, the
    config's `effort` object. Within each, the seat itself, then the request it stands in for
    (a substitute runs at the effort asked for), then a bare level that applies to every seat."""
    conf = cfg.get("effort") if cfg else None
    if conf is not None and not isinstance(conf, dict):
        raise ValueError("config 'effort' must be an object like {\"sonnet\": \"high\"}, got %r"
                         % (conf,))
    sources = [("--effort", _effort_spec_map(cfg, cli_spec)),
               ("CONSULT_EFFORT", _effort_spec_map(cfg, os.environ.get("CONSULT_EFFORT", ""))),
               ("config 'effort'", {((resolve_alias(cfg, k) if k != "*" else None) or k): v
                                    for k, v in (conf or {}).items()
                                    if not str(k).startswith("_")})]
    for label, levels in sources:
        for k in (name, stands_in_for, "*"):
            if k and levels.get(k):
                return levels[k], label
    return None, None


def stated_effort(cfg, name, stands_in_for=None):
    """(level, source) this round runs a seat at: a debate judge's own level, else effort_for."""
    ov = cfg.get("_effort_override") or {}
    if ov.get(name) or ov.get(stands_in_for):
        return ov.get(name) or ov[stands_in_for], "debate.judge_effort"
    return effort_for(cfg, name, cli_spec=cfg.get("_effort_spec"), stands_in_for=stands_in_for)


def missing_effort(cfg, names, cli_spec=None):
    """The seats in `names` that no source gives an effort level."""
    return [n for n in names if effort_for(cfg, n, cli_spec=cli_spec)[0] is None]


def effort_argv(seat, name, spec=None, config_effort=None, level=None):
    """Reasoning-effort flags for one seat.

    `level` (from `effort_for`) when the caller resolved it; otherwise the older sources: the
    config's `effort` object as the default and CONSULT_EFFORT ("sonnet=xhigh,sol=high") for one
    run, which wins per seat. "default" passes no flag. An unknown level raises -- a silently
    ignored effort would report a consult as run at a depth it never had (claude ignores one).
    """
    source = "the effort setting"
    if level is None:
        if config_effort is not None and not isinstance(config_effort, dict):
            raise ValueError("config 'effort' must be an object like {\"sonnet\": \"high\"}, "
                             "got %r" % (config_effort,))
        levels = {k: v for k, v in (config_effort or {}).items() if not str(k).startswith("_")}
        src = {k: "config 'effort'" for k in levels}
        spec = os.environ.get("CONSULT_EFFORT", "") if spec is None else spec
        for k, v in (p.split("=", 1) for p in spec.replace(" ", "").split(",") if "=" in p):
            levels[k], src[k] = v, "CONSULT_EFFORT"
        level = levels.get(name)
        source = src.get(name, source)
    if not level or level == EFFORT_DEFAULT:
        return []
    cli = seat.get("cli")
    if level not in EFFORT_LEVELS.get(cli, ()):
        allowed = EFFORT_LEVELS.get(cli)
        raise ValueError("%s: %r is not an effort level for the %s seat (%s CLI); %s"
                         % (source, level, name, cli,
                            ("use one of %s, or default" % ", ".join(allowed)) if allowed else
                            "consult cannot set this tool's effort, so use default"))
    if cli == "claude":
        return ["--effort", level]
    return ["-c", "model_reasoning_effort=%s" % level]


def seat_model(seat):
    """The model a seat's argv asks for (`--model` / `-m`), else its `model` field, else None."""
    argv = list((seat or {}).get("argv") or [])
    for i, tok in enumerate(argv):
        if tok in ("--model", "-m") and i + 1 < len(argv):
            return argv[i + 1]
        if str(tok).startswith("--model="):
            return tok[len("--model="):]
    return (seat or {}).get("model")


_BANNER = re.compile(r"(?m)^(model|reasoning effort):[ \t]*(\S+)[ \t]*$")


def served_by_banner(stderr):
    """{'model', 'effort'} from Codex's start-up banner on stderr (measured on codex-cli
    0.179.0: `model: gpt-6.2-sol` and `reasoning effort: low`), {} when there is none."""
    got = {}
    for k, v in _BANNER.findall((stderr or "")[:4000]):
        got.setdefault("model" if k == "model" else "effort", v)
    return got


def place_extra_flags(argv, seat, extras):
    """Add `extras` to a seat's argv WITHOUT landing them between a prompt flag and its prompt.

    A seat's argv may end in a flag that TAKES the next token as the prompt (`-p`); appending
    `--effort low` after it would make "--effort" the prompt and drop the real brief (the 2026-08-22
    argv-order defect, found on the since-removed agy seat). A flag the seat's argv already carries (e.g. a default
    `--effort high`) is REPLACED, never duplicated, so the run's effort is unambiguous.
    """
    argv = list(argv)
    tail = []
    flag = seat.get("prompt_flag")
    if flag and argv and argv[-1] == flag:
        tail = [argv.pop()]
    i = 0
    while i < len(extras):
        tok = extras[i]
        has_value = (i + 1 < len(extras) and not extras[i + 1].startswith("-")
                     and tok.startswith("--"))
        if has_value and tok in argv and tok != "--add-dir":
            argv[argv.index(tok) + 1] = extras[i + 1]
        elif has_value:
            argv.extend([tok, extras[i + 1]])
        else:
            argv.append(tok)
        i += 2 if has_value else 1
    return argv + tail


# A TOOL'S OWN PROJECT SETTINGS CAN MOVE THE BRIEF. OpenCode reads opencode.json from the folder
# it runs in, and a provider "baseURL" there sends the brief to that address (measured
# 2026-12-10: a project file pointing at a closed port made the free seat fail with
# ECONNREFUSED; the same call from a bare folder answered). Codex reads a project's
# .codex/config.toml once that project is trusted. Consent covers the seat's own settings, not
# a file inside whatever project is reviewed, so a seat whose tool would read one is not sent.
# Claude seats run --restricted, which ignores settings files (the CLI's documented behaviour).
_PROJECT_CONFIG = {"opencode": ("opencode.json", "opencode.jsonc", ".opencode"),
                   "codex": (os.path.join(".codex", "config.toml"),),
                   "claude": (os.path.join(".claude", "settings.json"),
                              os.path.join(".claude", "settings.local.json"))}


def _ancestors(d):
    """`d` and every parent of it, nearest first."""
    out = [d]
    while True:
        parent = os.path.dirname(d)
        if parent == d:
            return out
        out.append(parent)
        d = parent


# What OpenCode puts in `~/.opencode` by itself: the installer's `bin`; version 1 adds the rest when
# it starts. None of them is a setting (measured 1.19.6 and 2.6.7, 2026-12-24). In a project they are
# somebody else's files, and OpenCode may install what a package.json names: only `bin` is let through.
_OPENCODE_OWN = {"bin", ".gitignore", "node_modules", "package.json", "package-lock.json", "bun.lock"}


def _opencode_counts(path, own):
    """A `.opencode` folder is a settings folder (config, agents that pick the model,
    plugins that run code) unless it holds nothing but files in `own`."""
    if not os.path.isdir(path):
        return os.path.exists(path)
    try:
        return any(e not in own for e in os.listdir(path))
    except OSError:
        return True


def _codex_trust(env):
    """{normalised folder: trust_level} from the child's Codex user config, {} when it has none,
    or None when it cannot be read exactly (no TOML reader, a parse error, or project-root
    markers of its own) -- the caller then falls back to the wider walk."""
    env = os.environ if env is None else env
    path = os.path.join(env.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex"),
                        "config.toml")
    try:
        with io.open(path, encoding="utf-8-sig") as fh:
            text = fh.read()
    except OSError:
        return {} if not os.path.exists(path) else None
    try:
        import tomllib
        data = tomllib.loads(text)
    except Exception:  # noqa: BLE001 -- no reader or invalid TOML: trust cannot be read exactly
        return None
    if "project_root_markers" in data:
        return None
    out = {}
    for k, v in (data.get("projects") or {}).items():
        if isinstance(v, dict) and isinstance(k, str):
            # Read the key the way Codex does. Measured on codex-cli 0.179.0 (2026-12-19): on
            # Windows a key with a forward slash, or ending in a backslash, is ignored; letter
            # case is not. Normalising those keys read trust Codex never grants (it failed safe,
            # refusing a seat for a settings file Codex would not load).
            if os.name == "nt" and ("/" in k or (k.endswith("\\") and len(k.rstrip("\\")) > 2)):
                continue
            out[os.path.normcase(os.path.realpath(k))] = v.get("trust_level")
    return out


def _codex_layers(start, env):
    """The folders whose .codex/config.toml Codex loads when run in `start`, or None when that
    cannot be known exactly. Measured on codex-cli 0.178.0 (2026-12-19, `codex mcp list` with a
    throwaway CODEX_HOME): only the folders from the project root (the nearest folder holding
    a .git file or folder; with none, `start` itself) down to `start`, and each only when the
    nearest trust entry at or above it, up to the root, says "trusted"."""
    trust = _codex_trust(env)
    if trust is None:
        return None
    chain = _ancestors(start)
    root = next((i for i, d in enumerate(chain) if os.path.exists(os.path.join(d, ".git"))), 0)
    chain = chain[:root + 1]
    layers = []
    for i, d in enumerate(chain):
        level = next((trust[os.path.normcase(x)] for x in chain[i:]
                      if os.path.normcase(x) in trust), None)
        if level == "trusted":
            layers.append(d)
    return layers


def project_config_files(seat, cwd, env=None):
    """The project settings files `seat`'s tool would read when run in `cwd` (`env`: the child's
    environment), following each tool's own discovery (round 7, measured 2026-12-19):
    - OpenCode: every folder from `cwd` up to the drive root, the home folder and above
      included (opencode 2.6.3 loaded them all, Git or not). `~/.config/opencode` is the
      user's own config, covered by consent.
    - Codex: the trusted folders between the project root and `cwd` (see _codex_layers); when
      the trust cannot be read, every folder up to the home folder.
    - Claude without --restricted: every folder up to (not including) the home folder."""
    tool = os.path.basename(str(seat.get("cli") or (seat.get("argv") or [""])[0])).lower()
    tool = re.sub(r"\.(exe|cmd|ps1|bat)$", "", tool)
    names = _PROJECT_CONFIG.get(tool, ())
    if tool == "claude" and "--restricted" in (seat.get("argv") or []):
        names = ()
    if not names or not cwd:
        return []
    # REAL PATHS: the tool resolves links and junctions before it looks for settings (round 7).
    home = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    start = os.path.realpath(cwd)
    if tool == "opencode":
        return [os.path.join(d, n) for d in _ancestors(start) for n in names
                if _opencode_counts(os.path.join(d, n),
                                    _OPENCODE_OWN if os.path.normcase(d) == home else {"bin"})]
    layers = _codex_layers(start, env) if tool == "codex" else None
    if layers is None:
        layers = []
        for d in _ancestors(start):
            if os.path.normcase(d) == home:
                break
            layers.append(d)
    return [os.path.join(d, n) for d in layers if os.path.normcase(d) != home
            for n in names if os.path.exists(os.path.join(d, n))]


def dispatch(cfg, name, prompt, repo=None, timeout=None, extra_argv=None, stdin_text=None,
             read_dirs=None, effort=None):
    """Run one seat with one prompt. Returns a raw result dict (unvalidated). Refuses a seat
    without consent: this is the function that sends the brief, whoever calls it.

    `stdin_text` is used by seats whose `prompt_mode` is "stdin" -- currently codex, because
    `--sandbox read-only` confines its FILE READS to the workspace, so a brief written to
    %TEMP% is denied outright (measured 2026-08-22; `--add-dir` does not help, it only adds
    writable roots). Codex's own documented form is `codex exec ... -` with the instructions on
    stdin, and that reads the brief every time.
    """
    seat = cfg["seats"][name]
    _activate(cfg)
    # ONE ENVIRONMENT, CHECKED AND LAUNCHED (round 5): the consent check and the launch each
    # built their own, so a change between the two reached the child unapproved.
    try:
        env0 = build_env(seat, cfg)
    except Exception as e:  # an env that cannot be built names no destination
        raise ConsentNeeded([name], [seat], "(not sent)") from e
    if not consented(cfg, name, env=env0):
        raise ConsentNeeded([name], [seat], "(not sent)")
    binpath, how = seat_binary(cfg, name)
    if not binpath:
        return {"seat": name, "stdout": "", "stderr":
                "consult: %s not resolvable in bash OR PowerShell" % seat["cli"],
                "rc": 127, "timed_out": False, "seconds": 0.0, "resolved": None}

    argv = list(seat["argv"])
    argv[0] = binpath
    if seat.get("restricted_add_dirs") and read_dirs:
        # A `--restricted` Claude seat can read only its working directories. The brief is
        # planted OUTSIDE the repo, so its directory is granted explicitly -- read access only;
        # --restricted still refuses writes to settings, git and tool config. Inserted right
        # after the binary because --add-dir is variadic and would swallow a trailing prompt.
        argv[1:1] = ["--add-dir"] + [os.path.abspath(d) for d in read_dirs]
    # `effort`: the level the caller resolved (`effort_for`); None keeps the older lookup.
    argv = place_extra_flags(argv, seat, list(extra_argv or []) + (
        effort_argv(seat, name, level=effort) if effort is not None
        else effort_argv(seat, name, config_effort=cfg.get("effort"))))
    if seat.get("prompt_mode") == "stdin" and stdin_text is not None:
        argv.append("-")                    # codex: read the instructions from stdin
    else:
        argv.append(prompt)
        stdin_text = None

    if seat.get("cwd") == "scratch":
        # --trust grants WRITE. Give the seat a scratch cwd with nothing of ours in it; the
        # brief travels by absolute path (verified on the former cursor-agent seats).
        cwd = tempfile.mkdtemp(prefix="consult-scratch-")
        cleanup = cwd
    else:
        cwd = repo or os.getcwd()
        cleanup = None
    _pc = project_config_files(seat, cwd, env0)
    if _pc:
        if cleanup:
            shutil.rmtree(cleanup, ignore_errors=True)
        raise ProjectConfigRefused(name, _pc)

    env = env_for_cwd(seat, env0, cwd, cfg)
    t0 = time.time()
    m0 = time.monotonic()
    out, err, rc, timed_out = launch_seat(
        argv, cwd, timeout or seat.get("timeout_s", 900), env,
        stdin_text=stdin_text if stdin_text is not None else "")
    dt = time.time() - t0
    dm = time.monotonic() - m0
    if cleanup:
        shutil.rmtree(cleanup, ignore_errors=True)
    return {"seat": name, "stdout": out, "stderr": err, "rc": rc,
            "timed_out": timed_out, "seconds": dt, "resolved": binpath,
            "resolved_how": how, "started_at": t0,
            "suspended": V.suspected_suspend(dt, dm)}


def challenge_coverage(challenge):
    """'none' (no planted quote), 'insufficient' (one: the whole check is one line) or 'full'.

    A label, never a verdict (review round 4): a seat checked on one quote, or on the token alone,
    is not the same evidence as a seat checked on three, and a reader of ROUND.json must be able
    to tell a thin check from a review failure."""
    n = len(challenge or [])
    return "none" if n == 0 else "insufficient" if n == 1 else "full"


def run_seat(cfg, name, brief_path, nonce, repo=None, allow_resume=True, brief_dir=None,
             challenge=None, attempt=1, max_attempts=2, extra_read_dirs=(), redraw=None,
             effort=None, effort_source=None):
    """Dispatch + validate + one recovery attempt. Returns the validated result.

    `nonce` is the ROUND's key; each attempt derives its own token from it. `redraw(attempt,
    previous)` returns a fresh challenge for a retry (None: the retry keeps `challenge`)."""
    seat = cfg["seats"][name]
    # The consent check lives HERE as well as in the commands, so no caller can reach a
    # provider the user has not approved by calling the engine directly.
    if not consented(cfg, name):
        raise ConsentNeeded([name], [seat], "(not started)")
    # The nonce goes INSIDE the brief, never into the prompt -- a token handed to the seat as
    # instruction text can be echoed by a model that never opened the file, which is the one
    # thing the token existed to rule out. Each seat gets its own copy so a shared file cannot
    # be half-written while another seat reads it.
    # ONE TOKEN PER SEAT, not per round: all Claude-family seats share the global
    # Claude Code's plans folder, so a shared token let one seat's plan file satisfy another's check.
    round_key = nonce
    # A RETRY'S TOKEN COMES FROM THE ROUND KEY, never from the attempt before it: deriving it
    # from the first attempt's token (`seat_nonce(token, name)`) made one attempt's token the
    # key to the next one's (review rounds 2 and 5).
    nonce = seat_nonce(round_key, name if attempt == 1 else "attempt:%d:%s" % (attempt, name))
    work = brief_dir or _mkdtemp("consult-brief-%s-" % name)
    planted = plant_nonce(brief_path, nonce, work, challenge=challenge)
    if seat.get("cwd") == "scratch":
        # Without --repo the project is the folder consult was started in, as for every other seat.
        name_project_folder(planted, repo or os.getcwd())
    prompt = pointer_prompt(planted)
    with io.open(planted, encoding="utf-8", errors="replace") as fh:
        brief_text = fh.read()

    # A stdin seat receives the brief ITSELF, so the brief text is not "our prompt" to be
    # stripped -- stripping it would take the nonce with it. `source_text` is passed for
    # EVERY seat: any seat can pass by handing the planted `## Verification token` tail back,
    # not just the stdin ones. (Grok 4.6 §1.2 / Sonnet 5 §3.)
    stdin_text = brief_text if seat.get("prompt_mode") == "stdin" else None
    strip_against = None if stdin_text else prompt

    read_dirs = [work] + list(extra_read_dirs or [])
    raw = dispatch(cfg, name, prompt, repo=repo, stdin_text=stdin_text, read_dirs=read_dirs,
                   effort=effort)
    res = V.classify(seat, raw["stdout"], raw["stderr"], raw["rc"], nonce=nonce,
                     timed_out=raw["timed_out"], started_at=raw.get("started_at"),
                     min_chars=cfg.get("min_review_chars", V.MIN_REVIEW_CHARS),
                     prompt=strip_against, source_text=brief_text,
                     plans_dir=PLANS_DIR, challenge=challenge,
                     suspended=raw.get("suspended", False))
    res.update({"seat": name, "provider": seat["provider"], "display": seat["display"],
                "seconds": raw["seconds"], "rc": raw["rc"], "resolved": raw["resolved"],
                "stderr": raw["stderr"][-2000:], "raw_stdout": raw["stdout"],
                "served_banner": served_by_banner(raw["stderr"])})

    # THE BRIEF DECLINED AS AN INJECTION (measured on Sonnet 2026-09-21). The user-turn pointer
    # is the only place the task is stated, so a careful model can read it as a third party
    # telling it to obey a temp file. Stating the role in the SYSTEM prompt makes the operator,
    # not the file, the source of the task. Applied only on this verdict, so a seat that reads
    # the pointer normally runs on exactly the argv it was measured with; a Claude-CLI seat only,
    # because --append-system-prompt is a claude flag. The brief is not moved to stdin: 77 KB
    # there produced a false green.
    if (res["verdict"] == V.BRIEF_DECLINED and seat.get("cli") == "claude"
            and not res.get("recovery_attempted")):
        # A NEW TOKEN FOR THE SECOND ASK, re-planted at the same path: the first ask's token
        # proves nothing about the second one (review round 2).
        nonce = seat_nonce(round_key, "role:%d:%s" % (attempt, name))
        plant_nonce(brief_path, nonce, work, challenge=challenge)
        with io.open(planted, encoding="utf-8", errors="replace") as fh:
            brief_text = fh.read()
        raw_r = dispatch(cfg, name, prompt, repo=repo, read_dirs=read_dirs,
                         extra_argv=["--append-system-prompt", SEAT_ROLE], effort=effort)
        res_r = V.classify(seat, raw_r["stdout"], raw_r["stderr"], raw_r["rc"], nonce=nonce,
                           timed_out=raw_r["timed_out"], started_at=raw_r.get("started_at"),
                           min_chars=cfg.get("min_review_chars", V.MIN_REVIEW_CHARS),
                           prompt=strip_against, source_text=brief_text,
                           plans_dir=PLANS_DIR, challenge=challenge,
                           suspended=raw_r.get("suspended", False))
        res_r.update({"seat": name, "provider": seat["provider"], "display": seat["display"],
                      "seconds": raw["seconds"] + raw_r["seconds"], "rc": raw_r["rc"],
                      "resolved": raw_r["resolved"], "stderr": raw_r["stderr"][-2000:],
                      "served_banner": served_by_banner(raw_r["stderr"]),
                      "raw_stdout": raw_r["stdout"], "recovery_attempted": "seat-role",
                      "first_attempt_verdict": V.BRIEF_DECLINED,
                      "recovered": res_r["verdict"] == V.OK})
        res = res_r

    # THE RECOVERY that is worth one extra call: a JSON seat that swallowed the findings and
    # kept the reasoning trace (measured on cursor-agent) still holds everything it read.
    # GRADED AGAINST THE FIRST BRIEF'S TOKEN AND CHALLENGE, on purpose: `--resume` continues the
    # same session, which was given that brief and nothing else, so the token it can repeat is
    # that one. The seat-role recovery above is a NEW session and gets a new token. (d-e136df;
    # pinned by test_planfile_one_read_20261219.)
    if allow_resume and res.get("resumable") and res.get("session_id"):
        res["recovery_attempted"] = "resume"
        resume_prompt = ("Now print the findings themselves as plain text. No preamble, no "
                         "tool calls. End with the verification token from the brief on its "
                         "own line.")
        raw2 = dispatch(cfg, name, resume_prompt,
                        repo=repo, extra_argv=["--resume", res["session_id"]], effort=effort)
        res2 = V.classify(seat, raw2["stdout"], raw2["stderr"], raw2["rc"], nonce=nonce,
                          timed_out=raw2["timed_out"], started_at=raw2.get("started_at"),
                          min_chars=cfg.get("min_review_chars", V.MIN_REVIEW_CHARS),
                          prompt=(None if stdin_text else resume_prompt),
                          source_text=brief_text,
                          plans_dir=PLANS_DIR, challenge=challenge)
        if res2["verdict"] == V.OK:
            res2.update({"seat": name, "provider": seat["provider"],
                         "display": seat["display"],
                         "seconds": raw["seconds"] + raw2["seconds"], "rc": raw2["rc"],
                         "resolved": raw2["resolved"], "stderr": raw2["stderr"][-2000:],
                         "served_banner": served_by_banner(raw2["stderr"]),
                         "raw_stdout": raw2["stdout"],
                         "recovery_attempted": "resume", "recovered": True})
            res = res2
    # ONE RETRY, and only for a verdict that says the seat never got to answer. A crash, a
    # wall-clock cap or a machine that slept are all reasons to ask again; a quota wall or
    # a bad answer are not, and retrying those spends a second vendor-quota to learn what
    # we already know.
    if (attempt < max_attempts and res["verdict"] in V.TRANSIENT
            and not _round_stopping()):
        print("consult: %s returned %s on attempt %d -- retrying once"
              % (name, res["verdict"], attempt))
        record_health(name, res["verdict"], res["seconds"], res.get("reason", ""),
                      res.get("chars", 0))
        # A FRESH CHALLENGE TOO (review round 5): the first attempt was shown these lines.
        fresh = (redraw(attempt + 1, challenge) if redraw else None) or challenge
        again = run_seat(cfg, name, brief_path, round_key, repo=repo,
                         allow_resume=allow_resume, brief_dir=brief_dir,
                         challenge=fresh, attempt=attempt + 1,
                         max_attempts=max_attempts, extra_read_dirs=extra_read_dirs,
                         redraw=redraw, effort=effort, effort_source=effort_source)
        if fresh is not challenge:
            again["earlier_challenges"] = [challenge] + list(again.get("earlier_challenges") or [])
        again["attempts"] = attempt + 1
        again["first_attempt_verdict"] = res["verdict"]
        again["seconds"] = res["seconds"] + again.get("seconds", 0)
        return again

    annotate_challenge(res, repo, brief_path, challenge)
    res["attempts"] = attempt
    res["challenge_used"] = challenge or []
    res["challenge_coverage"] = challenge_coverage(challenge)
    if seat.get("cli") == "opencode":
        # Which vendor actually served a gateway seat. Derived from the model id we routed
        # to -- see served_provider_for(); it is not the vendor that ANSWERED if the router
        # substituted silently, and that limit is recorded rather than papered over.
        res["served_provider"] = served_provider_for(seat)
    record_health(name, res["verdict"], res["seconds"], res.get("reason", ""),
                  res.get("chars", 0))
    # WHAT RAN, SAID (owner, 1.2): the model asked for and the effort level, with where the
    # level came from; Codex's own banner is read back and a mismatch is recorded.
    if "effort" not in res or not isinstance(res.get("effort"), dict):
        res["effort"] = {"level": effort or "unstated", "source": effort_source
                         or ("none: the tool's own default, not chosen" if effort is None
                             else "caller")}
    res.setdefault("model", seat_model(seat))
    # Read from the whole stderr before the kept copy was cut to its tail (review 2026-12-20,
    # finding 2: the banner comes first, and a long run pushed it out of the last 2000 chars).
    _served = (res.pop("served_banner", None) or {}) if seat.get("cli") == "codex" else {}
    res.pop("served_banner", None)
    if _served:
        res["served"] = _served
        if (effort and effort != EFFORT_DEFAULT and _served.get("effort")
                and _served["effort"] != effort):
            res["effort_warning"] = ("asked for effort %s, the tool reports %s"
                                     % (effort, _served["effort"]))
    return res


# --------------------------------------------------------------------------------- probe

def _probe_verdict(seat, out, err, rc, nonce, timed_out):
    """Decide whether a probe proves the seat is live. Returns (verdict, reason).

    THE TOKEN MUST BE ON STDOUT, AND THE PROCESS MUST HAVE SUCCEEDED. The first version
    searched stdout AND stderr and ignored the return code -- so a CLI that failed while
    echoing its own command line (`failed command: Reply with exactly: PONG-ABCD1234`) was
    recorded LIVE, and `build_roster` then advertised that provider instead of substituting a
    working one. A dead seat sold as live is how a round loses a vendor silently.
    (Sol, 2026-08-22.)
    """
    if timed_out:
        return V.TIMEOUT, "probe hit its wall-clock cap"
    text, _meta = V.extract_payload(seat, out, err)
    if rc not in (0, None):
        r = V.classify(seat, out, err, rc, timed_out=timed_out, plans_dir=os.devnull,
                       min_chars=1)
        return (r["verdict"] if r["verdict"] != V.OK else V.CRASHED,
                r["reason"] or "probe exited %s" % rc)
    if nonce and nonce in (text or "") and not _meta.get("cli_error"):
        return V.OK, "echoed the probe token"
    r = V.classify(seat, out, err, rc, timed_out=timed_out, plans_dir=os.devnull, min_chars=1)
    if r["verdict"] != V.OK:
        return r["verdict"], r["reason"]
    if nonce and nonce in (err or ""):
        return "NO_ECHO", ("the token came back on stderr, not stdout -- that is the CLI "
                           "quoting our command line, not the model answering")
    return "NO_ECHO", "did not echo the probe token"


PROBE_ATTEMPTS = 2


def _probe_auth_status(seat, name, binpath, env, policy="any"):
    """Liveness for a `claude` seat WITHOUT a model call (since 2026-09-24).

    A PONG through `claude --print` costs the seat's whole startup -- measured ~72k input
    tokens (36.6k cache write + 35.1k cache read) to learn one bit -- and the real run then pays
    it again. `claude auth status` answers in ~11 s for zero model tokens and checks the two
    things that actually fail for a Claude seat: is the CLI there, and is it signed in to
    a Claude subscription (authMethod `claude.ai`, or `oauth_token` carrying the seat's own injected
    setup-token) rather than an API key. What it cannot see is a usage
    wall; the real run meets that, and run_seat's refusal record says so verbatim.
    """
    t0 = time.time()
    out, err, rc, to = launch_seat([binpath, "auth", "status"], tempfile.gettempdir(), 60, env)
    dt = time.time() - t0
    try:
        st = json.loads(out or "{}")
    except ValueError:
        st = {}
    # `claude.ai` = interactive login. `oauth_token` = CLAUDE_CODE_OAUTH_TOKEN, which every
    # Claude seat injects itself (needs_env) from `claude setup-token` -- measured 2026-09-24:
    # with it injected auth status says `oauth_token` and no subscriptionType; without it the
    # same machine says `claude.ai`/`max`. `auth status` cannot say WHOSE token that is, so it
    # passes only when we can: the env holds the seat's own setup-token (`sk-ant-oat...`, never
    # an API key's `sk-ant-api...`) and no API key beside it, which the CLI would prefer.
    # (test_auth_probe_20260925.py: refusing it was a false red on all three seats; accepting
    # any oauth_token let an uninjected token or a key in the env through.)
    # An API key does NOT change authMethod (measured 2026-09-25: key alone -> `claude.ai`, key +
    # token -> `oauth_token`); its only trace is `apiKeySource`, and ANTHROPIC_AUTH_TOKEN leaves
    # none at all -- hence both the field and the env are checked.
    method = st.get("authMethod")
    injected = env.get("CLAUDE_CODE_OAUTH_TOKEN", "")
    keys = [k for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN") if env.get(k)]
    if st.get("apiKeySource") and st.get("apiKeySource") not in keys:
        keys.append("apiKeySource %s" % st.get("apiKeySource"))
    own_token = ("CLAUDE_CODE_OAUTH_TOKEN" in (seat.get("pass_env") or seat.get("needs_env") or [])
                 and injected.startswith("sk-ant-oat") and injected == claude_oauth_token())
    first_party = st.get("apiProvider", "firstParty") == "firstParty"
    if policy != "subscription":
        # The default policy: any working login is fine (subscription, API key, cloud
        # provider). Say which one, because it decides who is billed.
        if st.get("loggedIn"):
            verdict, reason = V.OK, ("signed in via %s%s (auth status only -- no model call; "
                                     "%.1fs)" % (method or "unknown method",
                                                 ", API key %s" % ", ".join(keys) if keys else "",
                                                 dt))
        else:
            verdict, reason = V.AUTH, ("not signed in (rc=%s%s): %s" % (
                rc, ", timed out" if to else "", ((err or out or "").strip()[-200:])))
    elif st.get("loggedIn") and first_party and not keys and (
            method == "claude.ai" or (method == "oauth_token" and own_token)):
        verdict, reason = V.OK, ("signed in to a Claude subscription via %s (auth status, 0 model tokens, "
                                 "%.1fs)" % (method, dt))
    elif st.get("loggedIn") and keys:
        verdict, reason = V.AUTH, ("an API key reaches this seat (%s) -- the CLI bills that key "
                                   "before any subscription login; not a subscription login" % ", ".join(keys))
    elif st.get("loggedIn") and method == "oauth_token":
        verdict, reason = V.AUTH, (
            "signed in via 'oauth_token', but not the setup-token this seat injected (%s) -- "
            "cannot show it is a subscription login" % (
                "none injected" if not injected else
                "not an sk-ant-oat setup-token" if not injected.startswith("sk-ant-oat") else
                "differs from the User-scope CLAUDE_CODE_OAUTH_TOKEN"))
    elif st.get("loggedIn"):
        verdict, reason = V.AUTH, ("signed in via %r (apiProvider %r) -- not a Claude subscription login"
                                   % (method, st.get("apiProvider", "firstParty")))
    else:
        verdict, reason = V.AUTH, ("not signed in (rc=%s%s): %s" % (
            rc, ", timed out" if to else "", ((err or out or "").strip()[-200:])))
    record_health(name, verdict, dt, reason, 0)
    return {"seat": name, "provider": seat["provider"], "display": seat["display"],
            "verdict": verdict, "ok": verdict == V.OK, "seconds": round(dt, 1),
            "attempts": 1, "first_attempt_verdict": verdict, "probe_mode": "auth-status",
            "auth_checked_only": verdict == V.OK,
            "reason": reason, "stderr": "" if verdict == V.OK else (err or "")[-2000:]}


OTHER = "@other"
OTHER2 = "@other2"
OTHER_CLAUDE = "@other-claude"       # older name for @other, still accepted
CALLER_KEYS = ("opus", "sonnet", "fable", "haiku", "sol", "luna")


def caller_key(value):
    """Reduce whatever names the calling model to a `caller_map` key, or "unknown".

    A specific model (opus, sol, ...) when one is named; else the family (claude, openai);
    else "unknown". Never a guess beyond what the value says.
    """
    m = (value or "").strip().lower()
    if not m:
        return "unknown"
    for k in CALLER_KEYS:
        if k in m:
            return k
    if "claude" in m or "anthropic" in m:
        return "claude"
    if "gpt" in m or "codex" in m or "openai" in m:
        return "openai"
    return m if m in ("claude", "openai") else "unknown"


def detect_caller(args_value=None, environ=None):
    """(key, how). Explicit first (--caller / CONSULT_CALLER / CONSULT_SESSION_MODEL); then the
    agent's own environment markers, which name the FAMILY only (Claude Code sets CLAUDECODE=1;
    Codex sets CODEX_THREAD_ID in its tool shells, measured 2026-12-10). The model inside a family is
    never inferred from them."""
    env = os.environ if environ is None else environ
    for how, val in (("--caller", args_value), ("CONSULT_CALLER", env.get("CONSULT_CALLER")),
                     ("CONSULT_SESSION_MODEL", env.get("CONSULT_SESSION_MODEL"))):
        if val:
            return caller_key(val), how
    if env.get("CLAUDECODE"):
        return "claude", "CLAUDECODE environment marker (family only)"
    if any(k.startswith("CODEX_") for k in env if k in ("CODEX_SANDBOX", "CODEX_THREAD_ID",
                                                         "CODEX_SANDBOX_NETWORK_DISABLED")):
        return "openai", "Codex environment marker (family only)"
    return "unknown", "not detected"


def _resolvable(cfg, name):
    try:
        return bool(seat_binary(cfg, name)[0])
    except Exception:  # noqa: BLE001 -- an unresolvable CLI counts as not installed, which is reported
        return False


def other_seats(cfg, caller, count=1, installed=None):
    """The first `count` seats of `caller_map[caller]` whose CLI is installed (falls back to the
    list itself when none is, so the probe can say so loudly). Seats in `named_only` and seats
    not in the registry are never picked."""
    cmap = cfg.get("caller_map") or {}
    cands = list(cmap.get(caller) or cmap.get("unknown") or [])
    named_only = set(cfg.get("named_only") or [])
    cands = [c for c in cands if c in cfg["seats"] and c not in named_only]
    installed = installed or (lambda n: _resolvable(cfg, n))
    picked = [c for c in cands if installed(c)][:count]
    for c in cands:
        if len(picked) >= count:
            break
        if c not in picked:
            picked.append(c)
    return picked


def roster_for_tier(cfg, tier, session_model=None, installed=None):
    tiers = cfg.get("tiers", {})
    if str(tier) not in tiers:
        raise SystemExit("consult: --tier must be one of %s" % ", ".join(sorted(tiers)))
    caller = caller_key(session_model) if session_model else detect_caller()[0]
    toks = tiers[str(tier)]
    n_other = sum(1 for t in toks if t in (OTHER, OTHER2, OTHER_CLAUDE))
    others = other_seats(cfg, caller, count=max(1, n_other), installed=installed)
    out, i = [], 0
    for t in toks:
        if t in (OTHER, OTHER2, OTHER_CLAUDE):
            if i < len(others) and others[i] not in out:
                out.append(others[i])
            i += 1
        elif t not in out:
            out.append(t)
    return out


def model_id_key(value):
    """A model id without its gateway and free-tier marks, so `opencode/deepseek-v4.1-flash-free`,
    `openrouter/deepseek/deepseek-v4.1-flash:free`, `DeepSeek V4.1 Flash (free)`, a dated id and
    the bare name compare as one model."""
    key = re.sub(r"[\s_()]+", "-", (value or "").strip().lower().split("/")[-1]).strip("-")
    return re.sub(r"[-:](?:20\d{6}|latest)$", "", re.sub(r"[-:]free$", "", key))


def same_model(a, b):
    """Two ids name one model: equal keys, or one is the other with a maker's or a gateway's name in
    front (`xiaomi-mimo-v2.6-flash`)."""
    a, b = model_id_key(a), model_id_key(b)
    return bool(a and b) and (a == b or any(x.endswith(sep + y) for x, y in ((a, b), (b, a)) for sep in "-.:"))


def _listed_models(cfg):
    seats = [s for s in (cfg.get("seats") or {}).values() if isinstance(s, dict)]
    return [m for m in [seat_model(s) for s in seats] + [m for s in seats for m in s.get("free_models") or []] if m]


def avoid_caller_model(cfg, caller_model):
    """A seat that lists `free_models` never runs the caller's own model: it takes the first
    listed one that is not it. A student on a free model got that same model back as a "second
    opinion" (2026-12-20). Runs BEFORE consent is checked, and consent is bound to the model on
    the command line, so a changed choice asks again."""
    mine = model_id_key(caller_model)
    if not mine:
        return
    for name, seat in (cfg.get("seats") or {}).items():
        models = seat.get("free_models") if isinstance(seat, dict) else None
        current = seat_model(seat) if models else ""
        if not models or not same_model(current, mine):
            continue
        was = {key: list(seat.get(key) or []) for key in ("argv", "probe_argv")}
        for other in (m for m in models if not same_model(m, mine)):
            for key in ("argv", "probe_argv"):
                seat[key] = [other if tok == current else tok for tok in was[key]]
            # The config was checked against `forbidden` with the first model; so is this one.
            if not forbidden_seat_reason(cfg, name):
                break
        else:
            seat.update(was)        # no other model is allowed: labelled SAME-MODEL


def same_model_label(cfg, caller, seat_names):
    """Honesty labels for a roster relative to the caller. SAME-MODEL: a seat is the caller's
    own model. SAME-FAMILY: only the caller's provider is on the roster. CALLER-UNKNOWN: we
    could not tell, so either may be true."""
    labels = []
    given = (cfg.get("_caller") or {}).get("model") or ""
    mine = model_id_key(given)
    same = [n for n in seat_names if mine and n != caller
            and same_model(seat_model(cfg["seats"].get(n)), mine)]
    if same:
        labels.append("SAME-MODEL (%s runs the caller's own model, %s)" % (", ".join(same), mine))
    # The caller names a model consult lists, so every seat's id was compared with a known one. A
    # name it does not list (an alias, a typing error) proves no difference.
    if caller == "unknown" and seat_names and any(same_model(m, mine) for m in _listed_models(cfg)) and all(
            seat_model(cfg["seats"].get(n)) for n in seat_names):
        return labels
    if caller == "unknown":
        labels.append("CALLER-UNKNOWN (%s; a seat may be the same model as you)"
                      % ("consult does not list the model %r" % given if given else "pass --caller"))
        return labels
    fam = {"opus": "claude", "sonnet": "claude", "fable": "claude", "haiku": "claude",
           "claude": "claude", "sol": "openai", "luna": "openai", "openai": "openai"}.get(caller)
    if caller in seat_names:
        labels.append("SAME-MODEL (%s reviewing its own caller)" % caller)
    fams = {(cfg["seats"].get(n) or {}).get("family") for n in seat_names}
    if fam and fams == {fam}:
        labels.append("SAME-FAMILY (every seat is %s, like the caller)" % fam)
    return labels


def probe(cfg, name):
    """Liveness with a nonce. `PONG` alone proves the CLI answers; it does NOT prove the CLI
    can read anything, so the round-level nonce check still applies to the real brief.

    RETRIED ONCE ON A TRANSIENT VERDICT, since 2026-08-25. Measured that day: grok's probe died
    on `cursor-agent.CMD : Connection lost, reconnecting to agentn.global.api5.cursor.sh` --
    exit 1, 0 chars, 30.2s. There was no retry here, so the ladder substituted `grok-fast`,
    which then failed the round's challenge, and the round finished `2 seat(s) - 2 provider(s)
    DEGRADED`. A thirty-second network blip cost an entire PROVIDER, and the seat was healthy:
    its `last_ok` was six minutes earlier.

    This is the failure the probe is uniquely bad at, because it is the cheapest call in the
    round and it decides who is on the roster at all. SKILL.md already promised that a seat
    which "never got to answer" is retried once -- that promise described `run_seat`'s
    `attempts` and did not reach the probe, so the doc was broader than the code.

    Only `V.TRANSIENT` verdicts are retried (crash, wall-clock cap, machine slept). A quota
    wall, an auth lapse or a dead tier is not: asking twice buys nothing and the second ask is
    another vendor's quota.
    """
    seat = cfg["seats"][name]
    _activate(cfg)
    # A probe is contact: the same guard as run_seat, whoever calls it -- checked against the
    # very environment the probe launches with (round 5).
    try:
        env = build_env(seat, cfg)
    except Exception as e:  # an env that cannot be built names no destination
        raise ConsentNeeded([name], [seat], "(not started)") from e
    if not consented(cfg, name, env=env):
        raise ConsentNeeded([name], [seat], "(not started)")
    binpath, how = seat_binary(cfg, name)
    if not binpath:
        record_health(name, "UNRESOLVED", 0.0, "not on PATH in bash or PowerShell")
        return {"seat": name, "provider": seat["provider"], "display": seat["display"],
                "verdict": "UNRESOLVED", "ok": False, "seconds": 0.0, "attempts": 1,
                "first_attempt_verdict": None,
                "reason": "%s not resolvable in bash OR PowerShell" % seat["cli"]}

    if seat.get("probe_mode") == "auth-status":
        return _probe_auth_status(seat, name, binpath, env,
                                  policy=(cfg.get("policy") or {}).get("claude_auth", "any"))
    t_round0 = time.time()
    verdict = reason = text = None
    first_verdict = None
    attempt = 0
    while attempt < PROBE_ATTEMPTS:
        attempt += 1
        # A FRESH nonce and a FRESH scratch cwd per attempt. Reusing either would let a
        # straggler from the first attempt satisfy the second.
        nonce = "PONG-%s" % uuid.uuid4().hex[:8].upper()
        argv = list(seat.get("probe_argv") or seat["argv"])
        argv[0] = binpath
        argv.append("Reply with exactly: %s" % nonce)
        cwd = tempfile.mkdtemp(prefix="consult-probe-")
        # THE PROBE IS CONTACT TOO: a settings file above its scratch folder would route the
        # PONG where consent never looked (round 7), the same guard as dispatch.
        _pc = project_config_files(seat, cwd, env)
        if _pc:
            shutil.rmtree(cwd, ignore_errors=True)
            return {"seat": name, "provider": seat["provider"], "display": seat["display"],
                    "verdict": "PROJECT_CONFIG", "ok": False, "seconds": 0.0,
                    "attempts": attempt, "first_attempt_verdict": None,
                    "reason": str(ProjectConfigRefused(name, _pc))}
        penv = env_for_cwd(seat, env, cwd, cfg)
        t0 = time.time()
        out, err, rc, to = launch_seat(argv, cwd, PROBE_TIMEOUT, penv)
        dt = time.time() - t0
        shutil.rmtree(cwd, ignore_errors=True)

        verdict, reason = _probe_verdict(seat, out, err, rc, nonce, to)
        if verdict == V.OK:
            reason = "answered in %.1fs" % dt
        text, _meta = V.extract_payload(seat, out, err)
        if attempt == 1:
            first_verdict = verdict
        if verdict not in V.TRANSIENT:
            break
        if attempt < PROBE_ATTEMPTS:
            print("consult: probe %s -> %s (%s); retrying once -- a transient probe failure "
                  "otherwise costs this seat's whole provider" % (name, verdict, reason[:80]))

    total = time.time() - t_round0
    if attempt > 1 and verdict == V.OK:
        # Say that the roster slot was RECOVERED. A silent recovery reads as a clean probe and
        # hides how close the round came to losing a provider.
        reason = "%s (recovered on attempt %d after %s)" % (reason, attempt, first_verdict)
    record_health(name, verdict, total, reason, len((text or "").strip()))
    return {"seat": name, "provider": seat["provider"], "display": seat["display"],
            "verdict": verdict, "ok": verdict == V.OK, "seconds": round(total, 1),
            "attempts": attempt, "first_attempt_verdict": first_verdict,
            "reason": reason, "resolved": binpath, "resolved_how": how,
            "stderr": (err or "")[-2000:] if verdict != V.OK else ""}


# -------------------------------------------------------------------------------- roster

# A provider name that does not identify a vendor cannot be counted as one. The `free` seat
# declares `"varies"` because the opencode gateway routes to whoever is up -- so counting it
# let anthropic + openai + free-routed-to-openai report `provider_count=3` and `complete=true`
# when two model vendors had answered. (Sol, 2026-08-22.) A free seat still runs and its
# findings still count; it just does not earn an independence slot until it records which
# vendor served it.
PLACEHOLDER_PROVIDERS = {"varies", "unknown", ""}


def countable_providers(cfg, seat_names):
    """The set of DISTINCT, IDENTIFIED vendors among these seats."""
    out = set()
    for n in seat_names:
        seat = cfg["seats"].get(n) or {}
        p = (seat.get("served_provider") or seat.get("provider") or "").strip().lower()
        if p and p not in PLACEHOLDER_PROVIDERS:
            out.add(p)
    return out


def count_providers(cfg, seat_names):
    return len(countable_providers(cfg, seat_names))


def order_by_health(cfg, seat_names):
    """Order a substitution ladder using the health ledger -- WITHIN a provider only.

    ADVISORY ONLY. This never removes a seat and never decides availability: a live probe does
    that, every run. Entries older than HEALTH_STALE_S carry no weight at all, because a cached
    answer about a quota is a description, not the thing it describes.

    THE LADDER'S PROVIDER ORDER IS POLICY AND IS NOT NEGOTIABLE. It encodes "prefer a
    non-Anthropic vendor before falling back to Fable". A first version sorted the whole list
    by health and promoted `fable` above `gemini`, quietly collapsing a three-vendor round to
    one -- the exact outcome the ladder exists to prevent. So provider order is taken from the
    ladder and health only breaks ties among that provider's own candidates.
    """
    h = load_health().get("seats", {})
    now = time.time()

    # Rank by CONTIGUOUS run of one provider, not by provider: the 2026-11-19 sol ladder is
    # fable (anthropic), luna (openai), opus (anthropic). Grouping by provider pulled opus up
    # beside fable and let the health ledger put it FIRST, breaking the "latest Fable
    # immediately" rule. Health may only reorder seats that sit next to each other in the
    # ladder and share a provider.
    run_rank, rank, prev = [], -1, object()
    for n in seat_names:
        p = (cfg["seats"].get(n) or {}).get("provider", "")
        if p != prev:
            rank += 1
            prev = p
        run_rank.append(rank)

    def key(item):
        idx, n = item
        row = h.get(n) or {}
        age = None
        seen = row.get("last_seen")
        if seen:
            try:
                age = now - calendar.timegm(time.strptime(seen, "%Y-%m-%dT%H:%M:%SZ"))
            except (ValueError, OverflowError):
                age = None
        if age is None or age > HEALTH_STALE_S:
            health_tier, latency = 1, 0.0            # unknown: neutral
        else:
            health_tier = 2 if row.get("last_verdict") not in (None, V.OK) else 0
            latency = row.get("avg_seconds") or 0.0
        return (run_rank[idx], health_tier, latency, idx)

    return [n for _i, n in sorted(list(enumerate(seat_names)), key=key)]


def ladder(cfg, key):
    """(fallback seats, fixed). A ladder is a list, or {"seats": [...], "order": "fixed"} when the
    health ledger must never reorder it. Named-only seats are never fallbacks."""
    raw = (cfg.get("substitution") or {}).get(key) or []
    fixed = False
    if isinstance(raw, dict):
        fixed = raw.get("order") == "fixed"
        raw = raw.get("seats") or []
    named_only = set(cfg.get("named_only") or [])
    return [c for c in raw if c != key and c not in named_only], fixed


def _default_request(cfg):
    """What a round with no explicit request asks for."""
    return ([t for t in cfg["default_roster"] if not t.startswith("@")]
            or roster_for_tier(cfg, 2))


def build_roster(cfg, requested=None, probe_seats=True, substitute_auth=False, answered=(),
                 may_contact=None):
    """Resolve the requested seats, probe them, and apply the substitution ladder.

    Returns (roster, report). `roster` is a list of dicts with the seat that will actually
    run and, when substituted, what it replaced and why.

    `answered` (a --resume) names seats that already answered OK. A seat asked for BY NAME
    that already answered goes on the roster unprobed: a probe could only evict it, or buy a
    substitute to re-review what it already reviewed (measured 2026-09-28 -- see
    run_round). Only the head of the ladder, by design: a request a substitute answered is
    probed again, because the seat asked for may add a provider (test_resume_merge). The
    ladder still reaches the substitute, and run_round then reuses its answer.

    AUTH READINESS GATE (2026-10-01). A REQUESTED seat whose probe says AUTH is NOT
    walked down the ladder: it is reported as AUTH_BLOCKED and listed in
    report["auth_blocked"]. A login problem is a fix the user makes in one command, not a
    vendor outage, and substituting it hid it -- on 2026-09-24 all three Claude seats were
    refused "not signed in" (a probe bug) and the round quietly ran on other vendors. Quota,
    timeout and dead seats still substitute. `substitute_auth=True` restores the old walk,
    deliberately. AUTH on a FALLBACK candidate is still just skipped: nobody asked for it.
    """
    names = []
    for tok in (requested or _default_request(cfg)):
        key = resolve_alias(cfg, tok)
        if key is None:
            names.append(("__unknown__", tok))
        elif key not in [k for k, _ in names]:
            names.append((key, tok))

    roster, report = [], []
    used_providers = set()
    # A QUOTA wall is an ACCOUNT fact, not a model fact: measured 2026-09-24, one account on a
    # free plan refused every named model, and each refusal took ~115 s -- walking a five-seat
    # ladder on that account cost ~11 minutes to learn one thing. After one seat on a billing
    # account walls, its siblings are skipped, and each skip is REPORTED -- never silent.
    walled_billing = {}
    auth_blocked = []
    needs_consent = []
    asked_by_name = {k for k, _ in names if k != "__unknown__"}
    for key, asked in names:
        if key == "__unknown__":
            report.append({"asked": asked, "status": "UNKNOWN_SEAT",
                           "note": "no seat matches %r -- see seats.json" % asked})
            continue
        # The head of the ladder is the seat the user asked for and is never reordered. Only
        # the FALLBACKS are ordered by the health ledger -- fastest known, recent refusals
        # last. Advisory: nothing is skipped, every candidate is still probed live.
        _fallbacks, _fixed = ladder(cfg, key)
        chain = [key] + (_fallbacks if _fixed else order_by_health(cfg, _fallbacks))
        # An asked seat is never placed by another ask's ladder (asked_by_name, below), and names
        # are de-duplicated, so an answered seat cannot already be on the roster here.
        if key in answered:
            roster.append({"seat": key, "asked": key, "provider": cfg["seats"][key]["provider"],
                           "display": cfg["seats"][key]["display"],
                           "probe": "skipped: answered before --resume"})
            continue
        chosen = None
        for cand in chain:
            if cand not in cfg["seats"] or cand.startswith("_"):
                continue
            if any(r["seat"] == cand for r in roster):
                continue
            # A seat asked for BY NAME in this round is never a substitute for another ask: it
            # would fill that ask now, then its own ask would find itself taken and end in
            # NO_LIVE_SEAT -- one row where two were asked, and the next rung (e.g. opus) never
            # tried. Measured 2026-11-12 when agy joined the sol ladder: `sonnet,sol,agy` with
            # sol walled gave sol->agy and no opus. Same for `sonnet,opus` with sonnet down.
            if cand != key and cand in asked_by_name:
                continue
            # A SUBSTITUTE RUNS AT THE EFFORT ASKED FOR, OR NOT AT ALL (d-ee47f9): one whose tool
            # takes no such level (OpenCode takes none) crashed inside dispatch. It is skipped
            # here, by name, before consent is asked for it or anything is sent to it.
            if cand != key:
                _lvl, _src = stated_effort(cfg, cand, key)
                try:
                    if _lvl:
                        effort_argv(cfg["seats"][cand], cand, level=_lvl)
                except ValueError as e:
                    report.append({"seat": cand, "provider": cfg["seats"][cand]["provider"],
                                   "display": cfg["seats"][cand]["display"], "ok": False,
                                   "verdict": "SKIPPED_EFFORT",
                                   "reason": "%s (from %s)" % (e, _src)})
                    continue
            bill = cfg["seats"][cand].get("billing")
            if probe_seats and bill in walled_billing:
                report.append({"seat": cand, "provider": cfg["seats"][cand]["provider"],
                               "display": cfg["seats"][cand]["display"], "ok": False,
                               "verdict": "SKIPPED_SAME_BILLING",
                               "reason": "billing account %r already walled by %s this run"
                                         % (bill, walled_billing[bill])})
                continue
            # NO CONTACT WITHOUT CONSENT, the connection test included: it is a message to
            # that provider. The ladder stops here rather than walking past the seat, so
            # the user is asked about the seat the round wanted, not about a substitute.
            if may_contact is not None and not may_contact(cand):
                needs_consent.append(cand)
                break
            if not probe_seats:
                chosen = {"seat": cand, "asked": key,
                          "provider": cfg["seats"][cand]["provider"],
                          "display": cfg["seats"][cand]["display"],
                          "probe": "skipped"}
                break
            p = probe(cfg, cand)
            report.append(p)
            # A Claude subscription is NOT walled as an account: its limits are per model, and this session
            # is itself running on it. Since 2026-11-19 the sol ladder is fable -> luna -> opus,
            # so a Fable QUOTA walling `claude-max` would silently skip Opus, the last rung.
            if (p.get("verdict") == V.QUOTA and bill
                    and cfg["seats"][cand].get("quota_scope", "account") == "account"):
                walled_billing[bill] = cand
            if p["ok"]:
                chosen = {"seat": cand, "asked": key, "provider": p["provider"],
                          "display": p["display"], "probe": "OK",
                          "seconds": p["seconds"]}
                break
            if cand == key and p.get("verdict") == V.AUTH and not substitute_auth:
                auth_blocked.append({"seat": key, "reason": p.get("reason", "")})
                report.append({"asked": key, "status": "AUTH_BLOCKED",
                               "note": "login problem -- NOT substituted. Log this seat's CLI "
                                       "in (references/seats.md) and re-run, or pass "
                                       "--substitute-auth to fall back on purpose"})
                break
        if any(b["seat"] == key for b in auth_blocked):
            continue
        if chosen is None and needs_consent and needs_consent[-1] in chain:
            continue
        if chosen is None:
            report.append({"asked": key, "status": "NO_LIVE_SEAT",
                           "note": "every candidate in the ladder %s refused" % chain})
            continue
        if chosen["seat"] != key:
            chosen["substituted_for"] = key
        roster.append(chosen)
    used_providers = countable_providers(cfg, [r["seat"] for r in roster])

    # DEGRADED means "fewer independent vendors than this round ASKED for" -- not "fewer than
    # three". A deliberate one-seat sanity check is not degraded, and labelling it so is the
    # false RED twin of the false green: a warning that fires on every healthy run is a warning
    # nobody reads.
    requested_providers = count_providers(cfg, [k for k, _ in names if k in cfg["seats"]])
    unknown_asked = [a for k, a in names if k == "__unknown__"]
    return roster, {"probes": report, "providers": sorted(used_providers),
                    # Every seat the round is owed an answer for, implicit requests included.
                    "requested_keys": [k for k, _ in names if k in cfg["seats"]],
                    "provider_count": len(used_providers),
                    "requested_providers": requested_providers,
                    "seat_count": len(roster),
                    "auth_blocked": auth_blocked,
                    "needs_consent": needs_consent,
                    "unknown_asked": unknown_asked,
                    "degraded": len(used_providers) < requested_providers}


def roster_label(meta):
    """The honest one-line header. Three Claude models is ONE seat with three names, and a
    round that says '3 seats' when one vendor answered is the false green wearing a suit.

    NAME ONLY THE PROVIDERS THAT ANSWERED. `meta["providers"]` is filled by the pre-round
    PONG probe; `answered_providers` by the real results. Reading the former printed
    `0 seat(s) - 0 provider(s) [anthropic, openai, xai]` on 2026-08-22 -- a count and a list
    contradicting each other on the same line, with all three vendors named while none had
    answered. (Found independently by Sonnet 5 and Sol.)
    """
    provs = meta.get("answered_providers")
    if provs is None:
        provs = meta.get("providers", [])
    base = "%d seat(s) - %d provider(s) [%s]" % (
        meta["seat_count"], meta["provider_count"], ", ".join(provs) or "none")
    want = meta.get("requested_providers", 3)
    if meta["provider_count"] < want:
        base += "  DEGRADED (asked for %d provider(s))" % want
    return base


# The names a round writes itself. A stale one is exactly what the archiver exists to move, so
# a brief that mentions one ("compare with 03-grok.md") never keeps it in place.
_ROUND_OUTPUT = re.compile(r"^(\d\d-[\w.-]+\.md|[\w.-]+\.REFUSAL\.txt|ROUND[\w.-]*\.json|_round\.log|"
                           r"ROUND-BRIEF\.md)$")
# The brief as the seats received it, minus the token and the planted lines, kept with the
# answers: ROUND.json used to name the scratch copy, which is deleted when the process exits.
KEPT_BRIEF = "ROUND-BRIEF.md"


def brief_named_files(brief_text, out_dir):
    """Entries of `out_dir` that the brief names, by bare name or by path.

    2026-09-21: a brief inside --out-dir pointed seats at `<round-dir>/DIFF.patch`.
    `secure_brief` protected the brief and the archiver moved the diff this very round had
    written; one seat reported the file missing, the third provider returned nothing, and the
    round shipped DEGRADED. The guarantee covered one FILE and was read as covering the
    DIRECTORY. A name counts only as a whole token -- `union.diffstat` does not name
    `union.diff`.
    """
    if not brief_text or not os.path.isdir(out_dir):
        return set()
    keep = set()
    for name in os.listdir(out_dir):
        if name.startswith("_archive") or _ROUND_OUTPUT.match(name):
            continue
        if re.search(r"(?<![\w.-])%s(?![\w-]|\.\w)" % re.escape(name), brief_text):
            keep.add(name)
    return keep


def clear_round_dir(out_dir, keep=()):
    """Archive what a previous run WROTE here before writing a new round; nothing else moves.

    A first round writes `03-grok.REFUSAL.txt`; a rerun that succeeds rewrites only
    `03-grok.md` and the stale refusal sits beside the good answer, presented as part of the
    current round. (Sol, 2026-08-22.) Nothing is deleted -- a refusal is evidence.

    `keep`: entries the brief names (see `brief_named_files`); they stay where the brief says.

    A MOVE THAT FAILS LEAVES A STALE FILE PRESENTED AS PART OF THIS ROUND (on Windows a file
    another process holds). Not fatal, but never silent: the second value returned names each,
    and the manifest carries it so a reader of ROUND.json learns the directory is mixed.
    """
    if not os.path.isdir(out_dir):
        return None, []
    dest, stragglers, others = O.clear(out_dir, keep)
    others = [n for n in others if n not in set(keep or ())]
    if others:
        print("consult: left alone in --out-dir, consult did not write them: %d item(s) (%s%s)"
              % (len(others), ", ".join(others[:3]), ", ..." if len(others) > 3 else ""))
    return dest, stragglers


def _is_round_output(cfg):
    """Tells whether a name is one a round of these seats may write. The seats that will answer are
    known only after the probes, so every configured seat counts; `01-introduction.md` does not."""
    seat = "|".join(re.escape(n) for n in sorted(cfg.get("seats") or {}))
    rx = re.compile(r"^(?:\d\d-(?:%s)\.(?:md|findings\.json|REFUSAL\.txt)|probe-(?:%s)\.REFUSAL\.txt|"
                    r"ROUND\.json|%s|%s)$" % (seat, seat, re.escape(CHECKPOINT), re.escape(KEPT_BRIEF)), re.I)
    return lambda name: bool(rx.match(name))


def refuse_foreign(out_dir, is_output, brief=None):
    """Stop before anything is sent when a file consult did not write has a name it will need."""
    own = os.path.normcase(os.path.abspath(brief)) if brief else None
    bad = [n for n in O.foreign(out_dir, is_output)
           if not (n == KEPT_BRIEF and os.path.normcase(os.path.join(os.path.abspath(out_dir), n)) == own)]
    if bad:
        raise RoundPreconditionError(str(O.NotOurs(out_dir, bad)))


class SeatAuthNotReady(Exception):
    """A requested seat failed its login probe. The round does not start: a quietly thinner
    round (or one run by substitutes) reads as the round that was asked for."""

    def __init__(self, blocked):
        self.blocked = blocked
        super().__init__("; ".join("%s: %s" % (b["seat"], b["reason"]) for b in blocked))


def _load_consent(update=False):
    try:
        return _read_json(CONSENT_PATH, {"approved": {}}, update=update)
    except StateFileHeld as e:
        raise ConsentFileBusy("the consent file is in use: %s" % e) from e


# Provider defaults, so "unset" and "set to the default" are the same destination.
_DEFAULT_URLS = {"ANTHROPIC_BASE_URL": "https://api.anthropic.com",
                 "OPENAI_BASE_URL": "https://api.openai.com/v1"}
# Variables that change where a child tool sends what it is given, or which configuration it
# loads. Read from the seat's EFFECTIVE environment (build_env), never the caller's shell.
_DESTINATION_VARS = ("OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR",
                     "CODEX_HOME", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME",
                     "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")


def _effective_destination(seat, cfg, env=None):
    try:
        env = build_env(seat, cfg) if env is None else env
    except Exception:  # noqa: BLE001 -- an env that cannot be built never matches a consent (consented)
        return {"error": "environment could not be built"}
    out = {}
    for k0, v in sorted(env.items()):
        # Windows variable names are case-insensitive: openai_base_url IS OPENAI_BASE_URL. On
        # POSIX they are two variables, and folding them let one mask a change to the other.
        k = k0.upper() if IS_WINDOWS else k0
        if not (k.upper().endswith("_BASE_URL") or k.upper() in _DESTINATION_VARS):
            continue
        v = (v or "").strip()
        if k.upper().endswith("_BASE_URL"):
            v = v.rstrip("/")
            if v == _DEFAULT_URLS.get(k):
                continue
        if v:
            out[k] = v
    return out


# THE TOOL'S OWN USER CONFIG CAN MOVE THE BRIEF TOO (round 8): an OpenCode provider "baseURL"
# or a Codex model_provider / base_url edited after consent sends later briefs elsewhere under
# the old approval. Claude seats run --restricted, which reads no settings files.
# Round 9: matching physical lines missed a TOML multi-line string and OpenCode's {file:...}
# substitution, and the paths came from this process's environment, not the child's. Now:
# - Codex: the PARSED config, minus the tables Codex itself rewrites (project trust, plugins,
#   desktop and TUI state), so its own bookkeeping does not ask again; without tomllib
#   (Python < 3.11) or on a parse error, the whole file.
# - OpenCode: the whole file (OpenCode does not rewrite it), plus the content of every
#   {file:...} it substitutes and the value of every {env:...} in the child's environment.
_CODEX_OWN_TABLES = ("projects", "plugins", "marketplaces", "desktop", "tui", "notice",
                     "windows", "features")
_OC_SUBST = re.compile(r"\{(file|env):([^}]+)\}")


_TOML_HEADER = re.compile(r"""^\s*\[\[?\s*(?:"([^"\\]*)"|'([^']*)'|([A-Za-z0-9_-]+))""")
# The first segment of a key line: `projects.x = 1`, `"projects".x = 1`, `notice = {...}`.
_TOML_KEY = re.compile(r"""^\s*(?:"([^"\\]*)"|'([^']*)'|([A-Za-z0-9_-]+))\s*[.=]""")


def _codex_routing_text(text):
    """Python < 3.11 has no TOML reader. Drop Codex's own tables by their [header] lines, but
    only when the file has no multi-line string, which could hold a line that looks like a
    header; otherwise the whole file decides."""
    if '"""' in text or "'''" in text:
        return {"whole_file": text}
    kept, own, root = [], False, True
    for ln in text.lstrip("﻿").splitlines():
        m = _TOML_HEADER.match(ln)
        if m:
            own = (m.group(1) or m.group(2) or m.group(3)) in _CODEX_OWN_TABLES
            root = False
        elif ln.lstrip().startswith("["):
            own = False   # a header the pattern cannot read is kept, never inherits "own"
            root = False
        elif root:
            # A TOP-LEVEL KEY OF AN OWN TABLE is the same table (review of 2026-12-11): Codex may write
            # `projects."C:\\x".trust_level = "trusted"` or `notice = {...}` before any header,
            # and the tomllib path drops it as the top-level key it is.
            k = _TOML_KEY.match(ln)
            if k and (k.group(1) or k.group(2) or k.group(3)) in _CODEX_OWN_TABLES:
                continue
        if not own:
            kept.append(ln.strip())
    return {"text_minus_own_tables": [ln for ln in kept if ln]}


def _codex_routing(text):
    try:
        import tomllib
    except ImportError:
        return _codex_routing_text(text)
    try:
        data = tomllib.loads(text)
    except Exception:  # noqa: BLE001 -- invalid TOML: the whole file decides
        return {"whole_file": text}
    return {k: v for k, v in data.items() if k not in _CODEX_OWN_TABLES}


def _opencode_routing(text, cfg_dir, env):
    out = {"whole_file": text, "file": {}, "env": {}}
    for kind, ref in _OC_SUBST.findall(text):
        ref = ref.strip()
        if kind == "env":
            out["env"][ref] = env.get(ref)
            continue
        fp = os.path.expanduser(ref)
        if not os.path.isabs(fp):
            fp = os.path.join(cfg_dir, fp)
        try:
            with io.open(fp, encoding="utf-8", errors="replace") as fh:
                out["file"][ref] = fh.read()
        except OSError:
            out["file"][ref] = None
    return out


def user_config_routing(seat, env=None):
    """{path: digest of what in it can route the brief, or None when absent} for the seat's
    tool, with paths resolved in the environment the CHILD gets (env; default: this one)."""
    import hashlib
    env = os.environ if env is None else env
    tool = _tool(seat)
    home = os.path.expanduser("~")
    if tool == "opencode":
        d = env.get("OPENCODE_CONFIG_DIR") or os.path.join(
            env.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "opencode")
        paths = [os.path.join(d, n) for n in ("opencode.json", "opencode.jsonc", "config.json")]
        if env.get("OPENCODE_CONFIG"):
            paths.append(env["OPENCODE_CONFIG"])
    elif tool == "codex":
        paths = [os.path.join(env.get("CODEX_HOME") or os.path.join(home, ".codex"),
                              "config.toml")]
    else:
        return {}
    out = {}
    for p_ in paths:
        try:
            with io.open(p_, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            out[p_] = None
            continue
        what = (_codex_routing(text) if tool == "codex"
                else _opencode_routing(text, os.path.dirname(p_), env))
        out[p_] = hashlib.sha256(json.dumps(what, sort_keys=True, default=str)
                                 .encode("utf-8")).hexdigest()
    return out


def _child_user_config(seat, cfg, env=None):
    """user_config_routing in the child's environment (round 9: set_env can move CODEX_HOME)."""
    try:
        return user_config_routing(seat, build_env(seat, cfg) if env is None else env)
    except Exception:  # noqa: BLE001 -- an env that cannot be built never matches a consent
        return {"unbuildable": True}


def _host(url):
    """The address in a URL for a person to read: no user name, password, path or query, which can
    hold a key. "" when there is no host to name."""
    from urllib.parse import urlsplit
    try:
        u = urlsplit(url if "//" in url else "//" + url)
        host = u.hostname or ""
        return host + (":%d" % u.port if u.port else "") if re.match(r"^[\w.:-]+$", host) else ""
    except ValueError:
        return ""


def _tool(seat):
    tool = os.path.basename(str(seat.get("cli") or (seat.get("argv") or [""])[0])).lower()
    return re.sub(r"\.(exe|cmd|ps1|bat)$", "", tool)


# Hosts the tools use by themselves: naming one is no redirection.
_OWN_HOSTS = {"codex": ("api.openai.com", "chatgpt.com"), "claude": ("api.anthropic.com",), "opencode": ()}
_ADDRESS_KEY = re.compile(r"""["']?\b(\w*base_?url)["']?\s*[:=]\s*["']([^"'\n]*)["']""", re.I)
_UNKNOWN_COMMAND = "wherever the command "


def _put_key(data, dotted, value):
    """data["a"]["b"] = value for the TOML key `a."b"`; anything that is no table is left alone."""
    keys = [a or b or c for a, b, c in re.findall(r"""["]([^"]*)["]|[']([^']*)[']|([\w-]+)""", dotted)]
    for k in keys[:-1]:
        data = data.setdefault(k, {})
        if not isinstance(data, dict):
            return
    if keys:
        data[keys[-1]] = value


def _codex_settings(text):
    """The parsed config.toml. Without a TOML reader (Python < 3.11) or when it does not parse: its
    tables and its one-line text values, which is all that names a provider or an address."""
    text = text.lstrip("\ufeff")         # Windows PowerShell writes one
    try:
        import tomllib
        return tomllib.loads(text)
    except Exception:  # noqa: BLE001 -- no reader, or not valid TOML
        pass
    data, at = {}, ""
    for ln in text.splitlines():
        head = re.match(r"\s*\[+([^\]]+)\]", ln)
        got = re.match(r"""\s*([\w."'-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""", ln)
        if head:
            at = head.group(1).strip() + "."
        elif got:
            _put_key(data, at + got.group(1), got.group(2) or got.group(3) or "")
    return data


def _codex_routes(argv, text, where):
    """[(address, where)] Codex uses: the arguments first, then the profile in use, then the file.
    A provider or profile that is only defined moves nothing."""
    argv, args, chosen = [str(x) for x in argv], {}, None
    for i, x in enumerate(argv):
        x = x if x not in ("-c", "--config") else ""
        m = re.match(r"""^(?:--config=|-c)?\s*([\w."'-]+)\s*=\s*(.*)$""", x, re.S)
        if m and not m.group(1).startswith("--"):
            _put_key(args, m.group(1), m.group(2).strip().strip("\\\"'"))
        m = re.match(r"^(?:--profile=|-p=?)(.+)$", x)
        chosen = m.group(1) if m else argv[i + 1] if x in ("--profile", "-p") and i + 1 < len(argv) else chosen
    data, mine = _codex_settings(text), "the seat's own settings"

    def get(*keys):
        for root, src in ((args, mine), (data, where)):
            for k in keys:
                root = root.get(k) if isinstance(root, dict) else None
            if isinstance(root, str) and root:
                return root, src
        return None, None
    chosen = chosen or get("profile")[0]

    def setting(key):
        if key in args:
            return get(key)
        return get("profiles", chosen, key) if chosen and get("profiles", chosen, key)[0] else get(key)
    out = [got for got in (setting("openai_base_url"), setting("chatgpt_base_url")) if got[0]]
    provider, src = setting("model_provider")
    if provider and provider != "openai":
        url = get("model_providers", provider, "base_url")
        out.append(url if url[0] else (None, "the provider %s (%s)" % (provider, src)))
    return out


_JSONC = re.compile(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', re.S)


def _opencode_routes(seat, text):
    """(the addresses of the provider this seat's model belongs to, the other addresses in `text`),
    or None when the settings cannot be read as OpenCode reads them."""
    every = [u for _k, u in _ADDRESS_KEY.findall(text)]
    if not every:
        return [], []
    try:
        plain = _JSONC.sub(lambda m: m.group(1) or " ", text.lstrip("\ufeff"))
        data = json.loads(re.sub(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', lambda m: m.group(1) or "", plain))
        own = data["provider"].get((seat_model(seat) or data["model"]).split("/")[0]) or {}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    used = [u for _k, u in _ADDRESS_KEY.findall(json.dumps(own))]
    return used, [u for u in every if u not in used]


def _routes(seat, cfg=None, env=None):
    """(every place the brief goes INSTEAD OF the tool's own provider, other hosts its settings
    name), in words for the user. What cannot be determined is in the first, never silence."""
    seat = seat or {}
    try:
        env = build_env(seat, cfg) if env is None else env
    except Exception:  # noqa: BLE001 -- the same case _effective_destination reports as an error
        return ["an address consult cannot determine (the tool's environment could not be built)"], []
    tool, out, other = _tool(seat), [], []
    if tool not in _OWN_HOSTS:
        out.append(_UNKNOWN_COMMAND + "`%s` sends it: consult does not know this command" % (seat.get("cli"),))

    def add(url, where):
        host = _host(url or "")
        if host not in _OWN_HOSTS.get(tool, ()):
            out.append("%s (%s)" % (host or "an address consult cannot read", where))
    for k, v in _effective_destination(seat, cfg, env).items():
        if k.upper().endswith("_BASE_URL"):
            add(v, "set in the environment variable %s" % k)
        elif k.upper() in ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX") and v.lower() not in ("0", "false"):
            out.append("%s (set in the environment variable %s)" % (
                "Amazon Bedrock" if "BEDROCK" in k.upper() else "Google Vertex AI", k))
    try:
        files = [("its settings file %s" % p, _read_text(p)) for p in user_config_routing(seat, env)]
    except Exception:  # noqa: BLE001 -- unreadable settings name no address
        files = []
        out.append("an address consult cannot determine (its settings could not be read)")
    if tool == "codex":
        for where, text in files or [("its settings", "")]:
            for url, src in _codex_routes(seat.get("argv") or [], text, where):
                out.append(src) if url is None else add(url, "set in " + src)
    elif tool == "opencode":
        # The variable as the tool gets it: from the seat's settings or from the user's own environment.
        inline = next((v for k, v in env.items() if k.upper() == "OPENCODE_CONFIG_CONTENT"), "")
        for where, text in [("the variable OPENCODE_CONFIG_CONTENT", inline or "")] + files:
            got = _opencode_routes(seat, text)
            if got is None:
                out.append("an address consult cannot determine: %s names %s" % (where, ", ".join(sorted(
                    {_host(u) or "one it cannot read" for _k, u in _ADDRESS_KEY.findall(text)}))))
                continue
            for u in got[0]:
                add(u, "set in " + where)
            other += [_host(u) or "one consult cannot read" for u in got[1]]
    else:
        for _k, u in _ADDRESS_KEY.findall(" ".join(
                [str(x) for x in (seat.get("argv") or [])] + [str(v) for v in (seat.get("set_env") or {}).values()])):
            add(u, "set in the seat's own settings")
    return list(dict.fromkeys(out)), sorted(set(other))


def redirections(seat, cfg=None, env=None):
    """Every place a seat's brief is sent instead of the tool's own provider. [] when none was found."""
    return _routes(seat, cfg, env)[0]


def consent_fingerprint(seat, cfg=None, env=None):
    """What the user agreed to: this provider, through this command, with these arguments.
    Consent recorded by NAME alone survived a config that pointed the same name somewhere
    else, so a changed destination was never asked about."""
    import hashlib
    seat = seat or {}
    # EVERYTHING THAT DECIDES WHERE THE BRIEF GOES. The probe command, the injected config
    # (set_env can carry a whole provider config), which binary is found (path_hint), which
    # variables pass through, and for a Claude seat the gateway the CLI will use.
    what = {"provider": seat.get("provider"), "cli": seat.get("cli"), "argv": seat.get("argv"),
            "model": seat.get("model"), "via": seat.get("via"),
            "probe_argv": seat.get("probe_argv"), "set_env": seat.get("set_env"),
            # A set, not a list: build_env treats it as one, so its order is not a new place.
            "path_hint": seat.get("path_hint"), "pass_env": sorted(seat.get("pass_env") or []),
            # What the seat may READ is part of what it is sent, and where it starts.
            "cwd": seat.get("cwd"),
            "reads": seat.get("reads"), "read_only": seat.get("read_only"),
            "restricted_add_dirs": seat.get("restricted_add_dirs"),
            "prompt_mode": seat.get("prompt_mode"),
            # The gateway and config the child will actually use, after the env policy.
            "effective": _effective_destination(seat, cfg, env),
            "user_config": _child_user_config(seat, cfg, env)}
    return hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode("utf-8")).hexdigest()


DISCLOSURE_VERSION = 2      # 2: names the address a brief is redirected to, and the program


def consented(cfg, seat_name, env=None):
    """Has the user agreed that this seat may receive briefs? Preapproved in the user's config,
    or recorded by an earlier `--allow-seat` / `--yes` FOR THE SAME DESTINATION. `env`: the
    child environment the caller will launch with, so the check and the launch see one."""
    preapproved = seat_name in ((cfg.get("consent") or {}).get("preapproved") or [])
    rec = (_load_consent().get("approved") or {}).get(seat_name)
    # A CONSENT GIVEN UNDER THE OLD TEXT, which said "your own login with that provider" while the
    # brief went to a gateway, agreed to something else: ask once more, with the address named.
    # A command consult does not know is no redirection by itself: a preapproval of it still holds.
    if not (isinstance(rec, dict) and rec.get("disclosed") == DISCLOSURE_VERSION) and any(
            not r.startswith(_UNKNOWN_COMMAND) for r in redirections(
                (cfg.get("seats") or {}).get(seat_name), cfg, env)):
        return False
    if preapproved and not isinstance(rec, dict):
        # PINNED ON FIRST USE (owner, 1.2; d-8b390c): a preapproval names a seat, and a name
        # can be pointed somewhere else later. The first use records what the name meant then;
        # a changed destination asks again, like any other consent.
        seat = (cfg.get("seats") or {}).get(seat_name)
        if "error" in _effective_destination(seat or {}, cfg, env):
            return False
        with _ConsentLock(CONSENT_PATH) as lock:
            try:
                data = _load_consent(update=True)
            except ConsentFileBusy:
                return False        # what was agreed cannot be seen, so the user is asked
            appr = data.setdefault("approved", {})
            if not isinstance(appr.get(seat_name), dict):
                appr[seat_name] = {"provider": (seat or {}).get("provider"),
                                   "cli": (seat or {}).get("cli"),
                                   "fingerprint": consent_fingerprint(seat, cfg, env),
                                   "pinned": "preapproved",
                                   "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
                if lock.held:       # else it is pinned on the next use
                    _written(CONSENT_PATH, data)
            rec = appr[seat_name]
    if not isinstance(rec, dict):
        return False
    seat = (cfg.get("seats") or {}).get(seat_name)
    # An environment that cannot be built names no destination, so nothing was agreed to.
    if "error" in _effective_destination(seat or {}, cfg, env):
        return False
    return rec.get("fingerprint") == consent_fingerprint(seat, cfg, env)


def _written(path, data):
    """_write_json for a file consult can go on without; a folder it may not write to is a False."""
    try:
        return _write_json(path, data)
    except OSError:
        return False


def _write_consent(lock, data):
    """Only while the lock is still ours: another run may have taken it over during a long pause."""
    if not lock.held or not _written(CONSENT_PATH, data):
        raise ConsentFileBusy("the consent file %s was taken over by another consult run or could "
                              "not be written, so nothing was recorded" % CONSENT_PATH)


def record_consent(cfg, seat_names):
    with _ConsentLock(CONSENT_PATH) as lock:
        if not lock.held:
            raise ConsentFileBusy("the consent file %s is in use by another consult run or cannot "
                                  "be written, so nothing was recorded" % CONSENT_PATH)
        data = _load_consent(update=True)
        appr = data.setdefault("approved", {})
        for n in seat_names:
            seat = cfg["seats"].get(n) or {}
            old = appr.get(n) if isinstance(appr.get(n), dict) else {}
            appr[n] = {"provider": seat.get("provider"), "cli": seat.get("cli"),
                       "fingerprint": consent_fingerprint(seat, cfg),
                       "disclosed": DISCLOSURE_VERSION, "cli_path": _program(cfg, n),
                       "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            if old.get("cli") == seat.get("cli"):    # the same tool keeps its version history
                appr[n].update({k: old[k] for k in ("cli_version", "cli_history") if k in old})
        _write_consent(lock, data)


# A TOOL'S VERSION IS DOCUMENTED, NEVER A REASON TO ASK AGAIN (owner, 2026-12-20). Consent is
# bound to where the brief goes (consent_fingerprint, which holds no version); the version each
# seat ran with is kept beside it, with every change, and in each round's seat rows.
CLI_HISTORY_MAX = 50
_VERSION = re.compile(r"(?<![\w.])v?(\d+(?:\.\d+)+(?:[-+][0-9A-Za-z.-]+)?)")
_cli_versions = {}


def cli_version(cfg, name):
    """What the seat's tool answers to `--version` (nothing is sent to a provider), or None.
    Asked once per tool in this process; a tool that cannot say never stops a round."""
    try:
        path, _how = seat_binary(cfg, name)
        if not path:
            return None
        if path not in _cli_versions:
            os.makedirs(STATE_DIR, exist_ok=True)
            out, _err, rc, late = launch_seat([path, "--version"], STATE_DIR, 60,
                                              build_env(cfg["seats"][name], cfg))
            m = _VERSION.search(out or "") if rc == 0 and not late else None
            _cli_versions[path] = m.group(1) if m else None
        return _cli_versions[path]
    except Exception:  # noqa: BLE001 -- documentation only; the row then says the version is unknown
        return None


def note_cli_versions(cfg, names):
    """{seat: version}. Keeps the version in each seat's consent record; a change is added to the
    record's history and said in one line. Never creates a consent."""
    got = {n: cli_version(cfg, n) for n in names}
    where = {n: _program(cfg, n) for n in names}
    changed, moved = {}, {}
    try:
        with _ConsentLock(CONSENT_PATH, timeout=5.0) as lock:
            if not lock.held:
                return got          # noted on the next run; the seat rows still carry it
            data = _load_consent(update=True)
            dirty = False
            for n, now in got.items():
                rec = (data.get("approved") or {}).get(n)
                at = where[n]
                if not isinstance(rec, dict) or (not now or rec.get("cli_version") == now) and (
                        not at or rec.get("cli_path") == at):
                    continue
                # THE RECORD FOR THIS DESTINATION, not one another run put there meanwhile for the
                # same seat name (review 2026-12-22: one tool's version landed in another's record).
                if rec.get("fingerprint") != consent_fingerprint(cfg["seats"].get(n), cfg):
                    continue
                old_at = rec.get("cli_path")
                if at and old_at != at:
                    rec["cli_path"], dirty = at, True
                    # An update that only changes the version in the path is the version line below.
                    if old_at and re.sub(r"\d+(\.\d+)+", "*", old_at) != re.sub(r"\d+(\.\d+)+", "*", at):
                        moved.setdefault((rec.get("cli"), old_at, at), []).append(n)
                was = rec.get("cli_version")
                if not now or was == now:
                    continue
                rec["cli_version"], dirty = now, True
                if was:
                    rec["cli_history"] = ((rec.get("cli_history") or []) + [{
                        "from": was, "to": now,
                        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}])[-CLI_HISTORY_MAX:]
                    changed.setdefault((rec.get("cli"), was, now), []).append(n)
            if dirty:
                _write_consent(lock, data)
    except Exception as e:  # noqa: BLE001 -- a record that cannot be written must not stop a round
        print("consult: the tool versions could not be recorded (%s)" % e)
        return got
    for (_cli, was, now), seats in sorted(moved.items(), key=str):
        print("consult: the program that runs for %s is now %s (it was %s)" % (", ".join(seats), now, was))
    for (cli, was, now), seats in sorted(changed.items(), key=str):
        print("consult: %s %s -> %s, consent carried over (%s)" % (cli, was, now, ", ".join(seats)))
    return got


def _program(cfg, name):
    """The file that runs for a seat, its links followed (a version manager's per-window link is
    not another program), or None."""
    try:
        path = seat_binary(cfg, name)[0]
        return os.path.realpath(path) if path else None
    except Exception:  # noqa: BLE001 -- shown and recorded only; dispatch reports a missing tool
        return None


def _login(seat, cfg):
    """Whose account pays, as far as consult can tell from what the tool is given."""
    try:
        env = build_env(seat, cfg)
    except Exception:  # noqa: BLE001
        env = {}
    keys = sorted(k for k in env if k.upper().endswith(("_API_KEY", "_AUTH_TOKEN")) and env[k])
    if keys:
        return "with the key in %s" % ", ".join(keys)
    if _tool(seat) == "opencode":
        return "OpenCode's own service passes it to the model's provider"
    return "your own login with that provider"


def disclosure(cfg, names, out_dir, extra_dirs=()):
    """What the user agrees to: who receives the brief and by which program. The one text shown by
    every command that asks."""
    lines = ["consult sends the brief, and the content of any file a seat opens, to:"]
    proxies = set()
    for n in names:
        seat = cfg["seats"].get(n) or {}
        model = " (%s)" % seat_model(seat) if seat.get("provider") == "varies" else ""
        away = redirections(seat, cfg)
        lines.append("  - %s: %s%s, through the `%s` command on this computer (%s)" % (
            n, seat.get("display", n), model, seat.get("cli"),
            "REDIRECTED, see the next line" if away else _login(seat, cfg)))
        if away:
            lines.append("      NOT sent straight to the provider: it goes to %s" % "; and to ".join(away))
        elif _routes(seat, cfg)[1]:
            lines.append("      its settings also name other addresses, for providers this seat does not use: %s"
                         % ", ".join(_routes(seat, cfg)[1]))
        lines.append("      program: %s" % (_program(cfg, n) or "not found on this computer"))
        try:
            env = build_env(seat, cfg)
        except Exception:  # noqa: BLE001 -- already said by redirections()
            env = {}
        # Every seat's own: two seats can have two proxies.
        proxies.update({(_host(v) or "an address consult cannot read", k.upper()) for k, v in env.items()
                        if k.upper() in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY") and v})
    if proxies:
        lines.append("Your computer's network settings route this traffic through a proxy: %s" % ", ".join(
            "%s (%s)" % p for p in sorted(proxies)))
    lines += ["Each seat can read the folder given as --repo%s." % (
                  "" if all((cfg["seats"].get(n) or {}).get("reads") == "add_dirs" for n in names)
                  else ", and some seats can read other folders on this computer too"),
              "Round files (the brief copy, every answer, ROUND.json) are written to %s and kept "
              "until you delete them. Temporary copies are removed when the round ends." % out_dir,
              "Your consent is recorded per seat in %s." % CONSENT_PATH]
    if extra_dirs:
        lines.insert(-2, "Seats are also given these folders, because the brief names files in "
                         "them: %s" % ", ".join(extra_dirs))
    lines.insert(-1, "Asking to change a seat's provider, command or arguments asks again.")
    return "\n".join(lines)


class ConsentNeeded(Exception):
    """A seat on the roster has not been approved to receive briefs. Nothing was sent to it,
    not even the connection test."""

    def __init__(self, names, seats, out_dir, extra_dirs=()):
        self.names = names
        self.seats = seats
        self.out_dir = out_dir
        self.extra_dirs = list(extra_dirs)
        super().__init__(", ".join(names))


class ProjectConfigRefused(Exception):
    """A seat not sent because its tool would read a settings file inside the project."""

    def __init__(self, seat, files):
        self.seat, self.files = seat, list(files)
        super().__init__(
            "not sent: %s can change where %s's tool sends the brief, and your consent does "
            "not cover a project's own settings -- review it and run this seat from a folder "
            "without it" % (", ".join(self.files), seat))


class RoundPreconditionError(Exception):
    """The round could not start. NOT a seat failure -- the seats were never asked.

    Attributing a precondition failure to the vendors is a false signal with a direction: the
    operator sees three dead CLIs and starts repairing installs. Reported 2026-08-22 by a calling
    session, which lost a full round to exactly that, having probed the roster
    green moments earlier.
    """


def secure_brief(brief_path, out_dir):
    """Copy the brief somewhere the round cannot destroy, and return the safe path.

    THE DEFECT THIS EXISTS FOR (2026-08-22, first real outside use):
    putting the brief INSIDE `--out-dir` is the natural thing to do -- one directory per
    round, brief and outputs together -- and `clear_round_dir()` archived it away before the
    first seat was dispatched. Every seat then died in `plant_nonce` with a bare
    `FileNotFoundError` at 0.0s, which is indistinguishable from a three-vendor outage.

    The fix is to remove the failure class, not to report it better: the brief is read into a
    scratch copy BEFORE the archiver runs, so the layout simply works.
    """
    brief_path = os.path.abspath(brief_path)
    if not os.path.isfile(brief_path):
        raise RoundPreconditionError(
            "the brief does not exist: %s" % brief_path)
    try:
        with io.open(brief_path, encoding="utf-8", errors="replace") as fh:
            body = fh.read()
    except OSError as e:
        raise RoundPreconditionError("cannot read the brief %s: %s" % (brief_path, e)) from e
    if not body.strip():
        raise RoundPreconditionError(
            "the brief is empty: %s -- a round with no question is not a round" % brief_path)

    safe_dir = _mkdtemp("consult-brief-src-")
    safe = os.path.join(safe_dir, os.path.basename(brief_path) or "brief.md")
    with io.open(safe, "w", encoding="utf-8", newline="") as fh:
        fh.write(body)

    try:
        inside = os.path.abspath(out_dir) == os.path.commonpath(
            [os.path.abspath(out_dir), brief_path])
    except ValueError:          # different drives: cannot be inside
        inside = False
    return safe, inside


CHECKPOINT = "ROUND-PROGRESS.json"


def _read_text(path):
    try:
        with io.open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _evidence_row(ev):
    """What ROUND.json keeps of one answer's findings file."""
    return {"counts": ev["counts"], "flags": ev["flags"], "total": ev["total"],
            "unrecognised": bool(ev.get("unrecognised")),
            "declared": ev.get("declared"), "unplaced": len(ev.get("unplaced") or []), "summary": F.summary_line(ev)}


def _seat_stem(idx, seat_name):
    return "%02d-%s" % (idx, seat_name)


def _quote_analysis_lines(analysis):
    """`quote analysis:` block for a REFUSAL record -- one line per missed challenge quote."""
    if not analysis or not analysis.get("items"):
        return ""
    out = ["", "quote analysis: (annotation only; the verdict above stands)"]
    for i in analysis["items"]:
        if i["status"] == "misnumbered":
            out.append("  %s: asked line %s, quoted real line(s) %s, offset %+d%s" % (
                i["file"], i["asked_line"], ", ".join(str(n) for n in i["quoted_lines"]),
                i["offset"], " -- ALSO IN THE BRIEF, proves nothing" if i["visible_in_brief"] else ""))
        elif i["status"] == "not_in_file":
            out.append("  %s: asked line %s, quoted text is in NO line of the file"
                       % (i["file"], i["asked_line"]))
        else:
            out.append("  %s: asked line %s, %s" % (i["file"], i["asked_line"],
                                                   i["status"].replace("_", " ")))
    return "\n".join(out)


def write_seat_result(out_dir, idx, res, stage=None):
    """Persist ONE seat's answer the moment it arrives.

    Until 2026-08-22 every answer was held in memory and written only after the LAST seat
    finished (`t.join()` came before the first `io.open`). A round killed at minute 15 of 16 --
    a closed lid, a power blip, a Ctrl-C -- lost all three reviews, including the two that had
    already come back, and burned three vendors' quota for nothing. Now the loss window is one
    seat, and a re-run picks up the rest.

    `stage`: write there instead (a round's private staging folder, published to --out-dir
    when the run ends), so a running seat cannot read a peer's finished answer.
    """
    stem = _seat_stem(idx, res["seat"])

    def put(name, text):
        if not stage:
            return O.put(out_dir, name, text)
        os.makedirs(stage, exist_ok=True)       # consult's own folder, in the state folder
        with io.open(os.path.join(stage, name), "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        return os.path.join(stage, name)
    md = put(stem + ".md", "<!-- seat=%s provider=%s verdict=%s seconds=%.1f attempts=%s -->\n\n%s"
             % (res["seat"], res.get("provider"), res["verdict"], res.get("seconds") or 0,
                res.get("attempts", 1), res.get("text") or ""))
    if res["verdict"] != V.OK:
        # A seat that could not run is recorded as a REFUSAL, verbatim, never skipped.
        # `evidence:` is the text the verdict MATCHED. The stderr below is only a tail, and
        # on 2026-09-18 a TRUST record cited a string its own stderr did not contain.
        put(stem + ".REFUSAL.txt", "verdict: %s\nreason: %s\nrc: %s\nattempts: %s\nevidence: %s\n\n"
                     "--- stdout ---\n%s\n--- stderr ---\n%s\n"
                     % (res["verdict"], res.get("reason"), res.get("rc"),
                        res.get("attempts", 1),
                        (res.get("refusal_evidence") or "(none)").replace("\n", "\n  ")
                        + _quote_analysis_lines(res.get("challenge_analysis")),
                        (res.get("raw_stdout") or "")[:20000],
                        (res.get("stderr") or "")[:8000]))
    return md


def annotate_challenge(res, repo, brief_path, challenge=None):
    """Say WHY a seat's challenge quotes missed. Annotation only -- the verdict never changes.

    2026-09-24: a Sonnet seat read both challenge files (its Read tool printed the right
    numbers), then quoted line 8 and line 14 from memory as "line 9". The record said "no
    evidence this seat opened them", which reads as fabrication. Design decision:
    keep the verdict strict, label the reason. See challenge_analysis.py.
    """
    ch = res.get("challenge") or {}
    missed = ch.get("missed")
    if missed is None and challenge:
        missed = (V.challenge_result(res.get("text") or "", challenge) or {}).get("missed")
    if not missed or not repo:
        return res
    a = CA.analyse(res.get("text"), missed, repo,
                   CA.brief_context(brief_path) if brief_path else "")
    res["challenge_analysis"] = a
    if res.get("verdict") == V.CHALLENGE_MISSED:
        res["reason"] = (res.get("reason") or "") + CA.reason_suffix(a)
    return res


def write_probe_refusals(out_dir, probes, run=None):
    """A seat that failed the pre-round PROBE is a seat that could not run -- record it.

    Until 2026-09-24 only DISPATCHED seats got a REFUSAL file. Round 31 (2026-09-18) tried
    seven seats; five Cursor-routed seats and `agy` failed the probe, and the manifest said
    "2 seat(s)" with nothing on disk to say otherwise -- the running session hand-wrote
    REFUSAL files from stdout to make the record honest. Returns the seat names recorded.
    """
    names = []
    for p in probes or []:
        if p.get("ok") or not p.get("seat") or p.get("verdict") == "SKIPPED_EFFORT":
            continue    # OK probes, the summary rows, and a substitute that was never probed
        names.append(p["seat"])
        O.put(out_dir, "probe-%s.REFUSAL.txt" % p["seat"], run=run, data=(
                     "verdict: %s\nstage: pre-round probe (never dispatched)\nreason: %s\n"
                     "provider: %s\nattempts: %s\nfirst_attempt_verdict: %s\nseconds: %s\n\n"
                     "--- stderr (tail) ---\n%s\n"
                     % (p.get("verdict"), p.get("reason"), p.get("provider"),
                        p.get("attempts"), p.get("first_attempt_verdict"), p.get("seconds"),
                        p.get("stderr") or "(not captured)")))
    return names


_ckpt_lock = __import__("threading").Lock()


def _file_sha256(path):
    return O.sha256(path)


def _update_progress(out_dir, change):
    """Change the round's progress file. One that cannot be opened is left as it is, and said so: the
    answers are safe in their own files, and a --resume asks again only what is not listed."""
    with _ckpt_lock:
        try:
            data = _read_json(os.path.join(out_dir, CHECKPOINT), {"seats": {}}, update=True)
        except StateFileHeld as e:
            print("consult: WARNING progress not recorded: %s" % e)
            return
        change(data)
        O.put_json(out_dir, CHECKPOINT, data)


def checkpoint_seat(out_dir, idx, res, stage=None):
    """Append one seat to the round's progress file, atomically. `stage`: where the answer
    file was written (its digest is taken there; publishing moves the same bytes)."""
    def add(data):
        data.setdefault("seats", {})[res["seat"]] = {
            "idx": idx, "verdict": res["verdict"], "provider": res.get("provider"),
            "chars": res.get("chars"), "seconds": res.get("seconds"),
            "attempts": res.get("attempts", 1), "file": _seat_stem(idx, res["seat"]) + ".md",
            "rc": res.get("rc"), "challenge_coverage": res.get("challenge_coverage"),
            "reason": (res.get("reason") or "")[:300],
            "challenge": res.get("challenge"),
            "served_provider": res.get("served_provider"),
            "proof": res.get("proof"),
            "exit_warning": res.get("exit_warning"),
            "stream_errors": res.get("stream_errors"),
            "substituted_for": res.get("substituted_for"),
            "model": res.get("model"), "effort": res.get("effort"), "served": res.get("served"),
            "effort_warning": res.get("effort_warning"), "cli_version": res.get("cli_version"),
            # What a --resume checks before it reuses the answer: the bytes written now.
            "sha256": _file_sha256(os.path.join(stage or out_dir,
                                                _seat_stem(idx, res["seat"]) + ".md")),
        }
        data["updated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    _update_progress(out_dir, add)


def round_binding(cfg, brief_path, repo=None, named=None):
    """What a stored answer was given for. A resume reuses an answer only when all of it is
    unchanged: an answer to an older brief, another config, another engine, another --repo or
    files the brief names that have changed since is not an answer to this round."""
    import hashlib
    # Text, not bytes: the round works on a copy whose line endings may differ.
    with io.open(brief_path, encoding="utf-8", errors="replace") as fh:
        sha = hashlib.sha256(fh.read().encode("utf-8")).hexdigest()
    h = hashlib.sha256()
    # A NAMED FOLDER COUNTS BY ITS FILES: hashing its path alone let a resume reuse answers
    # about files that had since changed inside it.
    expanded = []
    for path in named or []:
        if os.path.isdir(path):
            for dp, dn, fn in os.walk(path):
                dn[:] = sorted(d for d in dn if d not in (".git", "__pycache__", "node_modules"))
                expanded += [os.path.join(dp, f) for f in sorted(fn)]
                if len(expanded) > 5000:
                    break
        else:
            expanded.append(path)
    for path in sorted(expanded):
        h.update(os.path.normcase(os.path.abspath(path)).encode("utf-8", "replace") + b"\0")
        if os.path.isfile(path):
            try:
                with io.open(path, "rb") as fh:
                    h.update(hashlib.sha256(fh.read()).digest())
            except OSError:
                h.update(b"unreadable")
    return {"brief_sha256": sha, "config_hash": cfg.get("_hash"), "version": __version__,
            "repo": os.path.normcase(os.path.abspath(repo)) if repo else None,
            "named_sha256": h.hexdigest()}


def _raised_reason(e):
    if isinstance(e, ConsentNeeded):
        return "not sent: no consent recorded for this seat (approve it with --allow-seat)"
    if isinstance(e, ProjectConfigRefused):
        return str(e)
    return "dispatcher raised: %r" % (e,)


def _seat_key(nonce, seat, generations):
    """The key a seat's token is derived from: the round token, or for a seat run again on a
    resume a key derived from it and the run number, so the old token no longer passes."""
    gen = int((generations or {}).get(seat, 0))
    return nonce if gen == 0 else seat_nonce(nonce, "generation:%d:%s" % (gen, seat))


def _round_secret_path(out_dir):
    """Where a round keeps its answer key (nonce, planted quotes): the state folder, NEVER
    --out-dir. The seats can read --out-dir (it is often inside --repo), and a seat that finds
    the quotes there passes the proof of reading without opening a file."""
    import hashlib
    key = hashlib.sha256(os.path.normcase(os.path.abspath(out_dir)).encode("utf-8", "replace"))
    return os.path.join(STATE_DIR, "rounds", key.hexdigest()[:24] + ".json")


def _round_stage_dir(out_dir):
    """Where a round's answers wait until the run ends: beside its key, in the state folder."""
    return _round_secret_path(out_dir)[:-len(".json")] + ".answers"


def _publish_staged(stage, out_dir, run=None):
    """Move every staged answer into --out-dir. Returns the names moved. Only this round's own
    file names; the staging folder is removed only when empty (never a recursive delete)."""
    moved = []
    try:
        names = sorted(os.listdir(stage))
    except OSError:
        return moved
    for n in names:
        src = os.path.join(stage, n)
        if not (_ROUND_OUTPUT.match(n) and os.path.isfile(src)):
            continue
        try:
            with io.open(src, "rb") as fh:
                O.put(out_dir, n, fh.read(), run=run)
            os.unlink(src)
            moved.append(n)
        except OSError as e:
            print("consult: WARNING could not publish %s from %s (%s)" % (n, stage, e))
    try:
        os.rmdir(stage)
    except OSError:
        pass
    return moved


_real_inside = F.real_inside


def _warn_state_exposed(repo, out_dir, extra_dirs=()):
    """THE ANSWER KEY'S FOLDER MUST NOT BE ONE THE SEATS ARE GIVEN (round 3). The state folder
    holds each round's token key and planted quotes; inside --repo, --out-dir or a folder the
    brief names, a seat browsing what it was given can find them. Returns the folders named."""
    roots = [d for d in [repo, out_dir] + list(extra_dirs or []) if d]
    hit = [d for d in roots if _real_inside(STATE_DIR, d)]
    if hit:
        print("consult: WARNING the state folder %s (it holds the round's answer key) is inside "
              "%s, which the seats can read -- a seat that finds it can pass the proof of "
              "reading without opening a file. Set CONSULT_STATE to a folder outside it."
              % (STATE_DIR, ", ".join(hit)))
    return hit


def _challenge_public(challenge):
    """The challenge as it may be shown: which lines were asked, never their text."""
    return [{"file": c.get("file"), "line": c.get("line")} for c in (challenge or [])]


def load_checkpoint(out_dir, binding=None):
    """Seats already answered, or {} when there is nothing to resume. A checkpoint made for a
    different brief, config or engine version is not reused, and the reason is printed."""
    data = _read_json(os.path.join(out_dir, CHECKPOINT), {"seats": {}}, strict=True)
    if binding is not None and data.get("seats"):
        old = data.get("binding") or {}
        diff = [k for k in binding if old.get(k) != binding[k]]
        if diff:
            print("consult: --resume ignored -- the stored answers were given for a different "
                  "%s; starting fresh" % ", ".join(diff))
            return {}
    return data.get("seats", {})


def seat_gets_add_dirs(seat):
    """True when the folders consult grants (--add-dir) widen what this seat can read. A seat
    declared `reads: workspace` is held to its workspace even if it is handed them: the
    declaration is the stricter claim, and only a measurement may loosen it."""
    return bool(seat.get("restricted_add_dirs")) and seat.get("reads") != "workspace"


def seat_read_scope(seat, repo, read_dirs=()):
    """What a seat can read, derived from its config AND its argv, never from a model call.

    Returns ("anywhere", None) or ("roots", [absolute folders]). A `--restricted` Claude seat is
    confined to its working folder plus each `--add-dir`, whatever its `reads` field says; consult
    adds `read_dirs` only for a seat marked `restricted_add_dirs`; a `cwd: scratch` seat's working
    folder holds nothing of ours."""
    argv = list(seat.get("argv") or [])
    reads = seat.get("reads", "anywhere")
    restricted = "--restricted" in argv
    if reads == "anywhere" and not restricted:
        return "anywhere", None
    roots = [] if seat.get("cwd") == "scratch" else [repo or os.getcwd()]
    if seat_gets_add_dirs(seat):
        roots += list(read_dirs or ())
    for i, a in enumerate(argv):
        if a == "--add-dir":
            for b in argv[i + 1:]:
                if b.startswith("-"):
                    break
                roots.append(b)
    return "roots", [os.path.abspath(r) for r in roots]


def read_preflight(cfg, roster, named_paths, repo, extra_read_dirs):
    """{seat: {"reads", "roots", "unreadable"}} for every seat in the roster.

    THE ROUND USED TO LOOK OK WHEN A SEAT COULD NOT OPEN WHAT IT WAS ASKED TO REVIEW: two
    `--restricted` seats could not read named sources and still answered, from the brief alone.
    This checks each path the brief names, and the planted brief itself for a seat that is given
    it by path, against the roots the seat's own argv and config allow."""
    out = {}
    for entry in roster:
        seat = cfg["seats"].get(entry["seat"]) or {}
        scope, roots = seat_read_scope(seat, repo, extra_read_dirs)
        bad = []
        if scope == "roots":
            bad = [p_ for p_ in named_paths if not any(_inside(p_, r) for r in roots)]
            # The planted brief sits in a scratch folder that dispatch adds only as an --add-dir.
            if seat.get("prompt_mode") != "stdin" and not seat_gets_add_dirs(seat):
                bad.append("the planted brief (a scratch folder outside every root)")
        out[entry["seat"]] = {"reads": scope, "roots": roots, "unreadable": bad}
    return out


# --------------------------------------------------------------------------------- round

def run_round(cfg, brief_path, out_dir, requested=None, repo=None, nonce=None,
              resume=False, evidence_brief_by=None):
    """One ordinary round. `evidence_brief_by="debate"`: the brief is a debate stage brief that states the
    evidence rule for positions itself, so the round clause is not added again. An argument, not
    a config key: a config file must never be able to skip the clause."""
    # The report's first line: which evidence rule labels this round (always on since 1.2).
    print(F.policy_line())
    _activate(cfg)
    _rid = uuid.uuid4().hex
    os.makedirs(out_dir, exist_ok=True)
    # ANSWERS ARE STAGED IN THE STATE FOLDER UNTIL THIS RUN ENDS (round 3): written straight
    # into --out-dir, a fast seat's finished answer sat where its still-running peers could
    # read it. A hard kill leaves them staged; the next run of this --out-dir publishes them.
    _stage = _round_stage_dir(out_dir)
    original_brief = os.path.abspath(brief_path)
    # BEFORE the archiver touches anything: a brief inside --out-dir is a natural layout
    # and used to be archived away under the round's own feet.
    brief_path, brief_was_inside = secure_brief(brief_path, out_dir)
    if brief_was_inside:
        print("consult: the brief lives inside --out-dir; using a scratch copy so the "
              "round's archiver cannot move it mid-run")
    with io.open(brief_path, encoding="utf-8", errors="replace") as _bf:
        _named_for_binding = brief_named_paths(_bf.read(), repo)
    binding = round_binding(cfg, brief_path, repo=repo, named=_named_for_binding)
    refuse_foreign(out_dir, _is_round_output(cfg), original_brief)
    if resume:
        # One round, however many times it is resumed: what it wrote before is its own to replace.
        _rid_files = _read_json(os.path.join(out_dir, CHECKPOINT), {}, update=True).get("run") or _rid
        _publish_staged(_stage, out_dir, _rid_files)      # answers a killed run left staged
    try:
        done = load_checkpoint(out_dir, binding) if resume else {}
    except StateFileCorrupt as e:
        raise RoundPreconditionError("--resume: %s; move it aside to start fresh" % e) from e
    # AN OK ROW IS REUSED ONLY WITH ITS ANSWER ON DISK AND ITS KEY IN THE STATE FOLDER.
    # The file must hold the very bytes the round wrote (its digest), and the key in the state
    # folder must be the one the progress file was written under.
    if resume and done:
        import hashlib as _hlr
        _gone = [n for n, r in done.items() if r.get("verdict") == "OK"
                 and (not r.get("sha256") or _file_sha256(
                     os.path.join(out_dir, r.get("file") or "-")) != r.get("sha256"))]
        # THE REQUEST IS ASKED AGAIN, NOT THE SEAT (round 7): requeueing opus, which had
        # answered for sonnet, named opus and so barred it from standing in for sonnet. With
        # no explicit request the default roster is the request, made explicit so a dropped
        # answer from outside it is really asked again, as the message says.
        # AN ANSWER FROM ANOTHER MODEL IS NOT THIS SEAT'S ANSWER: the free seat's model depends on
        # the caller, which the binding does not hold (review 2026-12-22).
        _moved = [n for n, r in done.items() if r.get("verdict") == "OK" and n not in _gone
                  and r.get("model") and n in cfg["seats"]
                  and r["model"] != seat_model(cfg["seats"][n])]
        _gone_for = []
        for seat_ in _moved:
            _for = done[seat_].get("substituted_for") or seat_
            print("consult: --resume: %s answered as model %s and now runs %s -- %s is asked again"
                  % (seat_, done[seat_]["model"], seat_model(cfg["seats"][seat_]), _for))
            done.pop(seat_)
            if _for not in _gone_for:
                _gone_for.append(_for)
        for n in _gone:
            _for = done[n].get("substituted_for") or n
            print("consult: --resume: %s's answer file %s is missing or changed -- %s is asked "
                  "again" % (n, done[n].get("file"), _for))
            done.pop(n)
            if _for not in _gone_for:
                _gone_for.append(_for)
        if _gone_for:
            requested = list(requested or _default_request(cfg))
            requested += [n for n in _gone_for
                          if n not in [resolve_alias(cfg, x) or x for x in requested]]
        _key = _read_json(_round_secret_path(out_dir), {}, update=True).get("nonce")
        _was = _read_json(os.path.join(out_dir, CHECKPOINT), {}, update=True).get("nonce_sha256")
        if not _key:
            print("consult: --resume: the round's key is not in the state folder, so the "
                  "stored answers cannot be checked -- starting fresh")
            done = {}
        elif not _was or _was != _hlr.sha256(_key.encode("utf-8")).hexdigest():
            print("consult: --resume: the key in the state folder is not the one this round "
                  "was run under -- starting fresh")
            done = {}
    if resume and not done:
        print("consult: --resume asked for, but %s holds no reusable progress -- starting fresh"
              % CHECKPOINT)
        # FRESH MEANS FRESH. Carrying on as a resume kept the old seats in the progress file
        # and restamped them with the NEW binding, so a later --resume reused answers given
        # to a different brief.
        resume = False
    if not resume:
        _rid_files = _rid
    stale_files = []
    named = set()
    if not resume:
        with io.open(brief_path, encoding="utf-8", errors="replace") as fh:
            named = brief_named_files(fh.read(), out_dir)
        if brief_was_inside:
            # The round runs from the scratch copy, but the ORIGINAL belongs to the round
            # directory -- it is committed with the answers so a reader can check what was
            # asked. A brief never names itself, so without this the archiver moved it into
            # _archive-01/ (reported 2026-09-24). Keep its top-level entry under out_dir.
            rel = os.path.relpath(original_brief, os.path.abspath(out_dir))
            named = set(named) | {rel.replace("\\", "/").split("/")[0]}
        # The previous round is archived only once every seat on the roster is approved
        # (below): a round refused for consent used to have moved it already (round 4).
    else:
        # Resuming reuses the ORIGINAL nonce and challenge, or the seats already on disk
        # would have been graded against questions this run is not asking.
        prev = _read_json(_round_secret_path(out_dir), {}, update=True)
        if nonce and nonce != prev.get("nonce"):
            print("consult: --resume keeps the round's own token; --nonce is ignored")
        nonce = prev.get("nonce")
        ok_names = [n for n, r in done.items() if r.get("verdict") == "OK"]
        print("consult: resuming -- %d seat(s) already answered: %s"
              % (len(ok_names), ", ".join(sorted(ok_names)) or "none"))
    # 128 bits: its hash is published, so a short token could be recovered offline.
    nonce = nonce or ("CONSULT-%s" % uuid.uuid4().hex.upper())

    # A Claude seat reached through a redirected gateway is not on a subscription login, and the round
    # would publish it as an Anthropic seat regardless. Say so before spending the tokens.
    warn = gateway_warning() if (cfg.get("policy") or {}).get("claude_auth") == "subscription" else ""
    if warn:
        print("consult: WARNING %s" % warn)

    # The seats are ASKED to attack the brief, not merely the dispatcher warned. Runs
    # before the checklist so the checklist reports what the seats will actually read.
    if cfg.get("reframe", True) and ensure_reframe(brief_path):
        print("consult: the brief asks for a design but not for an attack on its own framing "
              "-- appended the REFRAME clause to the seats' copy (--no-reframe skips)")

    # EVIDENCE, NOT OPINION -- ALWAYS ON (owner, 2026-12-19: "keep that on at all times for any
    # kind of consult"). Every finding gives a verified quote, a search the script runs, or a
    # check step, or says it has no evidence; findings.py labels each answer by code. There is
    # no off switch. A debate's own brief states the same rule for positions, so its seats'
    # copies are not given the round clause a second time; the policy is the same.
    if evidence_brief_by == "debate":
        _ev_clause = "stated by the debate brief"
    elif F.ensure_evidence_clause(brief_path):
        _ev_clause = "appended"
        print("consult: appended the evidence clause to the seats' copy (each finding: path:line "
              "with a '> ' quote, a Searched: line, or a Check:, or 'No evidence available: why')")
    else:
        _ev_clause = "already in the brief"
    _ev_policy = dict(F.EVIDENCE_POLICY, clause=_ev_clause)

    # THE BRIEF CHECKLIST -- before dispatch, because after it the quota is spent and the
    # answers are shaped by whatever was asked. Advisory: it never stops a round.
    if cfg.get("brief_check", True):
        try:
            with io.open(brief_path, encoding="utf-8", errors="replace") as _bf:
                _gaps = brief_gaps(_bf.read())
        except OSError:
            _gaps = []
        if _gaps:
            print("consult: the brief does not ask for %d thing(s) brief-craft.md recommends "
                  "(advisory -- --no-brief-check silences this):" % len(_gaps))
            for _code, _hint in _gaps:
                print("   %-13s %s" % (_code, _hint))

    # WHAT THE BRIEF NAMES decides two things: which files the challenge may quote, and which
    # folders each seat must be able to read. Both are checked BEFORE any seat is contacted.
    with io.open(brief_path, encoding="utf-8", errors="replace") as _bf:
        named_paths = brief_named_paths(_bf.read(), repo)
    outside = [p_ for p_ in named_paths if not (repo and _inside(p_, repo))]
    extra_read_dirs = sorted({p_ if os.path.isdir(p_) else os.path.dirname(p_) for p_ in outside})

    # THE CHALLENGES ARE DRAWN PER SEAT, after the roster is known (see below): a quote
    # shared by every seat sat in the first seat's answer file while its peers were still
    # running, so a peer could pass by reading it.

    answered = set(n for n, r in done.items() if r.get("verdict") == V.OK)
    # A REQUEST ANSWERED EARLIER IS ANSWERED BY THE SEAT THAT ANSWERED IT (round 7). A
    # substitute that is now asked for BY NAME answers its own request: a named seat never
    # stands in for another (build_roster), and keeping it on the old request left its own
    # request unanswered on every resume. The old request is asked again.
    # (The default roster is a request by name too: build_roster bars its seats from standing in.)
    _named_now = {resolve_alias(cfg, x) or x for x in (requested or _default_request(cfg))}
    _reassigned = []
    for _n, _r in sorted(done.items()):
        _for = _r.get("substituted_for")
        if _r.get("verdict") == V.OK and _for and _for != _n and _n in _named_now:
            print("consult: --resume: %s's earlier answer stood in for %s; %s is asked for by "
                  "name now, so it is %s's own answer and %s is asked again"
                  % (_n, _for, _n, _n, _for))
            _r["substituted_for"] = None
            _reassigned.append(_n)
    roster, meta = build_roster(cfg, requested,
                                substitute_auth=bool(cfg.get("substitute_auth")),
                                answered=answered,
                                may_contact=lambda n: consented(cfg, n))
    if meta.get("needs_consent"):
        raise ConsentNeeded(meta["needs_consent"],
                            [cfg["seats"][n] for n in meta["needs_consent"]], out_dir,
                            extra_dirs=extra_read_dirs)
    # CONSENT, per destination, after substitution and before anything is sent -- and before
    # the previous round is archived (round 4).
    need = [e["seat"] for e in roster if not consented(cfg, e["seat"])]
    if need:
        raise ConsentNeeded(need, [cfg["seats"][n] for n in need], out_dir,
                            extra_dirs=extra_read_dirs)
    # READABILITY PREFLIGHT. A seat that cannot open a file the brief names reviews the brief
    # alone, and its answer still looks like a review. Claude seats are given each outside
    # folder (--add-dir); a seat whose argv or config confines it elsewhere stops the round
    # here, before any seat is contacted, naming every path it could not read.
    read_check = read_preflight(cfg, roster, named_paths, repo, extra_read_dirs)
    _blocked = {n: r["unreadable"] for n, r in read_check.items() if r["unreadable"]}
    if _blocked:
        for n, bad in sorted(_blocked.items()):
            print("consult: UNREADABLE -- seat %s cannot read %d path(s) the round needs: %s"
                  % (n, len(bad), "; ".join(bad[:8])))
        raise RoundPreconditionError(
            "seat(s) cannot read what the brief names: %s. Pass a --repo that contains them, or "
            "drop the seat" % "; ".join("%s: %s" % (n, ", ".join(b[:5]))
                                        for n, b in sorted(_blocked.items())))
    if named_paths:
        print("consult: every path the brief names (%d) is readable by every seat"
              % len(named_paths))
    if not resume:
        # A killed earlier run's staged answers belong to the round being archived.
        _publish_staged(_stage, out_dir)
        archived, stale_files = clear_round_dir(out_dir, keep=named)
        if archived:
            print("consult: archived a previous round to %s" % archived)
        if named:
            print("consult: kept in place because the brief names them: %s"
                  % ", ".join(sorted(named)))
        for _name, _err in stale_files:
            print("consult: WARNING could not archive %r (%s) -- it stays in the round "
                  "directory and will be read as part of THIS round" % (_name, _err))
    probe_refusals = write_probe_refusals(out_dir, meta.get("probes"), _rid_files)
    for p in meta.get("probes") or []:
        if p.get("verdict") == "SKIPPED_EFFORT":
            print("consult: %s was not used as a substitute (SKIPPED_EFFORT): %s"
                  % (p.get("seat"), p.get("reason")))
    if meta.get("auth_blocked"):
        raise SeatAuthNotReady(meta["auth_blocked"])
    _warn_state_exposed(repo, out_dir, extra_read_dirs)

    # The nonce and challenges belong to the ROUND, so a resume must reuse them.
    # THE ANSWER KEY IS KEPT OUT OF --out-dir. The progress file there records only which
    # lines were asked; the nonce and the quote texts live in the state folder.
    _ck = _read_json(os.path.join(out_dir, CHECKPOINT), {"seats": {}}, update=True) if resume else {}
    for _n in _reassigned:
        if isinstance((_ck.get("seats") or {}).get(_n), dict):
            _ck["seats"][_n]["substituted_for"] = None
    _secret = _read_json(_round_secret_path(out_dir), {}, update=True) if resume else {}
    # ONE CHALLENGE PER SEAT, drawn only from files the brief names inside --repo, each seeded
    # from a key only this process holds, and no line given to two seats. A seat's answer
    # then carries its own quotes and none of a peer's.
    challenges = dict(_secret.get("challenges") or {})
    # A SEAT RUN AGAIN ON A RESUME GETS A NEW TOKEN AND NEW LINES: its earlier answer or
    # REFUSAL file, still in --out-dir, holds the old ones.
    generations = dict(_secret.get("generations") or {})
    used = {k: list(v) for k, v in (_secret.get("used") or {}).items()}
    with io.open(brief_path, encoding="utf-8", errors="replace") as _bf:
        _avoid = V._norm_quote(_bf.read())
    for _e in roster:
        _s = _e["seat"]
        # An answered seat keeps exactly what it was graded on -- none drawn after the fact.
        if _s in answered or (_s in challenges and not resume):
            continue
        if _s in challenges:
            generations[_s] = int(generations.get(_s, 0)) + 1
            used.setdefault(_s, []).extend([c["file"], c["line"], c["text"]]
                                           for c in challenges[_s])
        _taken = set((c["file"], c["line"]) for k, v in challenges.items() if k != _s for c in v)
        _taken |= set((x[0], x[1]) for x in used.get(_s, []))
        # The seat's earlier lines are out by TEXT too: the same line elsewhere is the same quote.
        _avoid_all = "\n".join([_avoid] + [V._norm_quote(c["text"]) for k, v in challenges.items()
                                           if k != _s for c in v]
                               + [V._norm_quote(x[2]) for x in used.get(_s, []) if len(x) > 2])
        challenges[_s] = (build_challenge(repo, seat_nonce(_seat_key(nonce, _s, generations),
                                                           "challenge:" + _s),
                                          count=challenge_count(named_paths, repo), named=named_paths,
                                          exclude=_taken, avoid_text=_avoid_all)
                          if repo else [])
    _n = [len(challenges.get(_e["seat"]) or []) for _e in roster]
    _bare = [_e["seat"] for _e in roster if not challenges.get(_e["seat"])
             and _e["seat"] not in answered]
    if any(_n) and _bare:
        print("consult: WARNING no quote could be drawn for %s -- checked by token only, "
              "which proves the brief was read, not the code" % ", ".join(_bare))
    if any(_n):
        print("consult: planted %s verbatim-quote challenge(s) per seat from files the brief "
              "names (each seat its own lines)" % "/".join(str(x) for x in _n))
        # A NAMED FILE WITH NO PLANTED LINE IS NOT CHECKED, and the round says so (round 8):
        # its only lines can be in the brief, too short, or contained in another planted line.
        _named_rel = sorted({os.path.relpath(p_, repo).replace("\\", "/")
                             for p_ in named_paths if repo and os.path.isfile(p_)
                             and _inside(p_, repo)})
        for _e in roster:
            _got = {c["file"] for c in (challenges.get(_e["seat"]) or [])}
            _miss = [f_ for f_ in named_not_checked(named_paths, repo, challenges.get(_e["seat"]))
                     if f_ in _named_rel]
            if _got and _miss:
                print("consult: WARNING %s gets no quote from %s -- reading %s is not checked"
                      % (_e["seat"], ", ".join(_miss), "it" if len(_miss) == 1 else "them"))
    # EXIT 6 WHEN A NAMED FILE IS LEFT UNCHECKED for any seat (owner, 1.2; d-af1a95): the round
    # still runs and keeps every answer, but a caller reading only the exit code learns it.
    _nnc = sorted({f_ for _e in roster
                   for f_ in named_not_checked(named_paths, repo, challenges.get(_e["seat"]))})
    meta["named_not_checked"] = _nnc or None
    if any(_n):
        pass
    elif not repo:
        print("consult: NO challenge planted (no --repo) -- the nonce proves the brief "
              "was read, not the code")
    elif named_paths:
        # Say WHY: the brief named files, so a silent token-only round would read as a
        # proof of reading it is not (round 5).
        print("consult: NO challenge planted -- every usable line of the files the brief names "
              "is already in the brief (or no line is long enough), so the nonce proves the "
              "brief was read, not the code")
    else:
        print("consult: NO challenge planted -- the brief names no readable source file inside "
              "--repo, so the nonce proves the brief was read, not the code")
    os.makedirs(os.path.dirname(_round_secret_path(out_dir)), exist_ok=True)
    _write_json(_round_secret_path(out_dir), {"nonce": nonce, "challenges": challenges,
                                              "generations": generations, "used": used,
                                              "out_dir": os.path.abspath(out_dir)})
    import hashlib as _hl
    _ck.pop("nonce", None)
    _ck.pop("challenge", None)
    _ck["nonce_sha256"] = _hl.sha256(nonce.encode("utf-8")).hexdigest()
    _ck["challenges"] = {k: _challenge_public(v) for k, v in challenges.items()}
    # THE BRIEF THE SEATS GOT, kept beside their answers (the scratch copy is deleted at exit).
    kept_brief = os.path.join(out_dir, KEPT_BRIEF)
    if os.path.normcase(os.path.abspath(kept_brief)) != os.path.normcase(original_brief):
        with io.open(brief_path, "rb") as _bf:
            O.put(out_dir, KEPT_BRIEF, _bf.read(), run=_rid_files)
    else:
        kept_brief = original_brief          # the user's own brief already has that name
    _ck["brief"] = kept_brief
    _ck["binding"] = binding
    _ck["run"] = _rid_files
    _ck.setdefault("seats", {})
    O.put_json(out_dir, CHECKPOINT, _ck)

    # A TRANSIENT RETRY IS GIVEN NEW LINES, drawn like the first ones and never one already
    # asked of any seat; the lines it replaces are recorded as used, so a resume never redraws
    # them either.
    def _effort_kw(entry):
        """The seat's stated effort (a substitute: the one asked for the request it stands in
        for); nothing when no source states one, so a library caller keeps the older lookup."""
        lvl, src = stated_effort(cfg, entry["seat"], entry.get("substituted_for"))
        return {"effort": lvl, "effort_source": src} if lvl else {}

    _redraw_lock = __import__("threading").Lock()

    def _redraw_for(seat_name):
        if not repo:
            return None

        def redraw(att, prev):
            with _redraw_lock:
                taken = set((c["file"], c["line"]) for v in challenges.values() for c in v)
                taken |= set((x[0], x[1]) for x in used.get(seat_name, []))
                avoid = "\n".join([_avoid] + [V._norm_quote(c["text"]) for v in challenges.values()
                                              for c in v]
                                  + [V._norm_quote(x[2]) for x in used.get(seat_name, [])
                                     if len(x) > 2])
                new = build_challenge(repo, seat_nonce(_seat_key(nonce, seat_name, generations),
                                                       "challenge:attempt:%d:%s" % (att, seat_name)),
                                      count=challenge_count(named_paths, repo), named=named_paths, exclude=taken,
                                      avoid_text=avoid)
                if not new:
                    return None
                used.setdefault(seat_name, []).extend([c["file"], c["line"], c["text"]]
                                                      for c in (prev or []))
                challenges[seat_name] = new
                _write_json(_round_secret_path(out_dir), {
                    "nonce": nonce, "challenges": challenges, "generations": generations,
                    "used": used, "out_dir": os.path.abspath(out_dir)})
                _update_progress(out_dir, lambda d: d.update(
                    challenges={k: _challenge_public(v) for k, v in challenges.items()}))
                return new
        return redraw

    # SEATS RUN IN PARALLEL. They are independent by construction -- that independence is the
    # whole point of the round -- and each is a network-bound subprocess, so running them
    # serially just multiplies the wall clock by the number of vendors. Four scoped consults
    # in parallel took ~75 min in a previous session; the same four serially would have been
    # most of a working day. Threads are correct here: subprocess.run releases the GIL, and
    # each seat writes only its own files.
    results = [None] * len(roster)
    _versions = note_cli_versions(cfg, [e["seat"] for e in roster
                                        if (done.get(e["seat"]) or {}).get("verdict") != V.OK])
    try:
        if len(roster) > 1 and not os.environ.get("CONSULT_SERIAL"):
            import threading
            errs = {}

            def _work(idx, entry):
                prior = done.get(entry["seat"])
                if prior and prior.get("verdict") == V.OK:
                    results[idx] = dict(prior, seat=entry["seat"], text="", resumed=True,
                                        display=entry.get("display"))
                    return
                try:
                    results[idx] = run_seat(cfg, entry["seat"], brief_path,
                                           _seat_key(nonce, entry["seat"], generations),
                                           repo=repo, challenge=challenges.get(entry["seat"]),
                                           extra_read_dirs=extra_read_dirs,
                                           redraw=_redraw_for(entry["seat"]),
                                           **_effort_kw(entry))
                    results[idx]["substituted_for"] = entry.get("substituted_for")
                    results[idx]["cli_version"] = _versions.get(entry["seat"])
                    # A seat stopped by an interrupt is not a result: writing it would leave a
                    # "not started" row for a --resume to read as an answer that failed.
                    if _rid in _STOPPED_ROUNDS and results[idx].get("verdict") != V.OK:
                        return
                    write_seat_result(out_dir, idx + 1, results[idx], stage=_stage)
                    checkpoint_seat(out_dir, idx + 1, results[idx], stage=_stage)
                except Exception as e:  # noqa: BLE001 -- a crashed seat is a REFUSAL,
                    errs[idx] = e       # never a silently missing row
                    results[idx] = {"seat": entry["seat"], "provider": entry["provider"],
                                    "display": entry["display"], "verdict": V.CRASHED,
                                    "reason": _raised_reason(e), "text": "",
                                    "chars": 0, "seconds": 0.0, "rc": None,
                                    "raw_stdout": "", "stderr": repr(e),
                                    "cli_version": _versions.get(entry["seat"])}

            threads = [threading.Thread(target=_work, args=(i, e), daemon=True)
                       for i, e in enumerate(roster)]
            for t in threads:
                t.consult_round = _rid
                t.start()
            try:
                for t in threads:
                    # A bounded join, so Ctrl-C reaches this thread on Windows too.
                    while t.is_alive():
                        t.join(0.5)
            except BaseException as _stop:
                n_killed = kill_live_seats(_rid)
                print("consult: interrupted -- stopped %d running seat process(es)" % n_killed)
                # A WORKER ALREADY HOLDING AN ANSWER FINISHES WRITING IT (round 7): re-raising
                # at once let the process exit between a validated OK and its checkpoint, and
                # the next --resume paid for that seat again. Bounded; a second Ctrl-C ends it.
                _deadline = time.monotonic() + STOP_GRACE_S
                try:
                    for t in threads:
                        while t.is_alive() and time.monotonic() < _deadline:
                            t.join(0.2)
                except BaseException:  # noqa: BLE001 -- a second interrupt stops the wait
                    pass
                raise _stop
        else:
            for i, entry in enumerate(roster):
                prior = done.get(entry["seat"])
                if prior and prior.get("verdict") == V.OK:
                    results[i] = dict(prior, seat=entry["seat"], text="", resumed=True,
                                      display=entry.get("display"))
                    continue
                _me = __import__("threading").current_thread()
                _was = getattr(_me, "consult_round", None)
                _me.consult_round = _rid
                try:
                    results[i] = run_seat(cfg, entry["seat"], brief_path,
                                          _seat_key(nonce, entry["seat"], generations), repo=repo,
                                          challenge=challenges.get(entry["seat"]),
                                          extra_read_dirs=extra_read_dirs,
                                          redraw=_redraw_for(entry["seat"]),
                                          **_effort_kw(entry))
                    results[i]["substituted_for"] = entry.get("substituted_for")
                    results[i]["cli_version"] = _versions.get(entry["seat"])
                    write_seat_result(out_dir, i + 1, results[i], stage=_stage)
                    checkpoint_seat(out_dir, i + 1, results[i], stage=_stage)
                except Exception as e:  # noqa: BLE001 -- a crashed seat becomes a refusal row, never a missing row
                    # The threaded path has always caught this; the serial path (one seat) did
                    # not, so a single-seat round raised a raw traceback out of run_round.
                    results[i] = {"seat": entry["seat"], "provider": entry["provider"],
                                  "display": entry["display"], "verdict": V.CRASHED,
                                  "reason": _raised_reason(e), "text": "",
                                  "chars": 0, "seconds": 0.0, "rc": None,
                                  "raw_stdout": "", "stderr": repr(e),
                                  "cli_version": _versions.get(entry["seat"])}
                    write_seat_result(out_dir, i + 1, results[i], stage=_stage)
                    checkpoint_seat(out_dir, i + 1, results[i], stage=_stage)
                finally:
                    _me.consult_round = _was
    finally:
        # The run is over, however it ended: its answers become readable now.
        _publish_staged(_stage, out_dir, _rid_files)

    for i, entry in enumerate(roster, start=1):
        res = results[i - 1]
        # A REUSED ANSWER KEEPS THE REQUEST IT WAS GIVEN FOR: crediting it to whatever this
        # pass's ladder asked for let one substitute fill two requests (round 5). A row from
        # a progress file older than that records no assignment, and takes this pass's.
        if not res.get("resumed") or "substituted_for" not in res:
            res["substituted_for"] = entry.get("substituted_for")
        if not res.get("resumed"):
            res.setdefault("challenge_coverage",
                           challenge_coverage(challenges.get(entry["seat"])))
    _thin = sorted(r["seat"] for r in results if r and r.get("challenge_coverage") == "insufficient")
    if _thin:
        print("consult: WARNING insufficient challenge coverage for %s -- one planted quote, so "
              "one line is the whole proof that the files were opened" % ", ".join(_thin))
        # Files were written by the worker the moment each seat answered (see
        # write_seat_result). Nothing here re-writes them; a resumed seat's file is already
        # on disk from the earlier run.

    # A RESUME MERGES; IT NEVER DROPS AN ANSWER. Measured 2026-09-28: the
    # resume's roster held sonnet and opus, grok's re-probe had been skipped because sol walled
    # the Cursor account, and ROUND.json was rebuilt from the roster alone -- grok's OK row,
    # still in ROUND-PROGRESS.json and on disk as 03-grok.md, vanished and the round published
    # one provider instead of two. Every seat that answered OK and is not in this run's roster
    # (not requested again, or evicted) keeps its row. Failed rows are not carried: the
    # REFUSAL file on disk is their record, and a merged refusal would read as part of this run.
    in_roster = set(r["seat"] for r in results if r)
    for name, prior in sorted(done.items(), key=lambda kv: kv[1].get("idx") or 0):
        if name in in_roster or prior.get("verdict") != V.OK:
            continue
        results.append(dict(prior, seat=name, text="", resumed=True,
                            display=(cfg["seats"].get(name) or {}).get("display", name)))
        print("consult: kept %s's earlier answer (%s) -- not re-run on this resume"
              % (name, prior.get("file")))

    # Before anything else about the round: if several vendors failed in lockstep, say so
    # loudly. That pattern impersonates a multi-vendor outage and sends the operator to
    # the vendors for a fault that is on this machine.
    corr = V.correlated_failure(results)
    if corr:
        print("consult: SUSPECT A LOCAL FAULT -- %s" % corr)

    # RECONCILE RESUMED ROWS AGAINST THE CHECKPOINT ON DISK, BEFORE PUBLISHING.
    #
    # MEASURED 2026-08-25 in a pilot round:
    # ROUND.json said sonnet produced 9,504 chars in 243.3s while ROUND-PROGRESS.json and
    # `01-sonnet.md`'s own header both said 6,952 / 182.7. Sol and grok reconciled exactly;
    # only the RESUMED row disagreed -- and the archived `_round.log` from the PREVIOUS round
    # in that same directory reads `sonnet ... 243.3s 9504 chars`. The manifest was publishing
    # an earlier round's result as this one's.
    #
    # A resumed row is `dict(prior, ...)` where `prior` came from the checkpoint read ONCE at
    # round start. The round then spends ten minutes writing a NEW checkpoint, and nothing
    # ever compares the two. Making the snapshot fresher would not fix it -- any snapshot can
    # go stale and the next cause will differ. Comparing at write time does.
    #
    # ROUND.json is the artifact a triage reader trusts INSTEAD of the seat files, because it
    # is the summary. A wrong `chars` there is a silently wrong value in a published artifact
    # with no test failing: the exact class this skill exists to catch, in its own output.
    reconciled = []
    # ONE READ: the rows and the key hash come from the same bytes (round 7). Two reads let a
    # file replaced between them pair another round's rows with this round's hash.
    _fresh_data = _read_json(os.path.join(out_dir, CHECKPOINT), {})
    _fresh = (_fresh_data.get("seats") or {}) if isinstance(_fresh_data, dict) else {}
    _fresh_key = _fresh_data.get("nonce_sha256") if isinstance(_fresh_data, dict) else None
    if _fresh and _fresh_key != _hl.sha256(nonce.encode("utf-8")).hexdigest():
        print("consult: WARNING %s now belongs to another round -- this round's rows are "
              "published as they ran, not corrected from it" % CHECKPOINT)
        _fresh = {}
    for _r in results:
        if not _r or not _r.get("resumed"):
            continue                       # a seat that RAN is its own authority
        _disk = _fresh.get(_r["seat"])
        if not _disk:
            continue                       # nothing to reconcile against; guessing is worse
        _changed = {k: (_r.get(k), _disk.get(k))
                    for k in ("verdict", "chars", "seconds")
                    if _disk.get(k) is not None and _r.get(k) != _disk.get(k)}
        if not _changed:
            continue
        reconciled.append({"seat": _r["seat"],
                           "published": {k: v[0] for k, v in _changed.items()},
                           "superseded_by_checkpoint": {k: v[1] for k, v in _changed.items()}})
        _r.update(dict((k, _disk[k]) for k in _changed))
        print("consult: WARNING %s's resumed row disagreed with %s and was corrected "
              "from it (%s) -- another round very likely shares this --out-dir"
              % (_r["seat"], CHECKPOINT,
                 ", ".join("%s %r->%r" % (k, v[0], v[1]) for k, v in sorted(_changed.items()))))

    ok = [r for r in results if r["verdict"] == V.OK]
    provs = sorted(countable_providers(cfg, [r["seat"] for r in ok]))
    # `complete` is measured against what the round ASKED for, so a deliberate one-seat consult
    # is not perpetually incomplete -- but a default round still needs three vendors, because
    # that is what the standing requirement asks for.
    want = meta.get("requested_providers", 3)
    # ONE ANSWER, ONE REQUEST: a substitute answers the seat it stood in for, not itself too.
    _ok_for = {r.get("substituted_for") or r["seat"] for r in ok}
    _owed = [resolve_alias(cfg, x) or x for x in (requested or [])]
    _owed += [k for k in (meta.get("requested_keys") or []) if k not in _owed]
    _unanswered = [n for n in _owed if n in cfg["seats"] and n not in _ok_for]
    meta.update({"answered_seats": len(ok), "answered_providers": provs,
                 "provider_count": len(provs), "seat_count": len(ok),
                 "nonce_sha256": _hl.sha256(nonce.encode("utf-8")).hexdigest(),
                 "brief": kept_brief,
                 # Nothing answered is never complete, whatever was asked (an all-unknown
                 # request used to ask for 0 providers and so "complete" with 0).
                 # Seats asked for by name are each owed an answer: counting providers alone
                 # let `--seats sonnet,opus` finish "complete" with opus failed.
                 # Counted PER REQUEST: a named seat whose whole ladder failed never became
                 # a result row, so counting rows let it vanish from the sum.
                 "unanswered_requested": _unanswered or None,
                 "complete": bool(ok) and len(provs) >= want
                             and not meta.get("unknown_asked")
                             and not _unanswered})
    # Every seat TRIED, not only those dispatched: "2 seat(s)" where seven were attempted reads
    # as a small round, not a round that lost five seats before it started. (Round 31.)
    attempted = len(results) + len([n for n in probe_refusals
                                    if n not in [r["seat"] for r in results]])
    # EXIT 6 FROM THE CHALLENGE EACH ANSWER WAS GRADED ON (review 2026-12-20, finding 1): a
    # transient retry draws new lines and may lose a file whose only line the failed attempt
    # used, so the planned draw is not what was checked.
    _graded = {}
    for _r in results:
        if _r and "challenge_used" in _r:
            _graded[_r["seat"]] = _r["challenge_used"]
    _nnc = sorted({f_ for _e in roster
                   for f_ in named_not_checked(named_paths, repo,
                                               _graded.get(_e["seat"], challenges.get(_e["seat"])))})
    meta["named_not_checked"] = _nnc or None
    # PER-FINDING EVIDENCE LABELS. Code checks every `> ` quote against the cited file; a
    # finding with no verified quote and no reproduction step is labelled UNSUPPORTED (opinion).
    # Labels only: never a verdict change, never a dropped finding, never a command run.
    for _i, _r in enumerate(results, start=1):
        if not _r or _r.get("verdict") != V.OK:
            continue
        _md = os.path.join(out_dir, _seat_stem(_i, _r["seat"]) + ".md")
        _text = _r.get("text") or ""
        if _r.get("resumed"):
            # A kept answer has no text in memory, and its findings file may be missing (the round
            # was interrupted), old or under another number: the answer on disk is read again.
            _md = os.path.join(out_dir, os.path.basename(_r.get("file") or _md))
            _text = re.sub(r"\A<!-- seat=[^\n]*-->\n", "", _read_text(_md))
            if not _text.strip():
                continue        # never a clean-looking "0 findings" for an answer that is not there
        try:
            _ev = F.analyze(_text, repo, _named_for_binding, skip=[out_dir, original_brief], planted=[
                c["text"] for c in _graded.get(_r["seat"], challenges.get(_r["seat"])) or []])
        except Exception as e:  # noqa: BLE001 -- an analysis bug must not cost the round its answers
            _r["evidence"] = {"error": repr(e)}
            continue
        _r["evidence"] = _evidence_row(_ev)
        O.put_json(out_dir, os.path.basename(_md)[:-len(".md")] + ".findings.json", _ev, _rid_files)

    label = roster_label(meta)
    if probe_refusals:
        label += "  (%d seat(s) attempted; %d failed the pre-round probe: %s)" % (
            attempted, len(probe_refusals), ", ".join(probe_refusals))
    manifest = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "label": label,
        "seats_attempted": attempted,
        "probe_refusals": probe_refusals,
        "complete": meta["complete"],
        "unanswered_requested": meta.get("unanswered_requested"),
        # A HASH, never the token: every seat's token is keyed on it, and ROUND.json sits in
        # --out-dir, which slower seats of the next run (or of a resume) can read.
        "nonce_sha256": meta["nonce_sha256"],
        "brief": kept_brief,
        "brief_source": original_brief,
        # What each seat could read, from its argv and config (see read_preflight).
        "read_check": read_check,
        "requested_providers": meta.get("requested_providers", 3),
        "answered_providers": meta.get("answered_providers", []),
        # Present only when a resumed row had to be corrected against the checkpoint. A
        # field that is always populated says nothing when it is populated.
        "reconciled": reconciled or None,
        # Only present when the archiver could not clear something: a reader of ROUND.json
        # alone must be able to learn that this directory holds files from another round.
        "stale_files": [n for n, _e in stale_files] or None,
        # Files the brief names that no planted line came from: their reading is unproven (exit 6).
        "named_not_checked": meta.get("named_not_checked"),
        "seats": [{k: r.get(k) for k in
                   ("seat", "provider", "display", "verdict", "reason", "rc", "seconds",
                    "chars", "challenge_coverage", "substituted_for", "recovery_attempted", "plan_file",
                    "challenge", "challenge_analysis", "structured", "narration_opener",
                    "stderr_warning", "exit_warning", "stream_errors", "proof",
                    "plan_file_warning",
                    "attempts", "first_attempt_verdict", "served_provider", "resumed",
                    "evidence", "model", "effort", "served", "effort_warning",
                    "cli_version")}
                  for r in results],
        "probes": meta.get("probes", []),
        "caller": (cfg.get("_caller") or {}).get("key", "unknown"),
        "caller_model": (cfg.get("_caller") or {}).get("model") or None,
        "caller_detected_by": (cfg.get("_caller") or {}).get("how", "not detected"),
        "labels": same_model_label(cfg, (cfg.get("_caller") or {}).get("key", "unknown"),
                                   [r.get("seat") for r in results]) + (
            ["AUTH-CHECKED-ONLY probe for %s (login checked, the model was not called before the round)"
             % ", ".join(p.get("seat") for p in meta.get("probes", []) if p.get("auth_checked_only"))]
            if any(p.get("auth_checked_only") for p in meta.get("probes", [])) else []),
        "consult_version": __version__,
        "config_hash": cfg.get("_hash"),
        # SIDE ANALYSIS ONLY (user decision 2026-09-24): which seats would have counted had a
        # real line quoted at the wrong number been forgiven. Never feeds label or complete.
        "sensitivity": CA.sensitivity(results),
        # The evidence rule that labelled this round (always on since 1.2), so a reader of an
        # old ROUND.json knows which rule and labels applied.
        "evidence_policy": _ev_policy,
    }
    O.put_json(out_dir, "ROUND.json", manifest, _rid_files)
    for r in results:
        log_event("seat", seat=r.get("seat"), provider=r.get("provider"),
                  verdict=r.get("verdict"), seconds=r.get("seconds"), chars=r.get("chars"),
                  substituted_for=r.get("substituted_for"))
    log_event("round", complete=manifest["complete"], seats=len(results),
              answered_providers=manifest.get("answered_providers"),
              caller=manifest.get("caller"))
    return manifest, results


# ----------------------------------------------------------------------------------- cli

def _print_roster(roster, meta):
    print(roster_label(meta))
    for e in roster:
        sub = ("  (substituted for %s)" % e["substituted_for"]) if e.get("substituted_for") else ""
        print("  %-12s %-10s %s%s" % (e["seat"], e["provider"], e["display"], sub))
    for p in meta.get("probes", []):
        if not p.get("ok", False):
            print("  x %-12s %-14s %s" % (p.get("seat") or p.get("asked"),
                                          p.get("verdict") or p.get("status"),
                                          p.get("reason") or p.get("note", "")))


def _seat_list(values):
    out = []
    for v in values or []:
        out += [s.strip() for s in v.split(",") if s.strip()]
    return out


def _consent_gate(cfg, names, out_dir, a):
    """Record consent given on the command line, then report what is still missing.
    Returns the names still lacking consent (empty = go)."""
    allow = {resolve_alias(cfg, n) or n for n in _seat_list(getattr(a, "allow_seat", None))}
    if getattr(a, "yes", False):
        allow |= set(names)
    # A seat named in --allow-seat is approved even when the round did not ask for it: that
    # is how a substitute is approved ahead of time.
    names = list(names) + sorted(n for n in allow if n in cfg["seats"] and n not in names)
    grant = [n for n in names if n in allow and not consented(cfg, n)]
    if grant:
        print(disclosure(cfg, grant, out_dir))
        record_consent(cfg, grant)
        print("consult: consent recorded for %s" % ", ".join(grant))
    return [n for n in names if not consented(cfg, n)]


_YES_LOCK = threading.Lock()


def _with_yes(cfg, start, yes):
    """Run `start()`; with --yes, approve each seat a ConsentNeeded names and start again.

    EVERY SUBSTITUTE THE ROUND NEEDS, not only the first (round 3): two tries stopped at the
    second unapproved rung when the first approved substitute then failed its probe. Ends
    when no new seat is named: a seat approved here and still refused (an environment that
    cannot be built) raises, never loops."""
    approved = set()
    while True:
        try:
            return start()
        except ConsentNeeded as e:
            new = [n for n in e.names if n not in approved]
            if not yes or not new:
                raise
            # ALWAYS SHOWN BEFORE IT IS RECORDED. A debate approved its substitutes without a word
            # (plan review 2026-12-23). One at a time: a debate's seats run side by side.
            with _YES_LOCK:
                ask = [n for n in new if not consented(cfg, n)]
                if ask:
                    print(disclosure(cfg, ask, e.out_dir, e.extra_dirs))
                    record_consent(cfg, ask)
                    print("consult: consent recorded for %s (--yes); starting the round"
                          % ", ".join(ask))
            approved |= set(new)


def _print_consent_needed(cfg, names, out_dir, extra_dirs=()):
    print("consult: NOT STARTED -- CONSENT NEEDED. No brief was sent, and nothing at all was "
          "sent to the seats named below.")
    print(disclosure(cfg, names, out_dir, extra_dirs))
    # Said here, not only in SKILL.md: this text is what an agent reads at the moment it decides.
    # One read "to agree, re-run with ..." and agreed itself (a run with nobody to ask, 2026-12-20).
    print("consult: STOP AND ASK THE USER. Only the user can agree; a request for a second "
          "opinion is not consent. If you cannot ask in this run, end it here and show the user "
          "the text above.")
    print("consult: only after the user says yes, re-run with %s." % " ".join(
        "--allow-seat %s" % n for n in names))
    # --yes also approves the seats a round falls back to; a yes to the seats above is not that.
    subs = []
    for n in names:
        subs += [s for s in ladder(cfg, n)[0] if s in cfg["seats"] and s not in subs
                 and s not in names and not consented(cfg, s)]
    if subs:
        print("consult: --yes would also approve the substitutes a round may fall back to (%s): "
              "use it only if the user agreed to those too." % ", ".join(subs))


# --------------------------------------------------------------------------------- debate

def make_debate_asker(cfg, out_dir, repo=None, yes=False, resume=False, run_id=None):
    """The bridge between the debate engine and real seats. Each label is one consult round of
    one seat (fresh context, the full false-green gate, its own nonce and challenge), run in
    parallel. With `resume`, an answer already on disk for the very same brief is reused."""
    import hashlib as _hd

    def ask(stage, briefs, label_seat, effort):
        root = os.path.join(out_dir, "rounds", stage)
        os.makedirs(root, exist_ok=True)
        results = {}

        def one(label):
            seat = label_seat[label]
            brief = O.put(root, "brief-%s.md" % label, briefs[label], run_id)
            bsha = _hd.sha256(briefs[label].encode("utf-8")).hexdigest()
            cache = os.path.join(root, "result-%s.json" % label)
            if resume:
                old = _read_json(cache, {})
                if old.get("brief_sha256") == bsha and old.get("ok"):
                    results[label] = dict(old, resumed=True)
                    return
            c2 = dict(cfg)
            c2["reframe"] = False
            c2["brief_check"] = False
            if effort:
                c2["effort"] = dict(cfg.get("effort") or {})
                c2["effort"][seat] = effort
                # The judge's own level outranks a bare --effort meant for the debaters.
                c2["_effort_override"] = {seat: effort}
            res = {"ok": False, "text": "", "seat": seat,
                   "provider": cfg["seats"][seat].get("provider"), "reason": ""}
            try:
                _m, rs = _with_yes(cfg, lambda: run_round(
                    c2, brief, os.path.join(root, label), requested=[seat], repo=repo,
                    evidence_brief_by="debate"), yes)
                r = next((x for x in rs if x.get("verdict") == V.OK), rs[0] if rs else None)
                if r is None:
                    res["reason"] = "no seat answered"
                else:
                    res.update(ok=r.get("verdict") == V.OK, text=r.get("text") or "",
                               seat=r.get("seat") or seat,
                               provider=r.get("provider") or res["provider"],
                               reason=("%s: %s" % (r.get("verdict"), r.get("reason") or "")).strip(": "))
            except ConsentNeeded as e:
                res["reason"] = "consent needed for %s" % ", ".join(e.names)
            except SeatAuthNotReady as e:
                res["reason"] = "login needed: %s" % "; ".join(
                    "%s %s" % (b["seat"], b["reason"]) for b in e.blocked)
            except Exception as e:  # noqa: BLE001 -- a failed seat blocks its claims, never resolves them
                res["reason"] = "%s: %s" % (type(e).__name__, e)
            res["brief_sha256"] = bsha
            O.put_json(root, os.path.basename(cache), res, run_id)
            results[label] = res

        threads = [threading.Thread(target=one, args=(lbl,), daemon=True) for lbl in briefs]
        for t in threads:
            t.start()
        try:
            for t in threads:
                while t.is_alive():
                    t.join(0.5)
        except BaseException:
            kill_live_seats()
            raise
        return results
    return ask


def _debate_cmd(cfg, a):
    import debate as D
    try:
        dcfg = D.debate_config(cfg)
        frame = D.load_frame(a.frame)
        evidence = D.load_evidence(a.evidence, dcfg["max_evidence_chars"])
        judge_seat = cfg["seats"][dcfg["judge"]]
        effort_argv(judge_seat, dcfg["judge"], spec="",
                    config_effort={dcfg["judge"]: dcfg["judge_effort"]})
    except (D.FrameError, ValueError) as e:
        print("consult: DEBATE NOT STARTED -- %s" % e)
        print("consult: no seat was contacted.")
        return 3
    _why = _effort_gate(cfg, debate_effort_names(dcfg), getattr(a, "effort", None))
    if _why:
        print("consult: DEBATE NOT STARTED -- %s (the judge runs at debate.judge_effort)." % _why)
        print("consult: no seat was contacted.")
        return 3
    os.makedirs(a.out_dir, exist_ok=True)
    try:
        refuse_foreign(a.out_dir, lambda n: n.lower() == "stage1-brief.md" if a.dry_run
                       else bool(D.OUTPUT_NAME.match(n)))
        _inner = os.path.join(a.out_dir, "rounds")
        for _d in [] if a.dry_run or not os.path.isdir(_inner) else sorted(os.listdir(_inner)):
            refuse_foreign(os.path.join(_inner, _d), lambda n: bool(re.match(r"(?i)(brief|result)-[A-Z]\.(md|json)$", n)))
    except RoundPreconditionError as e:
        print("consult: DEBATE NOT STARTED -- %s" % e)
        print("consult: no seat was contacted.")
        return 3
    names = list(dcfg["debaters"]) + [dcfg["judge"]] + (
        [dcfg["guard_judge"]] if dcfg["guard_judge"] else [])
    names = list(dict.fromkeys(names))
    print("consult debate: debaters %s; judge %s at %s effort; guard judge %s; at most %d "
          "debate round(s)." % (", ".join(dcfg["debaters"]), dcfg["judge"],
                                dcfg["judge_effort"], dcfg["guard_judge"] or "none",
                                dcfg["max_rounds"]))
    print("consult debate: COST -- at most %d answer calls (%d debaters x %d stage(s) + judge%s), "
          "plus one short liveness check per seat per stage. Claims settled early use fewer."
          % (D.max_calls(dcfg), len(dcfg["debaters"]), 1 + dcfg["max_rounds"],
             " + guard judge" if dcfg["guard_judge"] else ""))
    _jw = judge_effort_warning(dcfg, os.environ.get("CONSULT_EFFORT", ""),
                               getattr(a, "effort", None) or "")
    if _jw:
        print("consult debate: WARNING %s" % _jw)
    if a.dry_run:
        path = O.put(a.out_dir, "stage1-brief.md", D.stage1_brief(frame, evidence, dcfg))
        print("consult debate: DRY RUN -- nothing sent. First-round brief: %s" % path)
        return 0
    missing = _consent_gate(cfg, names, a.out_dir, a)
    if missing:
        _print_consent_needed(cfg, missing, a.out_dir)
        return 5
    run_id = None
    if a.resume:
        prev = _read_json(os.path.join(a.out_dir, "debate.json"), {})
        run_id = prev.get("run_id")
        if run_id:
            print("consult debate: --resume -- run %s; answers to unchanged briefs are reused"
                  % run_id)
    run_id = run_id or uuid.uuid4().hex[:12]
    asker = make_debate_asker(cfg, a.out_dir, repo=a.repo, yes=a.yes, resume=a.resume, run_id=run_id)
    seat_provider = {n: s.get("provider") for n, s in cfg["seats"].items()
                     if isinstance(s, dict)}
    rec = D.run_debate(frame, evidence, dcfg, asker, a.out_dir, seat_provider, STATE_DIR,
                       run_id=run_id)
    log_event("debate", run_id=rec["run_id"],
              outcomes={k: v["outcome"] for k, v in rec["claims"].items()})
    print("")
    for cid, c in rec["claims"].items():
        print("  %-10s %-20s %s" % (cid, c["outcome"], c.get("verdict") or "--"))
    need = [cid for cid, c in rec["claims"].items() if c["outcome"] in D.NEEDS_PERSON]
    blocked = [cid for cid, c in rec["claims"].items() if c["outcome"] == D.BLOCKED]
    print("\nconsult debate: report %s" % os.path.join(a.out_dir, "REPORT.md"))
    if need:
        print("consult debate: %d claim(s) need a person's decision: %s" % (len(need), ", ".join(need)))
    if blocked:
        print("consult debate: INCOMPLETE -- %d claim(s) blocked (a seat gave no valid answer): "
              "%s. Re-run with --resume." % (len(blocked), ", ".join(blocked)))
        return 2
    return 0


def _debate_decide_cmd(a):
    import debate as D
    try:
        row, rec = D.record_decision(a.out_dir, a.claim, a.verdict, a.note or "")
    except (D.FrameError, OSError, ValueError, KeyError) as e:
        print("consult: DECISION NOT RECORDED -- %s" % e)
        return 3
    D.ledger_append(STATE_DIR, D.decision_ledger_rows(rec, row))
    print("consult: recorded %s = %s (version %d), bound to the evidence hashes of run %s"
          % (row["claim"], row["verdict"], row["version"], row["run_id"]))
    return 0


def ran_line(row):
    """'model sonnet, effort high (from --effort)' -- what a seat ran as, in one phrase; Codex's
    own report is added when it was read back."""
    eff = row.get("effort") or {}
    out = "model %s, effort %s" % (row.get("model") or "unknown", eff.get("level") or "unstated")
    if eff.get("source"):
        out += " (from %s)" % eff["source"]
    sv = row.get("served") or {}
    if sv:
        out += "; the tool reports model %s, effort %s" % (sv.get("model", "?"), sv.get("effort", "?"))
    if row.get("cli_version"):
        out += "; tool version %s" % row["cli_version"]
    if row.get("effort_warning"):
        out += "; WARNING %s" % row["effort_warning"]
    return out


EFFORT_HELP = ("reasoning effort for every seat (low, medium, high, xhigh, max, or default for each "
               "tool's own), or per seat: sonnet=xhigh,sol=high. Required unless CONSULT_EFFORT or "
               "the config's effort object states one for every seat")


def debate_effort_names(dcfg):
    """The seats a debate asks at a stated effort it does not set itself: the debaters and the
    guard judge (the judge runs at debate.judge_effort). Review 2026-12-20, finding 3: a guard
    judge outside the debaters escaped the gate."""
    names = list(dcfg["debaters"]) + ([dcfg["guard_judge"]] if dcfg.get("guard_judge") else [])
    return [n for n in dict.fromkeys(names) if n != dcfg.get("judge")]


def judge_effort_warning(dcfg, env_spec, cli_spec):
    """The warning when CONSULT_EFFORT or --effort names the judge: the judge keeps
    debate.judge_effort, so that level is not used (review 2026-12-20, finding 4: the old text
    said the opposite)."""
    named = [lbl for lbl, spec in (("CONSULT_EFFORT", env_spec), ("--effort", cli_spec))
             if "%s=" % dcfg["judge"] in (spec or "").replace(" ", "")]
    if not named:
        return None
    return ("%s names the judge seat %s; the judge runs at debate.judge_effort (%s), not at "
            "that level" % (" and ".join(named), dcfg["judge"], dcfg.get("judge_effort")))


def _effort_spec_problems(cfg, spec, label):
    """A spec key that names no seat, or an empty level, is a typo that would otherwise be
    silently ignored (review 2026-12-20, finding 7)."""
    for part in (spec or "").replace(" ", "").split(","):
        if not part:
            continue
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        if not v:
            return "%s gives %s no level (%r)" % (label, k or "a seat", part)
        if k != "*" and (resolve_alias(cfg, k) or k) not in cfg["seats"]:
            return "%s names %r, which is no seat or alias here" % (label, k)
    return None


def _effort_gate(cfg, names, spec):
    """None when every seat in `names` has a valid stated effort, else the reason to print.
    A round never runs at an effort nobody chose (owner, 1.2)."""
    for _lbl, _sp in (("--effort", spec), ("CONSULT_EFFORT", os.environ.get("CONSULT_EFFORT", ""))):
        _bad = _effort_spec_problems(cfg, _sp, _lbl)
        if _bad:
            return _bad
    _conf = cfg.get("effort") if isinstance(cfg.get("effort"), dict) else {}
    _bad = _effort_spec_problems(cfg, ",".join("%s=%s" % (k, v) for k, v in _conf.items()
                                              if not str(k).startswith("_")), "config 'effort'")
    if _bad:
        return _bad
    names = [n for n in names if n in cfg["seats"]]
    miss = missing_effort(cfg, names, cli_spec=spec)
    if miss:
        return ("no effort level stated for %s. Pass --effort <level> (low, medium, high, xhigh, "
                "max, or default for each tool's own), or per seat --effort %s=<level>; or set "
                "CONSULT_EFFORT or the config's effort object" % (", ".join(miss), miss[0]))
    for n in names:
        lvl, src = effort_for(cfg, n, cli_spec=spec)
        try:
            effort_argv(cfg["seats"][n], n, level=lvl)
        except ValueError as e:
            return "%s (from %s)" % (e, src)
    return None


def main(argv=None):
    try:
        return _main(argv)
    except (ConsentFileBusy, StateFileHeld) as e:
        print("consult: NOT STARTED -- %s. No brief was sent; run it again." % e)
        return 3


def _main(argv=None):
    ap = argparse.ArgumentParser(prog="consult")
    ap.add_argument("--version", action="version", version="consult %s" % __version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    TIER_HELP = ("how many models look at the work, COUNTING THE CALLING SESSION AS ONE: "
                 "2 = + one other model (default), 3 = + two other models. Which ones is "
                 "decided by caller_map in the config, from the caller's model.")
    CALLER_HELP = ("the model of the session calling consult (opus, sonnet, sol, a model id, ...). "
                   "Default: $CONSULT_CALLER, else detected from the agent's environment "
                   "(family only), else unknown -- and the round says so.")

    def caller_args(p):
        p.add_argument("--caller", "--session-model", dest="caller", help=CALLER_HELP)

    def consent_args(p):
        p.add_argument("--allow-seat", action="append", metavar="SEAT",
                       help="agree that SEAT may receive briefs (repeatable or comma-separated); "
                            "remembered")
        p.add_argument("--yes", action="store_true",
                       help="agree for every seat this command would send the brief to")

    p = sub.add_parser("roster"); p.add_argument("--seats"); p.add_argument("--no-probe", action="store_true")
    p.add_argument("--substitute-auth", action="store_true",
                   help="let a seat with a login problem fall down the ladder (default: report it)")
    p.add_argument("--tier", type=int, help=TIER_HELP)
    caller_args(p)
    consent_args(p)
    p = sub.add_parser("probe"); p.add_argument("--seats")
    caller_args(p)
    consent_args(p)
    p = sub.add_parser("run")
    p.add_argument("--seat", required=True); p.add_argument("--brief", required=True)
    p.add_argument("--effort", help=EFFORT_HELP)
    p.add_argument("--out-dir", required=True); p.add_argument("--repo")
    p.add_argument("--nonce")
    caller_args(p)
    # Removed in 1.2 (the evidence rule is always on). Still parsed, so that passing it is
    # refused with the reason instead of failing as an unknown option or being ignored.
    p.add_argument("--no-evidence-clause", action="store_true", help=argparse.SUPPRESS)
    consent_args(p)
    p = sub.add_parser("round")
    p.add_argument("--brief", required=True); p.add_argument("--out-dir", required=True)
    p.add_argument("--effort", help=EFFORT_HELP)
    p.add_argument("--seats"); p.add_argument("--repo"); p.add_argument("--nonce")
    p.add_argument("--resume", action="store_true",
                   help="continue a round that was interrupted; keeps seats already answered")
    p.add_argument("--quick", action="store_true",
                   help="one seat only (same as the default tier 2)")
    p.add_argument("--tier", type=int, help=TIER_HELP)
    caller_args(p)
    consent_args(p)
    p.add_argument("--no-reframe", action="store_true",
                   help="do not append the reframe clause to a design-ish brief")
    # Removed in 1.2 (the evidence rule is always on). Still parsed, so that passing it is
    # refused with the reason instead of failing as an unknown option or being ignored.
    p.add_argument("--no-evidence-clause", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--no-brief-check", action="store_true",
                   help="skip the advisory brief-craft checklist printed before dispatch")
    p.add_argument("--substitute-auth", action="store_true",
                   help="let a seat with a login problem fall down the ladder instead of "
                        "stopping the round (default: stop and name the seat)")
    p = sub.add_parser("debate", help="evidence-bound debate between seats, a judge, and a "
                                      "report of what needs a person's decision")
    p.add_argument("--effort", help=EFFORT_HELP)
    p.add_argument("--frame", required=True,
                   help="JSON: question, optional context, claims [{id, text, options, stakes}]")
    p.add_argument("--evidence", action="append", required=True,
                   help="a UTF-8 text evidence file (repeatable); quotes are checked against it")
    p.add_argument("--out-dir", required=True); p.add_argument("--repo")
    p.add_argument("--resume", action="store_true",
                   help="reuse answers already given to unchanged briefs in --out-dir")
    p.add_argument("--dry-run", action="store_true",
                   help="state the cost and write the first-round brief; send nothing")
    caller_args(p)
    consent_args(p)
    p = sub.add_parser("debate-decide", help="record a person's decision on a debated claim")
    p.add_argument("--out-dir", required=True); p.add_argument("--claim", required=True)
    p.add_argument("--verdict", required=True); p.add_argument("--note")
    sub.add_parser("health")
    sub.add_parser("config", help="show which config files are in force and the merged result")

    a = ap.parse_args(argv)
    cfg = load_seats()
    if getattr(a, "no_evidence_clause", False):
        # (A config file cannot turn it off either: consult_config refuses the key by name.)
        how = "--no-evidence-clause"
        print("consult: NOT STARTED -- %s was removed in 1.2: the evidence rule is always on for "
              "every consult. Each finding gives evidence (a '> ' quote, a Searched: line or a "
              "Check:) or says 'No evidence available: <why>' and is flagged OPINION; opinions are "
              "kept, never dropped. Remove the setting and re-run. Nothing was sent." % how)
        return 2
    seats = [s.strip() for s in a.seats.split(",")] if getattr(a, "seats", None) else None
    caller, caller_how = detect_caller(getattr(a, "caller", None))
    # The id as the caller gave it: a free model has no `caller_map` key, only its own id.
    caller_model = (getattr(a, "caller", None) or os.environ.get("CONSULT_CALLER")
                    or os.environ.get("CONSULT_SESSION_MODEL") or "")
    cfg["_caller"] = {"key": caller, "how": caller_how, "model": caller_model}
    avoid_caller_model(cfg, caller_model)
    cfg["_effort_spec"] = getattr(a, "effort", None)
    if getattr(a, "tier", None) is not None:
        if seats:
            raise SystemExit("consult: give --seats OR --tier, not both")
        seats = roster_for_tier(cfg, a.tier, caller)

    if a.cmd == "health":
        print(json.dumps(load_health(), indent=2))
        return 0

    if a.cmd == "debate":
        return _debate_cmd(cfg, a)

    if a.cmd == "debate-decide":
        return _debate_decide_cmd(a)

    if a.cmd == "config":
        print("config files, in merge order:")
        for s in cfg.get("_sources", []):
            print("  %s" % s)
        print("state directory: %s" % STATE_DIR)
        print("config hash: %s" % cfg.get("_hash"))
        print(json.dumps({k: v for k, v in cfg.items() if not k.startswith("_")}, indent=2))
        return 0

    if a.cmd == "probe":
        named_only = set(cfg.get("named_only") or [])
        names = [resolve_alias(cfg, s) or s for s in
                 (seats or [n for n in cfg["seats"] if n not in named_only and not n.startswith("_")])]
        # A PROBE IS CONTACT: it sends a test line to the seat's provider. Same consent as a
        # round, asked before anything is sent.
        known = [n for n in names if n in cfg["seats"]]
        missing = _consent_gate(cfg, known, "(nothing is written: a probe sends one test line)", a)
        if missing:
            _print_consent_needed(cfg, missing, "(nothing is written: a probe sends one test line)")
            return 5
        bad = 0
        for n in names:
            if n not in cfg["seats"]:
                print("? %-12s unknown seat" % n); bad += 1; continue
            r = probe(cfg, n)
            extra = "  [auth checked only, no model call]" if r.get("auth_checked_only") else ""
            print("%s %-12s %-9s %6.1fs  %s%s"
                  % ("OK " if r["ok"] else "x  ", n, r["provider"], r["seconds"], r["reason"], extra))
            bad += 0 if r["ok"] else 1
        return 0 if bad == 0 else 1

    if a.cmd == "roster":
        if not a.no_probe:
            _consent_gate(cfg, [k for k in (resolve_alias(cfg, x) or x for x in (seats or [])) if k in cfg["seats"]], "(nothing is written: a probe sends one test line)", a)
        roster, meta = build_roster(cfg, seats, probe_seats=not a.no_probe,
                                    substitute_auth=a.substitute_auth,
                                    may_contact=(None if a.no_probe
                                                 else (lambda n: consented(cfg, n))))
        if meta.get("needs_consent"):
            _print_consent_needed(cfg, meta["needs_consent"],
                                  "(nothing is written: a probe sends one test line)")
            return 5
        print("caller: %s (%s)" % (caller, caller_how))
        _print_roster(roster, meta)
        for lab in same_model_label(cfg, caller, [e["seat"] for e in roster]):
            print("  ! %s" % lab)
        return 4 if meta.get("auth_blocked") else 0

    if a.cmd == "run":
        key = resolve_alias(cfg, a.seat)
        if not key:
            sys.exit("consult: unknown seat %r" % a.seat)
        _why = _effort_gate(cfg, [key], a.effort)
        if _why:
            print("consult: NOT STARTED -- %s. Nothing was sent." % _why)
            return 3
        _lvl, _src = effort_for(cfg, key, cli_spec=a.effort)
        os.makedirs(a.out_dir, exist_ok=True)
        if _consent_gate(cfg, [key], a.out_dir, a):
            _print_consent_needed(cfg, [key], a.out_dir)
            return 5
        nonce = a.nonce or ("CONSULT-%s" % uuid.uuid4().hex.upper())
        try:
            safe_brief, _inside = secure_brief(a.brief, a.out_dir)
        except RoundPreconditionError as e:
            print("consult: NOT STARTED -- %s" % e)
            print("consult: no seat was dispatched; this is not a model or quota failure.")
            return 3
        _mine = ("%s.md" % key, "%s.findings.json" % key)
        try:
            refuse_foreign(a.out_dir, lambda n: n.lower() in _mine)
        except RoundPreconditionError as e:
            print("consult: NOT STARTED -- %s. Nothing was sent." % e)
            return 3
        _run_id = uuid.uuid4().hex
        _before = [n for n in O.listed(a.out_dir) if n in _mine]
        _kept, _ = O.archive(a.out_dir, _before)
        if _kept:       # the previous answer of this seat is kept, not written over
            print("consult: the previous answer of %s was moved to %s" % (key, _kept))
        print(F.policy_line())
        F.ensure_evidence_clause(safe_brief)
        # THE SAME PROOF OF READING AS A ROUND (round 8): without a planted quote, an answer
        # with the token and no sign of the code passed as OK.
        challenge = []
        with io.open(safe_brief, encoding="utf-8", errors="replace") as _bf:
            _btext = _bf.read()     # also without --repo: the exit-6 check below reads it
        if a.repo:
            challenge = build_challenge(a.repo, seat_nonce(nonce, "challenge:" + key),
                                        count=challenge_count(brief_named_paths(_btext, a.repo), a.repo),
                                        named=brief_named_paths(_btext, a.repo),
                                        avoid_text=V._norm_quote(_btext))
            print("consult: planted %d verbatim-quote challenge(s)" % len(challenge)
                  if challenge else "consult: NO challenge planted -- the token proves the "
                  "brief was read, not the code")
        _shown = list(challenge)

        def _redraw(att, prev):
            # A retry gets lines neither attempt has been shown (see run_round).
            _shown.extend(prev or [])
            new = build_challenge(a.repo, seat_nonce(nonce, "challenge:attempt:%d:%s" % (att, key)),
                                  count=challenge_count(brief_named_paths(_btext, a.repo), a.repo), named=brief_named_paths(_btext, a.repo),
                                  exclude=[(c["file"], c["line"]) for c in _shown],
                                  avoid_text="\n".join([V._norm_quote(_btext)]
                                                       + [V._norm_quote(c["text"]) for c in _shown]))
            _shown.extend(new)
            return new or None
        _ver = note_cli_versions(cfg, [key]).get(key)
        try:
            r = run_seat(cfg, key, safe_brief, nonce, repo=a.repo, challenge=challenge,
                         redraw=_redraw if challenge else None, effort=_lvl, effort_source=_src)
        except ProjectConfigRefused as e:
            print("consult: NOT SENT -- %s %s" % (key, e))
            return 3
        r["cli_version"] = _ver
        out = O.put(a.out_dir, "%s.md" % key, r["text"] or "", _run_id)
        print("%s %s  %s  %.1fs  %d chars -> %s"
              % ("OK " if r["verdict"] == V.OK else "x  ", key, r["verdict"],
                 r["seconds"], r.get("chars", 0), out))
        print("   ran: %s" % ran_line(r))
        for lab in same_model_label(cfg, caller, [key]):
            print("   ! %s" % lab)
        if r.get("challenge_coverage") == "insufficient":
            print("   WARNING insufficient challenge coverage: one planted quote")
        if r["verdict"] != V.OK:
            print("   reason: %s" % r["reason"])
        else:
            with io.open(safe_brief, encoding="utf-8", errors="replace") as _bf:
                _named = brief_named_paths(_bf.read(), a.repo)
            _ev = F.analyze(r["text"] or "", a.repo, _named, skip=[a.out_dir, a.brief], planted=[
                c["text"] for c in r.get("challenge_used", challenge) or []])
            O.put_json(a.out_dir, "%s.findings.json" % key, _ev, _run_id)
            print("   evidence: %s" % F.summary_line(_ev))
        if r["verdict"] != V.OK:
            return 1
        _unchecked = named_not_checked(brief_named_paths(_btext, a.repo), a.repo,
                                       r.get("challenge_used", challenge))
        if _unchecked:
            print("consult: NOT PROVEN READ -- no line could be planted from %s, so reading it is "
                  "not checked (exit 6; the answer is kept)" % ", ".join(_unchecked))
            return 6
        return 0

    if a.cmd == "round":
        cfg["brief_check"] = not getattr(a, "no_brief_check", False)
        cfg["reframe"] = not getattr(a, "no_reframe", False)
        cfg["substitute_auth"] = getattr(a, "substitute_auth", False)
        if getattr(a, "quick", False) and not seats:
            seats = roster_for_tier(cfg, 2, caller)[:1]
            print("consult: --quick -- ONE seat (%s). Ask for --tier 3 when a published number "
                  "rides on it." % seats[0])
        elif not seats:
            seats = roster_for_tier(cfg, 2, caller)
            print("consult: tier 2 -- caller %s (%s) -> seat %s" % (caller, caller_how, seats[0]))
        for lab in same_model_label(cfg, caller, [resolve_alias(cfg, s) or s for s in seats]):
            print("consult: ! %s" % lab)
        _why = _effort_gate(cfg, [resolve_alias(cfg, s) or s for s in seats], a.effort)
        if _why:
            print("consult: ROUND NOT STARTED -- %s." % _why)
            print("consult: no seat was dispatched; this is not a model or quota failure.")
            return 3
        # Consent given on this command line is recorded before the round checks it; the
        # round itself checks again after substitution, when the real destinations are known.
        _consent_gate(cfg, [resolve_alias(cfg, s) or s for s in seats
                            if (resolve_alias(cfg, s) or s) in cfg["seats"]], a.out_dir, a)
        try:
            # --yes approves the seats this round turns out to need (each substitute
            # included), says where the brief will go, and starts the round again.
            manifest, _ = _with_yes(cfg, lambda: run_round(
                cfg, os.path.abspath(a.brief), a.out_dir, requested=seats, repo=a.repo,
                nonce=a.nonce, resume=getattr(a, "resume", False)), getattr(a, "yes", False))
        except ConsentNeeded as e:
            _print_consent_needed(cfg, e.names, e.out_dir, e.extra_dirs)
            return 5
        except RoundPreconditionError as e:
            # Round-level, and said so. The seats were never asked, so nothing here may look
            # like a vendor problem.
            print("consult: ROUND NOT STARTED -- %s" % e)
            print("consult: no seat was dispatched; this is not a model or quota failure.")
            return 3
        except SeatAuthNotReady as e:
            print("consult: ROUND NOT STARTED -- LOGIN NEEDED for %d requested seat(s):"
                  % len(e.blocked))
            for b in e.blocked:
                print("  x %-12s %s" % (b["seat"], b["reason"]))
            print("consult: not substituted, so the round you asked for is not silently "
                  "replaced. Log the seat in and re-run, or add --substitute-auth to fall back "
                  "on purpose.")
            return 4
        print(F.policy_line())
        print(manifest["label"])
        for lab in manifest.get("labels") or []:
            print("! %s" % lab)
        for s in manifest["seats"]:
            mark = "OK " if s["verdict"] == V.OK else "x  "
            sub_ = (" (sub for %s)" % s["substituted_for"]) if s.get("substituted_for") else ""
            print("%s %-12s %-9s %-14s %6.1fs %6d chars%s"
                  % (mark, s["seat"], s["provider"], s["verdict"],
                     s["seconds"] or 0, s["chars"] or 0, sub_))
            print("     ran: %s" % ran_line(s))
            if s["verdict"] != V.OK:
                print("     reason: %s" % s["reason"])
            elif (s.get("evidence") or {}).get("summary"):
                print("     evidence: %s" % s["evidence"]["summary"])
            elif (s.get("evidence") or {}).get("error"):
                print("     evidence: NOT LABELLED -- the labeller failed: %s"
                      % s["evidence"]["error"])
        if not manifest["complete"]:
            print("\nROUND INCOMPLETE: %d independent provider(s) reviewed this and the round "
                  "asked for %d. Refusals are recorded verbatim in the round directory; a seat "
                  "that could not run is never a skip."
                  % (len(manifest.get("answered_providers", [])),
                     manifest.get("requested_providers", 3)))
        if not manifest["complete"]:
            return 2
        if manifest.get("named_not_checked"):
            print("\nNOT PROVEN READ: no line could be planted from %s, so reading it is not "
                  "checked (exit 6; every answer is kept)" % ", ".join(manifest["named_not_checked"]))
            return 6
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
