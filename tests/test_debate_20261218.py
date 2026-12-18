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
               "reasoning": "Because of the quoted lines.", "would_change_my_mind": "x"}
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
    s = {("stage1", x): ans([("C1", "yes", [FAKE])]) for x in ("opus", "sonnet", "sol")}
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
    assert "a preference, not evidence" in need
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
    P = lambda v: {"verdict": v, "quotes": [], "counts": True}  # noqa: E731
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
        "Because of the quoted lines.", "As an OpenAI model, Claude Opus is wrong here."),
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
                 str(tmp_path / "o"), "--dry-run"])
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
                 str(tmp_path / "o"), "--yes"])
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
        text = ruling() if stage == "judge" else ans([("C1", "yes" if seat != "sol" else "no",
                                                          [Q1] if seat != "sol" else [Q3])])
        return {}, [{"seat": seat, "provider": PROV[seat], "verdict": "OK", "text": text}]
    monkeypatch.setattr(C, "run_round", fake_round)
    C.main(["debate", "--frame", str(fr), "--evidence", ev[0]["path"], "--out-dir",
            str(tmp_path / "o"), "--yes"])
    assert ("judge", "opus", "max") in seen, seen
    assert ("stage1", "opus", "max") not in seen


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
            str(tmp_path / "o"), "--yes"]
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
