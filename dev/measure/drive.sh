#!/bin/bash
# Seeded-defect measurement: hard fixture 5x2, easy fixture 3x2, with/without alternating.
# Set CONSULT_CONFIG / CONSULT_CALLER in the environment as for any consult run.
cd "$(dirname "$0")/../.." || exit 2
for i in 1 2 3 4 5; do
  for c in with without; do
    timeout 900 python dev/measure/run_condition.py --fixture fixture-hard --condition $c --runs 1 --start $i --out tmp/measure-hard
  done
done
for i in 1 2 3; do
  for c in with without; do
    timeout 900 python dev/measure/run_condition.py --fixture fixture --condition $c --runs 1 --start $i --out tmp/measure
  done
done
python dev/measure/score.py tmp/measure-hard tmp/measure > tmp/measure-scores.json
