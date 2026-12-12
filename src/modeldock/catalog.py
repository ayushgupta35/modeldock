from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Iterable

from .errors import ModelDockError
from .onboarding import (
    HERMES_API,
    OPENCODE_API,
    _changed_paths,
    _write_json,
    _write_yaml,
    manual_client_config,
)


_LOCAL_MARKERS = {"local", "ollama", "modeldock"}
_CLOUD_PROVIDERS = {
    "amazon",
    "anthropic",
    "bedrock",
    "cohere",
    "deepseek",
    "gemini",
    "google",
    "groq",
    "meta",
    "mistral",
    "nvidia",
    "openai",
    "openrouter",
    "together",
    "vertex",
    "xai",
}


def _model_id(item: dict[str, Any]) -> str:
    value = item.get("id")
    if not isinstance(value, str) or not value.strip():
        raise ModelDockError("LiteLLM catalog contains a model without a valid id")
    if any(char in value for char in "\r\n\t"):
        raise ModelDockError("LiteLLM catalog contains an invalid model id")
    return value.strip()


def _provider_from_ref(reference: str) -> str | None:
    value = reference.strip()
    if not value:
        return None
    prefix = value.split("/", 1)[0].split("_", 1)[0].lower()
    if prefix in _CLOUD_PROVIDERS:
        return prefix
    if value.startswith("ollama"):
        return "ollama"
    return None


def _source_for(
    item: dict[str, Any],
    *,
    local_ids: set[str],
    registry_sources: dict[str, str],
    config_refs: dict[str, str],
) -> tuple[str, str]:
    model_id = _model_id(item)
    reference = config_refs.get(model_id, "")
    registered_source = registry_sources.get(model_id, "")
    owned_by = item.get("owned_by") if isinstance(item.get("owned_by"), str) else ""
    provider = _provider_from_ref(reference) or _provider_from_ref(registered_source)
    if model_id in local_ids or provider == "ollama" or owned_by.lower() in _LOCAL_MARKERS:
        return "local", "ollama"
    if provider in _CLOUD_PROVIDERS:
        return "cloud", provider
    if owned_by and owned_by.lower() in _CLOUD_PROVIDERS:
        return "cloud", owned_by.lower()
    return "unknown", owned_by or "unknown"


