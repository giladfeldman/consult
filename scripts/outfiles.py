"""What consult wrote in an --out-dir, and nothing else.

A round used to move EVERYTHING it found in --out-dir into `_archive-NN`: pointed at a project
folder, it moved the sources and `.git` (audit 2026-12-22). Now each file consult writes is listed
with its digest in `.consult-files.json` beside it, and only a listed file is ever moved or
replaced. A file consult did not write is left where it is; when its name is one consult needs,
nothing is sent and the user is told. Standard library only.
"""
import hashlib
import io
import json
import os
import threading
import time
import uuid

JOURNAL = ".consult-files.json"
_lock = threading.RLock()


class NotOurs(OSError):
    """A file consult did not write has the name consult was about to write."""

    def __init__(self, out_dir, names):
        self.out_dir, self.names = out_dir, sorted(names)
        super().__init__(
            "%s already holds %s, which consult did not write, or wrote before version 1.2.2 (which "
            "kept no list), so it will not touch it. Choose another --out-dir, or move it" % (out_dir, ", ".join(self.names)))


def patient(action, path, attempts=20):
    """`action()`, tried again for about 4 s while `path` is refused. Windows refuses a file that a virus
    scanner or a backup holds for a moment. That says nothing about what is in the file: taken for "empty"
    or "changed", it cost the entries already there (2026-12-24)."""
    for i in range(attempts):
        try:
            return action()
        except PermissionError:
            if i + 1 == attempts or os.path.isdir(path):
                raise
            time.sleep(0.02 * (i + 1))


def read_bytes(path):
    with io.open(path, "rb") as fh:
        return fh.read()


def sha256(path, attempts=20):
    try:
        return hashlib.sha256(patient(lambda: read_bytes(path), path, attempts)).hexdigest()
    except OSError:
        return None


def _json(path):
    try:
        with io.open(path, encoding="utf-8") as fh:
            got = json.load(fh)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _entries(out_dir):
    try:
        return sorted(os.listdir(out_dir))
    except OSError:
        return []


def _recorded(out_dir):
    """The list itself: {} when there is none, None when a file of that name is not one of ours."""
    path = os.path.join(out_dir, JOURNAL)
    if not os.path.lexists(path):
        return {}
    for i in range(25):
        try:
            with io.open(path, encoding="utf-8") as fh:
                got = json.load(fh)
            break
        except ValueError:
            return None
        except OSError:                     # held for a moment by another program: ours, not a stranger's
            if i == 24:
                raise
            threading.Event().wait(0.02 * (i + 1))
    got = got.get("files") if isinstance(got, dict) else None
    if not isinstance(got, dict):
        return None
    return {k: v for k, v in got.items() if isinstance(v, dict) and os.path.basename(k) == k}


def listed(out_dir):
    """{name: {"sha256", "run"}} of what consult wrote in `out_dir`. NOT GUESSED for a folder made
    before 1.2.2: working out from names and old manifests what was consult's took files that were
    not, and blanked an older debate (diff review 2026-12-23). Such a folder is left as it is."""
    return _recorded(out_dir) or {}


def _entry(files, name):
    want = os.path.normcase(name)
    return next((k for k in files if os.path.normcase(k) == want), None)


def foreign(out_dir, is_output):
    """Names in `out_dir` that `is_output(name)` says consult will write and that it did not."""
    files = listed(out_dir)
    return [n for n in _entries(out_dir) if is_output(n) and _entry(files, n) is None
            or n == JOURNAL and _recorded(out_dir) is None]


def replace(path, data):
    tmp = "%s.%s.tmp" % (path, uuid.uuid4().hex)
    try:
        with io.open(tmp, "xb") as fh:
            fh.write(data)
        for i in range(25):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:         # Windows: another process holds the target for a moment
                if i == 24:
                    raise
                threading.Event().wait(0.02 * (i + 1))
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _save(out_dir, files):
    if _recorded(out_dir) is None:
        raise NotOurs(out_dir, [JOURNAL])
    replace(os.path.join(out_dir, JOURNAL), json.dumps(
        {"what": "Files consult wrote here. It never moves or replaces any other file.", "files": files},
        indent=1, sort_keys=True).encode("utf-8"))


def archive(out_dir, names):
    """Move `names` into a new `_archive-NN` folder. -> (the folder or None, [(name, error)])."""
    names = [n for n in names if os.path.lexists(os.path.join(out_dir, n))]
    if not names:
        return None, []
    n = 1
    while True:                             # as many as it takes: running out must not mean overwriting
        dest = os.path.join(out_dir, "_archive-%02d" % n)
        try:
            os.makedirs(dest)
            break
        except FileExistsError:
            n += 1
    left = []
    for name in names:
        try:
            os.rename(os.path.join(out_dir, name), os.path.join(dest, name))
        except OSError as e:
            left.append((name, str(e)))
    return dest, left


def clear(out_dir, keep=()):
    """Archive what consult wrote here before. -> (folder, [(name, error)], [names left alone])."""
    with _lock:
        files = listed(out_dir)
        mine = [n for n in _entries(out_dir) if _entry(files, n) and n not in set(keep or ())]
        dest, left = archive(out_dir, mine)
        stuck = [n for n, _e in left]
        if mine:
            _save(out_dir, {k: v for k, v in files.items() if k in stuck or k in set(keep or ())})
        others = [n for n in _entries(out_dir) if n != JOURNAL and not n.startswith("_archive") and n not in stuck]
        return dest, left, others


def put(out_dir, name, data, run=None, log=print):
    """Write one of consult's own files; returns its path. A file there now is replaced only when it
    is the very one this run wrote. One from another run, or changed since, goes to `_archive-NN`
    first. One consult did not write (or that cannot be moved) stays, and consult's file is written
    beside it under another name: an answer already paid for is never lost over a name.
    `run=None`: any run's file is this one's."""
    data = data.encode("utf-8") if isinstance(data, str) else data
    with _lock:
        os.makedirs(out_dir, exist_ok=True)
        files = listed(out_dir)
        key, path = _entry(files, name), os.path.join(out_dir, name)
        if os.path.lexists(path):
            why = None if key else "consult did not write the %s that is there" % name
            changed = key and sha256(path) != files[key].get("sha256")
            if key and (changed or run is not None and files[key].get("run") != run):
                dest, left = archive(out_dir, [name])
                if left:
                    why = "%s could not be moved (%s)" % (name, left[0][1])
                elif changed:
                    log("consult: %s was changed since consult wrote it; your version is kept in %s" % (name, dest))
            if why:
                root, ext = os.path.splitext(name)
                n = 2
                while True:
                    beside = "%s.consult-%d%s" % (root, n, ext)
                    k = _entry(files, beside)
                    at = os.path.join(out_dir, beside)
                    if not os.path.lexists(at) or k and files[k].get("run") == run and \
                            sha256(at) == files[k].get("sha256"):
                        break
                    n += 1
                log("consult: WARNING %s, so it was left alone and consult's file is %s" % (why, beside))
                key, name, path = None, beside, os.path.join(out_dir, beside)
        # LISTED BEFORE IT IS WRITTEN: a run killed between the two leaves no unlisted file.
        if key and key != name:
            files.pop(key)
        files[name] = {"sha256": hashlib.sha256(data).hexdigest(), "run": run}
        _save(out_dir, files)
        replace(path, data)
    return path


def put_json(out_dir, name, obj, run=None):
    return put(out_dir, name, json.dumps(obj, indent=2, ensure_ascii=False), run)
