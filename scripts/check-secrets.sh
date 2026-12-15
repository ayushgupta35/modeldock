#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
CURRENT_HOME="${HOME%/}"
failed=0

scan() {
  local pattern="$1"
  local label="$2"
  local matches
  matches="$(find "$ROOT" -type f \
    ! -path "$ROOT/.git/*" \
    ! -path "$ROOT/.env" \
    ! -path "$ROOT/.runtime/*" \
    ! -path "$ROOT/scripts/check-secrets.sh" \
    -print0 | xargs -0 grep -IEn "$pattern" 2>/dev/null || true)"
  if [[ -n "$matches" ]]; then
    echo "secret/path check failed for $label:"
    echo "$matches"
    failed=1
  fi
}

home_pattern="$(printf '%s' "$CURRENT_HOME" | sed 's/[.[\*^$()+?{|\\]/\\&/g')"
scan "$home_pattern" "current home path"
scan 'LITELLM_MASTER_KEY=sk-[^[:space:]]+' "master key"
scan 'DATABASE_URL=postgres(ql)?://[^[:space:]]+@' "database credentials"
scan 'OPENROUTER_API_KEY=sk-or-[^[:space:]]+' "OpenRouter key"
scan '(GEMINI|GEMENI)_API_KEY=AIza[^[:space:]]+' "Gemini API key"
scan 'AIzaSy[0-9A-Za-z_-]{20,}' "Google API key"
scan '/Users/[[:alnum:]_.-]+' "machine-specific macOS home path"
scan 'curl[^[:cntrl:]]*LITELLM_MASTER_KEY' "master key passed as a curl argument"

if (( failed )); then
  exit 1
fi
echo "secret/path checks passed"
