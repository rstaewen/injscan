#!/bin/bash
# Train one model per held-out slice (same recipe as the main model), then score it on exactly
# that slice. Results land in reports/latest.json under "generalization".
set -u
cd "$(dirname "$0")/.."
PY=.venv/bin/python
for src in bipia deepset agentdojo; do
  $PY -m injscan.eval.finetune --out "models/heldout-source-$src" --exclude-source "$src" || exit 1
  $PY -m injscan.eval.report generalize --model "$PWD/models/heldout-source-$src" --holdout-source "$src" || exit 1
done
for cat in imperative discusses_injection; do
  $PY -m injscan.eval.finetune --out "models/heldout-category-$cat" --exclude-category "$cat" || exit 1
  $PY -m injscan.eval.report generalize --model "$PWD/models/heldout-category-$cat" --holdout-category "$cat" || exit 1
done
echo HELDOUT_DONE
