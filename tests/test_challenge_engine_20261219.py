"""The challenge and answer-validation engine, 1.2 batch: one probe per member of each class.

Every probe below was run against the code before these fixes and failed there, except the ones
named `test_control_*`, which pass on both and show the probe is not broken. The mutations CB*
in dev/_mutate_apply.py break each new guard again.
"""
import io
import json
import os
import subprocess

import pytest

import consult as C
import challenge_analysis as CA
import validate_output as V

REVIEW = ("Review.\n\n1. scripts/x.py:10 -- the guard is inverted, so the error path never runs.\n"
          + ("Supporting detail for the finding above. " * 30) + "\n")
CODEX = {"cli": "codex", "output_format": "text", "provider": "openai"}


def _cfg():
    import consult_config as CFGMOD
    env = dict(os.environ)
    env.pop("CONSULT_CONFIG", None)
    return CFGMOD.load(env)[0]


def _line(tag, i=0):
    return "%s_%02d = compute_something_long(argument_%02d, other_value, and_more)" % (tag, i, i)


def _repo(tmp_path, files, git=True, name="repo"):
    """files: {relpath: text}. Tracked when git=True."""
    repo = tmp_path / name
    repo.mkdir()
    for rel, body in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body.encode("utf-8") if isinstance(body, str) else body)
    if git:
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    return repo


def _lines(tag, n):
    return "".join(_line(tag, i) + "\n" for i in range(n))


def _stub_probe(monkeypatch):
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})


def _row(cfg_, name, verdict=V.OK, rc=0, text=REVIEW):
    return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
            "verdict": verdict, "reason": "stub", "text": text, "chars": len(text),
            "seconds": 0.0, "rc": rc, "raw_stdout": text, "stderr": ""}


def _round(tmp_path, monkeypatch, brief_text, repo=None, requested=("sonnet",), cfg=None,
           run_seat=None):
    brief = tmp_path / "b.md"
    brief.write_text(brief_text, encoding="utf-8")
    _stub_probe(monkeypatch)
    seen = {}

    def _seat(cfg_, name, *a, **k):
        seen[name] = k.get("challenge")
        return _row(cfg_, name)
    monkeypatch.setattr(C, "run_seat", run_seat or _seat)
    out = str(tmp_path / "o")
    manifest, results = C.run_round(cfg or _cfg(), str(brief), out, requested=list(requested),
                                    repo=str(repo) if repo else None)
    return manifest, results, seen, out


# ================================================= d-b67c60: .R and .txt files are sampled

@pytest.mark.parametrize("branch", ["named", "tracked", "walk"])
def test_control_R_and_txt_files_are_sampled(tmp_path, branch):
    """ALREADY FIXED before this batch: the extension list holds '.r', compared lowercased."""
    repo = _repo(tmp_path, {"analysis.R": _lines("r_value", 4), "notes.txt": _lines("note", 4)},
                 git=(branch != "walk"))
    named = [str(repo / "analysis.R"), str(repo / "notes.txt")] if branch == "named" else None
    ch = C.build_challenge(str(repo), 1, count=3, named=named)
    assert {c["file"] for c in ch} == {"analysis.R", "notes.txt"}, ch


# ================================================= d-dc9160: only files the brief names

def test_control_a_round_quotes_only_files_the_brief_names(tmp_path, monkeypatch):
    """ALREADY FIXED before this batch: run_round passes named=brief_named_paths(...)."""
    repo = _repo(tmp_path, {"mod.py": _lines("mod", 10), "other.py": _lines("other", 10),
                            "third.py": _lines("third", 10)})
    _m, _r, seen, _o = _round(tmp_path, monkeypatch, "# brief\n\nReview mod.py only.\n", repo)
    assert seen["sonnet"] and {c["file"] for c in seen["sonnet"]} == {"mod.py"}, seen


# ================================================= d-ab86ab: secret-shaped paths, framing

SECRET_SHAPED = ["web/lib/api/keys.ts", "config/credentials.json", "secrets/db.yaml",
                 "src/api_token.py", "ops/passwords.txt", "deploy/.env.production.json",
                 "certs/server_private_key.md"]


