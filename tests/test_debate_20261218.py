"""consult debate (v1.1): evidence check, routing, guard, preferred pair, report, decisions.

Every debate here runs on stub seats: the asker returns scripted answers per (stage, seat), so
each outcome is reached on purpose and its guard can be broken by dev/mutate.sh (L*).
"""
import io
import json
import os
import re
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import consult as C  # noqa: E402
import debate as D  # noqa: E402

PROV = {"opus": "anthropic", "sonnet": "anthropic", "fable": "anthropic", "sol": "openai",
        "luna": "openai"}
LINES = [
    "Study 1 replicated the original effect with d = 0.21, 95% CI [0.05, 0.37].",
    "The sample size was 400 participants recruited online.",
    "Study 2 found no effect, d = 0.02, 95% CI [-0.12, 0.16].",
    "The authors conclude that the replication evidence is mixed.",
    "Table 2 reports the preregistered exclusion of 12 participants.",
]
Q1 = {"evidence": "E1", "line": 1, "text": "replicated the original effect with d = 0.21"}
Q3 = {"evidence": "E1", "line": 3, "text": "Study 2 found no effect, d = 0.02"}
Q4 = {"evidence": "E1", "line": 4, "text": "the replication evidence is mixed"}
FAKE = {"evidence": "E1", "line": 2, "text": "the effect was large and robust across all labs"}


@pytest.fixture
def ev(tmp_path):
    p = tmp_path / "paper.txt"
    p.write_text("\n".join(LINES) + "\n", encoding="utf-8")
    return D.load_evidence([str(p)])


def frame(stakes="critical", options=("yes", "no"), n=1):
    return {"question": "Did the replication succeed?",
            "claims": [{"id": "C%d" % i, "text": "The replication succeeded (claim %d)" % i,
                        "options": list(options), "stakes": stakes} for i in range(1, n + 1)],
            "_sha256": "x"}


def dcfg(**kw):
    d = dict(D.DEFAULTS)
    d.update({"debaters": ["opus", "sonnet", "sol"], "judge": "opus", "guard_judge": "sol",
              "preferred_pairs": [["opus", "sol"]]})
    d.update(kw)
    return d


def ans(rows):
    """rows: [(cid, verdict, quotes, changed_by)] -> an answer text the gate would accept."""
    claims = []
    for r in rows:
        cid, v, qs = r[0], r[1], r[2]
        row = {"id": cid, "verdict": v, "confidence": "high", "quotes": qs,
               "reasoning": "The quoted lines in E1 state this directly, so the verdict follows.",
               "would_change_my_mind": "A corrected table reporting the opposite result.",
               "deterministic_check": {"kind": "count", "evidence": "E1", "text": "Study 2",
                                       "expected": 1}}
        if len(r) > 3:
            row["changed_by"] = r[3]
        claims.append(row)
    return "## Verdicts\n\n1. ok\n\n```json\n%s\n```\n" % json.dumps({"claims": claims})


def ruling(cid="C1", action="unresolved", verdict=None, can=False, quotes=(), counter=False,
           assessed=True, rationale="The dissent rests on Study 2 alone and is noted.",
           critical=False):
    return "## Rulings\n\n1. x\n\n```json\n%s\n```\n" % json.dumps({"rulings": [{
        "id": cid, "action": action, "verdict": verdict, "can_resolve_from_evidence": can,
        "deciding_quotes": list(quotes), "counterevidence_against_majority": counter,
        "dissent_assessed": assessed, "dissent_rationale": rationale,
        "critical_unresolved": critical, "reasoning": "r"}]})


class Stub(object):
    """script[(stage, seat)] = text, or None for a failed seat. Stage names: stage1, round1,
    round2, judge, guard. A missing debate-round entry repeats the seat's last answer."""

    def __init__(self, script):
        self.script = script
        self.calls = []
        self.briefs = {}

    def __call__(self, stage, briefs, label_seat, effort):
        out = {}
        for l, seat in label_seat.items():
            self.calls.append((stage, seat, effort))
            self.briefs[(stage, seat)] = briefs[l]
            key = (stage, seat)
            if key not in self.script and stage.startswith("round"):
                prev = [k for k in self.script if k[1] == seat and k[0] in
                        ("stage1", "round1", "round2") and k[0] < stage or k == ("stage1", seat)]
                key = sorted(prev)[-1] if prev else key
            text = self.script.get(key)
            out[l] = {"ok": text is not None, "text": text or "", "seat": seat,
                      "provider": PROV[seat], "reason": "" if text else "TIMEOUT"}
        return out


def run(tmp_path, ev, script, fr=None, cfg=None):
    stub = Stub(script)
    rec = D.run_debate(fr or frame(), ev, cfg or dcfg(), stub, str(tmp_path / "out"), PROV,
                       str(tmp_path / "state"), run_id="t1", log=lambda *a: None)
    return rec, stub


# --------------------------------------------------------------------- evidence check

def test_a_fabricated_quote_is_struck_and_a_real_one_kept(ev):
    by = {e["id"]: e for e in ev}
    assert D.check_quote(Q1, by)["status"] == "verified"
    s = D.check_quote(FAKE, by)
    assert s["status"] == "struck" and "not found" in s["reason"]


def test_quote_normalisation_and_line_numbers(ev):
    by = {e["id"]: e for e in ev}
    curly = {"evidence": "E1", "line": 4, "text": "  The authors   CONCLUDE that the replication"}
    assert D.check_quote(curly, by)["status"] == "verified"
    pref = {"evidence": "E1", "line": 2, "text": "    2| The sample size was 400 participants"}
    assert D.check_quote(pref, by)["status"] == "verified"
    wrong = D.check_quote(dict(Q3, line=5), by)
    assert wrong["status"] == "verified" and wrong["found_line"] == 3 and "not at the cited" in wrong["reason"]
    span = {"evidence": "E1", "line": 1, "text": "[0.05, 0.37]. The sample size was 400"}
    assert D.check_quote(span, by)["status"] == "verified"


