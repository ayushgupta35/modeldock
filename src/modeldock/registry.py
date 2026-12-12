from __future__ import annotations

import json
import copy
import os
import tempfile
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover - exercised through the clear error path
    yaml = None

from .errors import ModelDockError
from .runtime import RuntimePaths, atomic_write_json, backup_once, read_json
from .sources import ModelSource


class ModelRegistry:
    def __init__(self, paths: RuntimePaths):
        self.paths = paths
        self.paths.ensure_state()

    def list(self) -> list[dict[str, Any]]:
        value = read_json(self.paths.registry, {"models": []})
        models = value.get("models", []) if isinstance(value, dict) else []
        return [item for item in models if isinstance(item, dict)]

    def find(self, name: str) -> dict[str, Any] | None:
        return next((item for item in self.list() if item.get("name") == name), None)

    def upsert(self, record: dict[str, Any]) -> dict[str, Any]:
        models = [item for item in self.list() if item.get("name") != record.get("name")]
        models.append(record)
        atomic_write_json(self.paths.registry, {"version": 1, "models": models})
        return record

    def remove(self, name: str) -> dict[str, Any] | None:
        record = self.find(name)
        if record is None:
            return None
        atomic_write_json(
            self.paths.registry,
            {"version": 1, "models": [item for item in self.list() if item.get("name") != name]},
        )
        return record


class RouteStore:
    def __init__(self, paths: RuntimePaths):
        self.paths = paths
        self.paths.ensure_state()

    def get(self) -> dict[str, Any]:
        value = read_json(self.paths.routes, {"version": 1, "active": "auto", "pool": []})
        if not isinstance(value, dict):
            value = {"version": 1, "active": "auto", "pool": []}
        value.setdefault("active", "auto")
        value.setdefault("pool", [])
        return value

    def save(self, value: dict[str, Any]) -> dict[str, Any]:
        value = {"version": 1, "active": value.get("active", "auto"), "pool": sorted(set(value.get("pool", [])))}
        atomic_write_json(self.paths.routes, value)
        return value