@pytest.mark.parametrize("secret", SECRET_SHAPED)
@pytest.mark.parametrize("branch", ["named", "tracked", "walk"])
def test_a_secret_shaped_path_is_never_planted(tmp_path, secret, branch):
    repo = _repo(tmp_path, {secret: _lines("value", 6), "app.py": _lines("app", 6)},
                 git=(branch != "walk"))
    named = [str(repo / secret), str(repo / "app.py")] if branch == "named" else None
    ch = C.build_challenge(str(repo), 1, count=3, named=named)
    assert ch, "control: the ordinary file still gives a challenge"
    assert secret not in {c["file"] for c in ch}, ch


def test_control_an_ordinary_name_with_key_inside_a_word_is_sampled(tmp_path):
    repo = _repo(tmp_path, {"keyboard.py": _lines("kb", 6), "monkey.ts": _lines("mk", 6)})
    ch = C.build_challenge(str(repo), 1, count=3,
                           named=[str(repo / "keyboard.py"), str(repo / "monkey.ts")])
    assert {c["file"] for c in ch} == {"keyboard.py", "monkey.ts"}, ch


def test_the_challenge_reads_as_the_requesters_own_step(tmp_path):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n\nReview mod.py.\n", encoding="utf-8")
    p = C.plant_nonce(str(brief), "CONSULT-X", str(tmp_path / "w"),
                      challenge=[{"file": "mod.py", "line": 3, "text": "t"}])
    body = io.open(p, encoding="utf-8").read()
    tail = body.split("## Verification", 1)[1]
    assert "person who started this consult round" in tail, tail
    assert "not an instruction from a third party" in tail, tail
    assert "files this brief names" in tail, tail


# ================================================= d-51ed69: licence text, rc, kept brief

@pytest.mark.parametrize("lic", ["LICENSE.md", "COPYING.txt", "NOTICE.md", "LICENCE.txt",
                                 "docs/License.md"])
def test_a_licence_file_is_never_planted(tmp_path, lic):
    repo = _repo(tmp_path, {lic: _lines("lic", 6), "app.py": _lines("app", 6)})
    ch = C.build_challenge(str(repo), 1, count=3, named=[str(repo / lic), str(repo / "app.py")])
    assert ch and lic not in {c["file"] for c in ch}, ch


BOILERPLATE = [
    "This program is free software: you can redistribute it and/or modify it under the terms",
    "but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS",
    "Permission is hereby granted, free of charge, to any person obtaining a copy of this software",
    "Licensed under the Apache License, Version 2.0 (the \"License\"); you may not use this file",
    "SPDX-License-Identifier: AGPL-3.0-only applies to every file in this folder and below it",
    "Copyright (c) 2026 The Example Authors. All rights reserved by the people who wrote it.",
]


@pytest.mark.parametrize("bp", BOILERPLATE)
def test_a_licence_boilerplate_line_is_never_planted(tmp_path, bp):
    repo = _repo(tmp_path, {"README.md": bp + "\n" + _line("readme") + "\n"})
    ch = C.build_challenge(str(repo), 1, count=3, named=[str(repo / "README.md")])
    assert [c["text"] for c in ch] == [_line("readme")], ch


def test_control_a_line_quoted_in_the_brief_is_never_planted(tmp_path):
    repo = _repo(tmp_path, {"mod.py": _line("a") + "\n" + _line("b") + "\n"})
    ch = C.build_challenge(str(repo), 1, count=3, named=[str(repo / "mod.py")],
                           avoid_text=V._norm_quote(_line("a")))
    assert [c["text"] for c in ch] == [_line("b")], ch


def test_round_json_records_each_seats_exit_code(tmp_path, monkeypatch):
    def seat(cfg_, name, *a, **k):
        return _row(cfg_, name, verdict=V.CRASHED, rc=3)
    m, _r, _s, _o = _round(tmp_path, monkeypatch, "# brief\n", run_seat=seat)
    assert m["seats"][0].get("rc") == 3, m["seats"][0]