def test_short_unknown_and_missing_quotes_are_struck(ev):
    by = {e["id"]: e for e in ev}
    assert D.check_quote({"evidence": "E1", "line": 1, "text": "d = 0.21"}, by)["status"] == "struck"
    assert D.check_quote(dict(Q1, evidence="E9"), by)["status"] == "struck"
    assert D.check_quote({"evidence": "E1"}, by)["status"] == "struck"


def test_calculations_are_recomputed():
    assert D.check_calc({"expression": "12/40*100", "result": 30})["status"] == "verified"
    assert D.check_calc({"expression": "12/40*100", "result": 31})["status"] == "struck"
    assert D.check_calc({"expression": "2/3", "result": "0.667"})["status"] == "verified"
    assert D.check_calc({"expression": "2/3", "result": "0.67"})["status"] == "verified"
    assert D.check_calc({"expression": "2/3", "result": "0.6"})["status"] == "struck"
    assert D.check_calc({"expression": "sqrt(16) + 2^3", "result": 12})["status"] == "verified"
    bad = D.check_calc({"expression": "__import__('os').getcwd()", "result": 1})
    assert bad["status"] == "struck" and "recompute" in bad["reason"]
    assert D.check_calc({"expression": "10**10**10", "result": 1})["status"] == "struck"


def test_frame_and_evidence_are_checked_before_anything_is_sent(tmp_path):
    p = tmp_path / "f.json"
    good = {"question": "q", "claims": [{"id": "C1", "text": "t", "options": ["a", "b"],
                                         "stakes": "routine"}]}
    p.write_text(json.dumps(good), encoding="utf-8")
    assert D.load_frame(str(p))["_sha256"]
    for bad in ({"question": "q", "claims": []},
                {"question": "q", "claims": [dict(good["claims"][0], options=["a"])]},
                {"question": "q", "claims": [dict(good["claims"][0], options=["a", "A"])]},
                {"question": "q", "claims": [dict(good["claims"][0], stakes="high")]},
                {"question": "q", "claims": [good["claims"][0], good["claims"][0]]}):
        p.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(D.FrameError):
            D.load_frame(str(p))
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.7\n\x00\xff\xfe binary")
    with pytest.raises(D.FrameError, match="pdftotext"):
        D.load_evidence([str(pdf)])
    big = tmp_path / "big.txt"
    big.write_text("x" * 50, encoding="utf-8")
    with pytest.raises(D.FrameError, match="over"):
        D.load_evidence([str(big)], max_chars=10)


def test_debate_config_refuses_a_guard_from_the_judges_provider():
    cfg = C.load_seats()
    cfg["debate"] = {"guard_judge": "sonnet"}
    with pytest.raises(D.FrameError, match="guard"):
        D.debate_config(cfg)
    cfg["debate"] = {"preferred_pairs": [["opus", "fable"]]}
    with pytest.raises(D.FrameError):
        D.debate_config(cfg)
    cfg["debate"] = {"guard_judge": None}
    assert D.debate_config(cfg)["guard_judge"] == "sol"


# --------------------------------------------------------------------- outcomes

def test_independent_agreement_with_verified_evidence_is_consensus_without_a_judge(tmp_path, ev):
    s = {("stage1", x): ans([("C1", "yes", [Q1])]) for x in ("opus", "sonnet", "sol")}
    rec, stub = run(tmp_path, ev, s)
    assert rec["claims"]["C1"]["outcome"] == D.CONSENSUS
    assert [c[0] for c in stub.calls] == ["stage1"] * 3


def test_agreement_without_verified_evidence_is_not_consensus(tmp_path, ev):
    # 1.2: a verified count is evidence too, so the helper's default count is replaced by
    # `none` here -- this probe is about invented quotes being the only basis.
    s = {("stage1", x): ans([("C1", "yes", [FAKE])]).replace(
        '"kind": "count", "evidence": "E1", "text": "Study 2", "expected": 1',
        '"kind": "none", "reason": "no deterministic check exists for this claim"')
        for x in ("opus", "sonnet", "sol")}
    s[("judge", "opus")] = ruling()
    rec, stub = run(tmp_path, ev, s, fr=frame("routine"))
    assert rec["claims"]["C1"]["outcome"] == D.DEFERRED
    assert "round1" in [c[0] for c in stub.calls]
    led = (tmp_path / "state" / "model-errors.jsonl").read_text(encoding="utf-8")
    assert '"struck_quote"' in led


def test_a_concession_with_evidence_reaches_consensus(tmp_path, ev):
    s = {("stage1", "opus"): ans([("C1", "no", [Q4])]),
         ("stage1", "sonnet"): ans([("C1", "no", [Q4])]),
         ("stage1", "sol"): ans([("C1", "yes", [Q1])]),
         ("round1", "sol"): ans([("C1", "no", [Q3], [Q3])])}
    rec, _ = run(tmp_path, ev, s)
    c = rec["claims"]["C1"]
    assert c["outcome"] == D.CONSENSUS and c["verdict"] == "no"
    sol = [p for l, p in c["final_positions"].items() if rec["labels"][l] == "sol"][0]
    assert sol["changed"] and sol["supported_change"]
    led = (tmp_path / "state" / "model-errors.jsonl").read_text(encoding="utf-8")
    assert '"changed_position"' in led


