#!/usr/bin/env python3
"""model-drift -- is any pinned model id superseded, retiring, or unknown?

Zero model tokens by default: it reads the vendors' own model lists, never asks a model.

  python model_drift.py                # check the seats in force (seats.json + your config)
  python model_drift.py --scan DIR     # ALSO list pinned model ids in text files under DIR
  python model_drift.py --self-test    # prove the check fires, and stays quiet when in sync
  python model_drift.py --probe-next   # ALSO PONG-test the next id of every codex seat (costs tokens)

Policy it checks:
  * Claude is reached by ALIAS (`opus`, `sonnet`, `haiku`) -- the CLI resolves it to the
    newest model, so a Claude release needs no edit. A dated Claude id is drift.
  * Other vendors have no "latest" alias. Their ids are pinned in ONE place (seats.json or your
    config), and this script says when a pinned id is superseded or retiring.
  * With --scan, a pinned non-Claude id in any other file under DIR is drift: it goes stale unseen.

Source: ~/.codex/models_cache.json (codex refreshes it; carries `upgrade` + retirement dates).
A source that cannot be read is reported UNCHECKED -- never as clean. Exit 0 = nothing to do,
1 = drift found, 2 = could not check (FATAL on empty input).

The cache lags releases: a codex version can serve a newer id than its models_cache.json lists,
so the cache check alone can say "ok" for a superseded id. `--probe-next` closes that hole: for a
pinned `gpt-X[.Y]-<name>` it PONG-tests `gpt-X.(Y+1)-<name>` and `gpt-(X+1)-<name>` with the seat's
own read-only codex argv, behind two controls (the pinned id must PONG, a bogus id must be
rejected). A newer id that PONGs is SUPERSEDED (exit 1); a probe that could not decide is
UNCHECKED (exit 2), never clean.
"""
import fnmatch
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SEATS = os.path.join(HERE, "..", "seats.json")
CODEX_CACHE = os.path.expanduser("~/.codex/models_cache.json")

# History, not live instructions: dated records are allowed to name what ran at the time.
SKIP_DIR = re.compile(r"(backups?|_?archive|__pycache__|\.git/|/node_modules/|/state/|/reports?/)", re.I)
SKIP_FILE = re.compile(r"(CHANGELOG|^test_|^state\.json$)", re.I)
# Top-level folders under a --scan root to skip (e.g. vendor-installed reference skills whose
# ids are example code, not a choice you made): CONSULT_DRIFT_SKIP="name1,name2".
VENDOR_SKILLS = {x.strip() for x in os.environ.get("CONSULT_DRIFT_SKIP", "").split(",") if x.strip()}
# A line carrying this marker is a dated MEASUREMENT (what an alias resolved to, what ran on a
# day) and is allowed to name an exact id.
OK_MARKER = "drift-ok"
TEXT_EXT = (".md", ".json", ".sh", ".ps1", ".py", ".yaml", ".yml", ".toml", ".txt")
PINNED = re.compile(r"\b(claude-(?:opus|sonnet|haiku|fable)-\d[\w.-]*|gpt-\d(?:\.\d)?-[a-z]+"
                    r"|gpt-\d\.\d\b|(?:cursor-)?grok-\d\.\d[\w-]*|gemini-\d\.\d[\w-]*)")


def version_key(model_id):
    """Integer parts, so 4.10 sorts above 4.7 (a float key got that backwards)."""
    nums = re.findall(r"\d+", model_id)
    return tuple(int(n) for n in nums[:3]) if nums else (0,)


def family(model_id):
    """'gpt-6.7-sol-fast' -> 'gpt|sol|fast'; 'gpt-6-sol' -> 'gpt|sol'."""
    m = model_id.lower().replace("cursor-", "")
    base = re.sub(r"[\d.]+", "#", m)
    parts = [p for p in base.split("-") if p and p != "#"]
    return "|".join(parts)


def codex_models(path=CODEX_CACHE):
    with io.open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    out = {}
    for m in data.get("models", []):
        out[m["slug"]] = {"visible": m.get("visibility") == "list",
                          "description": m.get("description") or "",
                          "upgrade": m.get("upgrade")}
    return out