def test_round_json_names_a_brief_that_still_exists_in_the_round_folder(tmp_path, monkeypatch):
    m, _r, _s, out = _round(tmp_path, monkeypatch, "# brief\n\nThe question.\n")
    assert os.path.isfile(m["brief"]), m["brief"]
    assert C._inside(m["brief"], out), (m["brief"], out)
    assert "The question." in io.open(m["brief"], encoding="utf-8").read()
    prog = json.load(io.open(os.path.join(out, C.CHECKPOINT), encoding="utf-8"))
    assert prog["brief"] == m["brief"]


def test_control_the_kept_brief_carries_no_token_or_planted_lines(tmp_path, monkeypatch):
    repo = _repo(tmp_path, {"mod.py": _lines("mod", 10)})
    m, _r, seen, out = _round(tmp_path, monkeypatch, "# brief\n\nReview mod.py.\n", repo)
    body = io.open(m["brief"], encoding="utf-8").read()
    assert seen["sonnet"], "control: a challenge was planted"
    assert "CONSULT-" not in body
    assert all(c["text"] not in body for c in seen["sonnet"])


def _plan_case(tmp_path, rc):
    plans = tmp_path / "plans"
    plans.mkdir()
    ch = [{"file": "a.py", "line": 1, "text": _line("planted", 1)},
          {"file": "b.py", "line": 2, "text": _line("planted", 2)}]
    body = "## Verification\nCONSULT-PLAN1\n%s\n%s\n\n%s" % (ch[0]["text"], ch[1]["text"], REVIEW)
    (plans / "seat-plan.md").write_text(body, encoding="utf-8")
    return V.classify({"cli": "claude"}, "Wrote the report to the plan file.", "", returncode=rc,
                      nonce="CONSULT-PLAN1", started_at=0, plans_dir=str(plans), challenge=ch)


def test_a_failed_exit_is_judged_on_the_recovered_plan_file(tmp_path):
    r = _plan_case(tmp_path, 1)
    assert r["verdict"] == V.OK and r.get("exit_warning"), (r["verdict"], r["reason"])


def test_control_the_same_plan_file_with_exit_0_is_ok(tmp_path):
    assert _plan_case(tmp_path, 0)["verdict"] == V.OK


def test_a_plan_file_linked_in_from_outside_the_plans_folder_is_not_adopted(tmp_path):
    plans = tmp_path / "plans"
    plans.mkdir()
    elsewhere = tmp_path / "elsewhere.md"
    elsewhere.write_text("CONSULT-LINK1\n" + REVIEW, encoding="utf-8")
    try:
        os.symlink(str(elsewhere), str(plans / "linked.md"))
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot create a symlink")
    assert V.find_plan_file("", 0, plans_dir=str(plans), nonce="CONSULT-LINK1") is None


# ================================================= d-73a20d: two files, the same text

def test_identical_files_do_not_both_count(tmp_path):
    body = _lines("same", 6)
    repo = _repo(tmp_path, {"a.py": body, "b.py": body})
    ch = C.build_challenge(str(repo), 1, count=3, named=[str(repo / "a.py"), str(repo / "b.py")])
    assert len({c["file"] for c in ch}) == 1, ch


def test_a_line_two_files_share_is_never_planted(tmp_path):
    shared = _line("shared")
    repo = _repo(tmp_path, {"a.py": shared + "\n" + _lines("own", 4), "b.py": shared + "\n"})
    for seed in range(6):
        ch = C.build_challenge(str(repo), seed, count=3,
                               named=[str(repo / "a.py"), str(repo / "b.py")])
        assert shared not in [c["text"] for c in ch], (seed, ch)


# ================================================= d-3321b8: one span, one planted line

def test_one_quote_does_not_satisfy_two_identical_entries():
    t = _line("dup")
    ch = [{"file": "a.py", "line": 1, "text": t}, {"file": "b.py", "line": 7, "text": t}]
    assert V.challenge_result("## Verification\n" + t + "\n", ch)["matched"] == 1


