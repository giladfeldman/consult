"""A cited path is read only inside --repo or where the brief pointed, and a search that skipped
anything never confirms an absence. One probe per member; each fails on 1.2.1 (audit 2026-12-22).
"""
import os
import subprocess
import sys

import pytest

import consult as C
import findings as F

SECRET = "the vault code is nineteen seventy two"
TAIL = "\nWhy: the text shows it plainly and completely, so the claim holds as it is written here.\nWrong if: no."


def link(target, at, folder=False):
    """A link as this platform makes one without special rights: a junction for a Windows folder."""
    try:
        os.symlink(str(target), str(at), target_is_directory=folder)
    except (OSError, NotImplementedError):
        if not (folder and os.name == "nt"):
            pytest.skip("this machine does not allow file links")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(target)], check=True,
                       stdout=subprocess.DEVNULL, creationflags=0x08000000)


@pytest.fixture
def tree(tmp_path):
    repo, out = tmp_path / "repo", tmp_path / "elsewhere"
    (repo / "src").mkdir(parents=True)
    out.mkdir()
    (out / "private.txt").write_text(SECRET + "\n", encoding="utf-8")
    (repo / "src" / "a.py").write_text("alpha = compute_the_first_value()\n", encoding="utf-8")
    return repo, out


def quote(path, repo, named=(), text=SECRET):
    f = F.analyze("1. HIGH %s:1 the line is wrong\n> %s%s" % (path, text, TAIL), str(repo), named)["findings"][0]
    return f["quotes"][0]["status"]


def search(where, repo, named=(), text="no_such_text_anywhere"):
    res = F.analyze('1. HIGH src/a.py:1 it is missing\nSearched: "%s" in %s%s' % (text, where, TAIL), str(repo), named)
    return res["findings"][0]["searches"][0], res["findings"][0]["label"], F.summary_line(res)


# ---------------------------------------------------------------- D: which file may be read

def test_a_path_that_climbs_out_of_the_repo_is_not_read(tree):
    assert quote("../elsewhere/private.txt", tree[0]) == "struck"
    assert quote("src/../../elsewhere/private.txt", tree[0]) == "struck"


def test_an_absolute_path_outside_the_repo_is_not_read(tree):
    full = str(tree[1] / "private.txt").replace("\\", "/")
    assert F._Files(str(tree[0])).resolve(full) is None
    assert F._Files(str(tree[0])).inside(full) is None


def test_a_linked_folder_that_leaves_the_repo_is_not_read(tree):
    link(tree[1], tree[0] / "docs", folder=True)
    assert quote("docs/private.txt", tree[0]) == "struck"
    rec, label, _ = search("docs", tree[0], text=SECRET)
    assert rec["status"] == "struck" and not rec["hits"] and label != F.SEARCH_VERIFIED


def test_a_linked_file_that_leaves_the_repo_is_not_read(tree):
    link(tree[1] / "private.txt", tree[0] / "notes.txt")
    assert quote("notes.txt", tree[0]) == "struck"
    assert not search("notes.txt", tree[0], text=SECRET)[0]["hits"]


def test_links_out_of_the_repo_are_never_planted_as_proof_lines(tree):
    link(tree[1], tree[0] / "docs", folder=True)
    (tree[1] / "private.txt").write_text("".join("%s, line %d of the file\n" % (SECRET, i) for i in range(30)))
    (tree[0] / "src" / "a.py").write_text("".join("value_%d = compute_the_value_number(%d)\n" % (i, i) for i in range(30)))
    for named in (None, [str(tree[0] / "docs" / "private.txt"), str(tree[0] / "src")], [str(tree[0] / "docs")]):
        got = C.build_challenge(str(tree[0]), named=named, rng_seed=1)
        assert not [c for c in got if "vault" in c["text"]], named


def test_a_file_in_the_repo_is_still_read_however_it_is_written(tree):
    ok = "alpha = compute_the_first_value()"
    for path in ("src/a.py", "./src/a.py", "src/../src/a.py"):
        assert quote(path, tree[0], text=ok) == "verified", path
    link(tree[0] / "src", tree[0] / "same", folder=True)
    assert quote("same/a.py", tree[0], text=ok) == "verified"


def test_what_the_brief_named_outside_the_repo_is_still_read(tree):
    f = tree[1] / "private.txt"
    assert quote("private.txt", tree[0], [str(f)]) == "verified"
    assert quote("../elsewhere/private.txt", tree[0], [str(f)]) == "verified"
    assert quote("../elsewhere/private.txt", tree[0], [str(tree[1])]) == "verified", "in a folder it named"


