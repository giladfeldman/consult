"""Evidence rule v2 in a debate (owner, 2026-12-19). A position gives evidence -- a verified quote,
or a count or search the script checks -- or states plainly "no_evidence": "<why>". Otherwise it is
OPINION (undeclared), a format gap. A position whose only basis is a proposed command is
CHECK-PROPOSED: shown, never run, and it does not count until someone runs it. Opinions are kept
and never count toward an outcome. One probe per member; each watched failing on 1.1.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

import pytest  # noqa: E402

import debate as D  # noqa: E402
import findings as F  # noqa: E402

LINES = [
    "Study 1 replicated the original effect with d = 0.21, 95% CI [0.05, 0.37].",
    "The sample size was 400 participants recruited online.",
    "Study 2 found no effect, d = 0.02, 95% CI [-0.12, 0.16].",
]
Q1 = {"evidence": "E1", "line": 1, "text": "replicated the original effect with d = 0.21"}


@pytest.fixture
def evb(tmp_path):
    p = tmp_path / "paper.txt"
    p.write_text("\n".join(LINES) + "\n", encoding="utf-8")
    ev = D.load_evidence([str(p)])
    return {e["id"]: e for e in ev}


def _pos(ev_by_id, quotes=(), dc=None, **kw):
    p = {"verdict": "yes", "quotes": [D.check_quote(q, ev_by_id) for q in quotes],
         "calculations": [],
         "reasoning": kw.pop("reasoning", "E1 settles it: the text states what the claim says."),
         "would_change_my_mind": kw.pop("would_change_my_mind",
                                        "A corrected E1 that says otherwise.")}
    p["deterministic_check"] = D.check_deterministic(dc, ev_by_id)
    p.update(kw)
    return D.assess_evidence(p)


def test_a_verified_quote_is_evidence(evb):
    p = _pos(evb, [Q1])
    assert p["evidence_class"] == "evidence" and p["opinion_kind"] is None


def test_a_verified_count_alone_is_evidence(evb):
    p = _pos(evb, dc={"kind": "count", "evidence": "E1", "text": "d = 0.", "expected": 2})
    assert p["deterministic_check"]["status"] == "verified"
    assert p["evidence_class"] == "evidence", p["opinion_because"]


def test_a_search_that_finds_nothing_is_evidence_of_absence(evb):
    p = _pos(evb, dc={"kind": "search", "evidence": "E1", "text": "manipulation check"})
    assert p["deterministic_check"]["status"] == "verified"
    assert p["deterministic_check"]["counted"] == 0
    assert p["evidence_class"] == "evidence"


def test_a_search_that_finds_its_text_is_struck(evb):
    p = _pos(evb, dc={"kind": "search", "evidence": "E1", "text": "400 participants"})
    assert p["deterministic_check"]["status"] == "struck"
    assert p["evidence_class"] == "opinion"


def test_a_proposed_command_alone_is_check_proposed_and_does_not_count(evb):
    p = _pos(evb, dc={"kind": "command", "command": "Rscript reanalysis.R"})
    assert p["evidence_class"] == "check-proposed"
    D.mark_change(None, p)
    assert p["counts"] is False


def test_a_declared_opinion_is_kept_and_does_not_count(evb):
    p = _pos(evb, no_evidence="This is a judgement about which design is more promising.")
    assert p["evidence_class"] == "opinion" and p["opinion_kind"] == "declared"
    D.mark_change(None, p)
    assert p["counts"] is False


def test_an_undeclared_opinion_is_a_format_gap(evb):
    p = _pos(evb)
    assert p["evidence_class"] == "opinion" and p["opinion_kind"] == "undeclared"
    assert "format gap" in "; ".join(p["opinion_because"])


@pytest.mark.parametrize("decl", ["", "n/a", "   ", None, 7])
def test_an_empty_declaration_is_undeclared(evb, decl):
    assert _pos(evb, no_evidence=decl)["opinion_kind"] == "undeclared"


def test_parse_positions_reads_the_declaration(evb):
    text = ('```json\n{"claims": [{"id": "C1", "verdict": "yes", "quotes": [], '
            '"reasoning": "A judgement call between two defensible designs here.", '
            '"would_change_my_mind": "A pilot showing the other design works better.", '
            '"no_evidence": "No document decides which design is more promising."}]}\n```')
    fr = {"question": "q", "claims": [{"id": "C1", "text": "t", "options": ["yes", "no"],
                                       "stakes": "routine"}]}
    out, errs = D.parse_positions(text, fr, ["C1"], evb, 12)
    assert not errs and out["C1"]["opinion_kind"] == "declared"


def test_a_claim_settles_on_verified_checks_not_only_quotes(evb):
    def p():
        q = _pos(evb, dc={"kind": "count", "evidence": "E1", "text": "d = 0.", "expected": 2})
        return D.mark_change(None, q)
    assert D.claim_settled({"A": p(), "B": p()}, ["A", "B"]) is True


def test_a_claim_does_not_settle_on_declared_opinions(evb):
    def p():
        return D.mark_change(None, _pos(evb, no_evidence="A judgement with no document behind it."))
    assert D.claim_settled({"A": p(), "B": p()}, ["A", "B"]) is False


def test_the_rules_teach_search_and_the_declaration():
    rules = D.EVIDENCE_RULES
    assert '"search"' in rules and "no_evidence" in rules and "OPINION (declared)" in rules
    assert "no_evidence" in D.POSITION_SCHEMA


def test_the_position_text_names_the_kind_of_opinion(evb):
    md = D._position_md("A", _pos(evb, no_evidence="A judgement with no document behind it."))
    assert "OPINION (declared)" in md and "judgement with no document" in md
    md2 = D._position_md("B", _pos(evb))
    assert "OPINION (undeclared" in md2
    md3 = D._position_md("C", _pos(evb, dc={"kind": "command", "command": "make check"}))
    assert "CHECK-PROPOSED" in md3


def test_the_report_opens_with_the_evidence_policy():
    rec = {"labels": {}, "frame": {"question": "q", "claims": []}, "evidence": [],
           "run_id": "r", "policy_version": D.POLICY_VERSION, "finished": "now",
           "config": {"judge": "opus", "judge_effort": "max"}, "claims": {}}
    first = D.report_md(rec).splitlines()[0]
    assert first == F.policy_line()
    assert D.POLICY_VERSION == "debate-v2"
