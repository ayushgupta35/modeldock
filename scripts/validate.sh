#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
required=(
  README.md
  assets/modeldock.svg
  assets/modeldock-architecture.svg
  CONTRIBUTING.md
  SECURITY.md
  LICENSE
  dependencies.env
  .env.example
  .gitignore
  requirements.txt
  pyproject.toml
  config/config.example.yaml
  docs/architecture.md
  docs/adaptive.md
  docs/cli.md
  docs/installation.md
  docs/evaluation.md
  docs/local-models.md
  docs/testing.md
  docs/lite-cli.md
  docs/openrouter.md
  docs/gemini.md
  docs/cline.md
  docs/opencode.md
  docs/claude-code.md
  docs/hermes.md
  docs/retention.md
  docs/release.md
  docs/discoverability.md
  deploy/launchd/local.ollama.serve.plist.template
  deploy/launchd/local.litellm.router.plist.template
  scripts/install.sh
  scripts/run-router.sh
  scripts/start-router.sh
  scripts/stop-router.sh
  scripts/status.sh
  scripts/uninstall.sh
  scripts/prewarm-model.sh
  scripts/enable-adaptive.sh
  scripts/evaluate-adaptive.py
  scripts/client-wrapper.sh
  scripts/install-wrappers.sh
  scripts/uninstall-wrappers.sh
  scripts/set-active-model.sh
  scripts/configure-openrouter.sh
  scripts/configure-gemini.sh
  scripts/check-secrets.sh
  scripts/evaluate-modeldock.py
  scripts/test-cli-live.sh
  src/modeldock/__init__.py
  src/modeldock/__main__.py
  src/modeldock/auth.py
  src/modeldock/cli.py
  src/modeldock/catalog.py
  src/modeldock/errors.py
  src/modeldock/http.py
  src/modeldock/onboarding.py
  src/modeldock/registry.py
  src/modeldock/runtime.py
  src/modeldock/sources.py
  src/modeldock/terminal.py
  tests/test_adaptive_policy.py
  tests/test_evaluate_adaptive.py
  tests/test_modeldock.py
)

for relative in "${required[@]}"; do
  [[ -f "$ROOT/$relative" ]] || {
    echo "missing required file: $relative" >&2
    exit 1
  }
done