def judge(seat, model_id, catalogue):
    """Return a list of problem strings for one pinned id against one vendor catalogue."""
    if not catalogue:
        return ["UNCHECKED %s: vendor model list is empty" % seat]
    probs = []
    info = catalogue.get(model_id)
    if info is None:
        # NOT drift on its own: measured 2026-09-24, codex 0.156 served `gpt-6-sol` (PONG) while
        # its models_cache.json (written by an older client build) did not list it. An unlisted
        # id is a question for a live probe, so it is reported as a NOTE, never as a failure.
        probs.append("NOTE-UNLISTED %s: %s is not in the vendor's model list -- confirm with "
                     "`consult.py probe --seats %s`" % (seat, model_id, seat))
    else:
        up = info.get("upgrade")
        if up:
            probs.append("RETIRING %s: %s -> vendor says use %s (%s)" % (
                seat, model_id, up.get("model"), up.get("retirement_at") or up.get("migration_markdown", "")))
        if re.match(r"(older|legacy|previous)\b", info.get("description", ""), re.I):
            probs.append("SUPERSEDED %s: vendor describes %s as %r" % (seat, model_id, info["description"]))
    fam = family(model_id)
    newer = sorted((c for c in catalogue if c != model_id and family(c) == fam
                    and version_key(c) > version_key(model_id)
                    and catalogue[c].get("visible", True)), key=version_key)
    if newer:
        probs.append("NEWER %s: %s has a newer same-family id: %s" % (seat, model_id, newer[-1]))
    return probs


def pinned_model(argv):
    for flag in ("--model", "-m"):
        if flag in argv and argv.index(flag) + 1 < len(argv):
            return argv[argv.index(flag) + 1]
    return None


def check_seats(cfg, catalogues):
    probs, lines = [], []
    for name, seat in sorted(cfg["seats"].items()):
        mid = pinned_model(seat.get("argv", []))
        cli = seat.get("cli")
        if cli == "claude":
            if mid and re.match(r"claude-", mid):
                probs.append("PINNED-CLAUDE %s: %s -- use the alias (opus/sonnet/haiku)" % (name, mid))
            lines.append("  %-11s claude alias %-22s auto-updates" % (name, mid))
            continue
        cat = catalogues.get(cli)
        if cat is None:
            lines.append("  %-11s %-12s %-22s not checked (no catalogue for this CLI)" % (name, cli, mid))
            continue
        p = judge(name, mid, cat)
        probs += p
        lines.append("  %-11s %-12s %-22s %s" % (name, cli, mid, "ok" if not p else "DRIFT"))
    return probs, lines


def _skipped(relpath, skip):
    """True when `relpath` (forward slashes, relative to the --scan root) matches a skip glob.
    A glob matches the path itself or any parent folder, so "*/lessons" drops a whole folder."""
    parts = relpath.split("/")
    for i in range(1, len(parts) + 1):
        sub = "/".join(parts[:i])
        if any(fnmatch.fnmatchcase(sub, g) for g in skip):
            return True
    return False


def skip_list(cfg):
    """The configured skip globs ("model_drift": {"skip": [...]}). A malformed list raises: a skip
    list that is silently ignored would report history files as live drift, or worse, a typo that
    is silently dropped would look like a clean scan."""
    block = cfg.get("model_drift") or {}
    if not isinstance(block, dict):
        raise ValueError("model_drift must be an object")
    skip = block.get("skip", [])
    if not isinstance(skip, list) or not all(isinstance(g, str) and g for g in skip):
        raise ValueError("model_drift.skip must be a list of non-empty glob strings, got %r" % (skip,))
    return skip


def scan_skills(root, skip=()):
    """Pinned model ids outside seats.json in live text files under `root`, minus `skip` globs."""
    hits = []
    for dp, dns, fns in os.walk(root):
        rel = dp.replace("\\", "/") + "/"
        relroot = os.path.relpath(dp, root).replace("\\", "/")
        top = relroot.split("/")[0]
        if SKIP_DIR.search(rel) or "/node_modules/" in rel or top in VENDOR_SKILLS \
                or (relroot != "." and _skipped(relroot, skip)):
            dns[:] = []
            continue
        for fn in fns:
            if not fn.endswith(TEXT_EXT) or SKIP_FILE.search(fn) or fn == "seats.json" \
                    or fn in ("model-drift.py", "model_drift.py"):
                continue
            relfile = fn if relroot == "." else relroot + "/" + fn
            if _skipped(relfile, skip):
                continue
            path = os.path.join(dp, fn)
            try:
                with io.open(path, encoding="utf-8", errors="replace") as fh:
                    for n, line in enumerate(fh, 1):
                        if OK_MARKER in line:
                            continue
                        for m in PINNED.findall(line):
                            hits.append((os.path.relpath(path, root).replace("\\", "/"), n, m))
            except OSError:
                continue
    return hits


