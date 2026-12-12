#!/usr/bin/env bash
set -euo pipefail
umask 077

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME_DIR="${LITELLM_RUNTIME_DIR:-$REPO_ROOT/.runtime}"
LOCAL_BIN_DIR="${LITELLM_WRAPPER_BIN_DIR:-$HOME/.local/bin}"

die() {
  echo "install-wrappers: $*" >&2
  exit 1
}

is_wrapper() {
  [[ -f "$1" ]] && grep -Eq '^# (modeldock|llm-router-stack|litellm-ollama-stack) prewarm wrapper$' "$1"
}

[[ "$(uname -s)" == "Darwin" ]] || die "this installer supports macOS only"
command -v cp >/dev/null 2>&1 || die "cp is required"
command -v mv >/dev/null 2>&1 || die "mv is required"
command -v ln >/dev/null 2>&1 || die "ln is required"
mkdir -p "$RUNTIME_DIR" "$LOCAL_BIN_DIR"

cp "$REPO_ROOT/scripts/prewarm-model.sh" "$RUNTIME_DIR/prewarm-model.sh"
chmod 700 "$RUNTIME_DIR/prewarm-model.sh"

prepare_real() {
  local name="$1"
  local fallback="$2"
  local target="$LOCAL_BIN_DIR/$name"
  local real="$LOCAL_BIN_DIR/$name.real"

  if [[ -e "$target" || -L "$target" ]]; then
    if is_wrapper "$target"; then
      [[ -e "$real" || -L "$real" ]] ||
        die "$target is already a wrapper but its real binary alias is missing: $real"
    else
      [[ ! -e "$real" && ! -L "$real" ]] ||
        die "refusing to overwrite an existing real-binary alias: $real"
      mv "$target" "$real"
    fi
  elif [[ ! -e "$real" && ! -L "$real" ]]; then
    [[ -e "$fallback" || -L "$fallback" ]] ||
      die "could not find the real $name binary at $fallback"
    ln -s "$fallback" "$real"
  fi
}

CLAUDE_FALLBACK="$(find "$HOME/.local/share/claude/versions" -maxdepth 1 -type f -perm -111 -print 2>/dev/null | sort | tail -n 1 || true)"
[[ -n "$CLAUDE_FALLBACK" ]] || CLAUDE_FALLBACK="$HOME/.local/share/claude/versions/2.1.337"
prepare_real opencode "$HOME/.opencode/bin/opencode"
prepare_real claude "$CLAUDE_FALLBACK"
prepare_real hermes "$HOME/.hermes/hermes-agent/.hermes/bin/hermes"

for name in opencode claude hermes; do
  target="$LOCAL_BIN_DIR/$name"
  temporary="$target.tmp.$$"
  cp "$REPO_ROOT/scripts/client-wrapper.sh" "$temporary"
  chmod 700 "$temporary"
  mv "$temporary" "$target"
done

echo "installed prewarm wrappers in $LOCAL_BIN_DIR"
echo "real client launchers are available as $LOCAL_BIN_DIR/{opencode,claude,hermes}.real"