class LiteLLMConfig:
    def __init__(self, path: Path):
        self.path = path

    def _load(self) -> dict[str, Any]:
        if yaml is None:
            raise ModelDockError("PyYAML is required to edit LiteLLM runtime configuration")
        if self.path.exists():
            try:
                value = yaml.safe_load(self.path.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError) as exc:
                raise ModelDockError("LiteLLM runtime config could not be parsed") from exc
        else:
            value = {}
        if not isinstance(value, dict):
            raise ModelDockError("LiteLLM runtime config root must be a mapping")
        value.setdefault("model_list", [])
        if not isinstance(value["model_list"], list):
            raise ModelDockError("LiteLLM config model_list is not a list")
        return value

    def _save(self, value: dict[str, Any]) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        backup_once(self.path)
        text = yaml.safe_dump(value, sort_keys=False) if yaml is not None else ""
        mode = self.path.stat().st_mode & 0o777 if self.path.exists() else 0o600
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=self.path.parent, prefix=f".{self.path.name}.", delete=False
        ) as handle:
            handle.write(text)
            temporary = Path(handle.name)
        os.chmod(temporary, mode)
        os.replace(temporary, self.path)

    def model_entries(self) -> dict[str, dict[str, Any]]:
        """Return model-list metadata without modifying the LiteLLM config."""
        value = self._load()
        entries: dict[str, dict[str, Any]] = {}
        for row in value["model_list"]:
            if not isinstance(row, dict) or not isinstance(row.get("model_name"), str):
                continue
            entries[row["model_name"]] = row
        return entries

    @staticmethod
    def _changed_paths(before: Any, after: Any, prefix: str = "") -> list[str]:
        if isinstance(before, dict) and isinstance(after, dict):
            paths: list[str] = []
            for key in sorted(set(before) | set(after)):
                child = f"{prefix}.{key}" if prefix else str(key)
                if key not in before:
                    paths.append(child)
                elif key not in after:
                    paths.append(child)
                else:
                    paths.extend(LiteLLMConfig._changed_paths(before[key], after[key], child))
            return paths
        if isinstance(before, list) and isinstance(after, list):
            if before == after:
                return []
            return [prefix or "$"]
        if before != after:
            return [prefix or "$"]
        return []

    def configure_modeldock(self, *, dry_run: bool = False) -> dict[str, Any]:
        """Add ModelDock's hook and a namespaced alias without replacing LiteLLM state."""
        if not self.path.exists() and dry_run:
            return {
                "client": "litellm",
                "status": "blocked",
                "path": str(self.path),
                "changed": ["litellm_settings.callbacks", "model_list.modeldock-auto"],
                "written": False,
                "dry_run": True,
                "preserved_unrelated_config": True,
                "reason": "existing LiteLLM config with an auto deployment is required before migration",
            }
        if not self.path.exists():
            raise ModelDockError(f"LiteLLM config does not exist: {self.path}")
        value = self._load()
        before = copy.deepcopy(value)
        settings = value.setdefault("litellm_settings", {})
        if not isinstance(settings, dict):
            raise ModelDockError("LiteLLM litellm_settings must be a mapping")
        callbacks = settings.setdefault("callbacks", [])
        if not isinstance(callbacks, list):
            raise ModelDockError("LiteLLM litellm_settings.callbacks must be a list")
        callback = "adaptive_policy.proxy_handler_instance"
        if callback not in callbacks:
            callbacks.append(callback)

        rows = value["model_list"]
        auto = next(
            (row for row in rows if isinstance(row, dict) and row.get("model_name") == "auto"),
            None,
        )
        if auto is None or not isinstance(auto.get("litellm_params"), dict):
            raise ModelDockError(
                "cannot add the ModelDock LiteLLM alias because the existing auto deployment is missing"
            )
        alias_names = {"modeldock-auto", "modeldock/auto"}
        existing_alias = next(
            (row for row in rows if isinstance(row, dict) and row.get("model_name") in alias_names),
            None,
        )
        if existing_alias is not None:
            if existing_alias.get("litellm_params") != auto.get("litellm_params"):
                raise ModelDockError(
                    "LiteLLM modeldock-auto already exists with different settings; refusing to overwrite it"
                )
        else:
            alias = copy.deepcopy(auto)
            alias["model_name"] = "modeldock-auto"
            rows.append(alias)

        changed = self._changed_paths(before, value)
        if changed and not dry_run:
            self._save(value)
            validated = self._load()
            if "adaptive_policy.proxy_handler_instance" not in validated.get("litellm_settings", {}).get(
                "callbacks", []
            ):
                raise ModelDockError("LiteLLM config validation failed after writing")
        return {
            "client": "litellm",
            "status": "configured" if changed else "unchanged",
            "path": str(self.path),
            "changed": changed,
            "written": bool(changed and not dry_run),
            "dry_run": dry_run,
            "preserved_unrelated_config": True,
            "callback": callback,
            "model_alias": "modeldock-auto",
        }

    def register(self, name: str, provider_model: str, *, api_base: str | None = None, num_ctx: int = 8192) -> bool:
        value = self._load()
        rows = value["model_list"]
        for row in rows:
            if isinstance(row, dict) and row.get("model_name") == name:
                params = row.setdefault("litellm_params", {})
                if params.get("model") == provider_model:
                    return False
                raise ModelDockError(f"LiteLLM model name already exists: {name}")
        params: dict[str, Any] = {
            "model": provider_model,
            "num_ctx": max(1024, int(num_ctx)),
            "input_cost_per_token": 0,
            "output_cost_per_token": 0,
        }
        if api_base:
            params["api_base"] = api_base
        rows.append({"model_name": name, "litellm_params": params})
        self._save(value)
        return True

    def remove(self, name: str) -> bool:
        value = self._load()
        rows = value["model_list"]
        kept = [row for row in rows if not (isinstance(row, dict) and row.get("model_name") == name)]
        if len(kept) == len(rows):
            return False
        if name == "auto":
            raise ModelDockError("the stable auto model cannot be removed")
        value["model_list"] = kept
        self._save(value)
        return True
