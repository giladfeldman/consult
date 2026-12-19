"""Evidence, not opinion, in an ordinary round (owner requirement, 2026-12-18).

Every finding a seat reports is labelled by code: QUOTE-VERIFIED (a `> ` quote that matches the
cited file), CHECK-PROPOSED (a check step, which consult never runs) or OPINION (renamed in 1.2
from SUPPORTED / REPRODUCIBLE / UNSUPPORTED; the 1.2 additions are in test_evidence_rule_v2).
Class members, one probe each; each was run against the code before findings.py existed:
  1. a finding with no quote at all             -> OPINION
  2. an invented quote                          -> struck, OPINION
  3. a real quote (two-sided control)           -> QUOTE-VERIFIED
  4. empty reasoning                            -> flagged no_reasoning
  5. no falsifier                               -> flagged no_falsifier
  6. a reproduction step only                   -> CHECK-PROPOSED, and the step is NOT run
  7. findings are never dropped                 -> every numbered item is labelled
  8. a quote shorter than the minimum           -> struck
  9. the brief copy gets the clause once; the committed brief is never edited
 10. a round writes NN-seat.findings.json and an `evidence` row in ROUND.json
"""
import json
import os

import consult as C
import findings as F
import validate_output as V

SRC = ("def total(xs):\n"
       "    # sums the list, skipping missing values\n"
       "    return sum(x for x in xs if x is not None)\n"
       "\n"
       "def mean(xs):\n"
       "    return total(xs) / len(xs)\n")


def _repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir(exist_ok=True)
    (r / "stats.py").write_text(SRC, encoding="utf-8")
    return str(r)


WHY = ("Why: len(xs) counts the None entries that total() skipped, so the "
       "denominator is too large and the mean is biased toward zero.")
WRONG = "Wrong if: mean([1, None, 3]) returns 2.0."


def _one(tmp_path, body):
    res = F.analyze(body, _repo(tmp_path))
    assert res["total"] == 1, res
    return res["findings"][0]


def test_a_finding_with_no_quote_is_unsupported(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 mean() is wrong for missing values.\n   %s\n   %s\n"
             % (WHY, WRONG))
    assert f["label"] == F.OPINION


def test_an_invented_quote_is_struck_and_does_not_support(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 mean divides by the wrong count\n"
             "   > return total(xs) / count_non_missing(xs)\n   %s\n   %s\n" % (WHY, WRONG))
    assert f["label"] == F.OPINION
    assert "struck_quote" in f["flags"]
    assert f["quotes"][0]["status"] == "struck"


def test_a_real_quote_supports_the_finding(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 mean divides by the wrong count\n"
             "   > return total(xs) / len(xs)\n   %s\n   %s\n" % (WHY, WRONG))
    assert f["label"] == F.QUOTE_VERIFIED
    assert f["flags"] == []
    assert f["quotes"][0]["found_line"] == 6


