"""Evidence rule v2 (owner, 2026-12-19): every consult is evidence-based; an unevidenced claim is
flagged OPINION. One probe per member of each class, each watched failing on 1.1.

Labels (an ordinary round's findings):
  QUOTE-VERIFIED   a `> ` quote matched the cited file
  SEARCH-VERIFIED  a `Searched: "<text>" in <path>` that the script ran and found nothing
                   (a finding about something MISSING)
  CHECK-PROPOSED   a check step, never run by consult
  OPINION          none of these; `declared` when the finding says "No evidence available: <why>",
                   `undeclared` (a format gap) when it says nothing
The off switch is gone: `--no-evidence-clause` and `evidence_clause: false` are refused, loudly.
The policy is recorded in ROUND.json, in every findings.json and on the first line of the report.
"""
import io
import json
import os
import subprocess
import sys

import pytest

import consult as C
import findings as F
import validate_output as V

HERE = os.path.dirname(os.path.abspath(__file__))
CONSULT = os.path.join(os.path.dirname(HERE), "scripts", "consult.py")
WHY = "Why: the divisor is the count of items, so the mean is off by a factor."
WRONG = "Wrong if: a test of mean([1, 2, 3]) returns 2."


def _repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True, exist_ok=True)
    (repo / "stats.py").write_text(
        "def total(xs):\n    return sum(xs)\n\n\ndef mean(xs):\n"
        "    return total(xs) / len(xs)\n", encoding="utf-8")
    (repo / "pkg" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "pkg" / "b.py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / "outside.py").write_text("SECRET_SENTINEL_TEXT = 1\n", encoding="utf-8")
    return str(repo)


def _one(tmp_path, body):
    res = F.analyze(body, _repo(tmp_path))
    assert res["total"] == 1, res
    return res["findings"][0]


# ------------------------------------------------------------------ labels: names and members

def test_the_labels_say_what_was_checked_not_that_a_claim_is_true():
    assert F.QUOTE_VERIFIED == "QUOTE-VERIFIED"
    assert F.CHECK_PROPOSED == "CHECK-PROPOSED"
    assert F.SEARCH_VERIFIED == "SEARCH-VERIFIED"
    assert F.OPINION == "OPINION"
    for old in ("SUPPORTED", "REPRODUCIBLE", "UNSUPPORTED"):
        assert not hasattr(F, old), "the overclaiming label %s is gone" % old


def test_a_real_quote_is_quote_verified(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 wrong divisor\n   > return total(xs) / len(xs)\n   %s\n   %s\n"
             % (WHY, WRONG))
    assert f["label"] == F.QUOTE_VERIFIED and f["opinion"] is None


def test_a_check_step_is_check_proposed_and_never_run(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 wrong divisor\n   Check: python -c \"import stats\"\n   %s\n"
             % WRONG)
    assert f["label"] == F.CHECK_PROPOSED and f["reproduction_run_by_consult"] is False


def test_a_declared_opinion_is_opinion_declared_not_a_format_gap(tmp_path):
    f = _one(tmp_path, "1. I would rename total to sum_of.\n"
             "   No evidence available: a naming preference; no file line decides it.\n")
    assert f["label"] == F.OPINION and f["opinion"] == "declared"
    assert "format_gap" not in f["flags"]
    assert "naming preference" in f["no_evidence_reason"]


def test_an_undeclared_opinion_is_a_format_gap(tmp_path):
    f = _one(tmp_path, "1. I would rename total to sum_of; it reads better that way.\n")
    assert f["label"] == F.OPINION and f["opinion"] == "undeclared"
    assert "format_gap" in f["flags"]


@pytest.mark.parametrize("decl", ["No evidence available:", "No evidence available: n/a",
                                  "No evidence available: -"])
def test_an_empty_declaration_is_still_undeclared(tmp_path, decl):
    f = _one(tmp_path, "1. I would rename total.\n   %s\n" % decl)
    assert f["opinion"] == "undeclared" and "format_gap" in f["flags"]


def test_a_declaration_does_not_outrank_real_evidence(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 wrong divisor\n   > return total(xs) / len(xs)\n"
             "   No evidence available: none needed\n   %s\n" % WRONG)
    assert f["label"] == F.QUOTE_VERIFIED and f["opinion"] is None


def test_a_struck_quote_with_nothing_else_is_an_undeclared_opinion(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 wrong divisor\n   > return len(xs) * 2 + 7\n")
    assert f["label"] == F.OPINION and "struck_quote" in f["flags"]


# ------------------------------------------------------------- SEARCH-VERIFIED: absence route

def test_a_search_that_finds_nothing_is_search_verified(tmp_path):
    f = _one(tmp_path, "1. stats.py has no input check for an empty list.\n"
             "   Searched: \"if not xs\" in stats.py -- found none.\n   %s\n" % WRONG)
    assert f["label"] == F.SEARCH_VERIFIED, f
    s = f["searches"][0]
    assert s["status"] == "verified" and s["hits"] == 0 and s["files"] == ["stats.py"]


def test_a_search_that_finds_the_text_is_struck_not_verified(tmp_path):
    f = _one(tmp_path, "1. stats.py never calls total.\n"
             "   Searched: \"total(xs)\" in stats.py -- found none.\n")
    assert f["label"] == F.OPINION, "the script found it, so the absence claim is false"
    assert f["searches"][0]["status"] == "struck" and f["searches"][0]["hits"] >= 1
    assert "search_found_hits" in f["flags"]


def test_a_search_matches_like_quotes_do_case_and_spacing(tmp_path):
    f = _one(tmp_path, "1. no total call.\n   Searched: \"RETURN   TOTAL(xs)\" in stats.py\n")
    assert f["searches"][0]["status"] == "struck", "normalised like a quote: case and spaces"


def test_a_search_in_a_file_that_does_not_resolve_is_struck(tmp_path):
    f = _one(tmp_path, "1. no check.\n   Searched: \"if not xs\" in nothere.py\n")
    assert f["label"] == F.OPINION and f["searches"][0]["status"] == "struck"
    assert "nothere.py" in f["searches"][0]["reason"]


def test_a_search_needs_a_text_long_enough_to_mean_something(tmp_path):
    f = _one(tmp_path, "1. no check.\n   Searched: \"x\" in stats.py\n")
    assert f["searches"][0]["status"] == "struck"


def test_a_search_with_no_file_is_struck(tmp_path):
    f = _one(tmp_path, "1. no check.\n   Searched: \"if not xs\"\n")
    assert f["searches"][0]["status"] == "struck"


def test_a_search_over_a_folder_covers_every_text_file_in_it(tmp_path):
    ok = _one(tmp_path, "1. no z.\n   Searched: \"z = 3\" in pkg/\n")
    assert ok["label"] == F.SEARCH_VERIFIED and sorted(ok["searches"][0]["files"]) == [
        "pkg/a.py", "pkg/b.py"]
    hit = _one(tmp_path, "1. no y.\n   Searched: \"y = 2\" in pkg/\n")
    assert hit["searches"][0]["status"] == "struck", "a hit in any file of the folder strikes it"


def test_a_search_never_reads_outside_the_repo(tmp_path):
    f = _one(tmp_path, "1. no secret.\n   Searched: \"SECRET_SENTINEL_TEXT\" in ../outside.py\n")
    assert f["searches"][0]["status"] == "struck", "a path outside the repo is not searched"
    absf = str(tmp_path / "outside.py")
    f2 = _one(tmp_path, "1. no secret.\n   Searched: \"SECRET_SENTINEL_TEXT\" in %s\n" % absf)
    assert f2["searches"][0]["status"] == "struck"


def test_a_search_outside_the_repo_is_never_run_either_way(tmp_path):
    """Struck because it was NOT RUN, not because it ran and found its text; and an absence
    outside the repo is never verified (mutation EV2 survived the test above, whose text is in
    the outside file, so "found" and "not searched" both read struck)."""
    f = _one(tmp_path, "1. no secret.\n   Searched: \"SECRET_SENTINEL_TEXT\" in ../outside.py\n")
    assert f["searches"][0].get("hits") is None, f["searches"][0]
    g = _one(tmp_path, "1. no absent.\n   Searched: \"TEXT_NOT_IN_ANY_FILE_42\" in ../outside.py\n")
    assert g["searches"][0]["status"] != "verified", "an absence outside the repo was verified"
    assert g["label"] != F.SEARCH_VERIFIED, g["label"]


def test_every_search_line_must_hold(tmp_path):
    f = _one(tmp_path, "1. two absences.\n   Searched: \"if not xs\" in stats.py\n"
             "   Searched: \"return sum(xs)\" in stats.py\n")
    assert f["label"] == F.OPINION, "one of two searches found its text"


def test_a_search_inside_a_fence_is_not_a_search(tmp_path):
    f = _one(tmp_path, "1. no check.\n```\nSearched: \"if not xs\" in stats.py\n```\n")
    assert f["searches"] == [] and f["label"] != F.SEARCH_VERIFIED


# --------------------------------------------------------------------- counts, summary, policy

def test_counts_and_summary_name_every_label(tmp_path):
    text = ("1. stats.py:6 a\n   > return total(xs) / len(xs)\n"
            "2. b\n   Searched: \"if not xs\" in stats.py\n"
            "3. c\n   Check: pytest -q\n"
            "4. d\n   No evidence available: a matter of taste in names.\n"
            "5. e and nothing else to say about it here.\n")
    res = F.analyze(text, _repo(tmp_path))
    assert res["counts"] == {F.QUOTE_VERIFIED: 1, F.SEARCH_VERIFIED: 1, F.CHECK_PROPOSED: 1,
                             F.OPINION_DECLARED: 1, F.OPINION_UNDECLARED: 1}
    line = F.summary_line(res)
    for word in ("QUOTE-VERIFIED", "SEARCH-VERIFIED", "CHECK-PROPOSED", "OPINION (declared)",
                 "OPINION (undeclared"):
        assert word in line, (word, line)


def test_every_findings_result_carries_the_policy(tmp_path):
    res = F.analyze("1. x and some words to make it a finding\n", _repo(tmp_path))
    p = res["policy"]
    assert p["name"] == F.EVIDENCE_POLICY["name"] and p["always_on"] is True
    assert p["version"] >= 2 and p["rules"]


def test_the_policy_line_names_the_rule():
    line = F.policy_line()
    assert line.startswith("Evidence policy ") and "always on" in line and "OPINION" in line


def test_the_clause_teaches_every_route():
    for word in ("QUOTE-VERIFIED", "SEARCH-VERIFIED", "CHECK-PROPOSED", "OPINION",
                 "No evidence available:", "Searched:"):
        assert word in F.EVIDENCE_CLAUSE, word
    for old in ("SUPPORTED (", "REPRODUCIBLE", "UNSUPPORTED"):
        assert old not in F.EVIDENCE_CLAUSE


# ------------------------------------------------------------------ the off switch is refused

def _cli(args, env_extra=None, tmp_path=None):
    env = dict(os.environ)
    env.pop("CONSULT_CONFIG", None)
    if tmp_path is not None:
        env["CONSULT_STATE"] = str(tmp_path / "state")
    env.update(env_extra or {})
    p = subprocess.run([sys.executable, CONSULT] + args, capture_output=True, text=True,
                       env=env, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return p.returncode, p.stdout + p.stderr


@pytest.mark.parametrize("cmd", [["round"], ["run", "--seat", "sonnet"]])
def test_the_removed_flag_is_refused_with_the_reason(tmp_path, cmd):
    brief = tmp_path / "b.md"
    brief.write_text("# x\n", encoding="utf-8")
    rc, out = _cli(cmd + ["--brief", str(brief), "--out-dir", str(tmp_path / "o"),
                          "--no-evidence-clause"], tmp_path=tmp_path)
    assert rc == 2, out
    assert "evidence" in out.lower() and "always on" in out and "removed" in out, out
    assert not (tmp_path / "o").exists() or not os.listdir(str(tmp_path / "o")), \
        "nothing was dispatched or written"


def test_a_config_that_turns_the_clause_off_is_refused(tmp_path):
    cfgp = tmp_path / "c.json"
    cfgp.write_text(json.dumps({"evidence_clause": False}), encoding="utf-8")
    brief = tmp_path / "b.md"
    brief.write_text("# x\n", encoding="utf-8")
    rc, out = _cli(["round", "--brief", str(brief), "--out-dir", str(tmp_path / "o")],
                   {"CONSULT_CONFIG": str(cfgp)}, tmp_path=tmp_path)
    assert rc == 1 and "evidence_clause" in out and "always on" in out, out
    assert "unknown setting" not in out, "named with its reason, not as a typo"


def test_the_flag_is_not_advertised_as_an_option():
    rc, out = _cli(["round", "--help"])
    assert rc == 0
    assert "do not append the evidence" not in out


# --------------------------------------------------------------- the round records the policy

def _cfg():
    import consult_config as CFGMOD
    env = dict(os.environ)
    env.pop("CONSULT_CONFIG", None)
    return CFGMOD.load(env)[0]


def _stub_round(tmp_path, monkeypatch, answer, brief_text="# Review stats.py\n"):
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    brief = tmp_path / "brief.md"
    brief.write_text(brief_text, encoding="utf-8")
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})
    seen = []

    def seat(cfg_, name, brief_, nonce, repo=None, challenge=None, extra_read_dirs=None,
             **_kw):
        seen.append(io.open(brief_, encoding="utf-8").read())
        return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
                "verdict": V.OK, "reason": "", "text": answer, "chars": len(answer),
                "seconds": 0.1, "rc": 0, "raw_stdout": answer, "stderr": ""}
    monkeypatch.setattr(C, "run_seat", seat)
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"], repo=repo)
    return out, seen


