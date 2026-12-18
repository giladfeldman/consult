"""A refusal word inside the brief, echoed to stderr by the seat's CLI, is not a refusal.

Measured 2026-12-18 (v1.1 debate trial): `codex exec` echoes its whole stdin brief into stderr.
The brief held an evidence file with numbered lines, one of them `  429|`; `\\b429\\b` filed a
complete, correct answer QUOTA in every stage. Class members, one probe each:
  1. a number in the brief that matches a refusal pattern (429)
  2. a refusal sentence quoted in the brief ("You've hit your usage limit")
  3. the CLI's own refusal line, not in the brief, is still a refusal (two-sided control)
  4. the echo is matched on the planted brief AND on the pointer prompt
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import validate_output as V  # noqa: E402

NONCE = "CONSULT-ECHO1"
ANSWER = ("## Verdicts\n\n1. C1: yes -- E1 line 3\n2. C2: no -- E1 line 9\n\n"
          "```json\n{\"claims\": [{\"id\": \"C1\", \"verdict\": \"yes\"}]}\n```\n\n" + NONCE + "\n")


def _brief(extra):
    return ("# Evidence-bound assessment\n\nAnswer every claim.\n\n```text\n"
            "    1| Methods\n  428|     },\n" + extra + "\n  430|       \"kind\": \"li\",\n```\n"
            "\n## Verification token\n" + NONCE + "\n")


def _codex_stderr(brief, tail=""):
    return ("OpenAI Codex v0.200\n--------\nworkdir: C:\\x\nmodel: gpt-6.1-sol\n--------\nuser\n"
            + brief + "\ncodex\n" + tail)


def test_a_number_in_the_echoed_brief_is_not_quota():
    brief = _brief("  429|     {")
    r = V.classify({}, ANSWER, _codex_stderr(brief), 0, nonce=NONCE, source_text=brief,
                   min_chars=40)
    assert r["verdict"] == V.OK, r


def test_a_quoted_refusal_sentence_in_the_brief_is_not_a_refusal():
    brief = _brief("  429| ERROR: You've hit your usage limit. Upgrade to Pro")
    r = V.classify({}, ANSWER, _codex_stderr(brief), 0, nonce=NONCE, source_text=brief,
                   min_chars=40)
    assert r["verdict"] == V.OK, r


def test_the_clis_own_refusal_still_counts():
    brief = _brief("  429|     {")
    err = _codex_stderr(brief, "ERROR: You've hit your usage limit. Try again later.\n")
    r = V.classify({}, "", err, 1, nonce=NONCE, source_text=brief, min_chars=40)
    assert r["verdict"] == V.QUOTA, r


def test_the_echo_of_the_prompt_is_stripped_too():
    prompt = "Read the brief at C:/tmp/brief.md; the retry budget is 429 requests per window."
    r = V.classify({}, ANSWER, "user\n" + prompt + "\n", 0, nonce=NONCE, prompt=prompt,
                   min_chars=40)
    assert r["verdict"] == V.OK, r
    assert V.strip_brief_echo("429 Too Many Requests", prompt) == "429 Too Many Requests"