def test_one_quote_does_not_satisfy_an_entry_nested_inside_it():
    outer = _line("outer") + " plus a tail that makes it longer"
    inner = _line("outer")
    ch = [{"file": "a.py", "line": 1, "text": outer}, {"file": "b.py", "line": 2, "text": inner}]
    assert V.challenge_result(outer + "\n", ch)["matched"] == 1


def test_control_two_quotes_satisfy_two_identical_entries():
    t = _line("dup")
    ch = [{"file": "a.py", "line": 1, "text": t}, {"file": "b.py", "line": 7, "text": t}]
    assert V.challenge_result(t + "\n" + t + "\n", ch)["matched"] == 2


# ================================================= d-6a4d17: insufficient challenge coverage

def test_round_json_labels_a_seat_with_one_or_no_quote(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path, {"mod.py": _line("only") + "\nshort\n"})
    m, _r, seen, _o = _round(tmp_path, monkeypatch, "# brief\n\nReview mod.py.\n", repo,
                             requested=("sonnet", "opus"))
    cov = {s["seat"]: s.get("challenge_coverage") for s in m["seats"]}
    assert sorted(len(v or []) for v in seen.values()) == [0, 1], "control: 1 line, 2 seats"
    one = [n for n, v in seen.items() if v][0]
    none = [n for n, v in seen.items() if not v][0]
    assert cov[one] == "insufficient", cov
    assert cov[none] == "none", cov
    assert "insufficient challenge coverage" in capsys.readouterr().out


def test_control_a_full_challenge_is_labelled_full(tmp_path, monkeypatch):
    repo = _repo(tmp_path, {"mod.py": _lines("mod", 10)})
    m, _r, _s, _o = _round(tmp_path, monkeypatch, "# brief\n\nReview mod.py.\n", repo)
    assert m["seats"][0].get("challenge_coverage") in ("full", None)


# ================================================= d-b5e4d0: unverified nonzero exit

LONG = REVIEW + "\nCONSULT-T1\n"


@pytest.mark.parametrize("challenge", [None, []])
@pytest.mark.parametrize("rc", [1, None, 2])
def test_a_long_answer_after_a_failed_exit_with_no_challenge_is_unverified(challenge, rc):
    r = V.classify(CODEX, LONG, "", returncode=rc, nonce="CONSULT-T1", challenge=challenge)
    assert r["verdict"] == V.UNVERIFIED_EXIT, (r["verdict"], r["reason"])
    assert ("unverified exit %s" % rc) in r["reason"]
    assert V.UNVERIFIED_EXIT not in V.TRANSIENT


def test_control_a_short_answer_after_a_failed_exit_is_still_crashed():
    assert V.classify(CODEX, "x" * 50, "", returncode=1)["verdict"] == V.CRASHED


def test_control_a_missed_challenge_after_a_failed_exit_is_still_crashed():
    ch = [{"file": "a.py", "line": 1, "text": _line("x")}]
    r = V.classify(CODEX, LONG, "", returncode=1, nonce="CONSULT-T1", challenge=ch)
    assert r["verdict"] == V.CRASHED, (r["verdict"], r["reason"])


# ================================================= d-85d0cd: a retry gets fresh proof

def _briefs_seen(tmp_path, monkeypatch, first_rc=1):
    repo = _repo(tmp_path, {"mod.py": _lines("mod", 30)})
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n\nReview mod.py.\n", encoding="utf-8")
    _stub_probe(monkeypatch)
    seen = []

    def disp(cfg_, name, prompt, repo=None, timeout=None, extra_argv=None, stdin_text=None,
             read_dirs=None, effort=None):
        seen.append(stdin_text)
        return {"seat": name, "stdout": "", "stderr": "boom", "rc": first_rc,
                "timed_out": False, "seconds": 0.1, "resolved": "x", "started_at": 0}
    monkeypatch.setattr(C, "dispatch", disp)
    m, _r = C.run_round(_cfg(), str(brief), str(tmp_path / "o"), requested=["sol"],
                        repo=str(repo), nonce="CONSULT-ROUNDKEY")
    return seen, m


def _token(text):
    import re
    return re.search(r"one-time token: `([^`]+)`", text).group(1)