def test_a_concession_without_evidence_is_flagged_and_does_not_count(tmp_path, ev):
    s = {("stage1", "opus"): ans([("C1", "no", [Q4])]),
         ("stage1", "sonnet"): ans([("C1", "no", [Q4])]),
         ("stage1", "sol"): ans([("C1", "yes", [Q1])]),
         ("round1", "sol"): ans([("C1", "no", [Q3], [])]),
         ("judge", "opus"): ruling()}
    rec, stub = run(tmp_path, ev, s, fr=frame("routine"))
    c = rec["claims"]["C1"]
    assert c["outcome"] != D.CONSENSUS, c
    assert ("judge", "opus", "max") in stub.calls
    led = (tmp_path / "state" / "model-errors.jsonl").read_text(encoding="utf-8")
    assert '"unsupported_change"' in led
    assert "NO evidence (flagged)" in (tmp_path / "out" / "REPORT.md").read_text(encoding="utf-8")


def test_a_concession_citing_a_struck_quote_does_not_count(tmp_path, ev):
    s = {("stage1", "opus"): ans([("C1", "no", [Q4])]),
         ("stage1", "sonnet"): ans([("C1", "no", [Q4])]),
         ("stage1", "sol"): ans([("C1", "yes", [Q1])]),
         ("round1", "sol"): ans([("C1", "no", [Q3], [FAKE])]),
         ("judge", "opus"): ruling()}
    rec, _ = run(tmp_path, ev, s, fr=frame("routine"))
    assert rec["claims"]["C1"]["outcome"] != D.CONSENSUS


def _split(extra=None):
    s = {("stage1", "opus"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sonnet"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sol"): ans([("C1", "no", [Q3])])}
    s.update(extra or {})
    return s


def test_persistent_dissent_settled_by_evidence_when_the_judge_quotes_it(tmp_path, ev):
    # The judge (anthropic) rules "no" with sol (openai): no self-preference, no guard.
    rec, stub = run(tmp_path, ev, _split({("judge", "opus"): ruling(
        action="resolve", verdict="no", can=True, quotes=[Q3])}))
    c = rec["claims"]["C1"]
    assert c["outcome"] == D.EVIDENCE and c["verdict"] == "no"
    assert "guard" not in [x[0] for x in stub.calls]
    assert len([x for x in stub.calls if x[0] == "round1"]) == 3
    assert len([x for x in stub.calls if x[0] == "round2"]) == 3
    led = (tmp_path / "state" / "model-errors.jsonl").read_text(encoding="utf-8")
    assert led.count('"overruled_by_evidence"') == 2


def test_a_resolve_ruling_without_a_verified_quote_is_not_evidence(tmp_path, ev):
    rec, _ = run(tmp_path, ev, _split({("judge", "opus"): ruling(
        action="resolve", verdict="no", can=True, quotes=[FAKE])}))
    assert rec["claims"]["C1"]["outcome"] == D.DECISION


def test_the_guard_runs_when_the_judge_sides_only_with_its_own_provider(tmp_path, ev):
    j = ruling(action="resolve", verdict="yes", can=True, quotes=[Q1])
    rec, stub = run(tmp_path, ev, _split({("judge", "opus"): j, ("guard", "sol"): j}))
    assert ("guard", "sol", None) in stub.calls
    c = rec["claims"]["C1"]
    assert c["outcome"] == D.EVIDENCE and c.get("guard") == "concurred"


def test_a_guard_that_does_not_concur_sends_the_claim_to_the_person(tmp_path, ev):
    j = ruling(action="resolve", verdict="yes", can=True, quotes=[Q1])
    rec, _ = run(tmp_path, ev, _split({("judge", "opus"): j, ("guard", "sol"): ruling()}))
    c = rec["claims"]["C1"]
    assert c["outcome"] == D.DECISION and c["provisional"] == "yes" and c["guard"] == "refused"
    rec2, _ = run(tmp_path, ev, _split({("judge", "opus"): j}))
    assert rec2["claims"]["C1"]["outcome"] == D.DECISION, "a failed guard never confirms"


def test_preferred_pair_is_raised_to_the_person_with_both_sides(tmp_path, ev):
    s = {("stage1", "opus"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sol"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sonnet"): ans([("C1", "no", [Q3])]),
         ("judge", "opus"): ruling()}
    rec, _ = run(tmp_path, ev, s, fr=frame("routine"))
    c = rec["claims"]["C1"]
    assert c["outcome"] == D.PREFERRED and c["verdict"] == "yes"
    rep = (tmp_path / "out" / "REPORT.md").read_text(encoding="utf-8")
    need = rep.split("## Needs your decision (1)")[1].split("## Every claim")[0]
    assert "OPINION-BASED, not evidence" in need
    assert "Study 2 found no effect" in need and "replicated the original effect" in need
    assert "Judge on the dissent" in need


def test_preferred_pair_needs_an_assessed_dissent_and_no_counterevidence(tmp_path, ev):
    base = {("stage1", "opus"): ans([("C1", "yes", [Q1])]),
            ("stage1", "sol"): ans([("C1", "yes", [Q1])]),
            ("stage1", "sonnet"): ans([("C1", "no", [Q3])])}
    for j in (ruling(counter=True), ruling(assessed=False), ruling(rationale="short"),
              ruling(critical=True)):
        script = dict(base)
        script[("judge", "opus")] = j
        rec, _ = run(tmp_path, ev, script, fr=frame("routine"))
        assert rec["claims"]["C1"]["outcome"] in (D.DEFERRED, D.DECISION), j


def test_the_pair_rule_is_off_unless_configured(tmp_path, ev):
    s = {("stage1", "opus"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sol"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sonnet"): ans([("C1", "no", [Q3])]),
         ("judge", "opus"): ruling()}
    rec, _ = run(tmp_path, ev, s, fr=frame("routine"), cfg=dcfg(preferred_pairs=[]))
    assert rec["claims"]["C1"]["outcome"] == D.DEFERRED


