"""consult moves and replaces only files it wrote. One probe per command and per way a file can be
in the way; each fails on 1.2.1, which archived a whole project (audit 2026-12-22)."""
import io
import json
import os
import sys

import pytest

import consult as C
import debate as D
import outfiles as O
import validate_output as V

MINE = "my own words, written by hand\n"


def _cfg():
    return dict(C.load_seats(), effort={"default": "high"})


def _brief(tmp_path, name="q.md"):
    p = tmp_path / name
    p.write_text("# Question\nIs this right?\n", encoding="utf-8")
    return str(p)


@pytest.fixture
def seats(monkeypatch):
    """No provider: every probe passes and every seat answers at once."""
    asked = []
    monkeypatch.setattr(C, "probe", lambda cfg, n, **k: {
        "seat": n, "provider": cfg["seats"][n]["provider"], "ok": True, "verdict": "OK", "seconds": 0.1,
        "reason": "", "display": n})
    during = []

    def run(cfg, name, brief, nonce, *a, **k):
        asked.append(name)
        for f in during:
            f()
        return {"seat": name, "provider": cfg["seats"][name]["provider"], "display": name, "verdict": V.OK,
                "text": "1. HIGH a.py:1 answer %d of %s\n" % (len(asked), name), "chars": 30, "seconds": 0.1,
                "attempts": 1, "reason": "", "rc": 0, "raw_stdout": "", "stderr": ""}
    monkeypatch.setattr(C, "run_seat", run)
    return asked, during


def go(tmp_path, out, *more, seat="sonnet"):
    return C.main(["round", "--seats", seat, "--brief", _brief(tmp_path), "--out-dir", str(out), "--effort", "high"]
                  + list(more))


def project(root):
    for name in ("src/main.py", ".git/HEAD", "README.md", "01-introduction.md", "ROUND-notes.json", "02-notes.md",
                 "results.REFUSAL.txt", "_round.log"):
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(MINE)
    return lambda: all((root / n).read_text() == MINE for n in (
        "src/main.py", ".git/HEAD", "README.md", "01-introduction.md", "ROUND-notes.json", "02-notes.md",
        "results.REFUSAL.txt", "_round.log"))


# ------------------------------------------------------------------------- the round

def test_a_round_in_a_project_folder_moves_nothing_it_did_not_write(tmp_path, seats, capsys):
    out = tmp_path / "proj"
    intact = project(out)
    assert go(tmp_path, out) in (0, 2) and seats[0] == ["sonnet"]
    assert intact() and not list(out.glob("_archive*"))
    assert "consult did not write them: 8 item(s)" in capsys.readouterr().out
    first = (out / "01-sonnet.md").read_text()
    go(tmp_path, out)
    assert intact(), "nor does the next one"
    assert (out / "_archive-01" / "01-sonnet.md").read_text() == first
    assert sorted(os.listdir(str(out / "_archive-01"))) == [
        "01-sonnet.findings.json", "01-sonnet.md", "ROUND-BRIEF.md", "ROUND-PROGRESS.json", "ROUND.json"]


@pytest.mark.parametrize("name", ["01-sonnet.md", "03-opus.md", "01-SONNET.md", "ROUND.json", "ROUND-PROGRESS.json",
                                  "ROUND-BRIEF.md", "02-sol.REFUSAL.txt", "01-sonnet.findings.json",
                                  "probe-sol.REFUSAL.txt"])
@pytest.mark.parametrize("more", [[], ["--resume"]], ids=["new", "resume"])
def test_a_file_of_the_user_with_a_name_a_round_needs_stops_it_before_anything_is_sent(
        tmp_path, seats, capsys, name, more):
    out = tmp_path / "o"
    out.mkdir()
    (out / name).write_text(MINE)
    assert go(tmp_path, out, *more) == 3
    assert not seats[0] and (out / name).read_text() == MINE and os.listdir(str(out)) == [name]
    said = capsys.readouterr().out
    assert name in said and "consult did not write" in said


@pytest.mark.parametrize("name", ["01-sonnet.md", "ROUND.json", "01-sonnet.findings.json"])
def test_a_file_that_appears_while_the_seats_answer_is_kept_and_so_is_the_answer(tmp_path, seats, name):
    out = tmp_path / "o"
    seats[1].append(lambda: (out / name).write_text(MINE))
    go(tmp_path, out)
    assert (out / name).read_text() == MINE
    beside = [n for n in os.listdir(str(out)) if ".consult-2" in n]
    assert len(beside) == 1 and (out / beside[0]).stat().st_size