# ---- --probe-next: a live check for a newer id the cache does not list yet ------------------
BOGUS_ID = "gpt-bogus-zz9"
MAX_HOPS = 4  # follow 6 -> 6.1 -> 6.2 ... at most this far in one run
REJECT = re.compile(r"not supported|does not exist|unknown model|model_not_found|invalid model", re.I)


def next_candidates(model_id):
    """'gpt-6-sol' -> ['gpt-6.1-sol', 'gpt-7-sol']; 'gpt-6.1-sol' -> ['gpt-6.2-sol', 'gpt-7-sol']."""
    m = re.match(r"^gpt-(\d+)(?:\.(\d+))?-([a-z][\w-]*)$", model_id or "")
    if not m:
        return []
    x, y, name = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    return ["gpt-%d.%d-%s" % (x, y + 1, name), "gpt-%d-%s" % (x + 1, name)]


def with_model(argv, model_id):
    out = list(argv)
    for flag in ("--model", "-m"):
        if flag in out and out.index(flag) + 1 < len(out):
            out[out.index(flag) + 1] = model_id
            return out
    return out + ["-m", model_id]


def codex_runner(argv, prompt, timeout=300, env=None, exe=None, seat=None):
    """One `codex exec ... -` with the prompt on STDIN (the seat's own form); (rc, stdout, stderr).

    Launched exactly as a round launches the seat (1.2, d-97b0aa / d-af8f67): `exe` is the binary
    consult's seat_binary resolved (path_hint included, the same as a round), and the start goes
    through consult.launch_seat, so a .cmd/.ps1 shim runs through PowerShell, a timeout stops the
    whole process tree, and the seat's working folder is a fresh scratch folder.

    `env` is the seat's own environment (consult.build_env): exactly what a round would give
    this seat, and nothing else from this process -- a check of the seat must not run under
    different credentials or settings than the seat itself."""
    import shutil
    import tempfile

    import consult
    if not exe:
        return 127, "", "%s not resolvable in bash OR PowerShell" % argv[0]
    cwd = tempfile.mkdtemp(prefix="consult-drift-")
    try:
        run_env = consult.env_for_cwd(seat or {}, dict(env or {}), cwd)
        out, err, rc, timed_out = consult.launch_seat([exe] + list(argv[1:]) + ["-"], cwd, timeout,
                                                      run_env, stdin_text=prompt)
    finally:
        shutil.rmtree(cwd, ignore_errors=True)
    if timed_out:
        return 124, out, (err + "\nTIMEOUT after %ss" % timeout).strip()
    return rc, out, err


def pong(runner, argv, model_id):
    """'PASS' only if rc 0, the `model: <id>` header names this id, AND the nonce is on STDOUT.
    Measured 2026-10-15: codex prints the header and echoes the prompt to stderr for ANY id, even
    a bogus one, so neither alone proves the model answered. 'REJECTED' = the vendor said the id
    is not supported. Anything else (timeout, auth, crash) = 'ERROR': undecided, not absent."""
    import random
    nonce = "PONG-%04d" % random.randint(1000, 9999)
    rc, out, err = runner(with_model(argv, model_id), "Reply with exactly: %s" % nonce)
    both = out + "\n" + err
    header = re.search(r"^model:\s*(\S+)\s*$", both, re.M)
    if rc == 0 and header and header.group(1) == model_id and nonce in out:
        return "PASS"
    if rc != 0 and REJECT.search(both):
        return "REJECTED"
    return "ERROR"


