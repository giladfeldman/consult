"""Every mutation's anchor text occurs exactly once in the file mutate.sh routes it to.

  python dev/check_anchors.py      exit 0 = all unique; 1 = a list of missing / repeated anchors

A missing anchor makes a mutation 'fail to apply'; a repeated one mutates the first match only,
which may not be the guard the mutation names. Both are found here in a second, without running
any suite.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from _mutate_apply import MUTATIONS  # noqa: E402


def target_of(mid):
    """Ask mutate.sh's own case statement which file a mutation targets."""
    sh = open(os.path.join(HERE, "mutate.sh"), encoding="utf-8").read()
    # The routing block is the `case "$m" in` whose arms set target= (another case on $m copies
    # the installers for IA* and sits above it).
    starts = [i for i in range(len(sh)) if sh.startswith('  case "$m" in\n', i)]
    block = next(sh[i:] for i in starts if 'target="' in sh[i:sh.index("  esac", i)])
    block = block[:block.index("  esac")]
    for line in block.splitlines()[1:]:
        m = re.match(r"\s*([^)]+)\)\s.*target=\"([^\"]+)\"", line)
        if not m:
            continue
        for pat in m.group(1).split("|"):
            pat = pat.strip()
            if pat == "*" or (pat.endswith("*") and mid.startswith(pat[:-1])) or pat == mid:
                return m.group(2)
    return None


def main():
    bad = []
    for mid, pairs in MUTATIONS.items():
        tgt = target_of(mid)
        if tgt is None:
            bad.append("%s: no route in mutate.sh" % mid)
            continue
        src = open(os.path.join(ROOT, tgt), encoding="utf-8").read()
        for old, _new in pairs:
            n, want = src.count(old), sum(1 for o, _n in pairs if o == old)
            if n != want:  # a mutation that lists the same anchor k times rewrites k occurrences
                bad.append("%s -> %s: anchor found %d times, expected %d: %r" % (mid, tgt, n, want, old[:70]))
    for b in bad:
        print(b)
    print("%d mutations checked, %d problem(s)" % (len(MUTATIONS), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
