#!/usr/bin/env bash
set -euo pipefail
umask 077

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME_DIR="${LITELLM_RUNTIME_DIR:-$REPO_ROOT/.runtime}"
LITELLM_BASE_URL="${LITELLM_BASE_URL:-http://127.0.0.1:4000}"
CONFIG_FILE="$RUNTIME_DIR/config.yaml"
BACKUP_FILE="$RUNTIME_DIR/config.yaml.bak-gemini"
CREDENTIAL_NAME="${LITELLM_GEMINI_CREDENTIAL_NAME:-Gemini}"
ACTION="${1:-enable}"

die() {
  echo "configure-gemini: $*" >&2
  exit 1
}

[[ "$(uname -s)" == "Darwin" ]] || die "this script supports macOS only"
command -v python3 >/dev/null 2>&1 || die "python3 is required"
command -v curl >/dev/null 2>&1 || die "curl is required"
[[ -r "$RUNTIME_DIR/.env" ]] || die "runtime env is missing: $RUNTIME_DIR/.env"
[[ -r "$CONFIG_FILE" ]] || die "runtime LiteLLM config is missing: $CONFIG_FILE"

PYTHON_BIN="$RUNTIME_DIR/.venv/bin/python"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="$(command -v python3)"
fi

# shellcheck disable=SC1091
set -a
. "$RUNTIME_DIR/.env"
set +a
[[ -n "${LITELLM_MASTER_KEY:-}" ]] || die "LITELLM_MASTER_KEY is missing from $RUNTIME_DIR/.env"

if [[ "$ACTION" == "rollback" ]]; then
  [[ -r "$BACKUP_FILE" ]] || die "no Gemini backup exists: $BACKUP_FILE"
  cp -p "$BACKUP_FILE" "$CONFIG_FILE"
  echo "restored $CONFIG_FILE from $BACKUP_FILE"
  exit 0
fi

[[ "$ACTION" == "enable" ]] || die "usage: $0 [enable|rollback]"

"$PYTHON_BIN" - "$LITELLM_BASE_URL" "$CREDENTIAL_NAME" "$CONFIG_FILE" "$BACKUP_FILE" <<'PY'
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

try:
    import litellm
except ImportError as exc:
    raise SystemExit(f"litellm is required in the runtime venv: {exc}")

base_url, credential_name, config_path, backup_path = sys.argv[1:]
base_url = base_url.rstrip("/")
headers = {"Authorization": f"Bearer {os.environ['LITELLM_MASTER_KEY']}"}
credential_path = "/credentials/by_name/" + urllib.parse.quote(credential_name, safe="")

request = urllib.request.Request(base_url + credential_path, headers=headers)
try:
    with urllib.request.urlopen(request, timeout=15) as response:
        credential = json.load(response)
except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
    raise SystemExit(f"could not verify LiteLLM credential {credential_name!r}: {type(exc).__name__}") from exc

if credential.get("display_name") != credential_name and credential.get("credential_name") != credential_name:
    raise SystemExit(f"LiteLLM credential {credential_name!r} was not found")

pricing_source = "litellm.model_cost"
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
gemini_models = [
    ("Gemini 4 Hydrogen", "gemini-4-hydrogen"),
    ("Gemini 4 Neon", "gemini-4-neon"),
    ("Gemini 3.8 Flash", "gemini-3.8-flash"),
]
retired_gemini_aliases = {"Gemini 2.5 Flash", "Gemini 2.5 Pro"}
gemini_aliases = [alias for alias, _ in gemini_models]
gemini_alias_set = set(gemini_aliases) | retired_gemini_aliases

# Ensure a local deployment exists so auto routing and fallbacks stay local-first.
existing_auto = next((row for row in model_list if row.get("model_name") == "auto"), None)
existing_local = next(
    (
        row
        for row in model_list
        if str((row.get("litellm_params") or {}).get("model", "")).startswith("ollama_chat/")
        and row.get("model_name") != "auto"
    ),
    None,
)
if existing_local is not None:
    local_alias = str(existing_local.get("model_name") or local_alias)
elif existing_auto and str((existing_auto.get("litellm_params") or {}).get("model", "")).startswith("ollama_chat/"):
    local_params = dict(existing_auto.get("litellm_params") or {})
    local_params.update(
        {
            "input_cost_per_token": 0,
            "output_cost_per_token": 0,
            "cache_read_input_token_cost": 0,
            "cache_creation_input_token_cost": 0,
        }
    )
    existing_local = {
        "model_name": local_alias,
        "litellm_params": local_params,
        "model_info": {"id": local_alias, "discoverable": True},
    }
    model_list.append(existing_local)
else:
    raise SystemExit("could not find an existing local Ollama deployment to preserve")