def probe_next(cfg, runner=None, consented=None):
    """(problems, lines). Clean only if both controls behaved (bogus id REJECTED, pinned id PASS)
    and every next candidate was positively REJECTED.

    `runner` defaults to codex_runner, one per seat. A caller-supplied runner is gated on consent
    like the default one (1.2, d-af8f67): whoever wrote the runner, a seat nobody approved is
    not probed. `consented(cfg, name)` defaults to consult's own consent record; only the
    offline self-test, whose fake runners send nothing, passes its own."""
    probs, lines = [], []
    seats = [(n, s) for n, s in sorted(cfg["seats"].items()) if s.get("cli") == "codex"]
    if not seats:
        return ["UNCHECKED probe-next: no codex seat in seats.json"], lines
    # EACH SEAT RUNS IN ITS OWN ENVIRONMENT, and only with consent. The probe sends a prompt
    # to the seat's provider, so it is contact like any round: a seat the user has not
    # approved is skipped, and a seat's environment (its keys, its config) is never lent
    # to another seat.
    runners = {}
    if runner is None or consented is None:
        import consult
        consult._ACTIVE["cfg"] = cfg
    may_contact = consented or consult.consented
    allowed = []
    import consult as _C
    for n, s_ in seats:
        # A seat a `forbidden` rule names is never contacted, here as in a round or `probe`.
        why = _C.forbidden_seat_reason(cfg, n)
        if why:
            probs.append("UNCHECKED %s: not probed -- a forbidden rule in the config names this route (%s)" % (n, why))
            continue
        if not may_contact(cfg, n):
            probs.append("UNCHECKED %s: not probed -- no consent recorded for this seat "
                         "(approve it first: consult.py probe --seats %s --allow-seat %s)" % (n, n, n))
            continue
        allowed.append((n, s_))
        if runner is None:
            exe, _how = consult.seat_binary(cfg, n)
            runners[n] = (lambda _env, _exe, _seat: (lambda a, p_, timeout=300: codex_runner(
                a, p_, timeout=timeout, env=_env, exe=_exe, seat=_seat)))(
                consult.build_env(s_, cfg), exe, s_)
        else:
            runners[n] = runner
    seats = allowed
    if not seats:
        return probs, lines
    argv0 = seats[0][1].get("probe_argv") or seats[0][1]["argv"]
    ctl = pong(runners[seats[0][0]], argv0, BOGUS_ID)
    if ctl != "REJECTED":
        return ["UNCHECKED probe-next: the bogus control %s came back %s (expected REJECTED) -- "
                "the probe cannot tell a real id from a fake one" % (BOGUS_ID, ctl)], lines
    lines.append("  control     %-22s REJECTED (as it must be)" % BOGUS_ID)
    for name, seat in seats:
        runner = runners[name]
        argv = seat.get("probe_argv") or seat["argv"]
        pinned = pinned_model(argv)
        if not next_candidates(pinned):
            lines.append("  %-11s %-22s not probed (id is not of the form gpt-X[.Y]-name)" % (name, pinned))
            continue
        base = pong(runner, argv, pinned)
        if base != "PASS":
            probs.append("UNCHECKED %s: the pinned id %s itself came back %s -- cannot judge newer ids"
                         % (name, pinned, base))
            lines.append("  %-11s %-22s UNCHECKED" % (name, pinned))
            continue
        newest, undecided = pinned, []
        for _ in range(MAX_HOPS):
            found = None
            for cand in next_candidates(newest):
                r = pong(runner, argv, cand)
                if r == "PASS":
                    found = cand
                    break
                if r == "ERROR":
                    undecided.append(cand)
            if not found:
                break
            newest = found
        if newest != pinned:
            probs.append("SUPERSEDED %s: %s -> %s PONGs live (the models cache may not list it yet); "
                         "re-pin seats.json" % (name, pinned, newest))
            lines.append("  %-11s %-22s SUPERSEDED by %s" % (name, pinned, newest))
        elif undecided:
            probs.append("UNCHECKED %s: probe of %s errored (not a clean rejection)"
                         % (name, ", ".join(undecided)))
            lines.append("  %-11s %-22s UNCHECKED" % (name, pinned))
        else:
            lines.append("  %-11s %-22s PONG; newest (rejected: %s)"
                         % (name, pinned, ", ".join(next_candidates(pinned))))
    return probs, lines