def test_empty_reasoning_is_flagged(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 bad\n   > return total(xs) / len(xs)\n   %s\n" % WRONG)
    assert "no_reasoning" in f["flags"]
    assert f["label"] == F.QUOTE_VERIFIED          # a label, not a verdict: the quote still counts


def test_a_missing_falsifier_is_flagged(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 bad\n   > return total(xs) / len(xs)\n   %s\n" % WHY)
    assert "no_falsifier" in f["flags"]


def test_a_reproduction_step_is_reproducible_and_never_run(tmp_path):
    marker = tmp_path / "RAN.txt"
    cmd = "python -c \"open(r'%s','w').write('x')\"" % marker
    f = _one(tmp_path, "1. stats.py:6 mean is biased\n   %s\n   %s\n   Check: %s\n"
             % (WHY, WRONG, cmd))
    assert f["label"] == F.CHECK_PROPOSED
    assert f["reproduction_run_by_consult"] is False
    assert not marker.exists(), "consult ran a model-proposed command"


def test_findings_are_never_dropped(tmp_path):
    body = ("Intro text.\n\n"
            "1. stats.py:6 first\n   > return total(xs) / len(xs)\n   %s\n   %s\n"
            "2. stats.py:1 second, pure opinion: I dislike the name.\n"
            "3. stats.py:3 third\n   > return sum(x for x in xs if x is not None)\n"
            % (WHY, WRONG))
    res = F.analyze(body, _repo(tmp_path))
    assert res["total"] == 3
    assert [f["label"] for f in res["findings"]] == [F.QUOTE_VERIFIED, F.OPINION, F.QUOTE_VERIFIED]
    assert res["counts"] == {F.QUOTE_VERIFIED: 2, F.SEARCH_VERIFIED: 0, F.CHECK_PROPOSED: 0,
                             F.OPINION_DECLARED: 0, F.OPINION_UNDECLARED: 1}


def test_a_too_short_quote_is_struck(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 bad\n   > len(xs)\n   %s\n   %s\n" % (WHY, WRONG))
    assert f["quotes"][0]["status"] == "struck"
    assert f["label"] == F.OPINION


def test_the_clause_goes_on_the_copy_once(tmp_path):
    b = tmp_path / "b.md"
    b.write_text("# Review stats.py\n", encoding="utf-8")
    assert F.ensure_evidence_clause(str(b)) is True
    assert F.ensure_evidence_clause(str(b)) is False
    assert b.read_text(encoding="utf-8").count("Evidence, not opinion") == 1


ANSWER = ("findings:\n\n"
          "1. stats.py:6 mean divides by the wrong count\n"
          "   > return total(xs) / len(xs)\n   %s\n   %s\n"
          "2. stats.py:1 I would rename total.\n" % (WHY, WRONG))


def _cfg():
    import consult_config as CFGMOD
    env = dict(os.environ)
    env.pop("CONSULT_CONFIG", None)
    return CFGMOD.load(env)[0]


def test_a_round_writes_labels_and_a_manifest_row(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    brief = tmp_path / "brief.md"
    brief.write_text("# Review stats.py for bugs\n", encoding="utf-8")
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})
    briefs_seen = []

    def seat(cfg_, name, brief_, nonce, repo=None, challenge=None, extra_read_dirs=None,
             **_kw):
        briefs_seen.append(open(brief_, encoding="utf-8").read())
        return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
                "verdict": V.OK, "reason": "", "text": ANSWER, "chars": len(ANSWER),
                "seconds": 0.1, "rc": 0, "raw_stdout": ANSWER, "stderr": ""}
    monkeypatch.setattr(C, "run_seat", seat)
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"], repo=repo)
    assert "Evidence, not opinion" in briefs_seen[0]
    assert "Evidence, not opinion" not in brief.read_text(encoding="utf-8")
    man = json.loads((out / "ROUND.json").read_text(encoding="utf-8"))
    ev = man["seats"][0]["evidence"]
    assert ev["counts"] == {F.QUOTE_VERIFIED: 1, F.SEARCH_VERIFIED: 0, F.CHECK_PROPOSED: 0,
                            F.OPINION_DECLARED: 0, F.OPINION_UNDECLARED: 1}
    assert man["seats"][0]["verdict"] == V.OK      # labels never change the verdict
    files = [p.name for p in out.iterdir() if p.name.endswith(".findings.json")]
    assert len(files) == 1, files


# ---------------------------------------------------------------- review round 1 (Sonnet)
# A real review of findings.py (2026-12-18) found these; each probe was watched failing first.

def test_an_inline_span_of_spaces_is_not_a_verified_quote(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 bad `%s`\n   %s\n   %s\n" % (" " * 14, WHY, WRONG))
    assert f["label"] == F.OPINION, f


def test_a_quote_far_from_its_cited_line_is_flagged(tmp_path):
    big = SRC + "".join("pad_%03d = %d\n" % (i, i) for i in range(60))
    r = tmp_path / "r"
    r.mkdir()
    (r / "stats.py").write_text(big, encoding="utf-8")
    res = F.analyze("1. stats.py:60 bad\n   > return total(xs) / len(xs)\n   %s\n   %s\n"
                    % (WHY, WRONG), str(r))
    assert "quote_far_from_cited_line" in res["findings"][0]["flags"]


def test_heading_style_findings_are_not_dropped(tmp_path):
    body = ("### 1. First\nstats.py:6\n> return total(xs) / len(xs)\n%s\n%s\n"
            "### 2. Second\nstats.py:1 opinion only.\n" % (WHY, WRONG))
    res = F.analyze(body, _repo(tmp_path))
    assert res["total"] == 2, res
    assert [f["label"] for f in res["findings"]] == [F.QUOTE_VERIFIED, F.OPINION]


def test_a_numbered_line_inside_a_fence_does_not_switch_modes(tmp_path):
    body = ("- stats.py:6 first bullet\n  > return total(xs) / len(xs)\n"
            "```\n1. not a finding\n```\n- stats.py:1 second bullet, opinion\n")
    assert F.analyze(body, _repo(tmp_path))["total"] == 2


def test_a_tilde_fence_hides_numbered_lines(tmp_path):
    body = ("1. stats.py:6 first\n   %s\n~~~\n2. inside a fence\n~~~\n" % WHY)
    assert F.analyze(body, _repo(tmp_path))["total"] == 1


def test_column_zero_sub_bullets_stay_with_their_finding(tmp_path):
    body = ("- stats.py:6 mean is biased\n- %s\n- %s\n- Check: python -m pytest -q\n"
            % (WHY, WRONG))
    res = F.analyze(body, _repo(tmp_path))
    assert res["total"] == 1, res
    assert res["findings"][0]["label"] == F.CHECK_PROPOSED
    assert res["findings"][0]["flags"] == []


def test_a_quote_spanning_a_blank_line_matches(tmp_path):
    f = _one(tmp_path, "1. stats.py:3 two functions\n"
             "   > return sum(x for x in xs if x is not None)\n"
             "   > def mean(xs):\n   %s\n   %s\n" % (WHY, WRONG))
    assert f["label"] == F.QUOTE_VERIFIED, f["quotes"]


def test_a_fence_or_an_empty_check_is_not_a_reproduction_step(tmp_path):
    f = _one(tmp_path, "1. stats.py:6 bad\n```\nreturn total(xs) / count(xs)\n```\n%s\n%s\n"
             % (WHY, WRONG))
    assert f["label"] == F.OPINION, "a fenced (unchecked) quote is not a reproduction step"
    f = _one(tmp_path, "1. stats.py:6 bad\n   %s\n   %s\n   Test: none\n" % (WHY, WRONG))
    assert f["label"] == F.OPINION
    f = _one(tmp_path, "1. stats.py:6 bad\n   %s\n   %s\n   Check:\n```\npython -m pytest\n```\n"
             % (WHY, WRONG))
    assert f["label"] == F.CHECK_PROPOSED, "a Check: label followed by a fence is a step"


def test_a_dot_folder_path_resolves(tmp_path):
    r = tmp_path / "r"
    (r / ".github").mkdir(parents=True)
    (r / ".github" / "ci.yml").write_text("run: python -m pytest -q --strict\n", encoding="utf-8")
    res = F.analyze("1. .github/ci.yml:1 bad\n   > run: python -m pytest -q --strict\n", str(r))
    assert res["findings"][0]["label"] == F.QUOTE_VERIFIED, res["findings"][0]


def test_a_path_inside_a_quote_is_not_a_citation(tmp_path):
    f = _one(tmp_path, "1. no citation here\n   > see stats.py:6 for return total(xs) / len(xs)\n")
    assert f["refs"] == [], f["refs"]


def test_the_summary_counts_findings_with_an_invented_quote(tmp_path):
    res = F.analyze("1. stats.py:6 bad\n   > return total(xs) / len(xs)\n"
                    "   > return median(xs) / len(xs)\n   %s\n   %s\n" % (WHY, WRONG),
                    _repo(tmp_path))
    assert "1 with a struck (unverified) quote" in F.summary_line(res)


def test_a_cited_repeat_past_the_fiftieth_is_not_flagged_far(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    (r / "rep.py").write_text("x = compute_the_value(a, b)\n" * 80, encoding="utf-8")
    res = F.analyze("1. rep.py:70 bad\n   > x = compute_the_value(a, b)\n   %s\n   %s\n"
                    % (WHY, WRONG), str(r))
    f = res["findings"][0]
    assert abs(f["quotes"][0]["found_line"] - 70) <= F.WINDOW and f["flags"] == [], f


def test_stacked_quotes_from_different_lines_are_checked_one_by_one(tmp_path):
    """A real round (2026-12-18) stacked lines 1 and 6 as consecutive `> ` lines; joined, the
    two real lines matched nothing and the finding lost its support."""
    f = _one(tmp_path, "1. stats.py:1 and stats.py:6 bad\n   > def total(xs):\n"
             "   > return total(xs) / len(xs)\n   > return median_of_everything(xs)\n"
             "   %s\n   %s\n" % (WHY, WRONG))
    st = [q["status"] for q in f["quotes"]]
    assert st == ["verified", "verified", "struck"], f["quotes"]
    assert f["label"] == F.QUOTE_VERIFIED


def test_a_real_passage_stays_one_quote(tmp_path):
    f = _one(tmp_path, "1. stats.py:5 bad\n   > def mean(xs):\n   > return total(xs) / len(xs)\n"
             "   %s\n   %s\n" % (WHY, WRONG))
    assert len(f["quotes"]) == 1 and f["quotes"][0]["status"] == "verified", f["quotes"]


def test_a_quote_near_any_citation_or_inside_a_range_is_not_far(tmp_path):
    """A real answer cited `stats.py:1` and `stats.py:5-6`; the quote on line 6 was flagged far
    because only the first citation was used, and the range end was ignored."""
    big = SRC + "".join("pad_%03d = %d\n" % (i, i) for i in range(60))
    r = tmp_path / "r"
    r.mkdir()
    (r / "stats.py").write_text(big, encoding="utf-8")
    body = ("1. stats.py:60 and stats.py:1-6 bad\n   > return total(xs) / len(xs)\n   %s\n   %s\n"
            % (WHY, WRONG))
    f = F.analyze(body, str(r))["findings"][0]
    assert f["flags"] == [], f
    assert "stats.py:1-6" in f["refs"]


def test_a_bare_line_reference_means_the_last_named_file(tmp_path):
    big = SRC + "".join("pad_%03d = %d\n" % (i, i) for i in range(60))
    r = tmp_path / "r"
    r.mkdir()
    (r / "stats.py").write_text(big, encoding="utf-8")
    body = ("1. `stats.py:60` and `:5-6` bad\n   > return total(xs) / len(xs)\n   %s\n   %s\n"
            % (WHY, WRONG))
    f = F.analyze(body, str(r))["findings"][0]
    assert f["refs"] == ["stats.py:60", "stats.py:5-6"], f["refs"]
    assert f["flags"] == [], f
    assert F.analyze("1. at :12 only, no file\n", str(r))["findings"][0]["refs"] == []


def test_a_labeller_crash_is_recorded_not_hidden(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    brief = tmp_path / "brief.md"
    brief.write_text("# Review stats.py for bugs\n", encoding="utf-8")
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: {
        "seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
        "verdict": V.OK, "reason": "", "text": ANSWER, "chars": len(ANSWER),
        "seconds": 0.1, "rc": 0, "raw_stdout": ANSWER, "stderr": ""})

    def boom(*a, **k):
        raise ValueError("labeller bug")
    monkeypatch.setattr(F, "analyze", boom)
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"], repo=repo)
    man = json.loads((out / "ROUND.json").read_text(encoding="utf-8"))
    assert "labeller bug" in man["seats"][0]["evidence"]["error"]
    assert man["seats"][0]["verdict"] == V.OK


def test_a_resumed_seat_is_not_relabelled_from_an_empty_text(tmp_path, monkeypatch):
    """Review round 2 (Sonnet): a resumed row carries text="" and was analysed as 0 findings,
    overwriting the seat's real findings.json with a clean-looking empty label."""
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    brief = tmp_path / "brief.md"
    brief.write_text("# Review stats.py for bugs\n", encoding="utf-8")
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: {
        "seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
        "verdict": V.OK, "reason": "", "text": ANSWER, "chars": len(ANSWER),
        "seconds": 0.1, "rc": 0, "raw_stdout": ANSWER, "stderr": ""})
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"], repo=repo)
    before = {p.name: p.read_text(encoding="utf-8") for p in out.iterdir()
              if p.name.endswith(".findings.json")}
    assert before and json.loads(next(iter(before.values())))["total"] == 2
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"], repo=repo, resume=True)
    after = {p.name: p.read_text(encoding="utf-8") for p in out.iterdir()
             if p.name.endswith(".findings.json")}
    assert after == before, "a resumed seat's findings are left as they were"
    man = json.loads((out / "ROUND.json").read_text(encoding="utf-8"))
    assert man["seats"][0].get("resumed")
    ev = man["seats"][0].get("evidence")
    assert ev is None or ev.get("total") == 2, ev


# ------------------------------------------------- 2026-12-19 three-model round (Sol, Sonnet, Fable)

def test_a_brief_that_mentions_the_heading_still_gets_the_clause(tmp_path):
    """findings.py skipped the clause when the owner's brief merely contained the heading text."""
    b = tmp_path / "b.md"
    b.write_text("# Review\n\n## Evidence, not opinion\n\nMy own notes on the rule.\n",
                 encoding="utf-8")
    assert F.ensure_evidence_clause(str(b)) is True
    body = b.read_text(encoding="utf-8")
    assert F.EVIDENCE_MARKER in body and "Why:" in body
    assert F.ensure_evidence_clause(str(b)) is False, "appended once"


def _round_with(tmp_path, monkeypatch, cfg_overrides):
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    brief = tmp_path / "brief.md"
    brief.write_text("# Review stats.py for bugs\n", encoding="utf-8")
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})
    monkeypatch.setattr(C, "run_seat", lambda cfg_, name, *a, **k: {
        "seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
        "verdict": V.OK, "reason": "", "text": ANSWER, "chars": len(ANSWER),
        "seconds": 0.1, "rc": 0, "raw_stdout": ANSWER, "stderr": ""})
    cfg = _cfg()
    cfg.update(cfg_overrides)
    C.run_round(cfg, str(brief), str(out), requested=["sonnet"], repo=repo)
    return json.loads((out / "ROUND.json").read_text(encoding="utf-8"))


