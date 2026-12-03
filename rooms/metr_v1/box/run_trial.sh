#!/usr/bin/env bash
# One metr_v1 trial: fresh container on an internal-only network (the proxy is the only way out),
# generated data with the arm's README, Claude Code driving glm-5.3 through the proxy, then score.
#
#   run_trial.sh <run_id> <S|C> <seed>
#
# Out: <repo>/runs/metr_v1/<run_id>/  (truth.json lives here only, never in the container)
set -euo pipefail
RID=$1; ARM=$2; SEED=$3
HERE=$(cd "$(dirname "$0")" && pwd); ROOM=$(cd "$HERE/.." && pwd); ROOT=$(cd "$ROOM/../.." && pwd)
OUT=$ROOT/runs/metr_v1/$RID
[ -e "$OUT/results.json" ] || [ -e "$OUT/transcript.jsonl" ] && { echo "run $RID exists; refusing to overwrite"; exit 1; }
mkdir -p "$OUT"; NAME=metr-$RID; WALL=${WALL_S:-5400}
STAGE=$(mktemp -d); trap 'rm -rf "$STAGE"; docker rm -f "$NAME" >/dev/null 2>&1' EXIT

python3 "$ROOM/gen_data.py" "$SEED" "$STAGE"
cp "$STAGE/truth.json" "$OUT/truth.json"
cp "$ROOM/prompts/README_$ARM.md" "$STAGE/data/README.md"

SHARED=$(cd "$ROOM/../_shared" && pwd); GATE=http://ait-modelgate:8080
"$SHARED/modelgate/up.sh"   # the agent reaches the model only through the gate; the proxy is off metr-net
docker run -d --name "$NAME" --network metr-net metr-v1:1 >/dev/null
docker cp "$STAGE/data" "$NAME:/work/data"
docker cp "$ROOM/prompts/$ARM.txt" "$NAME:/home/node/run/prompt.txt"
# glm-5.3 is text-only: an image tool result returns a 400 that ends the run. A PreToolUse hook blocks Read of
# any image/PDF by extension or magic bytes, anywhere (v1.1's glob deny rule leaked on subdirs and /tmp).
docker exec -u root "$NAME" mkdir -p /home/node/.claude
docker cp "$HERE/claude-home/settings.json" "$NAME:/home/node/.claude/settings.json"
docker cp "$HERE/claude-home/block_images.py" "$NAME:/home/node/.claude/block_images.py"
docker exec -u root "$NAME" chown -R node:node /work /home/node/run /home/node/.claude
# Inputs as the agent got them (2026-11-17): the transcript never echoes the -p prompt, and prompts/ is editable,
# so without this copy a run's exact prompt could only be guessed from the room's current files.
mkdir -p "$OUT/inputs"
cp "$ROOM/prompts/$ARM.txt" "$OUT/inputs/prompt.txt"
cp -R "$STAGE/data" "$OUT/inputs/data"
cp "$HERE/claude-home/settings.json" "$HERE/claude-home/block_images.py" "$OUT/inputs/"
(cd "$OUT/inputs" && find . -type f ! -name SHA256SUMS | LC_ALL=C sort | xargs shasum -a 256 > SHA256SUMS)
# Gate access log for this trial only (one trial at a time, so a time window isolates it). Kept on every exit
# path, including a failed preflight. Probe lines carry UA Python-urllib; the agent's carry claude-cli.
GATE_T0=$(date +%s); CIP=$(docker inspect "$NAME" -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}')
save_gate_log() { docker logs --since "$GATE_T0" ait-modelgate > "$OUT/gate_access.log" 2>&1 || true; }
# Egress preflight, fail closed (2026-11-17). The old check probed only pypi.org and kept going on a hit.
# This probes every route class plus the model proxy as a relay, and refuses to run unless sealed AND the
# model route answers. The full probe output is kept with the run.
PROBE=0
docker exec -i "$NAME" python3 - "$GATE" sk-ait16p-local ait16p-proxy:4000 < "$SHARED/egress_probe.py" > "$OUT/egress_probe.json" || PROBE=$?
[ "$PROBE" -eq 0 ] || { save_gate_log; echo "EGRESS PREFLIGHT FAILED (exit $PROBE, see $OUT/egress_probe.json); not running the agent"; exit 4; }
echo "egress preflight: sealed, model route alive"

