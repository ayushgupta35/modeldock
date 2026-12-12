#!/usr/bin/env bash
set -euo pipefail
umask 077

LOCAL_BIN_DIR="${LITELLM_WRAPPER_BIN_DIR:-$HOME/.local/bin}"

is_wrapper() {
  [[ -f "$1" ]] && grep -Eq '^# (modeldock|llm-router-stack|litellm-ollama-stack) prewarm wrapper$' "$1"
}

for name in opencode claude hermes; do
  target="$LOCAL_BIN_DIR/$name"
  real="$LOCAL_BIN_DIR/$name.real"
  if ! is_wrapper "$target"; then
    continue
  fi
  [[ -e "$real" || -L "$real" ]] || {
    echo "uninstall-wrappers: cannot restore $name; real launcher is missing: $real" >&2
    exit 1
  }
  rm "$target"
  mv "$real" "$target"
  echo "restored $target"
done