def test_a_three_way_split_never_qualifies_for_the_pair(ev):
    labels = ["A", "B", "C", "D"]
    seat = {"A": "opus", "B": "sol", "C": "sonnet", "D": "fable"}
    P = lambda v: {"verdict": v, "quotes": [], "counts": True}
    split = {"A": P("x"), "B": P("x"), "C": P("y"), "D": P("z")}
    assert D.preferred_pair_match(split, seat, [["opus", "sol"]], labels) is None
    two = {"A": P("x"), "B": P("x"), "C": P("y"), "D": P("y")}
    assert D.preferred_pair_match(two, seat, [["opus", "sol"]], labels)[1] == "x"
    two["B"]["counts"] = False
    assert D.preferred_pair_match(two, seat, [["opus", "sol"]], labels) is None


def test_critical_unresolved_goes_to_the_person_and_routine_is_deferred(tmp_path, ev):
    s = {("stage1", "opus"): ans([("C1", "a", [Q1])]),
         ("stage1", "sol"): ans([("C1", "b", [Q3])]),
         ("stage1", "sonnet"): ans([("C1", "c", [Q4])]),
         ("judge", "opus"): ruling()}
    rec, _ = run(tmp_path, ev, s, fr=frame("critical", options=("a", "b", "c")))
    assert rec["claims"]["C1"]["outcome"] == D.DECISION
    rec, _ = run(tmp_path, ev, s, fr=frame("routine", options=("a", "b", "c")))
    assert rec["claims"]["C1"]["outcome"] == D.DEFERRED


def test_a_seat_that_fails_blocks_the_claim_and_the_judge_never_rules_it(tmp_path, ev):
    s = {("stage1", "opus"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sonnet"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sol"): None, ("round1", "sol"): None, ("round2", "sol"): None,
         ("judge", "opus"): ruling(action="resolve", verdict="yes", can=True, quotes=[Q1])}
    rec, stub = run(tmp_path, ev, s)
    assert rec["claims"]["C1"]["outcome"] == D.BLOCKED
    assert "judge" not in [c[0] for c in stub.calls]
    assert [c[0] for c in stub.calls] == ["stage1"] * 3, "no debate without every debater"


def test_a_seat_that_fails_mid_debate_stops_the_debate_for_that_claim(tmp_path, ev):
    rec, stub = run(tmp_path, ev, _split({("round1", "sol"): None,
                                         ("judge", "opus"): ruling()}))
    assert rec["claims"]["C1"]["outcome"] == D.BLOCKED
    assert "round2" not in [c[0] for c in stub.calls] and "judge" not in [c[0] for c in stub.calls]


def test_a_malformed_answer_blocks_and_never_resolves(tmp_path, ev):
    s = {("stage1", "opus"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sonnet"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sol"): "## Verdicts\n\n1. yes\n\nno json here",
         ("round1", "sol"): ans([("C1", "maybe", [Q1])]),
         ("round2", "sol"): ans([("C1", "maybe", [Q1])])}
    rec, _ = run(tmp_path, ev, s)
    assert rec["claims"]["C1"]["outcome"] == D.BLOCKED


def test_a_malformed_judge_ruling_blocks(tmp_path, ev):
    rec, _ = run(tmp_path, ev, _split({("judge", "opus"): "## Rulings\n\n1. yes\n\n```json\n"
                                       '{"rulings": [{"id": "C1", "action": "resolve", '
                                       '"verdict": "yes"}]}\n```'}))
    assert rec["claims"]["C1"]["outcome"] == D.BLOCKED


def test_debate_briefs_use_neutral_labels_only(tmp_path, ev):
    s = _split({("stage1", "sol"): ans([("C1", "no", [Q3])]).replace(
        "The quoted lines in E1 state this directly", "As an OpenAI model, Claude Opus says E1 is wrong here"),
        ("judge", "opus"): ruling()})
    _rec, stub = run(tmp_path, ev, s)
    for (stage, seat), b in stub.briefs.items():
        if stage == "stage1":
            continue
        assert not re.search(r"\b(opus|sonnet|openai|claude)\b", b, re.I), (stage, seat)
        assert "Seat A" in b and "Seat B" in b and "Seat C" in b


def test_struck_quotes_are_shown_to_the_other_seats(tmp_path, ev):
    s = _split({("stage1", "sol"): ans([("C1", "no", [Q3, FAKE])]),
                ("judge", "opus"): ruling()})
    _rec, stub = run(tmp_path, ev, s)
    assert "STRUCK" in stub.briefs[("round1", "opus")]
    assert "VERIFIED" in stub.briefs[("round1", "opus")]


def test_every_stage_is_kept_on_disk(tmp_path, ev):
    rec, _ = run(tmp_path, ev, _split({("judge", "opus"): ruling()}))
    out = tmp_path / "out"
    names = {p.name for p in out.iterdir()}
    for n in ("debate.json", "REPORT.md", "judge-brief.md", "judge-answer.md",
              "stage1-brief-A.md", "stage1-answer-A.md", "round1-brief-B.md", "round2-answer-C.md"):
        assert n in names, n
    saved = json.loads((out / "debate.json").read_text(encoding="utf-8"))
    assert saved["evidence"][0]["sha256"] == ev[0]["sha256"]
    assert saved["model_consensus_is_not_ground_truth"] is True


# --------------------------------------------------------------------- decisions

