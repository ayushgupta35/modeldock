from __future__ import annotations

import json
import os
import plistlib
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ModelDockError


_CONFIG_ENV_NAMES = ("MODELDOCK_CONFIG", "LITELLM_CONFIG")
_RUNTIME_ENV_NAMES = ("MODELDOCK_RUNTIME_DIR", "LITELLM_RUNTIME_DIR")
_SERVICE_LABELS = ("local.litellm.router", "modeldock.litellm")


@dataclass(frozen=True)
class RuntimeDiscovery:
    root: Path
    config: Path | None
    source: str


def _candidate_repo_runtime() -> Path | None:
    current = Path.cwd() / ".runtime"
    return current if current.is_dir() else None


def _existing_config(path: Path) -> Path | None:
    candidate = path.expanduser().resolve()
    return candidate if candidate.is_file() else None


def _unique_paths(paths: list[Path]) -> list[Path]:
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        resolved = path.expanduser().resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


def _launchd_plists() -> list[Path]:
    candidates = [
        Path.home() / "Library" / "LaunchAgents" / "local.litellm.router.plist",
        Path.home() / "Library" / "LaunchAgents" / "modeldock.litellm.plist",
    ]
    launch_agents = Path.home() / "Library" / "LaunchAgents"
    if launch_agents.is_dir():
        candidates.extend(
            path
            for path in launch_agents.glob("*.plist")
            if any(token in path.name.lower() for token in ("litellm", "modeldock"))
        )
    return _unique_paths(candidates)


def _launchctl_details() -> tuple[list[Path], list[Path], list[Path]]:
    if not shutil_which("launchctl"):
        return [], [], []
    plists: list[Path] = []
    configs: list[Path] = []
    runtimes: list[Path] = []
    for label in _SERVICE_LABELS:
        try:
            completed = subprocess.run(
                ["launchctl", "print", f"gui/{os.getuid()}/{label}"],
                check=False,
                capture_output=True,
                text=True,
            )
        except OSError:
            continue
        if completed.returncode != 0:
            continue
        for line in completed.stdout.splitlines():
            stripped = line.strip()
            if stripped.startswith("path = "):
                path = Path(stripped.removeprefix("path = ").strip())
                if path.suffix == ".plist":
                    plists.append(path)
            elif stripped.startswith("working directory = "):
                runtimes.append(Path(stripped.removeprefix("working directory = ").strip()))
            elif " => " in stripped:
                name, value = stripped.split(" => ", 1)
                if name in _CONFIG_ENV_NAMES and value:
                    configs.append(Path(value))
                elif name in _RUNTIME_ENV_NAMES and value:
                    runtimes.append(Path(value))
    return _unique_paths(plists), _unique_paths(configs), _unique_paths(runtimes)


def shutil_which(command: str) -> str | None:
    """Keep launchctl discovery optional on non-macOS hosts and in tests."""
    import shutil

    return shutil.which(command)


def _plist_runtime_candidates(path: Path) -> tuple[list[Path], list[Path]]:
    config_paths: list[Path] = []
    runtime_paths: list[Path] = []
    try:
        with path.open("rb") as handle:
            value = plistlib.load(handle)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return config_paths, runtime_paths
    if not isinstance(value, dict):
        return config_paths, runtime_paths

    environment = value.get("EnvironmentVariables")
    if isinstance(environment, dict):
        for name in _CONFIG_ENV_NAMES:
            configured = environment.get(name)
            if isinstance(configured, str) and configured:
                config_paths.append(Path(configured))
        for name in _RUNTIME_ENV_NAMES:
            configured = environment.get(name)
            if isinstance(configured, str) and configured:
                runtime_paths.append(Path(configured))

    working_directory = value.get("WorkingDirectory")
    if isinstance(working_directory, str) and working_directory:
        runtime_paths.append(Path(working_directory))

    arguments = value.get("ProgramArguments")
    if isinstance(arguments, list):
        for argument in arguments:
            if not isinstance(argument, str):
                continue
            candidate = Path(argument)
            if candidate.name in {"run-router.sh", "start-router.sh"}:
                runtime_paths.append(candidate.parent)
    return config_paths, runtime_paths


def _repo_runtime_candidates() -> list[Path]:
    candidates: list[Path] = []
    configured = os.environ.get("MODELDOCK_REPO_ROOT")
    if configured:
        candidates.append(Path(configured).expanduser() / ".runtime")
    for parent in (Path.cwd(), *Path.cwd().parents):
        candidates.append(parent / ".runtime")
    return _unique_paths(candidates)


def _active_service_runtimes() -> list[Path]:
    launchctl_plists, launchctl_configs, launchctl_runtimes = _launchctl_details()
    del launchctl_configs
    runtimes = list(launchctl_runtimes)
    for plist in _unique_paths(_launchd_plists() + launchctl_plists):
        _, plist_runtimes = _plist_runtime_candidates(plist)
        runtimes.extend(plist_runtimes)
    return [
        runtime
        for runtime in _unique_paths(runtimes)
        if runtime.is_dir()
    ]


def _known_runtime_candidates() -> list[Path]:
    home = Path.home()
    return _unique_paths(
        [
            home / ".modeldock",
            home / ".config" / "modeldock",
            home / ".local" / "share" / "modeldock",
            home / "Library" / "Application Support" / "ModelDock",
            home / "litellm-ollama-stack" / ".runtime",
            home / "modeldock" / ".runtime",
        ]
    )