def self_test():
    cat = {"gpt-6-sol": {"visible": True, "description": "Frontier", "upgrade": None},
           "gpt-5.6-sol": {"visible": True, "description": "Older coding model", "upgrade": None},
           "gpt-5.5": {"visible": True, "description": "Legacy",
                       "upgrade": {"model": "gpt-5.6-sol", "retirement_at": "2026-10-14"}}}
    fails = 0

    def expect(cond, msg):
        nonlocal fails
        print(("ok   " if cond else "FAIL ") + msg)
        fails += 0 if cond else 1
    expect(judge("s", "gpt-6-sol", cat) == [], "in-sync id is quiet (the negative control)")
    p = judge("s", "gpt-5.6-sol", cat)
    expect(any("NEWER" in x for x in p) and any("SUPERSEDED" in x for x in p),
           "superseded id fires NEWER and SUPERSEDED: %s" % p)
    expect(any("SUPERSEDED" in x for x in judge("s", "gpt-6-sol", {"gpt-6-sol": {
        "visible": True, "description": "Previous generation workhorse model.", "upgrade": None}})),
        "'Previous generation' (codex wording 2026-10-15) fires SUPERSEDED")
    expect(any("RETIRING" in x for x in judge("s", "gpt-5.5", cat)), "retiring id fires RETIRING")
    expect(any("NOTE-UNLISTED" in x for x in judge("s", "gpt-zz", cat)), "unlisted id is noted")
    expect(judge("s", "gpt-6-sol", {}) and "UNCHECKED" in judge("s", "gpt-6-sol", {})[0],
           "an EMPTY catalogue is UNCHECKED, never clean")
    g = {"gpt-6.7-sol": {"visible": True}, "gpt-6.8-sol-fast": {"visible": True}}
    expect(any("gpt-6.10-sol" in x for x in judge("g", "gpt-6.7-sol", {**g, "gpt-6.10-sol": {"visible": True}})),
           "6.10 is newer than 6.7 (integer, not float, version order)")
    expect(not any("fast" in x for x in judge("g", "gpt-6.7-sol", g)),
           "a -fast variant is a different family, not an upgrade")
    cfg = {"seats": {"h": {"cli": "claude", "argv": ["claude", "--model", "claude-haiku-4-5-20251001"]}}}
    expect(any("PINNED-CLAUDE" in x for x in check_seats(cfg, {})[0]), "a dated Claude id fires")

    # --probe-next, no network: a fake runner serving a fixed set of live ids. It mimics codex as
    # measured 2026-10-15: the `model:` header and the prompt echo go to stderr for ANY id.
    def fake(live, header_lies=False, broken=False):
        def run(argv, prompt):
            mid = pinned_model(argv)
            nonce = prompt.rsplit(" ", 1)[-1]
            err = "model: %s\nuser\n%s\n" % ("gpt-other" if header_lies else mid, prompt)
            if broken:
                return 1, "", err + "ERROR: 401 Unauthorized"
            if mid in live:
                return 0, nonce + "\n", err
            return 1, "", err + "ERROR: The '%s' model is not supported" % mid
        return run
    pcfg = {"seats": {"sol": {"cli": "codex", "argv": ["codex", "exec", "-m", "gpt-6-sol"]}}}

    def offline(_cfg, _name):   # the fakes above send nothing anywhere: no consent to ask for
        return True
    expect(next_candidates("gpt-6-sol") == ["gpt-6.1-sol", "gpt-7-sol"]
           and next_candidates("gpt-6.1-sol") == ["gpt-6.2-sol", "gpt-7-sol"],
           "next candidates: minor bump and major bump")
    p, _ = probe_next(pcfg, consented=offline, runner=fake({"gpt-6-sol", "gpt-6.1-sol"}))
    expect(any("SUPERSEDED" in x and "gpt-6.1-sol" in x for x in p),
           "an unlisted newer id that PONGs is SUPERSEDED (the 2026-10-15 cache-lag case): %s" % p)
    p, _ = probe_next(pcfg, consented=offline, runner=fake({"gpt-6-sol", "gpt-6.1-sol", "gpt-6.2-sol"}))
    expect(any("SUPERSEDED" in x and "gpt-6.2-sol" in x for x in p),
           "follows the chain to the NEWEST live id: %s" % p)
    p, _ = probe_next(pcfg, consented=offline, runner=fake({"gpt-6-sol"}))
    expect(p == [], "no newer id live -> quiet (the negative control): %s" % p)
    p, _ = probe_next(pcfg, consented=offline, runner=fake({"gpt-6-sol", "gpt-6.1-sol"}, broken=True))
    expect(bool(p) and all("UNCHECKED" in x for x in p),
           "a probe that cannot run is UNCHECKED, never clean: %s" % p)
    p, _ = probe_next(pcfg, consented=offline, runner=fake({"gpt-6-sol", "gpt-6.1-sol", BOGUS_ID}))
    expect(bool(p) and "UNCHECKED" in p[0], "a bogus id that 'PONGs' makes the probe UNCHECKED: %s" % p)
    p, _ = probe_next(pcfg, consented=offline, runner=fake({"gpt-6-sol", "gpt-6.1-sol"}, header_lies=True))
    expect(bool(p) and all("UNCHECKED" in x for x in p),
           "a reply under the wrong `model:` header does not count: %s" % p)
    def echo_only(argv, prompt):  # bogus rejected properly; every other id: rc 0, empty stdout
        rc, out, err = fake(set())(argv, prompt)
        return (rc, out, err) if pinned_model(argv) == BOGUS_ID else (0, "", err.split("ERROR")[0])
    p, _ = probe_next(pcfg, echo_only, consented=offline)
    expect(bool(p) and "gpt-6-sol itself came back ERROR" in p[0],
           "the nonce echoed in the stderr prompt is not a reply: %s" % p)
    print("%d failure(s)" % fails)
    return 1 if fails else 0