def test_a_decision_is_recorded_versioned_and_bound_to_the_evidence(tmp_path, ev):
    s = {("stage1", "opus"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sol"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sonnet"): ans([("C1", "no", [Q3])]),
         ("judge", "opus"): ruling()}
    run(tmp_path, ev, s, fr=frame("routine"))
    out = str(tmp_path / "out")
    with pytest.raises(D.FrameError):
        D.record_decision(out, "C1", "perhaps")
    row, rec = D.record_decision(out, "C1", "No", "Study 2 is the larger study")
    assert row["verdict"] == "no" and row["version"] == 1
    assert [r["seat"] for r in D.decision_ledger_rows(rec, row)] and all(
        r["kind"] == "overruled_by_person" for r in D.decision_ledger_rows(rec, row))
    row2, _ = D.record_decision(out, "C1", "yes")
    assert row2["version"] == 2
    with io.open(ev[0]["path"], "a", encoding="utf-8") as fh:
        fh.write("an added line\n")
    with pytest.raises(D.FrameError, match="evidence changed"):
        D.record_decision(out, "C1", "yes")


def test_cli_debate_dry_run_states_cost_and_sends_nothing(tmp_path, ev, capsys, monkeypatch):
    fr = tmp_path / "frame.json"
    fr.write_text(json.dumps({k: v for k, v in frame().items() if not k.startswith("_")}),
                  encoding="utf-8")
    monkeypatch.setattr(C, "run_round", lambda *a, **k: pytest.fail("a seat was contacted"))
    rc = C.main(["debate", "--frame", str(fr), "--evidence", ev[0]["path"], "--out-dir",
                 str(tmp_path / "o"), "--dry-run", "--effort", "high"])
    out = capsys.readouterr().out
    assert rc == 0 and "COST -- at most 11 answer calls" in out
    assert (tmp_path / "o" / "stage1-brief.md").exists()


def test_cli_debate_refuses_a_bad_frame_before_contact(tmp_path, capsys, monkeypatch):
    fr = tmp_path / "frame.json"
    fr.write_text('{"question": "q", "claims": []}', encoding="utf-8")
    e = tmp_path / "e.txt"
    e.write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(C, "run_round", lambda *a, **k: pytest.fail("a seat was contacted"))
    rc = C.main(["debate", "--frame", str(fr), "--evidence", str(e), "--out-dir",
                 str(tmp_path / "o")])
    assert rc == 3 and "DEBATE NOT STARTED" in capsys.readouterr().out


def test_cli_debate_runs_on_real_rounds_and_records_who_answered(tmp_path, ev, capsys, monkeypatch):
    """The asker bridge: one round per label, the answer text taken from the OK result."""
    fr = tmp_path / "frame.json"
    fr.write_text(json.dumps({k: v for k, v in frame().items() if not k.startswith("_")}),
                  encoding="utf-8")
    seen = []

    def fake_round(cfg, brief, out_dir, requested=None, repo=None, **kw):
        seen.append((requested[0], (cfg.get("effort") or {}).get(requested[0]),
                     cfg.get("reframe"), cfg.get("brief_check")))
        return {}, [{"seat": requested[0], "provider": PROV[requested[0]], "verdict": "OK",
                     "text": ans([("C1", "yes", [Q1])])}]
    monkeypatch.setattr(C, "run_round", fake_round)
    rc = C.main(["debate", "--frame", str(fr), "--evidence", ev[0]["path"], "--out-dir",
                 str(tmp_path / "o"), "--yes", "--effort", "high"])
    assert rc == 0, capsys.readouterr().out
    assert sorted(s[0] for s in seen) == ["opus", "sol", "sonnet"]
    assert all(s[2] is False and s[3] is False for s in seen)
    rec = json.loads((tmp_path / "o" / "debate.json").read_text(encoding="utf-8"))
    assert rec["claims"]["C1"]["outcome"] == D.CONSENSUS


def test_cli_judge_runs_at_the_configured_effort(tmp_path, ev, capsys, monkeypatch):
    fr = tmp_path / "frame.json"
    fr.write_text(json.dumps({k: v for k, v in frame("routine").items()
                              if not k.startswith("_")}), encoding="utf-8")
    seen = []

    def fake_round(cfg, brief, out_dir, requested=None, repo=None, **kw):
        seat = requested[0]
        stage = os.path.basename(os.path.dirname(out_dir))
        seen.append((stage, seat, (cfg.get("effort") or {}).get(seat)))
        if stage == "judge":
            seen.append(("override", seat, (cfg.get("_effort_override") or {}).get(seat)))
        text = ruling() if stage == "judge" else ans([("C1", "yes" if seat != "sol" else "no",
                                                          [Q1] if seat != "sol" else [Q3])])
        return {}, [{"seat": seat, "provider": PROV[seat], "verdict": "OK", "text": text}]
    monkeypatch.setattr(C, "run_round", fake_round)
    C.main(["debate", "--frame", str(fr), "--evidence", ev[0]["path"], "--out-dir",
            str(tmp_path / "o"), "--yes", "--effort", "high"])
    assert ("judge", "opus", "max") in seen, seen
    assert ("stage1", "opus", "max") not in seen
    # The config entry alone loses to a bare --effort (it outranks config); the override is
    # what keeps the judge at its own level (review 2026-12-20, finding 10).
    assert ("override", "opus", "max") in seen, seen


def test_cli_resume_reuses_answers_to_unchanged_briefs(tmp_path, ev, capsys, monkeypatch):
    fr = tmp_path / "frame.json"
    fr.write_text(json.dumps({k: v for k, v in frame().items() if not k.startswith("_")}),
                  encoding="utf-8")
    n = {"calls": 0}

    def fake_round(cfg, brief, out_dir, requested=None, repo=None, **kw):
        n["calls"] += 1
        if requested[0] == "sol" and n.get("fail_sol", True):
            return {}, [{"seat": "sol", "provider": "openai", "verdict": "TIMEOUT", "text": "",
                         "reason": "cap"}]
        return {}, [{"seat": requested[0], "provider": PROV[requested[0]], "verdict": "OK",
                     "text": ans([("C1", "yes", [Q1])])}]
    monkeypatch.setattr(C, "run_round", fake_round)
    args = ["debate", "--frame", str(fr), "--evidence", ev[0]["path"], "--out-dir",
            str(tmp_path / "o"), "--yes", "--effort", "high"]
    assert C.main(args) == 2, "sol never answered: blocked, incomplete"
    n["fail_sol"] = False
    n["calls"] = 0
    assert C.main(args + ["--resume"]) == 0
    assert n["calls"] == 1, "only the seat that failed is asked again"