def test_no_config_key_turns_the_rule_off(tmp_path, monkeypatch):
    """1.2: always on. Keys that used to (or might be guessed to) switch it off do nothing."""
    man = _round_with(tmp_path, monkeypatch, {"evidence_clause": False,
                                              "_evidence_clause_set_by": "x",
                                              "_evidence_brief_by": "debate"})
    assert man["evidence_policy"]["clause"] == "appended", man["evidence_policy"]


def test_a_debate_stage_brief_is_not_given_the_clause_twice(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    brief = tmp_path / "brief.md"
    brief.write_text("# a debate stage brief\n", encoding="utf-8")
    monkeypatch.setattr(C, "probe", lambda cfg_, n: {
        "seat": n, "provider": cfg_["seats"][n]["provider"], "display": n, "verdict": V.OK,
        "ok": True, "seconds": 0.1, "reason": "stub"})
    seen = []

    def seat(cfg_, name, brief_, *a, **k):
        seen.append(open(brief_, encoding="utf-8").read())
        return {"seat": name, "provider": cfg_["seats"][name]["provider"], "display": name,
                "verdict": V.OK, "reason": "", "text": ANSWER, "chars": len(ANSWER),
                "seconds": 0.1, "rc": 0, "raw_stdout": ANSWER, "stderr": ""}
    monkeypatch.setattr(C, "run_seat", seat)
    C.run_round(_cfg(), str(brief), str(out), requested=["sonnet"], repo=repo,
                evidence_brief_by="debate")
    man = json.loads((out / "ROUND.json").read_text(encoding="utf-8"))
    assert man["evidence_policy"]["clause"] == "stated by the debate brief"
    assert F.EVIDENCE_MARKER not in seen[0]