def catalog_rows(
    lite_models: Iterable[dict[str, Any]],
    ollama_models: Iterable[dict[str, Any]],
    registry_models: Iterable[dict[str, Any]] = (),
    config_entries: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Normalize LiteLLM and Ollama inventories into safe, displayable rows."""
    local_rows: dict[str, dict[str, Any]] = {}
    for item in ollama_models:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        model_id = item["name"].strip()
        if not model_id:
            continue
        local_rows[model_id] = {
            "id": model_id,
            "source": "local",
            "provider": "ollama",
            "status": "installed",
            "catalog": "ollama",
        }

    registry_sources = {
        str(item["name"]): str(item.get("source", ""))
        for item in registry_models
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }
    for item in registry_models:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        model_id = item["name"].strip()
        if not model_id or model_id in local_rows:
            continue
        source_ref = str(item.get("source", ""))
        provider = "ollama" if source_ref.startswith("ollama:") else "runtime"
        local_rows[model_id] = {
            "id": model_id,
            "source": "local",
            "provider": provider,
            "status": "registered",
            "catalog": "runtime",
        }
    refs = {}
    for name, row in (config_entries or {}).items():
        params = row.get("litellm_params") if isinstance(row, dict) else None
        if isinstance(params, dict) and isinstance(params.get("model"), str):
            refs[name] = params["model"]

    rows: dict[str, dict[str, Any]] = dict(local_rows)
    for item in lite_models:
        if not isinstance(item, dict):
            continue
        model_id = _model_id(item)
        source, provider = _source_for(
            item,
            local_ids=set(local_rows),
            registry_sources=registry_sources,
            config_refs=refs,
        )
        current = rows.get(model_id)
        if current is None:
            rows[model_id] = {
                "id": model_id,
                "source": source,
                "provider": provider,
                "status": "available",
                "catalog": "litellm",
            }
        else:
            current["status"] = "installed+available"
            current["catalog"] = "ollama+litellm"
            if current["source"] == "local":
                continue
            current["source"] = source
            current["provider"] = provider
    return [rows[key] for key in sorted(rows)]


def _catalog_model_ids(lite_models: Iterable[dict[str, Any]]) -> list[str]:
    seen: set[str] = set()
    ids: list[str] = []
    for item in lite_models:
        if not isinstance(item, dict):
            continue
        model_id = _model_id(item)
        if model_id not in seen:
            seen.add(model_id)
            ids.append(model_id)
    return ids


def _add_model_map(
    models: dict[str, Any],
    model_ids: Iterable[str],
    *,
    description_prefix: str,
) -> list[str]:
    changed: list[str] = []
    for model_id in model_ids:
        existing = models.get(model_id)
        if existing is None:
            models[model_id] = {"name": model_id, "description": f"{description_prefix} {model_id}"}
            changed.append(model_id)
            continue
        if not isinstance(existing, dict):
            raise ModelDockError(f"catalog model entry conflicts with existing non-object: {model_id}")
        # Existing objects may carry client-specific labels and tuning; sync is
        # additive and must not overwrite those fields.
    return changed


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ModelDockError(f"client catalog is not valid JSON: {path}") from exc
    if not isinstance(value, dict):
        raise ModelDockError("OpenCode config root must be a JSON object")
    return value


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover
        raise ModelDockError("PyYAML is required to sync Hermes catalogs") from exc
    if not path.exists():
        return {}
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ModelDockError(f"client catalog is not valid YAML: {path}") from exc
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ModelDockError("Hermes config root must be a mapping")
    return value


def sync_opencode_catalog(
    path: Path,
    model_ids: Iterable[str],
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    before = _load_json(path)
    after = copy.deepcopy(before)
    provider = after.setdefault("provider", {})
    if not isinstance(provider, dict):
        raise ModelDockError("OpenCode config provider must be an object")
    litellm = provider.setdefault("litellm", {})
    if not isinstance(litellm, dict):
        raise ModelDockError("OpenCode litellm provider must be an object")
    if "api" in litellm and litellm["api"] != OPENCODE_API:
        raise ModelDockError("OpenCode litellm provider already points at a different API; refusing to overwrite it")
    litellm.setdefault("name", "LiteLLM (local gateway)")
    litellm.setdefault("npm", "@ai-sdk/openai-compatible")
    litellm.setdefault("api", OPENCODE_API)
    env = litellm.setdefault("env", ["LITELLM_MASTER_KEY"])
    if not isinstance(env, list):
        raise ModelDockError("OpenCode litellm provider env must be an array")
    if "LITELLM_MASTER_KEY" not in env:
        env.append("LITELLM_MASTER_KEY")
    models = litellm.setdefault("models", {})
    if not isinstance(models, dict):
        raise ModelDockError("OpenCode litellm provider models must be an object")
    if "model" not in after:
        after["model"] = "litellm/auto"
    changed_models = _add_model_map(models, model_ids, description_prefix="LiteLLM model")
    changed = _changed_paths(before, after)
    if changed and not dry_run:
        _write_json(path, after)
    return {
        "client": "opencode",
        "status": "configured" if changed else "unchanged",
        "path": str(path),
        "changed": changed,
        "models_added": changed_models,
        "written": bool(changed and not dry_run),
        "dry_run": dry_run,
        "preserved_unrelated_config": True,
    }


def sync_hermes_catalog(
    path: Path,
    model_ids: Iterable[str],
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    before = _load_yaml(path)
    after = copy.deepcopy(before)
    model = after.setdefault("model", {})
    if not isinstance(model, dict):
        raise ModelDockError("Hermes model config must be a mapping")
    model.setdefault("default", "auto")
    model.setdefault("provider", "custom:ModelDock")
    model.setdefault("base_url", HERMES_API)
    providers = after.setdefault("custom_providers", [])
    if not isinstance(providers, list):
        raise ModelDockError("Hermes custom_providers must be a list")
    modeldock = next(
        (entry for entry in providers if isinstance(entry, dict) and entry.get("name") == "ModelDock"),
        None,
    )
    if modeldock is None:
        modeldock = {
            "name": "ModelDock",
            "base_url": HERMES_API,
            "key_env": "LITELLM_MASTER_KEY",
            "model": "auto",
            "discover_models": True,
            "models": {},
        }
        providers.append(modeldock)
    if not isinstance(modeldock, dict):
        raise ModelDockError("Hermes ModelDock provider must be a mapping")
    expected = {
        "base_url": HERMES_API,
        "key_env": "LITELLM_MASTER_KEY",
        "model": "auto",
    }
    conflicts = [
        key for key, value in expected.items() if key in modeldock and modeldock[key] != value
    ]
    if conflicts:
        raise ModelDockError(
            "Hermes ModelDock provider has conflicting values: " + ", ".join(sorted(conflicts))
        )
    modeldock.setdefault("base_url", HERMES_API)
    modeldock.setdefault("key_env", "LITELLM_MASTER_KEY")
    modeldock.setdefault("model", "auto")
    modeldock.setdefault("discover_models", True)
    models = modeldock.setdefault("models", {})
    if not isinstance(models, dict):
        raise ModelDockError("Hermes ModelDock provider models must be a mapping")
    changed_models = _add_model_map(models, model_ids, description_prefix="LiteLLM model")
    changed = _changed_paths(before, after)
    if changed and not dry_run:
        _write_yaml(path, after)
    return {
        "client": "hermes",
        "status": "configured" if changed else "unchanged",
        "path": str(path),
        "changed": changed,
        "models_added": changed_models,
        "written": bool(changed and not dry_run),
        "dry_run": dry_run,
        "preserved_unrelated_config": True,
    }


def sync_client_catalogs(
    clients: Iterable[str],
    model_ids: list[str],
    *,
    opencode_path: Path,
    hermes_path: Path,
    dry_run: bool = False,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for client in clients:
        if client == "opencode":
            results.append(sync_opencode_catalog(opencode_path, model_ids, dry_run=dry_run))
        elif client == "hermes":
            results.append(sync_hermes_catalog(hermes_path, model_ids, dry_run=dry_run))
        elif client in {"claude", "cline"}:
            result = manual_client_config(client)
            result.update(
                {
                    "catalog_models": len(model_ids),
                    "catalog_changed": False,
                    "reason": result["reason"] + "; catalog sync cannot edit this client's storage",
                }
            )
            results.append(result)
        else:
            raise ModelDockError(f"unsupported client: {client}")
    return {"clients": results, "model_count": len(model_ids), "dry_run": dry_run}