def scan_roots(argv):
    """Folders named by --scan DIR (repeatable). None by default: the check reads only the
    seats in force unless asked to look further."""
    roots = []
    for i, a in enumerate(argv):
        if a == "--scan":
            if i + 1 >= len(argv):
                raise SystemExit("model-drift: --scan needs a folder")
            roots.append(os.path.abspath(os.path.expanduser(argv[i + 1])))
        elif a.startswith("--scan="):
            roots.append(os.path.abspath(os.path.expanduser(a.split("=", 1)[1])))
    return roots


def main():
    if "--self-test" in sys.argv:
        return self_test()
    try:
        sys.path.insert(0, HERE)
        import consult_config
        cfg, _sources = consult_config.load()
    except Exception as e:  # noqa: BLE001 -- a config that cannot load is stated, not skipped
        print("model-drift: FATAL config could not be loaded: %s" % e)
        return 2
    if not cfg.get("seats"):
        print("model-drift: FATAL seats.json has no seats -- refusing to report clean")
        return 2
    catalogues, unchecked = {}, []
    try:
        catalogues["codex"] = codex_models()
    except Exception as e:  # noqa: BLE001 -- any read failure is UNCHECKED, stated
        unchecked.append("codex (%s)" % e)
    probs, lines = check_seats(cfg, catalogues)
    if "--probe-next" in sys.argv:
        pp, plines = probe_next(cfg)
        lines += ["model-drift: --probe-next (live PONG of the next ids; the cache lags releases)"] + plines
        unchecked += [p[len("UNCHECKED "):] for p in pp if p.startswith("UNCHECKED ")]
        probs += [p for p in pp if not p.startswith("UNCHECKED ")]
    notes = [p for p in probs if p.startswith("NOTE-")]
    probs = [p for p in probs if not p.startswith("NOTE-")]
    print("model-drift: seats.json")
    print("\n".join(lines))
    stray = []
    try:
        skip = skip_list(cfg)
    except ValueError as e:
        print("model-drift: FATAL config %s" % e)
        return 2
    for root in scan_roots(sys.argv):
        if not os.path.isdir(root):
            print("model-drift: FATAL --scan %s is not a folder" % root)
            return 2
        found = scan_skills(root, skip)
        print("model-drift: %d pinned model id(s) under %s outside seats.json" % (len(found), root))
        for f, n, m in found:
            print("  %s:%d  %s" % (f, n, m))
        stray += found
    for u in unchecked:
        print("UNCHECKED %s" % u)
    for p in notes + probs:
        print(p)
    if unchecked and not probs:
        return 2
    return 1 if (probs or stray) else 0


if __name__ == "__main__":
    sys.exit(main())
