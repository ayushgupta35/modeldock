#!/usr/bin/env bash
set -euo pipefail
umask 077

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME_DIR="${LITELLM_RUNTIME_DIR:-$REPO_ROOT/.runtime}"
LITELLM_BASE_URL="${LITELLM_BASE_URL:-http://127.0.0.1:4000}"
CONFIG_FILE="$RUNTIME_DIR/config.yaml"
BACKUP_FILE="$RUNTIME_DIR/config.yaml.bak-openrouter"
CREDENTIAL_NAME="${LITELLM_OPENROUTER_CREDENTIAL_NAME:-OpenRouter}"
ACTION="${1:-enable}"

die() {
  echo "configure-openrouter: $*" >&2
  exit 1
}

[[ "$(uname -s)" == "Darwin" ]] || die "this script supports macOS only"
command -v python3 >/dev/null 2>&1 || die "python3 is required"
command -v curl >/dev/null 2>&1 || die "curl is required"
[[ -r "$RUNTIME_DIR/.env" ]] || die "runtime env is missing: $RUNTIME_DIR/.env"
[[ -r "$CONFIG_FILE" ]] || die "runtime LiteLLM config is missing: $CONFIG_FILE"

# shellcheck disable=SC1091
set -a
. "$RUNTIME_DIR/.env"
set +a
[[ -n "${LITELLM_MASTER_KEY:-}" ]] || die "LITELLM_MASTER_KEY is missing from $RUNTIME_DIR/.env"

if [[ "$ACTION" == "rollback" ]]; then
  [[ -r "$BACKUP_FILE" ]] || die "no OpenRouter backup exists: $BACKUP_FILE"
  cp -p "$BACKUP_FILE" "$CONFIG_FILE"
  echo "restored $CONFIG_FILE from $BACKUP_FILE"
  exit 0
fi

[[ "$ACTION" == "enable" ]] || die "usage: $0 [enable|rollback]"

python3 - "$LITELLM_BASE_URL" "$CREDENTIAL_NAME" "$CONFIG_FILE" "$BACKUP_FILE" <<'PY'
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

try:
    import yaml
except ImportError as exc:
    raise SystemExit(f"PyYAML is required: {exc}")

base_url, credential_name, config_path, backup_path = sys.argv[1:]
base_url = base_url.rstrip("/")
headers = {"Authorization": f"Bearer {os.environ['LITELLM_MASTER_KEY']}"}
credential_path = "/credentials/by_name/" + urllib.parse.quote(credential_name, safe="")
catalog_url = os.environ.get("LITELLM_OPENROUTER_CATALOG_URL", "https://openrouter.ai/api/v1/models")

request = urllib.request.Request(base_url + credential_path, headers=headers)
try:
    with urllib.request.urlopen(request, timeout=15) as response:
        credential = json.load(response)
except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
    raise SystemExit(f"could not verify LiteLLM credential {credential_name!r}: {type(exc).__name__}") from exc

if credential.get("display_name") != credential_name and credential.get("credential_name") != credential_name:
    raise SystemExit(f"LiteLLM credential {credential_name!r} was not found")

catalog_request = urllib.request.Request(
    catalog_url,
    headers={"Accept": "application/json", "User-Agent": "modeldock/configure-openrouter"},
)
try:
    with urllib.request.urlopen(catalog_request, timeout=30) as response:
        catalog_payload = json.load(response)
except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError) as exc:
    raise SystemExit(f"could not fetch official OpenRouter pricing catalog: {type(exc).__name__}") from exc

catalog_models = {
    item.get("id"): item
    for item in catalog_payload.get("data", [])
    if isinstance(item, dict) and isinstance(item.get("id"), str)
}
pricing_fetched_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

path = Path(config_path)
backup = Path(backup_path)
if not backup.exists():
    shutil.copy2(path, backup)

config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
model_list = config.get("model_list")
if not isinstance(model_list, list):
    raise SystemExit("runtime config model_list must be a YAML list")

local_alias = "Qwen 2.5 Coder 3B"
legacy_local_aliases = {"local-auto"}
cloud_models = [
    ("Amazon Ergo", "amazon/ergo-1.0", "cloud-openrouter-amazon-ergo"),
    ("DeepSeek V4.1 Flash 1017", "deepseek/deepseek-v4.1-flash-1017", "cloud-openrouter-deepseek-v4-1-flash-1017"),
    ("Claude Haiku 5.5", "anthropic/claude-haiku-5.5", "cloud-openrouter-claude-haiku-5-5"),
    ("Nemotron 3.5 Lightning (Free)", "nvidia/nemotron-3.5-lightning:free", "cloud-openrouter-nemotron-3-5-lightning-free"),
    ("GPT-OSS 120B", "openai/gpt-oss-120b", "cloud-openrouter-gpt-oss-120b"),
]
cloud_aliases = [alias for alias, _, _ in cloud_models]
legacy_cloud_aliases = {legacy for _, _, legacy in cloud_models}
removed_names = {local_alias, *legacy_local_aliases, *cloud_aliases, *legacy_cloud_aliases}
complex_pool = [local_alias, *cloud_aliases]