def test_naming_the_disk_or_the_home_folder_opens_nothing(tree, monkeypatch):
    home = tree[0].parent
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    for wide in (home, os.path.abspath(os.sep)):
        assert quote("../elsewhere/private.txt", tree[0], [str(wide)]) == "struck", wide


# ---------------------------------------------------------------- E: what a search covered

@pytest.mark.parametrize("name", [".github/flow.yml", "src/.hidden/x.txt"])
def test_hidden_folders_are_searched(tree, name):
    p = tree[0] / name
    p.parent.mkdir(parents=True)
    p.write_text(SECRET, encoding="utf-8")
    assert search(".", tree[0], text=SECRET)[0]["hits"] == 1


@pytest.mark.parametrize("data", [
    b"x" * 2100000 + b"\n" + SECRET.encode(),                 # larger than the old limit
    b"\x7fELF\0\0\0" + SECRET.encode() + b"\0",               # a program
    ("\ufeff" + SECRET).encode("utf-16-le"),                  # UTF-16 with its mark
    SECRET.encode("utf-16-le"),                               # and without
    ("caf\u00e9 " + SECRET.upper()).encode("utf-8")], ids=["large", "program", "utf16", "utf16-bare", "accents"])
def test_files_once_skipped_in_silence_are_searched(tree, data):
    (tree[0] / "blob.dat").write_bytes(data)
    assert search(".", tree[0], text=SECRET)[0]["hits"] == 1


def _too_many(tree, mp):
    mp.setattr(F, "MAX_SEARCH_FILES", 3)
    for i in range(6):
        (tree[0] / "src" / ("f%d.txt" % i)).write_text("x")


def _too_large(tree, mp):
    mp.setattr(F, "MAX_SEARCH_BYTES", 50)
    (tree[0] / "big.txt").write_text("x" * 60)


def _too_much(tree, mp):
    mp.setattr(F, "MAX_SEARCH_TOTAL", 50)
    (tree[0] / "big.txt").write_text("x" * 40)


def _pdf(tree, mp):
    (tree[0] / "paper.pdf").write_bytes(b"%PDF-1.7 stream")


def _docx(tree, mp):
    (tree[0] / "paper.docx").write_bytes(b"PK\x03\x04 stream")


def _unreadable(tree, mp):
    real = F.io.open
    (tree[0] / "locked.txt").write_text(SECRET)
    mp.setattr(F.io, "open", lambda p, *a, **k: (_ for _ in ()).throw(PermissionError(13, "no"))
               if str(p).endswith("locked.txt") else real(p, *a, **k))


def _folder_link(tree, mp):
    link(tree[1], tree[0] / "docs", folder=True)


@pytest.mark.parametrize("make", [_too_many, _too_large, _too_much, _unreadable, _folder_link])
def test_a_search_that_skipped_anything_does_not_confirm_absence(tree, monkeypatch, make):
    make(tree, monkeypatch)
    rec, label, line = search(".", tree[0])
    assert rec["status"] == "incomplete" and rec["skipped"], rec
    assert label != F.SEARCH_VERIFIED
    assert "absence is NOT confirmed: NOT SEARCHED: " in line and "0 SEARCH-VERIFIED" in line