def test_round_json_and_findings_json_record_the_policy(tmp_path, monkeypatch):
    out, seen = _stub_round(tmp_path, monkeypatch, "1. no check.\n   Searched: \"if not xs\" in stats.py\n")
    man = json.loads((out / "ROUND.json").read_text(encoding="utf-8"))
    pol = man["evidence_policy"]
    assert pol["always_on"] is True and pol["name"] == F.EVIDENCE_POLICY["name"]
    assert pol["clause"] == "appended"
    assert "evidence_clause" not in man, "the old on/off record is gone with the switch"
    fj = [p for p in out.iterdir() if p.name.endswith(".findings.json")][0]
    assert json.loads(fj.read_text(encoding="utf-8"))["policy"]["name"] == F.EVIDENCE_POLICY["name"]
    assert man["seats"][0]["evidence"]["counts"][F.SEARCH_VERIFIED] == 1


def test_the_report_opens_with_the_policy_line(tmp_path, monkeypatch, capsys):
    brief = tmp_path / "b.md"
    brief.write_text("# x\n", encoding="utf-8")
    _stub_round(tmp_path, monkeypatch, "1. a finding with enough words in it to count here.\n")
    out = capsys.readouterr().out
    first = [ln for ln in out.splitlines() if ln.strip()][0]
    assert first.startswith("Evidence policy "), first
