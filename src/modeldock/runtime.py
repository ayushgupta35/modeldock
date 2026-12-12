from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def _candidate_repo_runtime() -> Path | None:
    current = Path.cwd() / ".runtime"
    return current if current.is_dir() else None


def resolve_runtime_dir(value: str | Path | None = None) -> Path:
    if value:
        return Path(value).expanduser().resolve()
    for variable in ("MODELDOCK_RUNTIME_DIR", "LITELLM_RUNTIME_DIR"):
        configured = os.environ.get(variable)
        if configured:
            return Path(configured).expanduser().resolve()
    repo_runtime = _candidate_repo_runtime()
    if repo_runtime:
        return repo_runtime.resolve()
    return (Path.home() / ".modeldock").resolve()


@dataclass(frozen=True)
class RuntimePaths:
    root: Path

    @property
    def env_file(self) -> Path:
        return self.root / ".env"

    @property
    def config(self) -> Path:
        return Path(os.environ.get("LITELLM_CONFIG", self.root / "config.yaml")).expanduser()

    @property
    def state(self) -> Path:
        return self.root / "modeldock"

    @property
    def registry(self) -> Path:
        return self.state / "models.json"

    @property
    def routes(self) -> Path:
        return self.state / "routes.json"

    @property
    def cache(self) -> Path:
        return self.state / "cache"

    def ensure_state(self) -> None:
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.cache.mkdir(mode=0o700, parents=True, exist_ok=True)


def load_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'\"")
    return values


def runtime_env(paths: RuntimePaths) -> dict[str, str]:
    values = load_env_file(paths.env_file)
    for key in ("LITELLM_MASTER_KEY", "DATABASE_URL", "OLLAMA_MODEL"):
        if os.environ.get(key):
            values[key] = os.environ[key]
    return values


def atomic_write_json(path: Path, payload: Any, *, mode: int = 0o600) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        temporary = Path(handle.name)
    os.chmod(temporary, mode)
    os.replace(temporary, path)


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def backup_once(path: Path) -> Path | None:
    if not path.exists():
        return None
    backup = path.with_name(path.name + ".bak")
    backup.write_bytes(path.read_bytes())
    return backup