def test_a_complete_search_still_confirms_absence(tree):
    (tree[0] / ".git").mkdir()
    (tree[0] / ".git" / "config").write_text("no_such_text_anywhere")
    (tree[0] / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0")
    link(tree[0] / "src", tree[0] / "same", folder=True)
    rec, label, line = search(".", tree[0])
    assert rec["status"] == "verified" and label == F.SEARCH_VERIFIED and "NOT SEARCHED" not in line


def test_an_incomplete_search_is_a_check_to_do_not_the_seats_format_gap(tree):
    (tree[0] / "paper.pdf").write_bytes(b"%PDF-1.7 stream")
    f = F.analyze('1. HIGH src/a.py:1 it is missing\nSearched: "no_such_text" in paper.pdf' + TAIL, str(tree[0]))
    f = f["findings"][0]
    assert f["label"] == F.CHECK_PROPOSED and "format_gap" not in f["flags"]


def test_a_compressed_file_the_finding_names_beside_a_folder_is_a_gap(tree):
    (tree[0] / "paper.pdf").write_bytes(b"%PDF-1.7 stream")
    rec, label, line = search("src, paper.pdf", tree[0])
    assert rec["files"] and rec["skipped"] and label != F.SEARCH_VERIFIED, (rec, label)
    assert "NOT SEARCHED" in line


@pytest.mark.parametrize("make", [_pdf, _docx])
def test_a_paper_beside_the_code_is_said_and_does_not_undo_the_search(tree, monkeypatch, make):
    make(tree, monkeypatch)
    rec, label, line = search(".", tree[0])
    assert label == F.SEARCH_VERIFIED and rec["compressed"], rec
    assert "NOT SEARCHED: 1 compressed file(s)" in line
    name = rec["compressed"][0]
    assert search(name, tree[0])[1] == F.CHECK_PROPOSED, "named itself, it is a gap"
    (tree[0] / "papers").mkdir()
    os.rename(str(tree[0] / name), str(tree[0] / "papers" / name))
    assert search("papers", tree[0])[1] == F.CHECK_PROPOSED, "nothing else was there to search"


def test_a_file_searched_again_counts_once_against_the_limit(tree, monkeypatch):
    monkeypatch.setattr(F, "MAX_SEARCH_TOTAL", 50)
    text = "".join('%d. HIGH src/a.py:1 it is missing\nSearched: "no_such_text" in .%s\n' % (i, TAIL) for i in range(1, 6))
    res = F.analyze(text, str(tree[0]))
    assert res["counts"][F.SEARCH_VERIFIED] == 5, F.summary_line(res)


def test_installed_packages_are_not_the_project_where_git_cannot_say(tree):
    (tree[0] / ".venv").mkdir()
    (tree[0] / ".venv" / "lib.py").write_text(SECRET)
    rec, label, line = search(".", tree[0], text=SECRET)
    assert label == F.SEARCH_VERIFIED and "caches (.venv)" in line, rec
    assert search(".venv", tree[0], text=SECRET)[0]["hits"] == 1, "named, so it is read"


def test_a_text_file_in_utf16_with_accents_is_searched(tree):
    (tree[0] / "notes.txt").write_bytes("les données brutes manquent".encode("utf-16"))
    assert search(".", tree[0], text="données brutes")[0]["hits"] == 1


def test_a_path_written_with_a_leading_slash_is_the_repos_file(tree):
    line = "alpha = compute_the_first_value()"
    assert quote("/src/a.py", tree[0], text=line) == "verified"
    assert quote("/src/none.py", tree[0], text=line) != "verified"


def test_a_path_with_letters_of_any_language_is_read(tmp_path):
    line = "alpha = compute_the_first_value()"
    for home, name in (("j\u00fcrgen", "a.py"), ("\u674e\u96f7", "\u5206\u6790.py"), ("o", "\u00e9tude.py")):
        repo = tmp_path / home / "course"
        repo.mkdir(parents=True)
        (repo / name).write_text(line + "\n", encoding="utf-8")
        full = str(repo / name).replace("\\", "/")
        for path in (full, str(repo / name), name):
            assert quote(path, repo, text=line) == "verified", path
        assert quote("\u89c1" + name, repo, text=line) == ("verified" if name.isascii() else "struck")
        assert search(full, repo)[1] == F.SEARCH_VERIFIED


def test_a_link_to_a_file_elsewhere_in_the_repo_is_searched(tree):
    (tree[0] / "common").mkdir()
    (tree[0] / "common" / "h.py").write_text(SECRET)
    link(tree[0] / "common" / "h.py", tree[0] / "src" / "h.py")
    assert search("src", tree[0], text=SECRET)[0]["hits"] == 1


# ---------------------------------------------------------------- in a git project

def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), "-c", "core.autocrlf=false"] + list(a), check=True, capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


@pytest.fixture
def project(tree):
    repo = tree[0]
    _git(repo, "init", "-q")
    (repo / ".gitignore").write_text(".venv/\n.env\n")
    (repo / ".venv").mkdir()
    for i in range(5):
        (repo / ".venv" / ("m%d.py" % i)).write_text(SECRET)
    _git(repo, "add", ".gitignore", "src")
    return repo


def test_a_search_covers_the_project_and_says_ignored_files_are_outside_it(project, monkeypatch):
    monkeypatch.setattr(F, "MAX_SEARCH_FILES", 4)
    rec, label, line = search(".", project, text=SECRET)
    assert rec["status"] == "verified" and label == F.SEARCH_VERIFIED, rec
    assert "not those git ignores" in line
    assert search(".venv/m1.py", project, text=SECRET)[0]["hits"] == 1, "named, so it is read"


def test_new_and_hidden_files_of_a_project_are_searched(project):
    (project / ".github").mkdir()
    (project / ".github" / "new.yml").write_text(SECRET)
    assert search(".", project, text=SECRET)[0]["hits"] == 1