for script in "$ROOT"/scripts/*.sh; do
  bash -n "$script"
done

python3 -m py_compile "$ROOT"/src/modeldock/*.py \
  "$ROOT"/scripts/evaluate-modeldock.py "$ROOT"/scripts/evaluate-adaptive.py
PYTHONPATH="$ROOT/src:$ROOT/scripts" python3 -m unittest discover \
  -s "$ROOT/tests" -p 'test_*.py' >/dev/null

if command -v ruby >/dev/null 2>&1; then
  ruby -e 'require "yaml"; YAML.load_file(ARGV.fetch(0))' \
    "$ROOT/config/config.example.yaml"
else
  echo "ruby not found; skipped YAML parser check"
fi

if command -v plutil >/dev/null 2>&1; then
  plutil -lint "$ROOT/deploy/launchd/local.ollama.serve.plist.template" >/dev/null
  plutil -lint "$ROOT/deploy/launchd/local.litellm.router.plist.template" >/dev/null
else
  echo "plutil not found; skipped launchd plist parser check"
fi

grep -q 'model_name: auto' "$ROOT/config/config.example.yaml"
grep -q 'maximum_spend_logs_retention_period: "90d"' "$ROOT/config/config.example.yaml"
grep -q 'maximum_spend_logs_retention_interval: "1d"' "$ROOT/config/config.example.yaml"
grep -q 'num_ctx: 12288' "$ROOT/config/config.example.yaml"
grep -q 'request_timeout: 900' "$ROOT/config/config.example.yaml"
grep -q 'auto' "$ROOT/docs/cline.md"
grep -q 'localhost:4000/v1' "$ROOT/docs/opencode.md"
grep -q 'localhost:4000/v1' "$ROOT/docs/claude-code.md"
grep -q 'localhost:4000/v1' "$ROOT/docs/hermes.md"
grep -q 'Tracked files contain templates and scripts only' "$ROOT/docs/architecture.md"
grep -q 'docs/prewarm.md' "$ROOT/README.md"
grep -q 'docs/adaptive.md' "$ROOT/README.md"
grep -q 'docs/evaluation.md' "$ROOT/README.md"
grep -q 'docs/cli.md' "$ROOT/README.md"
grep -q 'docs/installation.md' "$ROOT/README.md"
grep -q 'docs/testing.md' "$ROOT/README.md"
grep -q 'docs/openrouter.md' "$ROOT/README.md"
grep -q 'docs/gemini.md' "$ROOT/README.md"
grep -q 'docs/lite-cli.md' "$ROOT/README.md"
grep -q 'docs/discoverability.md' "$ROOT/README.md"
grep -q 'docs/release.md' "$ROOT/README.md"
grep -q 'ayushgupta35/modeldock' "$ROOT/README.md"
grep -q 'CONTRIBUTING.md' "$ROOT/README.md"
grep -q 'SECURITY.md' "$ROOT/README.md"
grep -q 'Apache License 2.0' "$ROOT/README.md"
grep -q 'Copyright 2026 Ayush Gupta' "$ROOT/LICENSE"
grep -q 'lite login --pkce' "$ROOT/docs/lite-cli.md"
grep -q 'macOS Keychain' "$ROOT/docs/lite-cli.md"
grep -q 'LITELLM_PROXY_API_KEY' "$ROOT/docs/lite-cli.md"
grep -q 'keep_alive' "$ROOT/scripts/prewarm-model.sh"
grep -q '/api/ps' "$ROOT/scripts/prewarm-model.sh"
grep -q 'prewarm wrapper' "$ROOT/scripts/client-wrapper.sh"
grep -q 'OLLAMA_CONTEXT_LENGTH' "$ROOT/deploy/launchd/local.ollama.serve.plist.template"
grep -q 'amazon/ergo-1.0' "$ROOT/config/config.example.yaml"
grep -q 'deepseek/deepseek-v4.1-flash-1017' "$ROOT/config/config.example.yaml"
grep -q 'anthropic/claude-haiku-5.5' "$ROOT/config/config.example.yaml"
grep -q 'nvidia/nemotron-3.5-lightning:free' "$ROOT/config/config.example.yaml"
grep -q 'openai/gpt-oss-120b' "$ROOT/config/config.example.yaml"
grep -q 'Qwen 2.5 Coder 3B' "$ROOT/config/config.example.yaml"
grep -q 'Amazon Ergo' "$ROOT/config/config.example.yaml"
grep -q 'DeepSeek V4.1 Flash 1017' "$ROOT/config/config.example.yaml"
grep -q 'Claude Haiku 5.5' "$ROOT/config/config.example.yaml"
grep -q 'Nemotron 3.5 Lightning (Free)' "$ROOT/config/config.example.yaml"
grep -q 'GPT-OSS 120B' "$ROOT/config/config.example.yaml"
grep -q 'Gemini Hydrogen' "$ROOT/docs/openrouter.md"
grep -q 'litellm_credential_name' "$ROOT/scripts/configure-openrouter.sh"
grep -q '"discoverable": True' "$ROOT/scripts/configure-openrouter.sh"
grep -q 'litellm_credential_name' "$ROOT/scripts/configure-gemini.sh"
grep -q '"discoverable": True' "$ROOT/scripts/configure-gemini.sh"
grep -q 'qwen2.5-coder:3b' "$ROOT/config/config.example.yaml"
grep -q 'cache_read_input_token_cost: 0' "$ROOT/config/config.example.yaml"
grep -q 'https://openrouter.ai/api/v1/models' "$ROOT/config/config.example.yaml"
grep -q 'cache_creation_input_token_cost' "$ROOT/scripts/configure-openrouter.sh"
grep -q 'pricing_fetched_at' "$ROOT/scripts/configure-openrouter.sh"
[[ "$(grep -c '^  - model_name:' "$ROOT/config/config.example.yaml")" -eq 1 ]]
grep -q 'model_name: auto' "$ROOT/config/config.example.yaml"
grep -q '"model": "litellm/auto"' "$ROOT/docs/opencode.md"
grep -q '"auto": {' "$ROOT/docs/opencode.md"
grep -q '"enabled_providers": \["litellm"\]' "$ROOT/docs/opencode.md"
grep -q 'ANTHROPIC_MODEL' "$ROOT/docs/claude-code.md"
grep -q 'provider (`LiteLLM`) and the seven' "$ROOT/docs/hermes.md"
grep -q 'excluded_providers:' "$ROOT/docs/hermes.md"
grep -q 'does not expose a supported user setting' "$ROOT/docs/claude-code.md"
grep -qF '.runtime/model-cache/' "$ROOT/.gitignore"
grep -qF '.runtime/imports/' "$ROOT/.gitignore"
grep -qF '.runtime/model-files/' "$ROOT/.gitignore"
grep -qF '*.gguf' "$ROOT/.gitignore"
grep -qF '*.safetensors' "$ROOT/.gitignore"
grep -q 'adaptive_policy.proxy_handler_instance' "$ROOT/config/config.example.yaml"
grep -q 'LITELLM_ADAPTIVE_ENABLED' "$ROOT/.env.example"
grep -q 'async_pre_call_hook' "$ROOT/scripts/adaptive_policy.py"
grep -q 'LITELLM_ADAPTIVE_UNLOAD_ON_PRESSURE' "$ROOT/docs/adaptive.md"
grep -q 'input-rate-per-million' "$ROOT/scripts/evaluate-adaptive.py"
grep -q 'cold_request_latency_ms' "$ROOT/scripts/evaluate-adaptive.py"
grep -q 'modeldock' "$ROOT/pyproject.toml"
grep -q 'assets/modeldock-architecture.svg' "$ROOT/README.md"
grep -q 'assets/modeldock.svg' "$ROOT/README.md"
grep -q 'model add' "$ROOT/README.md"
grep -q 'models --all' "$ROOT/README.md"
grep -q 'catalog sync' "$ROOT/README.md"
grep -q 'modeldock setup' "$ROOT/README.md"
grep -q 'modeldock config opencode' "$ROOT/README.md"
if grep -R -n -E 'auto-(3b|7b|14b)|local-qwen-coder' \
  "$ROOT/README.md" "$ROOT/config" "$ROOT/docs" "$ROOT/scripts" \
  --exclude='validate.sh' >/dev/null 2>&1; then
  echo "client-visible model aliases remain in package files" >&2
  exit 1
fi

echo "repository validation passed"
