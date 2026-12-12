#!/usr/bin/env bash
set -euo pipefail

MODELDOCK_BIN="${MODELDOCK_EXECUTABLE:-$(command -v modeldock || true)}"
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
run_help config
run_help config opencode
run_help client
run_help client configure
run_help client configure opencode

"$MODELDOCK_BIN" --json setup --dry-run >/tmp/modeldock-setup.json
"$MODELDOCK_BIN" --json doctor >/tmp/modeldock-doctor.json
"$MODELDOCK_BIN" --json status >/tmp/modeldock-status.json
"$MODELDOCK_BIN" --json model list >/tmp/modeldock-models.json
"$MODELDOCK_BIN" --json model add ollama:example:tag --dry-run >/tmp/modeldock-add.json
"$MODELDOCK_BIN" --json route status >/tmp/modeldock-routes.json
"$MODELDOCK_BIN" --json cache clear >/tmp/modeldock-cache.json
"$MODELDOCK_BIN" --json model test auto --prompt 'Reply with exactly: OK' --timeout 120 >/tmp/modeldock-test.json
"$MODELDOCK_BIN" --json eval auto --prompt 'Reply with exactly: OK' --timeout 120 >/tmp/modeldock-eval.json
"$MODELDOCK_BIN" --json prewarm auto --keep-alive 30m --timeout 120 >/tmp/modeldock-prewarm.json

if "$MODELDOCK_BIN" --json model test modeldock-nonexistent >/dev/null 2>&1; then
  echo "expected missing-model failure did not occur" >&2
  exit 1
fi
if "$MODELDOCK_BIN" --json model add hf:example/example >/dev/null 2>&1; then
  echo "expected explicit-Hugging-Face-file failure did not occur" >&2
  exit 1
fi

fixture_runtime="$(mktemp -d "${TMPDIR:-/tmp}/modeldock-live.XXXXXX")"
trap 'rm -rf "$fixture_runtime" /tmp/modeldock-setup.json /tmp/modeldock-doctor.json /tmp/modeldock-status.json /tmp/modeldock-models.json /tmp/modeldock-routes.json /tmp/modeldock-add.json /tmp/modeldock-cache.json /tmp/modeldock-test.json /tmp/modeldock-eval.json /tmp/modeldock-prewarm.json' EXIT
mkdir -p "$fixture_runtime/modeldock"
cat > "$fixture_runtime/modeldock/models.json" <<'EOF'
{"version": 1, "models": [{"name": "fixture", "source": "ollama:fixture", "kind": "local"}]}
EOF
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --json config opencode --path "$fixture_runtime/opencode.json" --dry-run >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json route add fixture --skip-test >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json route add fixture --skip-test >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json route use fixture >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json route remove fixture >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json route remove fixture >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json model remove fixture >/dev/null
env LITELLM_CONFIG="$fixture_runtime/config.yaml" "$MODELDOCK_BIN" --runtime-dir "$fixture_runtime" --ollama-url http://127.0.0.1:9 --litellm-url http://127.0.0.1:9 --json model remove fixture >/dev/null

echo "modeldock live matrix passed"