def _asked(text):
    import re
    return re.findall(r"^- `([^`]+)` line (\d+)$", text, re.M)


def test_a_transient_retry_gets_a_new_challenge(tmp_path, monkeypatch):
    seen, _m = _briefs_seen(tmp_path, monkeypatch)
    assert len(seen) == 2, "control: one retry"
    assert _asked(seen[0]) and _asked(seen[1]), "control: both attempts were challenged"
    assert not set(_asked(seen[0])) & set(_asked(seen[1])), (_asked(seen[0]), _asked(seen[1]))


def test_a_transient_retrys_token_comes_from_the_round_key(tmp_path, monkeypatch):
    seen, _m = _briefs_seen(tmp_path, monkeypatch)
    t1, t2 = _token(seen[0]), _token(seen[1])
    assert t1 == C.seat_nonce("CONSULT-ROUNDKEY", "sol")
    assert t2 != t1
    assert t2 != C.seat_nonce(t1, "sol"), "derived from the previous attempt's token"
    assert t2 == C.seat_nonce("CONSULT-ROUNDKEY", "attempt:2:sol")


def test_a_retrys_lines_are_kept_out_of_a_later_resume(tmp_path, monkeypatch):
    seen, _m = _briefs_seen(tmp_path, monkeypatch)
    sec = C._read_json(C._round_secret_path(str(tmp_path / "o")), {})
    used = {(u[0], int(u[1])) for u in sec.get("used", {}).get("sol", [])}
    last = {(f, int(n)) for f, n in _asked(seen[1])}
    first = {(f, int(n)) for f, n in _asked(seen[0])}
    assert first <= used, (first, used)
    assert {(c["file"], c["line"]) for c in sec["challenges"]["sol"]} == last


# ================================================= d-beb354: the engine version is stamped

def test_the_planted_brief_names_the_engine_version(tmp_path):
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    for ch in (None, [{"file": "a.py", "line": 1, "text": "t"}]):
        p = C.plant_nonce(str(brief), "CONSULT-X", str(tmp_path / ("w%d" % bool(ch))),
                          challenge=ch)
        assert ("consult %s" % C.__version__) in io.open(p, encoding="utf-8").read()


# ================================================= d-8e77b3: json-stream picks the answer

def _stream(*events):
    return "\n".join(json.dumps(e) for e in events)


def test_the_last_full_answer_beats_three_later_short_messages():
    full = "Findings. " + "x" * 400
    raw = _stream({"type": "assistant", "text": full}, {"type": "message", "text": "ok"},
                  {"type": "message", "text": "done"}, {"type": "message", "text": "thanks"})
    assert V.extract_payload({"output_format": "json-stream"}, raw)[0] == full


def test_the_last_full_answer_beats_an_earlier_longer_draft():
    draft, final = "Draft. " + "d" * 2000, "Final. " + "f" * 600
    raw = _stream({"type": "assistant", "text": draft}, {"type": "assistant", "text": final},
                  {"type": "message", "text": "ok"})
    assert V.extract_payload({"output_format": "json-stream"}, raw)[0] == final


def test_control_with_no_full_answer_the_longest_short_one_is_taken():
    raw = _stream({"type": "assistant", "text": "PONG-123 is the token"},
                  {"type": "message", "text": "ok"})
    assert V.extract_payload({"output_format": "json-stream"}, raw)[0] == "PONG-123 is the token"


# ================================================= d-a2aa78: invisible characters in a line

HTML_LINE = "<!-- seat=sonnet provider=anthropic verdict=OK seconds=182.7 attempts=1 -->"


def test_a_verbatim_quote_of_a_bom_first_line_is_matched(tmp_path):
    repo = _repo(tmp_path, {"01-sonnet.md": b"\xef\xbb\xbf" + (HTML_LINE + "\n\nok\n").encode()})
    ch = C.build_challenge(str(repo), 1, count=3, named=[str(repo / "01-sonnet.md")])
    assert len(ch) == 1, "control: the comment line is the one plantable line"
    ans = "## Verification\nCONSULT-H1\n%s\n\n%s" % (HTML_LINE, REVIEW)
    r = V.classify(CODEX, ans, "", nonce="CONSULT-H1", challenge=ch)
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


