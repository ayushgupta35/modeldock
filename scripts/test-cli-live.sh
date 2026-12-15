#!/usr/bin/env bash
set -euo pipefail

MODELDOCK_BIN="${MODELDOCK_EXECUTABLE:-$(command -v modeldock || true)}"
if [[ -z "$MODELDOCK_BIN" && -x "${HOME}/.local/bin/modeldock" ]]; then
  MODELDOCK_BIN="${HOME}/.local/bin/modeldock"
fi
if [[ -z "$MODELDOCK_BIN" && -x "${LITELLM_RUNTIME_DIR:-.runtime}/.venv/bin/modeldock" ]]; then
  MODELDOCK_BIN="${LITELLM_RUNTIME_DIR:-.runtime}/.venv/bin/modeldock"
fi
if [[ -z "$MODELDOCK_BIN" ]]; then
  echo "modeldock is not installed; run python3 -m pip install -e ." >&2
  exit 2
fi

run_help() {
  "$MODELDOCK_BIN" "$@" --help >/dev/null
}

echo "modeldock live matrix (managed services are not modified)"
run_help
run_help setup
run_help doctor
run_help status
run_help models
run_help models --all
run_help models --local
run_help model
run_help model list
run_help model add
run_help model test
run_help model remove
run_help route
run_help route status
run_help route use
run_help route add
run_help route remove
run_help eval
run_help prewarm
run_help cache
run_help cache clear
run_help catalog
run_help catalog sync
run_help config
run_help config opencode
run_help config hermes
run_help config claude
run_help config cline
run_help config litellm
run_help config --all
run_help client
run_help client configure
run_help client configure opencode
run_help client configure hermes
run_help client configure claude
run_help client configure cline
run_help client configure litellm
run_help client configure all

"$MODELDOCK_BIN" --json setup --dry-run >/tmp/modeldock-setup.json
"$MODELDOCK_BIN" --no-color setup --dry-run >/tmp/modeldock-setup-plain.txt
"$MODELDOCK_BIN" --json doctor >/tmp/modeldock-doctor.json
"$MODELDOCK_BIN" --json status >/tmp/modeldock-status.json
"$MODELDOCK_BIN" models --all --json >/tmp/modeldock-models-all.json
"$MODELDOCK_BIN" models --local --json >/tmp/modeldock-models-local.json
"$MODELDOCK_BIN" models -local --no-color >/tmp/modeldock-models-local.txt
"$MODELDOCK_BIN" --json model list >/tmp/modeldock-models.json
"$MODELDOCK_BIN" --json model add ollama:example:tag --dry-run >/tmp/modeldock-add.json
"$MODELDOCK_BIN" --json route status >/tmp/modeldock-routes.json
"$MODELDOCK_BIN" --json cache clear >/tmp/modeldock-cache.json
"$MODELDOCK_BIN" --json model test auto --prompt 'Reply with exactly: OK' --timeout 120 >/tmp/modeldock-test.json
"$MODELDOCK_BIN" --json eval auto --prompt 'Reply with exactly: OK' --timeout 120 >/tmp/modeldock-eval.json
"$MODELDOCK_BIN" --json eval auto --samples 3 --warm-samples 3 --prompt 'Reply with exactly: OK' --timeout 120 >/tmp/modeldock-eval-benchmark.json
"$MODELDOCK_BIN" --json prewarm auto --keep-alive 30m --timeout 120 >/tmp/modeldock-prewarm.json

if "$MODELDOCK_BIN" --json model test modeldock-nonexistent >/dev/null 2>&1; then
  echo "expected missing-model failure did not occur" >&2
  exit 1
fi
if "$MODELDOCK_BIN" --json model add hf:example/example >/dev/null 2>&1; then
  echo "expected explicit-Hugging-Face-file failure did not occur" >&2
  exit 1
fi

if grep -q $'\033' /tmp/modeldock-models-local.txt; then
  echo "plain output unexpectedly contains ANSI color" >&2
  exit 1
fi

fixture_runtime="$(mktemp -d "${TMPDIR:-/tmp}/modeldock-live.XXXXXX")"
trap 'rm -rf "$fixture_runtime" /tmp/modeldock-setup.json /tmp/modeldock-setup-plain.txt /tmp/modeldock-doctor.json /tmp/modeldock-status.json /tmp/modeldock-models-all.json /tmp/modeldock-models-local.json /tmp/modeldock-models-local.txt /tmp/modeldock-models.json /tmp/modeldock-routes.json /tmp/modeldock-add.json /tmp/modeldock-cache.json /tmp/modeldock-test.json /tmp/modeldock-eval.json /tmp/modeldock-eval-benchmark.json /tmp/modeldock-prewarm.json' EXIT
mkdir -p "$fixture_runtime/modeldock"
cat > "$fixture_runtime/modeldock/models.json" <<'EOF'
{"version": 1, "models": [{"name": "fixture", "source": "ollama:fixture", "kind": "local"}]}
EOF
cat > "$fixture_runtime/config.yaml" <<'EOF'
model_list:
  - model_name: auto
    litellm_params:
      model: ollama_chat/fixture
litellm_settings:
  callbacks:
    - existing.callback
router_settings:
  routing_strategy: simple-shuffle
general_settings:
  database_url: os.environ/DATABASE_URL
EOF
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --json config opencode --path "$fixture_runtime/opencode.json" --dry-run >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --json config --all --dry-run \
  --opencode-path "$fixture_runtime/opencode.json" \
  --hermes-path "$fixture_runtime/hermes.yaml" \
  --litellm-path "$fixture_runtime/config.yaml" >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --json config --all \
  --opencode-path "$fixture_runtime/opencode.json" \
  --hermes-path "$fixture_runtime/hermes.yaml" \
  --litellm-path "$fixture_runtime/config.yaml" >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" catalog sync --client all --dry-run \
  --opencode-path "$fixture_runtime/opencode.json" \
  --hermes-path "$fixture_runtime/hermes.yaml" >/dev/null
test -f "$fixture_runtime/opencode.json"
test -f "$fixture_runtime/hermes.yaml"
grep -q 'adaptive_policy.proxy_handler_instance' "$fixture_runtime/config.yaml"
! grep -q 'modeldock-auto' "$fixture_runtime/config.yaml"
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json route add fixture --skip-test >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json route add fixture --skip-test >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json route use fixture >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json route remove fixture >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json route remove fixture >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json model remove fixture >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json model remove fixture >/dev/null

if [[ "${MODELDOCK_LIVE_COLD_SAMPLES:-0}" =~ ^[1-9][0-9]*$ ]]; then
  : "${MODELDOCK_LIVE_OLLAMA_MODEL:?set MODELDOCK_LIVE_OLLAMA_MODEL to an existing local tag for cold samples}"
  "$MODELDOCK_BIN" --json eval auto \
    --cold-samples "$MODELDOCK_LIVE_COLD_SAMPLES" \
    --warm-samples "${MODELDOCK_LIVE_WARM_SAMPLES:-3}" \
    --ollama-model "$MODELDOCK_LIVE_OLLAMA_MODEL" \
    --prompt 'Reply with exactly: OK' --timeout 180 >/tmp/modeldock-eval-cold-warm.json
fi

echo "modeldock live matrix passed"
