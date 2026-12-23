"""One probe for each guard of the findings reader that a later rule had come to hide: every probe here
fails when its guard is taken out (dev/mutate.sh)."""
import pytest

import consult as C
import findings as F

X = "x = 1"


@pytest.mark.parametrize("text", [
    "## Consent locking\n\nNo issues found.",
    "## Claim 1\n\n### Findings\n\nNo issues found.",
    "None.\n\nThe parser divides wrongly.",
    "## Findings\n\nThe divisor is wrong.\n\nNone.",
    "No issues found. However, the divisor is wrong.",
    "## Consent locking\n\n**Findings:**\nNone.",
    "No issues found.\n\n## Consent locking\n\nThe divisor is wrong.",
    "## Findings (consent locking)\n\nNo issues found.\n\nThe divisor is wrong."])
def test_a_zero_that_is_not_about_the_whole_answer(text):
    assert F.analyze(text)["unrecognised"]


def test_a_finding_that_starts_with_the_word_none():
    assert F.analyze("Finding: None (the default) is returned by it.")["total"] == 1


def test_a_copied_line_without_a_verification_heading_is_no_finding():
    line = "1. The lock is held."
    assert F.analyze(line + "\n\nfindings: 0", planted=[line])["total"] == 0


def test_a_verification_heading_inside_a_fence_starts_nothing():
    text = "```\n## Verification\n```\n\n- the divisor is wrong\n\n## Findings\n\nMore."
    assert [f["head"] for f in F.analyze(text)["findings"]] == ["- the divisor is wrong"]


def test_the_quote_of_a_finding_is_not_taken_for_the_proof():
    assert "> x = 1" in F.split_findings("1. HIGH a.py:9 is wrong\n> x = 1", [X])[0]


def test_a_number_after_a_check_that_is_not_one_is_a_finding():
    assert len(F.split_findings("1. a.py:3 is wrong\nCheck:\n2. The divisor is wrong")) == 2


class _NotHeld(object):
    held = False

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_a_consent_file_another_run_holds_is_left_alone(monkeypatch, capsys):
    def never(*a, **k):
        raise AssertionError("read or written without the lock")
    monkeypatch.setattr(C, "_ConsentLock", _NotHeld)
    monkeypatch.setattr(C, "_load_consent", never)
    monkeypatch.setattr(C, "cli_version", lambda cfg, n: "9.9.9")
    with pytest.raises(C.ConsentFileBusy, match="in use by another"):
        C.record_consent({"seats": {}}, ["sonnet"])
    assert C.note_cli_versions({"seats": {}}, ["sonnet"]) == {"sonnet": "9.9.9"}
    assert capsys.readouterr().out == ""