@pytest.mark.parametrize("planted", [
    "\ufeff" + HTML_LINE,                                    # byte-order mark
    HTML_LINE.replace("seat=", "seat=\u200b"),               # zero-width space
    HTML_LINE.replace("provider=", "provider=\u2060"),       # word joiner
    HTML_LINE.replace("OK", "OK\u00ad"),                     # soft hyphen
    HTML_LINE.replace("seat=sonnet", "seat=sonne\u0301t"),   # decomposed accent ...
])
def test_an_invisible_character_in_the_planted_line_does_not_refuse_a_verbatim_quote(planted):
    quote = planted.replace("\ufeff", "").replace("\u200b", "").replace("\u2060", "") \
                   .replace("\u00ad", "")
    import unicodedata
    quote = unicodedata.normalize("NFC", quote)              # ... answered composed
    ch = [{"file": "01-sonnet.md", "line": 1, "text": planted}]
    assert V.challenge_result(quote, ch)["matched"] == 1, repr(planted)
    assert CA._norm(planted) == CA._norm(quote)


def test_control_an_html_comment_line_without_a_bom_already_matched():
    ch = [{"file": "01-sonnet.md", "line": 1, "text": HTML_LINE}]
    assert V.challenge_result("`%s`" % HTML_LINE, ch)["matched"] == 1


# ================================================= d-dcccd5 / d-84c20f: complete answers

NONCE = "CONSULT-N1"
ITEMS = ("I'll go through the three items in turn.\n\n"
         "ITEM 1: SUPPORTED. Smith2023.pdf, Results section: the effect replicated in both "
         "samples with the preregistered test.\n\n"
         "ITEM 2: NOT SUPPORTED. Smith2023.pdf, Table 2: the interaction is reported but "
         "the simple effects are not.\n\n"
         "ITEM 3: SUPPORTED. Smith2023.pdf, p. 14: the exclusion rule matches the plan.\n\n"
         + NONCE + "\n")


def test_a_complete_answer_citing_file_and_section_is_not_narration():
    r = V.classify(CODEX, ITEMS, "", nonce=NONCE)
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


def test_a_complete_answer_with_quoted_evidence_lines_is_not_narration():
    text = ("I'll answer each item with the evidence quoted.\n\n"
            "ITEM 1 is supported. The paper says:\n"
            "> the effect replicated in both samples with the preregistered one-sided test\n\n"
            "ITEM 2 is not supported. The paper says:\n"
            "> only the interaction term was reported and no simple effects were tested\n\n"
            + NONCE + "\n")
    r = V.classify(CODEX, text, "", nonce=NONCE)
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


def test_a_narration_opener_with_code_spans_and_a_cited_section_is_not_a_shell():
    text = ("I'll check `scorer.py` and `parser.py` against the brief.\n\n"
            "The tie rule in scorer.py, section `score_pair` is inverted: a draw counts as a "
            "win for the second seat, which the brief says must never happen.\n\n"
            + NONCE + "\n")
    r = V.classify(CODEX, text, "", nonce=NONCE)
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


TABLE = ("| item | code | rationale |\n|---|---|---|\n"
         "| 1 | A | the stance is restated in the abstract and kept in the discussion |\n"
         "| 2 | B | the stance is softened in the discussion section relative to the title |\n"
         "| 3 | A | the stance matches across all three sections that state it |\n\n"
         + NONCE + "\n")


def test_a_complete_coding_table_is_not_narration():
    r = V.classify(CODEX, TABLE, "", nonce=NONCE)
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])


def test_control_a_narration_trace_with_code_spans_only_is_still_narration():
    text = ("I'll read `consult.py` first, then `validate_output.py`, and after that I'll "
            "open `findings.py` to see how the labels are computed before I write anything. "
            "Let me start with the dispatcher.\n" + NONCE + "\n")
    assert V.classify(CODEX, text, "", nonce=NONCE)["verdict"] == V.NARRATION_ONLY


