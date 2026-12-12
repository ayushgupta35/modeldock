from __future__ import annotations

import json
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
            value = {}
        value.setdefault("model_list", [])
        if not isinstance(value["model_list"], list):
            raise ModelDockError("LiteLLM config model_list is not a list")
        return value

    def _save(self, value: dict[str, Any]) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        backup_once(self.path)
        text = yaml.safe_dump(value, sort_keys=False) if yaml is not None else ""
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(self.path)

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
