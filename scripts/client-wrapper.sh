#!/usr/bin/env bash
set -euo pipefail

# modeldock prewarm wrapper
CLIENT_NAME="$(basename -- "$0")"
if [[ -n "${LITELLM_STACK_ROOT:-}" ]]; then
  STACK_ROOT="$LITELLM_STACK_ROOT"
elif [[ -d "$HOME/modeldock" ]]; then
  STACK_ROOT="$HOME/modeldock"
elif [[ -d "$HOME/llm-router-stack" ]]; then
  STACK_ROOT="$HOME/llm-router-stack"
else
  # Backward-compatible fallback for installations made before the rename.
  STACK_ROOT="$HOME/litellm-ollama-stack"
fi
RUNTIME_DIR="${LITELLM_RUNTIME_DIR:-$STACK_ROOT/.runtime}"
REAL_BIN="$HOME/.local/bin/${CLIENT_NAME}.real"

case "$CLIENT_NAME" in
  opencode|claude|hermes) ;;
  *) echo "litellm-wrapper: unsupported command name: $CLIENT_NAME" >&2; exit 64 ;;
esac

[[ -x "$RUNTIME_DIR/prewarm-model.sh" ]] ||
  { echo "litellm-wrapper: prewarm helper is missing: $RUNTIME_DIR/prewarm-model.sh" >&2; exit 1; }
[[ -x "$REAL_BIN" ]] ||
  { echo "litellm-wrapper: real $CLIENT_NAME binary is missing: $REAL_BIN" >&2; exit 1; }

if [[ "${LITELLM_PREWARM_SKIP:-0}" != "1" ]]; then
  "$RUNTIME_DIR/prewarm-model.sh"
fi

export LITELLM_ADAPTIVE_CLIENT="$CLIENT_NAME"
exec "$REAL_BIN" "$@"