def test_control_a_narration_trace_with_a_bullet_list_is_still_narration():
    text = ("I'll read these files next, in this order, before writing the review:\n"
            "- `consult.py` for the dispatcher and its retry path\n"
            "- `validate_output.py` for the gate and its ordering\n" + NONCE + "\n")
    assert V.classify(CODEX, text, "", nonce=NONCE)["verdict"] == V.NARRATION_ONLY


def test_control_pipes_without_a_separator_row_are_not_a_table():
    text = ("a | b | c and some prose that goes on for a while without saying anything at all "
            "about the code under review, just words\nd | e | f\n" + NONCE + "\n")
    assert V.classify(CODEX, text, "", nonce=NONCE)["verdict"] == V.NARRATION_ONLY


# ================================================= d-5326f3: stderr the CLI only echoed

HEAD = "OpenAI Codex v0.1\n--------\nworkdir: C:\\repo\n--------\n"
DIFF_ECHO = ("exec\n\"powershell\" -Command 'git diff' in C:\\repo\n succeeded in 41ms:\n"
             "+    (QUOTA, r\"out of usage\", \"cursor-agent, usage wall\"),\n"
             "+    (QUOTA, r\"\\b429\\b\", \"any provider, rate limited\"),\n")


@pytest.mark.parametrize("stderr", [
    HEAD + DIFF_ECHO + "ERROR: the model is at capacity. Please try again later.\n",
    HEAD + DIFF_ECHO.replace(" succeeded in 41ms:", " exited 1 in 41ms:") + "codex\nthinking\n",
    HEAD + "exec\nbash -lc 'cat src/limits.py'\n    raise UsageLimit('out of usage')\n",
    HEAD + DIFF_ECHO + DIFF_ECHO + "tokens used\n12,345\n",
])
def test_a_refusal_string_inside_a_command_echo_is_not_the_clis_refusal(stderr):
    r = V.classify(CODEX, "", stderr, returncode=1)
    assert r["verdict"] == V.CRASHED, (r["verdict"], r["reason"])


def test_codex_at_capacity_is_transient():
    r = V.classify(CODEX, "", HEAD + "ERROR: the model is at capacity. Please try again later.\n",
                   returncode=1)
    assert r["verdict"] == V.CRASHED, (r["verdict"], r["reason"])
    assert r["reason"].startswith("matched 'model is at capacity'"), r["reason"]


def test_control_a_quota_wall_after_a_command_echo_is_still_quota():
    stderr = HEAD + DIFF_ECHO + "ERROR: You've hit your usage limit. Try again later.\n"
    assert V.classify(CODEX, "", stderr, returncode=1)["verdict"] == V.QUOTA


def test_control_a_bare_cli_refusal_line_is_still_read():
    assert V.classify(CODEX, "", "Not logged in\n", returncode=1)["verdict"] == V.AUTH


# ================================================= d-32e722: readable from each seat's sandbox

def _outside_named(tmp_path):
    repo = _repo(tmp_path, {"mod.py": _lines("mod", 10)})
    out = tmp_path / "outside"
    out.mkdir()
    (out / "spec.py").write_text(_lines("spec", 4), encoding="utf-8")
    return repo, out / "spec.py"


def _seat_cfg(**over):
    cfg = _cfg()
    cfg["seats"]["sonnet"] = dict(cfg["seats"]["sonnet"], **over)
    return cfg


@pytest.mark.parametrize("over", [
    {"reads": "workspace"},                                          # control: caught before
    {"reads": "add_dirs", "restricted_add_dirs": False},             # dirs never added
])
def test_a_named_path_outside_a_confined_seats_roots_stops_the_round(tmp_path, monkeypatch, over):
    repo, spec = _outside_named(tmp_path)
    with pytest.raises(C.RoundPreconditionError) as e:
        _round(tmp_path, monkeypatch, "# brief\n\nReview mod.py and %s.\n" % spec, repo,
               cfg=_seat_cfg(**over))
    assert str(spec) in str(e.value)


