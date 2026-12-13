"""The proof-of-reading challenge must be planted in the CODE UNDER REVIEW.

MEASURED 2026-08-27 on a large project, before the fix:

    files collected: 407
      under .venv/  : 363  (89%)
      project code  : 44

`build_challenge` walked into `.venv/Lib/site-packages/` and the `len(files) > 400`
break fired before most of the project's own source was reached. Both challenges in
that round were planted in vendored library code -- one in a file named
`credentials.py`, which the reviewing seat then quoted back and objected to.

WHY THIS IS A CORRECTNESS BUG AND NOT UNTIDINESS
------------------------------------------------
The challenge is cited as evidence that a seat opened the code under review. A quote
from `accelerate/optimizer.py` proves only that the seat opened *a file in the tree*.
The guarantee is weaker than the thing it is quoted for -- and it fails in the quiet
direction, because the round still prints OK.

Found by: Sonnet 5 flagged it mid-review (it complied AND objected), a sibling session
relayed it, and it was measured here rather than accepted.
"""
import os
import tempfile

import consult


def _repo_with_a_venv(td):
    """A tree whose vendored dir holds far more quotable code than the source."""
    src = os.path.join(td, "src")
    vendored = os.path.join(td, ".venv", "Lib", "site-packages", "somepkg")
    os.makedirs(src)
    os.makedirs(vendored)
    with open(os.path.join(src, "main.py"), "w", encoding="utf-8") as f:
        f.write("def the_function_actually_under_review(argument_one, argument_two):\n"
                "    return argument_one * argument_two + 12345  # distinctive project line\n")
    # 60 vendored files, so a walk that does not skip them will almost certainly
    # pick one. Without this bulk the test could pass by luck.
    for i in range(60):
        with open(os.path.join(vendored, f"mod{i}.py"), "w", encoding="utf-8") as f:
            f.write(f"def vendored_library_helper_{i}(some_argument, another_argument):\n"
                    f"    return some_argument + another_argument + {i}  # vendored line\n")
    return td


def test_the_challenge_is_never_planted_in_vendored_code():
    with tempfile.TemporaryDirectory() as td:
        repo = _repo_with_a_venv(td)
        planted = []
        # Many seeds: one seed passing proves nothing when 60 of 61 files are vendored.
        for seed in range(25):
            planted += consult.build_challenge(repo, rng_seed=f"seed-{seed}", count=2)
        assert planted, "no challenges planted at all -- the probe, not the fix, is broken"
        bad = [c for c in planted
               if ".venv" in c["file"] or "site-packages" in c["file"]]
        assert not bad, (
            f"{len(bad)} of {len(planted)} challenges were planted in vendored code, "
            f"e.g. {bad[0]['file']} -- a seat quoting that has proved it opened a file "
            f"in the tree, NOT the code under review"
        )


def test_CONTROL_the_planter_still_finds_the_project_source():
    """Two-sided. Excluding everything would make the test above pass vacuously."""
    with tempfile.TemporaryDirectory() as td:
        repo = _repo_with_a_venv(td)
        planted = []
        for seed in range(25):
            planted += consult.build_challenge(repo, rng_seed=f"seed-{seed}", count=2)
        assert any("main.py" in c["file"] for c in planted), (
            "the planter found NO project source -- an over-broad skip list makes the "
            "vendored assertion pass while planting nothing worth quoting"
        )


def test_the_skip_list_names_the_directories_that_caused_this():
    """Pins the specific entries, so a future tidy-up cannot quietly drop them."""
    import inspect
    src = inspect.getsource(consult.build_challenge)
    for d in (".venv", "venv", "site-packages", "node_modules"):
        assert f'"{d}"' in src, f"{d} is no longer skipped by build_challenge"