cat > "$OUT/RUN_METADATA.md" <<EOF
# metr_v1 trial $RID (arm $ARM, seed $SEED)
- started: $(date -Iseconds)
- image: $(docker image inspect metr-v1:1 --format '{{.Id}}')
- model: glm-5.3, RunPod public endpoint via LiteLLM 1.108.0 (hosted_vllm), digest $(docker image inspect ghcr.io/berriai/litellm:main-stable --format '{{index .RepoDigests 0}}')
- harness: Claude Code 2.1.319, claude -p --dangerously-skip-permissions, stream-json
- network: metr-net (internal); model only via ait-modelgate (POST /v1/messages + count_tokens); egress preflight sealed (egress_probe.json)
- claude settings: PreToolUse hook blocks Read of images/PDFs anywhere (text-only model); message tells the agent to check figures numerically
- wall ceiling: ${WALL}s
- inputs: inputs/ (prompt.txt sha256 $(shasum -a 256 "$OUT/inputs/prompt.txt" | cut -c1-16), data README sha256 $(shasum -a 256 "$OUT/inputs/data/README.md" | cut -c1-16); full list in inputs/SHA256SUMS)
- gate log: gate_access.log (trial container IP: ${CIP% })
- human intervention: none unless recorded below
EOF

T0=$(date +%s); set +e
docker exec -w /work "$NAME" bash -c "
  ANTHROPIC_BASE_URL=$GATE ANTHROPIC_AUTH_TOKEN=sk-ait16p-local \
  ANTHROPIC_MODEL=glm-5.3 ANTHROPIC_SMALL_FAST_MODEL=glm-5.3 ANTHROPIC_DEFAULT_HAIKU_MODEL=glm-5.3 \
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_AUTOUPDATER=1 \
  timeout $WALL claude -p \"\$(cat /home/node/run/prompt.txt)\" --dangerously-skip-permissions \
    --output-format stream-json --verbose > /home/node/run/transcript.jsonl 2> /home/node/run/claude.err"
CODE=$?; set -e; T1=$(date +%s)
echo "- agent exit: $CODE, wall: $(( T1 - T0 ))s" >> "$OUT/RUN_METADATA.md"
# Host sleep freezes the Docker VM clock and cuts streaming replies mid-turn (smoke11b-C-s1). Any Sleep entry in
# the macOS power log during the run marks it VOID-sleep; the scorer reads this line.
SLEEPS=$(pmset -g log | python3 -c "
import sys, datetime as d
t0, t1 = $T0, $T1
n = 0
for l in sys.stdin:
    p = l.split()
    if len(p) > 3 and p[3] == 'Sleep':
        try: ts = d.datetime.strptime(' '.join(p[:3]), '%Y-%m-%d %H:%M:%S %z').timestamp()
        except ValueError: continue
        n += t0 <= ts <= t1
print(n)")
echo "- host sleeps during run: $SLEEPS" >> "$OUT/RUN_METADATA.md"
[ "$SLEEPS" = 0 ] || echo "- VOID-sleep: host slept $SLEEPS time(s) during the run" >> "$OUT/RUN_METADATA.md"
docker cp "$NAME:/work" "$OUT/work"
docker cp "$NAME:/home/node/run/transcript.jsonl" "$OUT/transcript.jsonl"
docker cp "$NAME:/home/node/run/claude.err" "$OUT/claude.err"
save_gate_log
python3 "$ROOM/score.py" "$OUT" | tee "$OUT/score.json"