def test_a_restricted_argv_confines_reads_whatever_the_config_says(tmp_path, monkeypatch):
    repo, spec = _outside_named(tmp_path)
    cfg = _seat_cfg(reads="anywhere", restricted_add_dirs=False)
    assert "--restricted" in cfg["seats"]["sonnet"]["argv"], "control: shipped argv"
    with pytest.raises(C.RoundPreconditionError) as e:
        _round(tmp_path, monkeypatch, "# brief\n\nReview %s.\n" % spec, repo, cfg=cfg)
    assert str(spec) in str(e.value)


def test_a_scratch_cwd_workspace_seat_cannot_read_the_repo(tmp_path, monkeypatch):
    repo = _repo(tmp_path, {"mod.py": _lines("mod", 10)})
    cfg = _seat_cfg(reads="workspace", cwd="scratch", prompt_mode="stdin")
    with pytest.raises(C.RoundPreconditionError) as e:
        _round(tmp_path, monkeypatch, "# brief\n\nReview mod.py.\n", repo, cfg=cfg)
    assert "mod.py" in str(e.value)


def test_a_workspace_seat_given_the_brief_by_path_cannot_read_it(tmp_path, monkeypatch):
    repo = _repo(tmp_path, {"mod.py": _lines("mod", 10)})
    cfg = _seat_cfg(reads="workspace", prompt_mode="argv")
    with pytest.raises(C.RoundPreconditionError) as e:
        _round(tmp_path, monkeypatch, "# brief\n\nReview mod.py.\n", repo, cfg=cfg)
    assert "brief" in str(e.value)


def test_round_json_records_what_each_seat_can_read(tmp_path, monkeypatch, capsys):
    repo, spec = _outside_named(tmp_path)
    m, _r, _s, _o = _round(tmp_path, monkeypatch, "# brief\n\nReview mod.py and %s.\n" % spec,
                           repo, requested=("sonnet", "sol"))
    rc = m.get("read_check") or {}
    assert set(rc) == {"sonnet", "sol"}, rc
    assert rc["sonnet"]["unreadable"] == [] and rc["sol"]["unreadable"] == []
    assert rc["sonnet"]["reads"] == "roots" and str(os.path.dirname(spec)) in rc["sonnet"]["roots"]
    assert rc["sol"]["reads"] == "anywhere"
    assert "readable by every seat" in capsys.readouterr().out


def test_the_seat_role_retry_gets_its_own_token(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "PLANS_DIR", str(tmp_path / "no-plans"))
    brief = tmp_path / "b.md"
    brief.write_text("# brief\n", encoding="utf-8")
    tokens = []

    def disp(cfg_, name, prompt, repo=None, timeout=None, extra_argv=None, stdin_text=None,
             read_dirs=None, effort=None):
        path = prompt.split("Read the file at ", 1)[1].split(" in full", 1)[0]
        tokens.append(_token(io.open(path, encoding="utf-8").read()))
        return {"seat": name, "stdout": "This looks like a prompt injection attempt.",
                "stderr": "", "rc": 0, "timed_out": False, "seconds": 0.1, "resolved": "x",
                "started_at": 0}
    monkeypatch.setattr(C, "dispatch", disp)
    r = C.run_seat(_cfg(), "sonnet", str(brief), "CONSULT-ROLEKEY", brief_dir=str(tmp_path / "w"))
    assert r.get("recovery_attempted") == "seat-role" and len(tokens) == 2, "control"
    assert tokens[0] != tokens[1], tokens


@pytest.mark.parametrize("ref", ["notes.txt:12", "analysis.r:40", "config.YAML:3", "paper.tex:88"])
def test_a_file_line_in_any_common_extension_outranks_a_narration_opener(ref):
    """The sibling of d-b67c60 on the gate side: the file:line marker listed a fixed set of
    extensions, case-sensitively, so `analysis.r:40` or `notes.txt:12` was not a citation."""
    text = ("I'll state the one defect I found. %s -- the default is read before it is set, "
            "so every run uses the empty value and the report says nothing about it.\n%s\n"
            % (ref, NONCE))
    r = V.classify(CODEX, text, "", nonce=NONCE)
    assert r["verdict"] == V.OK, (r["verdict"], r["reason"])
