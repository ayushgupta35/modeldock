from __future__ import annotations

import os
import plistlib
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .errors import ModelDockError
from .runtime import RuntimePaths, backup_once, load_env_file


_KEY_NAMES = (
    "MODELDOCK_LITELLM_API_KEY",
    "LITELLM_API_KEY",
    "LITELLM_PROXY_API_KEY",
    "LITELLM_MASTER_KEY",
)
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONFIG_KEY_NAMES = ("master_key", "api_key", "proxy_api_key")
_PLACEHOLDERS = {
    "",
    "none",
    "null",
    "auto",
    "changeme",
    "your-key",
    "your_api_key",
    "replace-me",
}


@dataclass(frozen=True)
class ApiCredential:
    value: str
    name: str
    kind: str
    source: str

    def metadata(self) -> dict[str, Any]:
        return {
            "configured": True,
            "source": self.source,
            "name": self.name,
            "kind": self.kind,
            "redacted": True,
        }


def _kind(name: str) -> str:
    return "master_key" if "master" in name.lower() else "api_key"


def _usable(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lower() not in _PLACEHOLDERS


def _source_paths(paths: RuntimePaths) -> list[Path]:
    candidates = [paths.env_file]
    for variable in ("MODELDOCK_ENV_FILE", "LITELLM_ENV_FILE", "LITELLM_DOTENV"):
        configured = os.environ.get(variable)
        if configured:
            candidates.append(Path(configured).expanduser())
    candidates.extend(
        [
            paths.config.parent / ".env",
            Path.home() / ".config" / "litellm" / ".env",
            Path.home() / ".litellm" / ".env",
        ]
    )
    unique: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.expanduser()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


def _launchd_paths(paths: RuntimePaths) -> list[Path]:
    candidates = list((paths.root / "launchd").glob("*.plist"))
    candidates.extend(
        [
            Path.home() / "Library" / "LaunchAgents" / "local.litellm.router.plist",
            Path.home() / "Library" / "LaunchAgents" / "local.ollama.serve.plist",
        ]
    )
    unique: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.expanduser()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


def _env_sources(paths: RuntimePaths) -> list[tuple[str, Mapping[str, Any]]]:
    sources: list[tuple[str, Mapping[str, Any]]] = [("process environment", os.environ)]
    for path in _source_paths(paths):
        values = load_env_file(path)
        if values:
            sources.append((f"env file {path}", values))
    for path in _launchd_paths(paths):
        try:
            with path.open("rb") as handle:
                plist = plistlib.load(handle)
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
        environment = plist.get("EnvironmentVariables") if isinstance(plist, dict) else None
        if isinstance(environment, dict) and environment:
            sources.append((f"launchd plist {path}", environment))
    return sources


def _lookup_name(
    name: str,
    sources: list[tuple[str, Mapping[str, Any]]],
    visited: set[str] | None = None,
) -> tuple[str, str] | None:
    visited = set() if visited is None else visited
    if name in visited:
        return None
    visited.add(name)
    for source, values in sources:
        value = values.get(name)
        if _usable(value):
            text = str(value).strip()
            if text.startswith(("os.environ/", "${", "$", "os.getenv(")):
                resolved = _resolve_reference(text, sources, visited)
                if resolved is None:
                    continue
                return resolved
            return text, source
    return None


def _resolve_reference(
    value: str,
    sources: list[tuple[str, Mapping[str, Any]]],
    visited: set[str] | None = None,
) -> tuple[str, str] | None:
    candidate = value.strip()
    name = candidate
    if candidate.startswith("os.environ/"):
        name = candidate.removeprefix("os.environ/")
    elif candidate.startswith("${") and candidate.endswith("}"):
        name = candidate[2:-1]
    elif candidate.startswith("$"):
        name = candidate[1:]
    elif candidate.startswith("os.getenv(") and candidate.endswith(")"):
        name = candidate[10:-1].strip("'\"")
    else:
        return (candidate, "LiteLLM config") if _usable(candidate) else None
    if _ENV_NAME.fullmatch(name):
        found = _lookup_name(name, sources, visited)
        if found is not None:
            return found
        if name != candidate:
            return None
    return (candidate, "LiteLLM config") if _usable(candidate) else None


def _config_values(paths: RuntimePaths) -> list[tuple[str, str, str]]:
    try:
        import yaml
    except ImportError:
        return []
    if not paths.config.is_file():
        return []
    try:
        value = yaml.safe_load(paths.config.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return []
    if not isinstance(value, dict):
        return []
    values: list[tuple[str, str, str]] = []
    for section_name in ("general_settings", "litellm_settings"):
        section = value.get(section_name)
        if isinstance(section, dict):
            for key_name in _CONFIG_KEY_NAMES:
                candidate = section.get(key_name)
                if isinstance(candidate, str):
                    values.append((key_name, candidate, f"LiteLLM config {paths.config}"))
    for key_name in _CONFIG_KEY_NAMES:
        candidate = value.get(key_name)
        if isinstance(candidate, str):
            values.append((key_name, candidate, f"LiteLLM config {paths.config}"))
    return values


def missing_key_error(paths: RuntimePaths, *, api_key_env: str | None = None, api_key_file: str | None = None) -> ModelDockError:
    selectors = []
    if api_key_env:
        selectors.append(f"--api-key-env {api_key_env}")
    if api_key_file:
        selectors.append(f"--api-key-file {api_key_file}")
    hint = " or ".join(selectors) if selectors else "--api-key-env NAME or --api-key-file PATH"
    return ModelDockError(
        "no LiteLLM API key was found; authenticated operations need an existing scoped "
        f"API key or master key. Provide one with {hint}. ModelDock checked the process "
        f"environment, {paths.env_file}, configured env files, launchd EnvironmentVariables, "
        "and documented LiteLLM config locations. It cannot derive a key from a hash or "
        "process response, and it will not rotate or replace an external secret."
    )


def discover_api_key(
    paths: RuntimePaths,
    *,
    api_key_env: str | None = None,
    api_key_file: str | None = None,
) -> ApiCredential:
    if api_key_env and api_key_file:
        raise ModelDockError("choose only one of --api-key-env or --api-key-file")
    sources = _env_sources(paths)
    if api_key_env:
        if not _ENV_NAME.fullmatch(api_key_env):
            raise ModelDockError("--api-key-env must be a shell variable name")
        found = _lookup_name(api_key_env, sources)
        if found is None:
            raise ModelDockError(
                f"the selected API-key environment variable is not set: {api_key_env}; "
                "ModelDock will not fall back to another secret"
            )
        value, source = found
        return ApiCredential(value, api_key_env, _kind(api_key_env), source)
    if api_key_file:
        path = Path(api_key_file).expanduser()
        try:
            value = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ModelDockError(f"could not read API-key file: {path}") from exc
        value = value.strip()
        if not value or any(char in value for char in "\r\n"):
            raise ModelDockError(f"API-key file is empty or contains multiple lines: {path}")
        return ApiCredential(value, path.name, "api_key", f"key file {path}")

    for name in _KEY_NAMES:
        found = _lookup_name(name, sources)
        if found is not None:
            value, source = found
            return ApiCredential(value, name, _kind(name), source)

    for name, value, source in _config_values(paths):
        resolved = _resolve_reference(value, sources)
        if resolved is not None:
            resolved_value, resolved_source = resolved
            return ApiCredential(resolved_value, name, _kind(name), f"{source} via {resolved_source}")

    raise missing_key_error(paths)


def credential_metadata(
    paths: RuntimePaths,
    *,
    api_key_env: str | None = None,
    api_key_file: str | None = None,
) -> dict[str, Any]:
    try:
        return discover_api_key(
            paths,
            api_key_env=api_key_env,
            api_key_file=api_key_file,
        ).metadata()
    except ModelDockError as exc:
        return {
            "configured": False,
            "redacted": True,
            "reason": str(exc),
        }


def management_metadata(paths: RuntimePaths, credential: ApiCredential | None) -> dict[str, Any]:
    if credential is None:
        return {"mode": "unconfigured", "managed": False}
    managed_runtime = is_managed_runtime(paths)
    runtime_source = f"env file {paths.env_file}"
    managed = managed_runtime and credential.source == runtime_source and credential.name in {
        "MODELDOCK_LITELLM_API_KEY",
        "LITELLM_MASTER_KEY",
    }
    return {
        "mode": "managed" if managed else "external",
        "managed": managed,
        "runtime": str(paths.root) if managed else None,
    }


def is_managed_runtime(paths: RuntimePaths) -> bool:
    return (
        (paths.root / "run-router.sh").is_file()
        and (paths.root / "launchd" / "local.litellm.router.plist").is_file()
    )


def write_runtime_key(paths: RuntimePaths, name: str, value: str, *, replace: bool = False) -> dict[str, Any]:
    if not _ENV_NAME.fullmatch(name):
        raise ModelDockError("runtime key name must be a shell variable name")
    if not _usable(value) or any(char in value for char in "\r\n"):
        raise ModelDockError("API key must be a non-empty single-line value")
    path = paths.env_file
    try:
        original = path.read_text(encoding="utf-8") if path.exists() else ""
    except OSError as exc:
        raise ModelDockError(f"could not read runtime environment file: {path}") from exc
    lines = original.splitlines(keepends=True)
    prefix = f"{name}="
    found = False
    changed: list[str] = []
    rendered: list[str] = []
    for line in lines:
        if line.lstrip().startswith(prefix):
            found = True
            current = line.split("=", 1)[1].strip().strip("'\"")
            if current == value:
                rendered.append(line)
                continue
            if not replace:
                raise ModelDockError(
                    f"{name} already exists in the managed runtime; use `modeldock auth replace --yes` "
                    "to explicitly replace it"
                )
            rendered.append(f"{name}={value}\n")
            changed.append(name)
        else:
            rendered.append(line)
    if not found:
        if rendered and not rendered[-1].endswith("\n"):
            rendered[-1] += "\n"
        rendered.append(f"{name}={value}\n")
        changed.append(name)
    if not changed:
        return {"path": str(path), "changed": False, "backup": None}
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = backup_once(path)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as handle:
        handle.writelines(rendered)
        temporary = Path(handle.name)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    return {"path": str(path), "changed": True, "backup": str(backup) if backup else None}


def runtime_key_value(paths: RuntimePaths, name: str) -> str | None:
    value = load_env_file(paths.env_file).get(name)
    return value if _usable(value) else None


def restore_runtime_backup(paths: RuntimePaths, backup: str | None) -> None:
    if not backup:
        return
    source = Path(backup)
    if not source.is_file():
        raise ModelDockError(f"runtime key backup is missing: {source}")
    path = paths.env_file
    with tempfile.NamedTemporaryFile(
        "wb", dir=path.parent, prefix=f".{path.name}.restore.", delete=False
    ) as handle:
        handle.write(source.read_bytes())
        temporary = Path(handle.name)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