existing_auto = next((row for row in model_list if row.get("model_name") == "auto"), None)
existing_local = next((row for row in model_list if row.get("model_name") in ({local_alias} | legacy_local_aliases)), None)
if existing_local is None and existing_auto:
    params = dict(existing_auto.get("litellm_params") or {})
    if not str(params.get("model", "")).startswith("ollama_chat/"):
        raise SystemExit(f"existing auto deployment is not an Ollama model and {local_alias} is absent")
    existing_local = {"model_name": "local-auto", "litellm_params": params}
    existing_local["model_info"] = {"id": local_alias, "discoverable": True}
elif existing_local is None:
    raise SystemExit("could not find an existing local Ollama deployment to preserve")

local_params = dict(existing_local.get("litellm_params") or {})
if not str(local_params.get("model", "")).startswith("ollama_chat/"):
    raise SystemExit(f"{local_alias} must point to an Ollama deployment")
local_params.update(
    {
        "input_cost_per_token": 0,
        "output_cost_per_token": 0,
        "cache_read_input_token_cost": 0,
        "cache_creation_input_token_cost": 0,
    }
)
local_info = dict(existing_local.get("model_info") or {})
local_info.update({"id": local_alias, "discoverable": True})
local_entry = {"model_name": local_alias, "litellm_params": local_params, "model_info": local_info}

router_config = {
    "classifier_type": "heuristic",
    "default_model": local_alias,
    "classifier_fallback": "default_model",
    "tiers": {
        "SIMPLE": local_alias,
        "MEDIUM": local_alias,
        "COMPLEX": complex_pool,
        "REASONING": complex_pool,
    },
    "keyword_tier_rules": [
        {"keywords": ["LITELLM CLOUD", "LITELLM ESCALATE"], "tier": "COMPLEX"},
    ],
}
router_entry = {
    "model_name": "auto",
    "litellm_params": {
        "model": "auto_router/complexity_router",
        "complexity_router_config": router_config,
    },
}

cloud_entries = []
for alias, model_id, _ in cloud_models:
    catalog_entry = catalog_models.get(model_id)
    if not catalog_entry:
        raise SystemExit(f"OpenRouter catalog does not contain registered model {model_id}")
    catalog_pricing = catalog_entry.get("pricing")
    if not isinstance(catalog_pricing, dict):
        raise SystemExit(f"OpenRouter catalog has no pricing for registered model {model_id}")

    def price(source_key):
        value = catalog_pricing.get(source_key)
        if value is None or value == "":
            return None
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise SystemExit(f"OpenRouter pricing for {model_id} has invalid {source_key}: {value!r}") from exc

    input_price = price("prompt")
    output_price = price("completion")
    if input_price is None or output_price is None:
        raise SystemExit(f"OpenRouter pricing for {model_id} is missing prompt or completion pricing")

    pricing = {
        "input_cost_per_token": input_price,
        "output_cost_per_token": output_price,
    }
    for source_key, litellm_key in (
        ("input_cache_read", "cache_read_input_token_cost"),
        ("input_cache_write", "cache_creation_input_token_cost"),
        ("input_cache_write_1h", "cache_creation_input_token_cost_above_1hr"),
    ):
        value = price(source_key)
        if value is not None:
            pricing[litellm_key] = value

    cloud_entries.append(
        {
            "model_name": alias,
            "litellm_params": {
                "model": f"openrouter/{model_id}",
                "litellm_credential_name": credential_name,
                "timeout": 120,
                "drop_params": True,
                **pricing,
            },
            "model_info": {
                "id": alias,
                "discoverable": True,
                "pricing_source": catalog_url,
                "pricing_fetched_at": pricing_fetched_at,
            },
        }
    )

removed = {"auto", *removed_names}
other_entries = [row for row in model_list if row.get("model_name") not in removed]
config["model_list"] = [router_entry, local_entry, *cloud_entries, *other_entries]

router_settings = dict(config.get("router_settings") or {})
router_settings.setdefault("routing_strategy", "simple-shuffle")
router_settings.setdefault("num_retries", 1)
fallbacks = list(router_settings.get("fallbacks") or [])
fallback_map = {}
for item in fallbacks:
    if isinstance(item, dict):
        for key, value in item.items():
            if key not in removed_names:
                targets = value if isinstance(value, list) else [value]
                fallback_map[key] = [local_alias if target in removed_names else target for target in targets]
for alias in cloud_aliases:
    fallback_map[alias] = [local_alias]
router_settings["fallbacks"] = [{key: value} for key, value in fallback_map.items()]
config["router_settings"] = router_settings
general_settings = dict(config.get("general_settings") or {})
general_settings["store_model_in_db"] = True
config["general_settings"] = general_settings

path.write_text(yaml.safe_dump(config, sort_keys=False, width=140), encoding="utf-8")
print("configured auto complexity router with", local_alias, "local default and", len(cloud_entries), "OpenRouter deployments")
print("credential:", credential_name)
print("pricing source:", catalog_url, pricing_fetched_at)
PY

echo "backup: $BACKUP_FILE"
echo "restart LiteLLM with scripts/start-router.sh, then verify /v1/models and the cloud aliases"