def test_a_repository_inside_the_project_is_not_searched_and_said(project):
    (project / "inner").mkdir()
    _git(project / "inner", "init", "-q")
    (project / "inner" / "x.txt").write_text(SECRET)
    rec = search(".", project, text=SECRET)[0]
    assert rec["status"] == "incomplete" and "inner" in rec["skipped"][0], rec


def test_the_rounds_own_answers_are_not_part_of_the_project(project):
    (project / "round").mkdir()
    C.O.put(str(project / "round"), "01-sonnet.md", 'Searched: "%s" in .' % SECRET)
    text = '1. HIGH src/a.py:1 it is missing\nSearched: "%s" in .%s' % (SECRET, TAIL)
    got = F.analyze(text, str(project), skip=[str(project / "round")])["findings"][0]
    assert got["label"] == F.SEARCH_VERIFIED
    got = F.analyze(text, str(project), skip=[str(project), str(project.parent)])["findings"][0]
    assert got["searches"][0]["hits"], "the project itself is never left out"


def test_the_brief_itself_is_not_part_of_the_project(project):
    (project / "round").mkdir()
    (project / "round" / "brief.md").write_text("Is this there: " + SECRET)
    text = '1. HIGH src/a.py:1 it is missing\nSearched: "%s" in .%s' % (SECRET, TAIL)
    skip = [str(project / "round"), str(project / "round" / "brief.md")]
    assert F.analyze(text, str(project), skip=skip)["findings"][0]["label"] == F.SEARCH_VERIFIED


def test_the_users_files_in_the_out_dir_are_searched(project):
    C.O.put(str(project / "src"), "01-sonnet.md", "an answer")
    (project / "src" / "b.py").write_text(SECRET)
    text = '1. HIGH src/a.py:1 it is missing\nSearched: "%s" in .%s' % (SECRET, TAIL)
    assert F.analyze(text, str(project), skip=[str(project / "src")])["findings"][0]["searches"][0]["hits"] == 1


def test_a_tracked_file_behind_a_folder_that_became_a_link_is_not_read(project, tree):
    (tree[1] / "a.py").write_text(SECRET)
    os.unlink(str(project / "src" / "a.py"))
    os.rmdir(str(project / "src"))
    link(tree[1], project / "src", folder=True)
    rec = search(".", project, text=SECRET)[0]
    assert not rec["hits"] and rec["status"] == "incomplete", rec


def test_a_tracked_link_to_an_ignored_or_secret_file_is_never_planted(project):
    body = "".join("%s, line %d of the file\n" % (SECRET, i) for i in range(30))
    (project / ".env").write_text(body)
    (project / ".venv" / "local.txt").write_text(body)
    link(project / ".env", project / "notes.md")
    link(project / ".venv" / "local.txt", project / "more.md")
    _git(project, "add", "notes.md", "more.md")
    for named in (None, [str(project / "notes.md"), str(project / "more.md")]):
        assert not [c for c in C.build_challenge(str(project), named=named, rng_seed=1) if "vault" in c["text"]]


# ---------------------------------------------------------------- the path as it was written

@pytest.mark.parametrize("root", ["C:/", "D:\\"])
def test_an_absolute_path_is_not_looked_up_as_a_path_in_the_repo(tree, root):
    (tree[0] / "private").mkdir()
    (tree[0] / "private" / "a.py").write_text(SECRET)
    path = root + "private/a.py"
    assert quote(path, tree[0]) == "struck", path
    assert not search(path, tree[0], text=SECRET)[0]["hits"]


def test_a_network_path_is_refused_without_contacting_the_server(tree, monkeypatch):
    asked = []
    for name in ("isfile", "isdir", "exists", "realpath"):
        real = getattr(os.path, name)
        monkeypatch.setattr(F.os.path, name, lambda p, *a, _r=real, **k: (asked.append(str(p)), _r(p, *a, **k))[1])
    files = F._Files(str(tree[0]), [str(tree[1])])
    for path in ("\\\\server\\share\\a.py", "//server/share/a.py", "//server/share"):
        assert files.resolve(path) is None and files.inside(path) is None
    assert not [p for p in asked if "server" in p]


def test_an_absolute_path_into_the_repo_is_read(tree):
    full = str(tree[0] / "src" / "a.py")
    for path in (full, full.replace("\\", "/")):
        assert quote(path, tree[0], text="alpha = compute_the_first_value()") == "verified", path
        assert search(path, tree[0])[0]["status"] == "verified", path


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
