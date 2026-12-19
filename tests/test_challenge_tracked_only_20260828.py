"""Guard: the challenge sampler may quote ONLY git-tracked files.

THE DEFECT, 2026-08-28. A round on a private repo
planted a challenge from a GITIGNORED file holding a real person's
email address, and all three seats -- anthropic, openai, xai -- received the line
verbatim. Measured on that repo: `build_challenge`'s directory walk built a
401-file pool of which 90 (22%) were untracked, and 49 files inside its reach
contained real email addresses.

`_SKIP_DIRS` cannot close this. It is a denylist grown one incident at a time and
can only exclude directory names somebody already thought of; every project puts
its untracked output somewhere different, and in a research project "gitignored" is
precisely where personal data is REQUIRED to live.

These tests were watched failing against the pre-fix walk-based sampler.
"""
import io
import os
import subprocess
import pytest
import time
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import consult

FAILURES = []


def check(name, ok, detail=""):
    if not ok:
        FAILURES.append(name)
        print("FAIL %s: %s" % (name, detail))
    else:
        print("ok   %s" % name)


def _git(repo, *args):
    """Fail the fixture loudly when git fails (d-e5193a). It used to ignore the exit code, so a
    git call that failed under load left a half-built repo and the TEST failed on a symptom."""
    last = None
    for _attempt in range(3):          # a transient lock under load clears on a retry
        last = subprocess.run(["git", "-C", repo] + list(args),
                              capture_output=True, text=True, check=False)
        if last.returncode == 0:
            return last
        time.sleep(0.5)
    raise RuntimeError("fixture git %s failed (exit %s): %s"
                       % (" ".join(args), last.returncode, (last.stderr or "").strip()[:300]))


def test_a_failing_git_call_fails_the_fixture_loudly(tmp_path):
    with pytest.raises(RuntimeError, match="fixture git"):
        _git(str(tmp_path / "not-a-repo"), "commit", "-q", "-m", "x")


def _make_repo(tmp):
    """A repo with one TRACKED source file and one GITIGNORED secret file."""
    _git(tmp, "init", "-q")
    _git(tmp, "config", "user.email", "t@example.invalid")
    _git(tmp, "config", "user.name", "t")

    io.open(os.path.join(tmp, ".gitignore"), "w", newline="\n").write("out/\n")
    io.open(os.path.join(tmp, "tracked.ts"), "w", newline="\n").write(
        "\n".join(
            "export const publicThing%d = compute(alpha, beta, gamma, delta);" % i
            for i in range(40)
        )
        + "\n"
    )
    os.makedirs(os.path.join(tmp, "out"), exist_ok=True)
    io.open(os.path.join(tmp, "out", "people.json"), "w", newline="\n").write(
        "\n".join(
            '  "disabled_reason": "merging into person%d@mail.example.edu on 2026-05-05",' % i
            for i in range(40)
        )
        + "\n"
    )
    _git(tmp, "add", ".gitignore", "tracked.ts")
    _git(tmp, "commit", "-q", "-m", "init")


def test_challenge_uses_tracked_files_only():
    """All checks, as one pytest test. They ran at MODULE scope and ended in sys.exit(),
    which killed `python -m pytest -q` for every suite at collection (2026-09-24)."""
    del FAILURES[:]
    with tempfile.TemporaryDirectory() as tmp:
        _make_repo(tmp)

        # Establish ground truth WITHOUT the helper under test. If this test asked
        # `consult._git_tracked_files` what is tracked, then against the pre-fix
        # sampler it would die with AttributeError -- erroring on its fixture rather
        # than failing on its assertion, which is the shape that makes a guard look
        # red while proving nothing. Ask git directly instead, so the leak assertion
        # below stands whether or not the helper exists.
        tracked = set(
            n for n in subprocess.run(
                ["git", "-C", tmp, "ls-files", "-z"], capture_output=True,
            ).stdout.decode("utf-8", "replace").split(chr(0)) if n
        )
        check(
            "test_ground_truth_git_sees_the_tracked_file",
            "tracked.ts" in tracked,
            repr(sorted(tracked)),
        )
        check(
            "test_ground_truth_git_excludes_the_gitignored_file",
            "out/people.json" not in tracked,
            repr(sorted(tracked)),
        )
        check(
            "test_helper_exists_and_agrees_with_git",
            hasattr(consult, "_git_tracked_files")
            and set(consult._git_tracked_files(tmp) or []) == tracked,
            "helper missing or disagrees with `git ls-files`",
        )

        # POSITIVE control -- the sampler must still produce challenges, or a
        # "0 untracked picked" result would be vacuously true.
        picked, empty, leaked = set(), 0, []
        for seed in range(120):
            ch = consult.build_challenge(tmp, "seed-%d" % seed, count=1)
            if not ch:
                empty += 1
            for c in ch:
                picked.add(c["file"])
                if c["file"] not in tracked:
                    leaked.append((seed, c["file"], c["line"]))

        check(
            "test_sampler_still_finds_challenges",
            empty == 0 and "tracked.ts" in picked,
            "empty=%d picked=%s" % (empty, sorted(picked)),
        )
        # NEGATIVE control -- the whole point.
        check(
            "test_sampler_never_quotes_a_gitignored_file",
            not leaked,
            "leaked %d: %s" % (len(leaked), leaked[:3]),
        )
        check(
            "test_the_secret_file_is_still_there_to_be_found",
            os.path.isfile(os.path.join(tmp, "out", "people.json")),
            "fixture vanished -- the negative control proves nothing",
        )

    # A non-git directory must still work, and must SAY it is degraded rather than
    # quietly falling back -- an unannounced fallback is how this class hides.
    with tempfile.TemporaryDirectory() as tmp2:
        io.open(os.path.join(tmp2, "a.ts"), "w", newline="\n").write(
            "\n".join("const x%d = alpha + beta + gamma + delta + epsilon;" % i
                      for i in range(40)) + "\n"
        )
        check(
            "test_non_git_tree_reports_no_oracle_rather_than_empty",
            hasattr(consult, "_git_tracked_files")
            and consult._git_tracked_files(tmp2) is None,
            "expected None for a non-git directory",
        )
        ch = consult.build_challenge(tmp2, "seed", count=1)
        check("test_non_git_tree_still_yields_a_challenge", len(ch) == 1, repr(ch))
    assert not FAILURES, FAILURES


if __name__ == "__main__":
    try:
        test_challenge_uses_tracked_files_only()
    except AssertionError:
        pass
    print("%d failure(s)" % len(FAILURES))
    sys.exit(1 if FAILURES else 0)