def _ambiguous_config_error(candidates: list[tuple[Path, str]]) -> ModelDockError:
    paths = "\n".join(f"  - {path}" for path, _ in candidates)
    return ModelDockError(
        "multiple LiteLLM runtime configs were found:\n"
        f"{paths}\n"
        "Choose one explicitly with `--config PATH` (or set MODELDOCK_CONFIG)."
    )


def discover_runtime(
    runtime_value: str | Path | None = None,
    config_value: str | Path | None = None,
) -> RuntimeDiscovery:
    if config_value:
        config = Path(config_value).expanduser().resolve()
        root = Path(runtime_value).expanduser().resolve() if runtime_value else config.parent
        return RuntimeDiscovery(root, config, "explicit --config")

    if runtime_value:
        root = Path(runtime_value).expanduser().resolve()
        return RuntimeDiscovery(root, root / "config.yaml", "explicit --runtime-dir")

    for variable in _CONFIG_ENV_NAMES:
        configured = os.environ.get(variable)
        if configured:
            config = Path(configured).expanduser().resolve()
            runtime = os.environ.get("MODELDOCK_RUNTIME_DIR") or os.environ.get("LITELLM_RUNTIME_DIR")
            if runtime:
                root = Path(runtime).expanduser().resolve()
            else:
                active_runtimes = _active_service_runtimes()
                if len(active_runtimes) > 1:
                    raise _ambiguous_config_error(
                        [(item / "config.yaml", "active launchd service") for item in active_runtimes]
                    )
                root = active_runtimes[0] if active_runtimes else config.parent
            return RuntimeDiscovery(root, config, f"environment {variable}")

    for variable in _RUNTIME_ENV_NAMES:
        configured = os.environ.get(variable)
        if configured:
            root = Path(configured).expanduser().resolve()
            return RuntimeDiscovery(root, root / "config.yaml", f"environment {variable}")

    launchd_configs: list[tuple[Path, str]] = []
    launchd_runtimes: list[Path] = []
    launchctl_plists, launchctl_configs, launchctl_runtimes = _launchctl_details()
    for config in launchctl_configs:
        existing = _existing_config(config)
        if existing is not None:
            launchd_configs.append((existing, "active launchd service environment"))
    launchd_runtimes.extend(launchctl_runtimes)
    for plist in _unique_paths(_launchd_plists() + launchctl_plists):
        config_paths, runtime_paths = _plist_runtime_candidates(plist)
        for config in config_paths:
            existing = _existing_config(config)
            if existing is not None:
                launchd_configs.append((existing, f"launchd plist {plist}"))
        for runtime in runtime_paths:
            launchd_runtimes.append(runtime)
    launchd_configs = list({path: source for path, source in launchd_configs}.items())
    if len(launchd_configs) > 1:
        raise _ambiguous_config_error(launchd_configs)
    if launchd_configs:
        config, source = launchd_configs[0]
        if len(launchd_runtimes) == 1:
            root = launchd_runtimes[0]
        else:
            root = next(
                (runtime for runtime in launchd_runtimes if (runtime / "config.yaml").resolve() == config),
                config.parent,
            )
        return RuntimeDiscovery(root.resolve(), config, source)
    launchd_runtimes = [
        runtime.resolve()
        for runtime in _unique_paths(launchd_runtimes)
        if runtime.is_dir()
    ]
    if len(launchd_runtimes) == 1:
        root = launchd_runtimes[0]
        return RuntimeDiscovery(root, _existing_config(root / "config.yaml"), "active launchd service")
    if len(launchd_runtimes) > 1:
        configs = [
            (runtime / "config.yaml", "active launchd service")
            for runtime in launchd_runtimes
            if (runtime / "config.yaml").is_file()
        ]
        if len(configs) > 1:
            raise _ambiguous_config_error(configs)

    known_configs = [
        (config, "known managed runtime")
        for runtime in _known_runtime_candidates()
        if (config := _existing_config(runtime / "config.yaml")) is not None
    ]
    if len(known_configs) > 1:
        raise _ambiguous_config_error(known_configs)
    if known_configs:
        config, source = known_configs[0]
        return RuntimeDiscovery(config.parent, config, source)

    repo_configs = [
        (config, "repository .runtime")
        for runtime in _repo_runtime_candidates()
        if (config := _existing_config(runtime / "config.yaml")) is not None
    ]
    if len(repo_configs) > 1:
        raise _ambiguous_config_error(repo_configs)
    if repo_configs:
        config, source = repo_configs[0]
        return RuntimeDiscovery(config.parent, config, source)

    return RuntimeDiscovery((Path.home() / ".modeldock").resolve(), None, "default ~/.modeldock")


def resolve_runtime_paths(
    runtime_value: str | Path | None = None,
    config_value: str | Path | None = None,
) -> "RuntimePaths":
    discovery = discover_runtime(runtime_value, config_value)
    return RuntimePaths(discovery.root, discovery.config, discovery.source)


def resolve_runtime_dir(value: str | Path | None = None) -> Path:
    return discover_runtime(value).root


@dataclass(frozen=True)
class RuntimePaths:
    root: Path
    config_path: Path | None = None
    discovery_source: str | None = None

    @property
    def env_file(self) -> Path:
        return self.root / ".env"

    @property
    def config(self) -> Path:
        if self.config_path is not None:
            return self.config_path
        for variable in _CONFIG_ENV_NAMES:
            configured = os.environ.get(variable)
            if configured:
                return Path(configured).expanduser()
        return self.root / "config.yaml"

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