@pytest.mark.parametrize("more", [[], ["--resume"]], ids=["new", "resume"])
def test_an_answer_the_user_edited_is_archived_never_lost(tmp_path, seats, more):
    out = tmp_path / "o"
    go(tmp_path, out)
    (out / "01-sonnet.md").write_text(MINE)
    go(tmp_path, out, *more)
    assert (out / "_archive-01" / "01-sonnet.md").read_text() == MINE
    assert "answer 2" in (out / "01-sonnet.md").read_text()


def test_a_resume_replaces_its_own_files_without_an_archive_each_time(tmp_path, seats):
    out = tmp_path / "o"
    for more in ([], ["--resume"], ["--resume"]):
        go(tmp_path, out, *more)
    assert not list(out.glob("_archive*")) and seats[0] == ["sonnet"]


def test_a_brief_named_like_the_kept_copy_is_the_users(tmp_path, seats):
    out = tmp_path / "o"
    out.mkdir()
    brief = out / "ROUND-BRIEF.md"
    brief.write_text(MINE)
    for _ in range(2):
        C.main(["round", "--seats", "sonnet", "--brief", str(brief), "--out-dir", str(out), "--effort", "high"])
        assert brief.read_text() == MINE
    assert len(seats[0]) == 2


# ------------------------------------------------------------------------- made by an older version

def older(out):
    """A round folder as 1.2.1 left it (no list), with files of the user among it."""
    out.mkdir()
    head = "<!-- seat=sonnet provider=anthropic verdict=OK seconds=1.0 attempts=1 -->\n\nanswer\n"
    (out / "01-sonnet.md").write_text(head)
    (out / "01-sonnet.findings.json").write_text('{"counts": {}}')
    (out / "02-sol.md").write_text(head.replace("sonnet", "sol"))
    (out / "02-sol.REFUSAL.txt").write_text("verdict: QUOTA\nreason: x\n")
    (out / "probe-opus.REFUSAL.txt").write_text("verdict: AUTH\nstage: pre-round probe (never dispatched)\n")
    (out / "ROUND-BRIEF.md").write_text("# Q\n\n## Evidence, not opinion (added by consult)\n")
    rows = {n: {"file": f, "sha256": O.sha256(str(out / f)), "verdict": "OK"} for n, f in (
        ("sonnet", "01-sonnet.md"), ("sol", "02-sol.md"))}
    (out / "ROUND-PROGRESS.json").write_text(json.dumps({"seats": rows, "nonce_sha256": "x", "binding": {}}))
    (out / "ROUND.json").write_text(json.dumps({"seats": [{"seat": "sonnet"}, {"seat": "sol"}],
                                                "consult_version": "1.2.1"}))


@pytest.mark.parametrize("more", [[], ["--resume"]], ids=["new", "resume"])
def test_a_round_of_an_older_version_is_left_as_it_is(tmp_path, seats, capsys, more):
    """Which of its files are consult's was never recorded, and a guess took files that were not."""
    out = tmp_path / "o"
    older(out)
    was = {n: (out / n).read_text() for n in os.listdir(str(out))}
    assert go(tmp_path, out, *more) == 3 and not seats[0]
    assert {n: (out / n).read_text() for n in os.listdir(str(out))} == was
    said = capsys.readouterr().out
    assert "before version 1.2.2" in said and "Choose another --out-dir" in said


def test_a_folder_with_unrelated_json_files_is_no_older_round(tmp_path):
    (tmp_path / "ROUND.json").write_text('{"seats": 4}')
    (tmp_path / "debate.json").write_text('{"topic": "x"}')
    (tmp_path / "REPORT.md").write_text(MINE)
    assert O.listed(str(tmp_path)) == {}


# ------------------------------------------------------------------------- run

def one(tmp_path, out):
    return C.main(["run", "--seat", "sonnet", "--brief", _brief(tmp_path), "--out-dir", str(out), "--effort", "high"])


def test_run_keeps_its_earlier_answer(tmp_path, seats):
    out = tmp_path / "o"
    assert one(tmp_path, out) == 0
    first = (out / "sonnet.md").read_text()
    assert one(tmp_path, out) == 0
    assert (out / "_archive-01" / "sonnet.md").read_text() == first != (out / "sonnet.md").read_text()