gemini_entries = []
for alias, model_id in gemini_models:
    litellm_model = f"gemini/{model_id}"
    cost_entry = litellm.model_cost.get(litellm_model)
    if not isinstance(cost_entry, dict):
        raise SystemExit(f"LiteLLM cost map does not contain {litellm_model}")

    input_price = cost_entry.get("input_cost_per_token")
    output_price = cost_entry.get("output_cost_per_token")
    if input_price is None or output_price is None:
        raise SystemExit(f"LiteLLM cost map for {litellm_model} is missing input or output pricing")

    pricing = {
        "input_cost_per_token": float(input_price),
        "output_cost_per_token": float(output_price),
    }
    for key in (
        "cache_read_input_token_cost",
        "cache_creation_input_token_cost",
        "cache_creation_input_token_cost_above_1hr",
    ):
        value = cost_entry.get(key)
        if value is not None:
            pricing[key] = float(value)

    gemini_entries.append(
        {
            "model_name": alias,
            "litellm_params": {
                "model": litellm_model,
                "litellm_credential_name": credential_name,
                "timeout": 120,
                "drop_params": True,
                **pricing,
            },
            "model_info": {
                "id": alias,
                "discoverable": True,
                "pricing_source": pricing_source,
                "pricing_fetched_at": pricing_fetched_at,
            },
        }
    )


def _extend_pool(existing):
    raw = list(existing) if isinstance(existing, list) else ([existing] if existing else [])
    # Keep COMPLEX/REASONING cloud-capable: exclude small local 3B and retired aliases.
    pool = [item for item in raw if item not in retired_gemini_aliases and item != local_alias]
    for alias in gemini_aliases:
        if alias not in pool:
            pool.append(alias)
    return pool or [local_alias]


updated_rows = []
saw_auto_router = False
for row in model_list:
    name = row.get("model_name")
    if name in gemini_alias_set:
        continue
    if name == "auto":
        params = dict(row.get("litellm_params") or {})
        if params.get("model") == "auto_router/complexity_router":
            router_cfg = dict(params.get("complexity_router_config") or {})
            tiers = dict(router_cfg.get("tiers") or {})
            tiers.setdefault("SIMPLE", local_alias)
            tiers.setdefault("MEDIUM", local_alias)
            complex_pool = _extend_pool(tiers.get("COMPLEX"))
            tiers["COMPLEX"] = complex_pool
            tiers["REASONING"] = list(complex_pool)
            router_cfg["tiers"] = tiers
            params["complexity_router_config"] = router_cfg
            row = {**row, "litellm_params": params}
            if name == "auto":
                saw_auto_router = True
        elif name == "auto":
            complex_pool = _extend_pool([local_alias])
            row = {
                "model_name": "auto",
                "litellm_params": {
                    "model": "auto_router/complexity_router",
                    "complexity_router_config": {
                        "classifier_type": "heuristic",
                        "default_model": local_alias,
                        "classifier_fallback": "default_model",
                        "tiers": {
                            "SIMPLE": local_alias,
                            "MEDIUM": local_alias,
                            "COMPLEX": complex_pool,
                            "REASONING": list(complex_pool),
                        },
                        "keyword_tier_rules": [
                            {"keywords": ["LITELLM CLOUD", "LITELLM ESCALATE"], "tier": "COMPLEX"},
                        ],
                    },
                },
            }
            saw_auto_router = True
    updated_rows.append(row)

if not saw_auto_router:
    complex_pool = _extend_pool([local_alias])
    updated_rows.insert(
        0,
        {
            "model_name": "auto",
            "litellm_params": {
                "model": "auto_router/complexity_router",
                "complexity_router_config": {
                    "classifier_type": "heuristic",
                    "default_model": local_alias,
                    "classifier_fallback": "default_model",
                    "tiers": {
                        "SIMPLE": local_alias,
                        "MEDIUM": local_alias,
                        "COMPLEX": complex_pool,
                        "REASONING": list(complex_pool),
                    },
                    "keyword_tier_rules": [
                        {"keywords": ["LITELLM CLOUD", "LITELLM ESCALATE"], "tier": "COMPLEX"},
                    ],
                },
            },
        },
    )

config["model_list"] = updated_rows + gemini_entries

router_settings = dict(config.get("router_settings") or {})
router_settings.setdefault("routing_strategy", "simple-shuffle")
router_settings.setdefault("num_retries", 1)
fallbacks = list(router_settings.get("fallbacks") or [])
fallback_map = {}
for item in fallbacks:
    if isinstance(item, dict):
        for key, value in item.items():
            if key in retired_gemini_aliases:
                continue
            targets = value if isinstance(value, list) else [value]
            fallback_map[key] = list(targets)
for alias in gemini_aliases:
    fallback_map[alias] = [local_alias]
router_settings["fallbacks"] = [{key: value} for key, value in fallback_map.items()]
config["router_settings"] = router_settings

general_settings = dict(config.get("general_settings") or {})
general_settings["store_model_in_db"] = True
config["general_settings"] = general_settings

path.write_text(yaml.safe_dump(config, sort_keys=False, width=140), encoding="utf-8")
print("configured", len(gemini_entries), "Gemini deployments with local fallback", local_alias)
print("credential:", credential_name)
print("pricing source:", pricing_source, pricing_fetched_at)
PY

echo "backup: $BACKUP_FILE"
echo "restart LiteLLM with scripts/start-router.sh, then verify /v1/models and the Gemini aliases"
