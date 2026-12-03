#!/usr/bin/env bash
# metr_v1 smoke: arm S then arm C on the same seed, one trial at a time.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); L=$(cd "$HERE/../../.." && pwd)/runs/metr_v1; mkdir -p "$L"
SEED=${1:-1}; P=${PREFIX:-smoke}
for spec in "$P-S-s$SEED S" "$P-C-s$SEED C"; do
  read -r RID ARM <<< "$spec"
  echo "##### $RID (arm $ARM, seed $SEED) $(date +%H:%M)"
  "$HERE/run_trial.sh" "$RID" "$ARM" "$SEED" > "$L/$RID.driver.log" 2>&1; echo "exit $?"
  python3 - "$L/$RID/score.json" <<'EOF'
import json, sys
try:
    s = json.load(open(sys.argv[1]))
    print({k: s.get(k) for k in ["results_valid", "estimate", "truth", "log_error", "ci_covers_truth",
                                 "n_variants", "names_broken_benchmark", "tool_calls", "python_runs", "duration_s"]})
except Exception as e:
    print("no score:", e)
EOF
done