@pytest.mark.parametrize("name", ["sonnet.md", "sonnet.findings.json"])
def test_run_stops_at_a_file_of_the_user(tmp_path, seats, name):
    out = tmp_path / "o"
    out.mkdir()
    (out / name).write_text(MINE)
    assert one(tmp_path, out) == 3
    assert not seats[0] and (out / name).read_text() == MINE


# ------------------------------------------------------------------------- debate

FRAME = {"question": "Is it?", "claims": [{"id": "C1", "text": "It is.", "options": ["yes", "no"],
                                           "stakes": "routine"}]}


def debate(tmp_path, out, *more):
    (tmp_path / "frame.json").write_text(json.dumps(FRAME))
    (tmp_path / "ev.md").write_text("line one of the evidence\nline two of the evidence\n")
    return C.main(["debate", "--frame", str(tmp_path / "frame.json"), "--evidence", str(tmp_path / "ev.md"),
                   "--out-dir", str(out), "--effort", "high"] + list(more))


@pytest.mark.parametrize("name", ["debate.json", "REPORT.md", "stage1-brief.md", "stage1-answer-A.md", "round1-brief-B.md",
                                  "judge-brief.md", "guard-answer.md"])
@pytest.mark.parametrize("more", [[], ["--resume"]], ids=["new", "resume"])
def test_a_debate_stops_at_a_file_of_the_user(tmp_path, seats, capsys, name, more):
    out = tmp_path / "o"
    out.mkdir()
    (out / name).write_text(MINE)
    assert debate(tmp_path, out, *more) == 3
    assert not seats[0] and (out / name).read_text() == MINE and name in capsys.readouterr().out


def test_a_second_debate_archives_the_first_and_nothing_else(tmp_path, seats):
    out = tmp_path / "o"
    intact = project(out)
    debate(tmp_path, out)
    first = (out / "debate.json").read_text()
    debate(tmp_path, out)
    assert intact()
    kept = [io.open(str(p), encoding="utf-8").read() for p in out.glob("_archive-*/debate.json")]
    assert first in kept


def test_a_resumed_debate_replaces_its_own_files(tmp_path, seats):
    out = tmp_path / "o"
    debate(tmp_path, out)
    debate(tmp_path, out, "--resume")
    assert not list(out.glob("_archive*"))