def test_a_guard_substituted_by_the_judges_own_provider_never_confirms(tmp_path, ev):
    """The guard seat fell down its ladder to an Anthropic model: that is no second provider."""
    j = ruling(action="resolve", verdict="yes", can=True, quotes=[Q1])
    stub = Stub(_split({("judge", "opus"): j, ("guard", "sol"): j}))

    def sub(stage, briefs, label_seat, effort):
        out = stub(stage, briefs, label_seat, effort)
        if stage == "guard":
            out["G"].update(seat="fable", provider="anthropic")
        return out
    rec = D.run_debate(frame(), ev, dcfg(), sub, str(tmp_path / "out"), PROV,
                       str(tmp_path / "state"), run_id="t1", log=lambda *a: None)
    assert rec["claims"]["C1"]["outcome"] == D.DECISION


def test_every_shipped_setting_can_be_set_in_a_user_config(tmp_path, monkeypatch):
    """Class: a key added to seats.json but not to the overlay's known keys makes every user
    config that sets it fail to load (found 2026-12-18 with `debate`)."""
    import consult_config as K
    with io.open(K.SHIPPED, encoding="utf-8") as fh:
        shipped = json.load(fh)
    assert not [k for k in shipped if not k.startswith("_") and k not in K.KNOWN_KEYS]
    ov = tmp_path / "overlay.json"
    ov.write_text(json.dumps({"debate": {"preferred_pairs": [["opus", "sol"]]}}), encoding="utf-8")
    monkeypatch.setenv("CONSULT_CONFIG", str(ov))
    cfg = C.load_seats()
    assert D.debate_config(cfg)["preferred_pairs"] == [["opus", "sol"]]
    assert D.debate_config(cfg)["debaters"] == ["opus", "sonnet", "sol"], "objects merge by key"


def test_a_misspelt_debate_setting_is_refused():
    cfg = C.load_seats()
    cfg["debate"] = dict(cfg["debate"], judge_efort="high")
    with pytest.raises(D.FrameError, match="judge_efort"):
        D.debate_config(cfg)


# --------------------------------------------------------------------- evidence, not opinion

def _pos(**kw):
    p = {"verdict": "yes", "quotes": [dict(Q1, status="verified")],
         "reasoning": "E1 line 1 states the effect replicated, which settles it.",
         "would_change_my_mind": "A corrected E1 showing no effect."}
    p.update(kw)
    return D.assess_evidence(p)


def test_a_position_without_a_verified_quote_is_opinion():
    assert _pos()["evidence_class"] == "evidence", "the control"
    p = _pos(quotes=[dict(FAKE, status="struck")])
    assert p["evidence_class"] == "opinion" and \
        "no verified quote, count or search" in p["opinion_because"]


def test_empty_or_short_reasoning_is_opinion():
    assert _pos(reasoning="")["evidence_class"] == "opinion"
    assert _pos(reasoning="Yes, E1.")["evidence_class"] == "opinion"


def test_reasoning_that_cites_no_verified_evidence_id_is_opinion():
    p = _pos(reasoning="I am confident this is right based on my general knowledge of the field.")
    assert p["evidence_class"] == "opinion" and "cites no verified" in p["opinion_because"][0]
    assert _pos(reasoning="E2 says the effect replicated clearly in the main study.")[
        "evidence_class"] == "opinion", "E2 is not the id of a verified quote"


def test_a_missing_falsifier_is_opinion():
    assert _pos(would_change_my_mind="")["evidence_class"] == "opinion"