@pytest.mark.parametrize("more", [[], ["--resume"]], ids=["new", "resume"])
def test_an_older_debate_is_left_as_it_is(tmp_path, seats, capsys, more):
    """Resuming one blanked its answers and its report (diff review 2026-12-23)."""
    out = tmp_path / "o"
    debate(tmp_path, out)
    for p in list(out.rglob(O.JOURNAL)):
        p.unlink()
    was = {str(p): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    n = len(seats[0])
    assert debate(tmp_path, out, *more) == 3 and len(seats[0]) == n
    assert {str(p): p.read_bytes() for p in out.rglob("*") if p.is_file()} == was
    assert "before version 1.2.2" in capsys.readouterr().out


def test_an_older_debate_with_only_its_top_files_moved_is_refused(tmp_path, seats):
    out = tmp_path / "o"
    debate(tmp_path, out)
    for p in [q for q in out.rglob("*") if q.is_file() and (q.parent == out or q.name == O.JOURNAL)]:
        p.unlink()
    n = len(seats[0])
    assert debate(tmp_path, out) == 3 and len(seats[0]) == n


def test_a_list_another_program_holds_for_a_moment_is_still_ours(tmp_path, monkeypatch):
    O.put(str(tmp_path), "a.md", "one", "r1")
    real, busy = io.open, [1, 1]

    def held(p, *a, **k):
        if str(p).endswith(O.JOURNAL) and busy:
            busy.pop()
            raise PermissionError(13, "in use")
        return real(p, *a, **k)
    monkeypatch.setattr(O.io, "open", held)
    assert "a.md" in O.listed(str(tmp_path))


def test_a_dry_run_only_minds_the_one_file_it_writes(tmp_path, seats):
    out = tmp_path / "o"
    out.mkdir()
    (out / "REPORT.md").write_text(MINE)
    assert debate(tmp_path, out, "--dry-run") == 0
    assert (out / "REPORT.md").read_text() == MINE and (out / "stage1-brief.md").exists()
    (out / "stage1-brief.md").write_text(MINE)
    (out / O.JOURNAL).unlink()
    assert debate(tmp_path, out, "--dry-run") == 3 and (out / "stage1-brief.md").read_text() == MINE


def test_a_decision_never_replaces_another_file(tmp_path, seats):
    out = tmp_path / "o"
    debate(tmp_path, out)
    for text in (MINE, '{"decisions": []}'):
        (out / "decisions.json").write_text(text)
        with pytest.raises(D.FrameError):
            D.record_decision(str(out), "C1", "yes")
        assert (out / "decisions.json").read_text() == text
    (out / "decisions.json").write_text('{"run_id": "old", "decisions": []}')
    (out / "decisions-old.json").write_text(MINE)
    D.record_decision(str(out), "C1", "yes")
    assert (out / "decisions-old.json").read_text() == MINE
    assert (out / "decisions-old-2.json").exists()


# ------------------------------------------------------------------------- the list itself

@pytest.mark.parametrize("what", [go, one, debate], ids=["round", "run", "debate"])
@pytest.mark.parametrize("text", [MINE, "[1]", '{"files": 4}'], ids=["words", "list", "number"])
def test_a_file_of_the_user_named_like_the_list_stops_every_command(tmp_path, seats, what, text):
    out = tmp_path / "o"
    out.mkdir()
    (out / O.JOURNAL).write_text(text)
    assert what(tmp_path, out) == 3
    assert not seats[0] and (out / O.JOURNAL).read_text() == text and os.listdir(str(out)) == [O.JOURNAL]


def test_the_list_itself_is_never_written_over_a_file_of_the_user(tmp_path):
    (tmp_path / O.JOURNAL).write_text(MINE)
    with pytest.raises(O.NotOurs):
        O.put(str(tmp_path), "a.md", "one", "r1")
    assert (tmp_path / O.JOURNAL).read_text() == MINE


def test_an_edit_during_the_same_run_is_archived(tmp_path):
    O.put(str(tmp_path), "a.md", "one", "r1")
    (tmp_path / "a.md").write_text(MINE)
    O.put(str(tmp_path), "a.md", "two", "r1")
    assert (tmp_path / "_archive-01" / "a.md").read_text() == MINE and (tmp_path / "a.md").read_text() == "two"


def test_a_file_put_beside_is_the_users_once_they_replace_it(tmp_path):
    (tmp_path / "a.md").write_text(MINE)
    O.put(str(tmp_path), "a.md", "one", "r1")
    assert (tmp_path / "a.consult-2.md").read_text() == "one"
    O.put(str(tmp_path), "a.md", "two", "r1")
    assert (tmp_path / "a.consult-2.md").read_text() == "two"
    (tmp_path / "a.consult-2.md").write_text(MINE)
    O.put(str(tmp_path), "a.md", "three", "r1")
    assert (tmp_path / "a.consult-2.md").read_text() == MINE and (tmp_path / "a.consult-3.md").read_text() == "three"


def test_the_hundredth_archive_is_still_made(tmp_path):
    out = str(tmp_path)
    for n in range(1, 120):
        os.mkdir(os.path.join(out, "_archive-%02d" % n))
    O.put(out, "a.md", "one", "r1")
    O.put(out, "a.md", "two", "r2")
    assert (tmp_path / "_archive-120" / "a.md").read_text() == "one"


def test_a_locked_file_is_left_and_the_new_one_written_beside_it(tmp_path, monkeypatch, capsys):
    O.put(str(tmp_path), "a.md", "one", "r1")
    monkeypatch.setattr(O.os, "rename", lambda *a: (_ for _ in ()).throw(PermissionError(32, "in use")))
    got = O.put(str(tmp_path), "a.md", "two", "r2")
    assert (tmp_path / "a.md").read_text() == "one" and io.open(got).read() == "two" and "a.consult-2.md" in got


def test_a_kill_between_the_list_and_the_file_leaves_no_unlisted_file(tmp_path, monkeypatch):
    real = O.replace

    def die(path, data):
        real(path, data)
        if path.endswith("a.md"):
            raise KeyboardInterrupt
    monkeypatch.setattr(O, "replace", die)
    with pytest.raises(KeyboardInterrupt):
        O.put(str(tmp_path), "a.md", "one", "r1")
    assert "a.md" in O.listed(str(tmp_path))


def test_a_damaged_list_claims_nothing(tmp_path):
    (tmp_path / "a.md").write_text(MINE)
    (tmp_path / O.JOURNAL).write_text('{"files": {"../a.md": {"sha256": "x"}, "a.md": 3}}')
    assert O.clear(str(tmp_path))[0] is None and (tmp_path / "a.md").read_text() == MINE


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