def test_an_opinion_only_position_never_settles_a_claim(tmp_path, ev):
    op = json.loads(ans([("C1", "yes", [Q1])]).split("```json\n")[1].split("\n```")[0])
    op["claims"][0]["reasoning"] = "I just think so."
    optext = "## Verdicts\n\n1. x\n\n```json\n%s\n```\n" % json.dumps(op)
    s = {("stage1", "opus"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sonnet"): ans([("C1", "yes", [Q1])]),
         ("stage1", "sol"): optext,
         ("judge", "opus"): ruling()}
    rec, stub = run(tmp_path, ev, s, fr=frame("routine"))
    assert rec["claims"]["C1"]["outcome"] != D.CONSENSUS
    assert "round1" in [c[0] for c in stub.calls]
    rep = (tmp_path / "out" / "REPORT.md").read_text(encoding="utf-8")
    assert "OPINION (undeclared: format gap): reasoning shorter than" in rep
    table = rep.split("| Seat | Model |")[1].split("\n\n")[0]
    assert table.index("OPINION") > table.index("| evidence |"), "opinions rank below evidence"


def test_an_opinion_pair_member_does_not_qualify_for_the_pair(ev):
    labels = ["A", "B", "C"]
    seat = {"A": "opus", "B": "sol", "C": "sonnet"}
    P = lambda v, c=True: {"verdict": v, "quotes": [], "counts": c}
    assert D.preferred_pair_match({"A": P("x"), "B": P("x"), "C": P("y")}, seat,
                                  [["opus", "sol"]], labels)
    assert D.preferred_pair_match({"A": P("x"), "B": P("x", False), "C": P("y")}, seat,
                                  [["opus", "sol"]], labels) is None
    p = {"verdict": "x", "quotes": [], "reasoning": "", "would_change_my_mind": ""}
    D.assess_evidence(p)
    D.mark_change(None, p)
    assert p["counts"] is False, "an opinion never counts"


def test_the_deterministic_check_is_run_only_when_code_can_run_it(ev):
    by = {e["id"]: e for e in ev}
    ok = D.check_deterministic({"kind": "count", "evidence": "E1", "text": "Study",
                                "expected": 2}, by)
    assert ok["status"] == "verified" and ok["counted"] == 2
    bad = D.check_deterministic({"kind": "count", "evidence": "E1", "text": "Study",
                                 "expected": 5}, by)
    assert bad["status"] == "struck" and "counted 2" in bad["reason"]
    called = []
    import subprocess as sp
    real = sp.run
    try:
        sp.run = lambda *a, **k: called.append(a) or real(*a, **k)
        cmd = D.check_deterministic({"kind": "command", "command": "python -c 'print(1)'"}, by)
    finally:
        sp.run = real
    assert cmd["status"] == "proposed" and called == [], "a model's command is never run"
    assert D.check_deterministic(None, by)["status"] == "missing"
    assert D.check_deterministic({"kind": "none"}, by)["status"] == "missing"
    assert D.check_deterministic({"kind": "none", "reason": "only a judgement of intent"},
                                 by)["status"] == "none"


def test_a_missing_deterministic_check_is_shown_in_the_report(tmp_path, ev):
    noc = ans([("C1", "yes", [Q1])]).replace('"deterministic_check"', '"_dropped"')
    s = {("stage1", x): noc for x in ("opus", "sonnet", "sol")}
    run(tmp_path, ev, s)
    rep = (tmp_path / "out" / "REPORT.md").read_text(encoding="utf-8")
    assert "missing: no deterministic_check given" in rep


def test_the_brief_states_the_evidence_rule(tmp_path, ev):
    b = D.stage1_brief(frame(), ev, dcfg())
    assert "Evidence, not opinion" in b and "deterministic_check" in b and "never run" in b


def test_an_opinion_seat_ranks_below_evidence_whatever_its_label():
    """Seat A holds the opinion: sorting by label alone would put it first."""
    ev_pos = {"verdict": "yes", "evidence_class": "evidence", "quotes": []}
    op_pos = {"verdict": "no", "evidence_class": "opinion", "quotes": [],
              "opinion_because": ["no verified quote"]}
    rec = {"labels": {"A": "model-a", "B": "model-b"}}
    c = {"first_positions": {"A": op_pos, "B": ev_pos},
         "final_positions": {"A": op_pos, "B": ev_pos}}
    rows = D._positions_table(rec, c)
    body = [r for r in rows[2:] if r]
    assert body[0].startswith("| B |") and body[1].startswith("| A |"), body


def test_a_quote_spanning_a_blank_line_is_verified():
    """The matcher joined a blank line as a double space, which a whitespace-collapsed quote
    can never match (Sonnet review of the shared matcher, 2026-12-18)."""
    ev = {"E9": {"id": "E9", "name": "e9.txt",
                 "lines": ["Results were robust.", "", "Exclusions followed the plan."]}}
    q = D.check_quote({"evidence": "E9", "line": 1,
                       "text": "Results were robust. Exclusions followed the plan."}, ev)
    assert q["status"] == "verified", q
    assert q["found_line"] == 1


def test_a_cited_repeat_past_the_fiftieth_is_found_at_its_line():
    lines = ["the same repeated line here"] * 80
    ev = {"E9": {"id": "E9", "name": "e9.txt", "lines": lines}}
    q = D.check_quote({"evidence": "E9", "line": 70, "text": "the same repeated line here"}, ev)
    assert q["status"] == "verified" and abs(q["found_line"] - 70) <= 1, q


def test_claim_settled_needs_verified_quotes_even_when_counts_is_true():
    """claim_settled checks verified quotes itself, as a second line behind assess_evidence.
    Since 'evidence, not opinion' made `counts` follow the quotes, a mutant that drops this
    check (dev/mutate.sh L4) survived: no test built a position that counts but cites only a
    struck quote."""
    good = {"verdict": "yes", "counts": True, "quotes": [{"status": "verified"}]}
    bare = {"verdict": "yes", "counts": True, "quotes": [{"status": "struck"}]}
    assert D.claim_settled({"A": good, "B": dict(good)}, ["A", "B"]) is True
    assert D.claim_settled({"A": good, "B": bare}, ["A", "B"]) is False
    assert D.claim_settled({"A": good, "B": dict(good, counts=False)}, ["A", "B"]) is False


def test_two_debaters_answered_by_the_same_seat_are_not_independent_consensus(tmp_path, ev):
    """Class: an outcome label that says 'every debater agrees' while two labels are one model
    (a substitute fell down the ladder onto a seat already debating) is a silently wrong label."""
    good = ans([("C1", "yes", [Q1])])

    def sub(stage, briefs, label_seat, effort):
        out = {}
        for l, seat in label_seat.items():
            real = "sonnet" if seat == "opus" else seat
            out[l] = {"ok": True, "text": good, "seat": real, "provider": PROV[real], "reason": ""}
        return out
    rec = D.run_debate(frame(), ev, dcfg(), sub, str(tmp_path / "out"), PROV,
                       str(tmp_path / "state"), run_id="t1", log=lambda *a: None)
    c = rec["claims"]["C1"]
    assert c["outcome"] == D.BLOCKED and c["verdict"] is None
    assert "sonnet" in c["basis"] and "independent" in c["basis"]


# --------------------------------------------------------------------- review round (Sonnet, 2026-12-18)
# Class: a silently wrong outcome label, or an opinion counted as evidence, in the report.
# Each probe below was watched failing against the code before the fix.

def test_an_unsupported_flip_that_is_merely_held_next_round_still_does_not_count(tmp_path, ev):
    s = {("stage1", "opus"): ans([("C1", "no", [Q4])]),
         ("stage1", "sonnet"): ans([("C1", "no", [Q4])]),
         ("stage1", "sol"): ans([("C1", "yes", [Q1])]),
         ("round1", "sol"): ans([("C1", "no", [Q3], [])]),
         ("round2", "sol"): ans([("C1", "no", [Q3], [])]),
         ("round1", "opus"): ans([("C1", "no", [Q4])]), ("round2", "opus"): ans([("C1", "no", [Q4])]),
         ("round1", "sonnet"): ans([("C1", "no", [Q4])]),
         ("round2", "sonnet"): ans([("C1", "no", [Q4])]),
         ("judge", "opus"): ruling()}
    rec, _ = run(tmp_path, ev, s, fr=frame("routine"))
    assert rec["claims"]["C1"]["outcome"] != D.CONSENSUS, rec["claims"]["C1"]
    rep = (tmp_path / "out" / "REPORT.md").read_text(encoding="utf-8")
    assert "NO evidence (flagged)" in rep
    led = (tmp_path / "state" / "model-errors.jsonl").read_text(encoding="utf-8")
    assert led.count('"unsupported_change"') == 1, "one flip is one ledger row, not one per round"


def test_a_struck_deterministic_check_or_calculation_makes_the_position_opinion():
    base = dict(quotes=[{"status": "verified", "evidence": "E1"}],
                reasoning="E1 shows the count is five so the claim holds",
                would_change_my_mind="a different count in the E1 file")
    ok = D.assess_evidence(dict(base, calculations=[{"status": "verified"}],
                                deterministic_check={"status": "verified"}))
    assert ok["evidence_class"] == "evidence", "the control: checks that held change nothing"
    for extra in ({"deterministic_check": {"status": "struck"}},
                  {"calculations": [{"status": "struck"}]}):
        p = D.assess_evidence(dict(base, **extra))
        assert p["evidence_class"] == "opinion" and p["opinion_because"], extra


def test_a_malformed_deterministic_check_is_struck_never_a_crash(ev):
    by = {e["id"]: e for e in ev}
    for bad in (["E1"], {"a": 1}, 3, None):
        r = D.check_deterministic({"kind": "count", "evidence": bad, "text": "Study",
                                   "expected": 1}, by)
        assert r["status"] == "struck", (bad, r)


def test_a_struck_quote_is_booked_against_the_seat_that_wrote_it(tmp_path, ev):
    """A substitute answers in round 1: stage 1's struck quote still belongs to stage 1's seat."""
    s = {("stage1", "opus"): ans([("C1", "no", [FAKE])]),
         ("stage1", "sonnet"): ans([("C1", "no", [Q4])]),
         ("stage1", "sol"): ans([("C1", "yes", [Q1])]),
         ("judge", "opus"): ruling()}
    stub = Stub(s)

    def sub(stage, briefs, label_seat, effort):
        out = stub(stage, briefs, label_seat, effort)
        if stage == "round1":
            for l, seat in label_seat.items():
                if seat == "opus":
                    out[l].update(seat="fable", provider="anthropic")
        return out
    D.run_debate(frame(), ev, dcfg(), sub, str(tmp_path / "out"), PROV, str(tmp_path / "state"),
                 run_id="t1", log=lambda *a: None)
    rows = [json.loads(x) for x in (tmp_path / "state" / "model-errors.jsonl")
            .read_text(encoding="utf-8").splitlines() if x.strip()]
    struck = [r for r in rows if r["kind"] == "struck_quote" and r["stage"] == 0]
    assert struck and all(r["seat"] == "opus" for r in struck), struck


def test_a_corrupt_decisions_file_is_refused_not_overwritten(tmp_path, ev):
    rec, _ = run(tmp_path, ev, {("stage1", x): ans([("C1", "yes", [Q1])])
                                for x in ("opus", "sonnet", "sol")})
    out = str(tmp_path / "out")
    D.record_decision(out, "C1", "yes", "first")
    dpath = tmp_path / "out" / "decisions.json"
    dpath.write_text("{not json", encoding="utf-8")
    with pytest.raises(D.FrameError):
        D.record_decision(out, "C1", "no", "second")
    assert dpath.read_text(encoding="utf-8") == "{not json", "the damaged file is left for a person"


def test_decisions_from_an_earlier_run_are_not_versioned_into_this_run(tmp_path, ev):
    s = {("stage1", x): ans([("C1", "yes", [Q1])]) for x in ("opus", "sonnet", "sol")}
    run(tmp_path, ev, s)
    out = str(tmp_path / "out")
    D.record_decision(out, "C1", "yes", "old run")
    D.run_debate(frame(), ev, dcfg(), Stub(s), out, PROV, str(tmp_path / "state"), run_id="t2",
                 log=lambda *a: None)
    row, _ = D.record_decision(out, "C1", "no", "new run")
    assert row["version"] == 1 and row["run_id"] == "t2"
    dec = json.loads((tmp_path / "out" / "decisions.json").read_text(encoding="utf-8"))
    assert {d["run_id"] for d in dec["decisions"]} == {"t2"}


def test_a_guard_that_was_unavailable_is_not_reported_as_refusing(tmp_path, ev):
    j = ruling(action="resolve", verdict="yes", can=True, quotes=[Q1])
    rec, _ = run(tmp_path, ev, _split({("judge", "opus"): j, ("guard", "sol"): None}))
    c = rec["claims"]["C1"]
    assert c["outcome"] == D.DECISION and c["guard"] == "unavailable", c
    assert "did not concur" not in c["basis"]


def test_a_hand_built_position_without_labels_never_counts():
    pos = {"verdict": "yes", "quotes": [{"status": "verified", "evidence": "E1"}]}
    assert D.mark_change(None, dict(pos))["counts"] is False
    assert D.claim_settled({"A": dict(pos)}, ["A"]) is False
