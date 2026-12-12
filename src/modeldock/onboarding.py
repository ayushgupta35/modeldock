from __future__ import annotations

import copy
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .errors import ModelDockError
from .http import ServiceEndpoints, endpoint_health
from .runtime import RuntimePaths, backup_once


OPENCODE_CONFIG = Path.home() / ".config" / "opencode" / "opencode.json"
HERMES_CONFIG = Path.home() / ".hermes" / "config.yaml"
OPENCODE_API = "http://localhost:4000/v1"
HERMES_API = "http://localhost:4000/v1"


def repository_root() -> Path | None:
    configured = os.environ.get("MODELDOCK_REPO_ROOT")
    if configured:
        root = Path(configured).expanduser().resolve()
        return root if (root / "scripts" / "install.sh").is_file() else None

    candidates = [Path.cwd(), Path(__file__).resolve().parents[2]]
    candidates.extend(Path.cwd().parents)
    for candidate in candidates:
        if (candidate / "scripts" / "install.sh").is_file():
            return candidate.resolve()
    return None


def _available(command: str) -> bool:
    return shutil.which(command) is not None


def _brew_formula() -> str | None:
    if not _available("brew"):
        return None
    for formula in ("postgresql@17", "postgresql@16", "postgresql@15", "postgresql@14", "postgresql"):
        result = subprocess.run(
            ["brew", "list", "--formula", formula],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode == 0:
            return formula
    return None


def setup_plan(paths: RuntimePaths, client: str | None = None) -> dict[str, Any]:
    root = repository_root()
    checks = {
        "platform": {
            "ok": platform.system() == "Darwin",
            "detail": platform.system(),
        },
        "python": {
            "ok": sys.version_info >= (3, 11),
            "detail": platform.python_version(),
        },
        "homebrew": {"ok": _available("brew"), "detail": "available" if _available("brew") else "missing"},
        "curl": {"ok": _available("curl"), "detail": "available" if _available("curl") else "missing"},
        "launchctl": {
            "ok": _available("launchctl"),
            "detail": "available" if _available("launchctl") else "missing",
        },
        "ollama": {
            "ok": _available("ollama"),
            "detail": "available" if _available("ollama") else "missing",
        },
        "postgresql": {
            "ok": _brew_formula() is not None,
            "detail": _brew_formula() or "a supported Homebrew formula will be selected",
        },
    }
    blockers = [
        name
        for name, value in checks.items()
        if not value["ok"] and name in {"platform", "python", "homebrew", "curl", "launchctl"}
    ]
    actions = [
        "reuse existing runtime .env and LiteLLM config when present",
        "install only missing Ollama/PostgreSQL dependencies through the existing installer",
        "create or reuse the managed Python environment and LiteLLM package",
        "render missing launchd templates and preserve existing service ownership",
        "start or reuse PostgreSQL, Ollama, and LiteLLM, then run health checks",
    ]
    if client:
        actions.append(f"configure the {client} client after the stack is healthy")
    return {
        "runtime_dir": str(paths.root),
        "repository": str(root) if root else None,
        "runtime": {
            "directory_exists": paths.root.is_dir(),
            "env_exists": paths.env_file.is_file(),
            "config_exists": paths.config.is_file(),
            "launchd_directory_exists": (paths.root / "launchd").is_dir(),
        },
        "checks": checks,
        "actions": actions,
        "preserves": [
            "existing runtime .env and secrets",
            "existing generated LiteLLM config",
            "unrelated client configuration keys",
        ],
        "blockers": blockers + (["repository checkout or MODELDOCK_REPO_ROOT is required"] if root is None else []),
        "dry_run": True,
    }


def _changed_paths(before: Any, after: Any, prefix: str = "") -> list[str]:
    if isinstance(before, dict) and isinstance(after, dict):
        paths: list[str] = []
        for key in sorted(set(before) | set(after)):
            child = f"{prefix}.{key}" if prefix else str(key)
            if key not in before:
                if isinstance(after[key], dict):
                    paths.extend(_changed_paths({}, after[key], child))
                else:
                    paths.append(child)
            elif key not in after:
                paths.append(child)
            else:
                paths.extend(_changed_paths(before[key], after[key], child))
        return paths
    if before != after:
        return [prefix or "$"]
    return []


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup_once(path)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        temporary = Path(handle.name)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def _write_yaml(path: Path, value: dict[str, Any]) -> None:
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - package dependency normally supplies this
        raise ModelDockError("PyYAML is required to configure Hermes") from exc
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup_once(path)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as handle:
        yaml.safe_dump(value, handle, sort_keys=False)
        temporary = Path(handle.name)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def configure_opencode(path: Path | None = None, *, dry_run: bool = False) -> dict[str, Any]:
    target = (path or OPENCODE_CONFIG).expanduser()
    if target.exists():
        try:
            before = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise ModelDockError(f"OpenCode config is not valid JSON: {target}") from exc
        if not isinstance(before, dict):
            raise ModelDockError("OpenCode config root must be a JSON object")
    else:
        before = {}

    after = copy.deepcopy(before)
    provider = after.setdefault("provider", {})
    if not isinstance(provider, dict):
        raise ModelDockError("OpenCode config provider must be an object")
    litellm = provider.setdefault("litellm", {})
    if not isinstance(litellm, dict):
        raise ModelDockError("OpenCode litellm provider must be an object")
    if "api" in litellm and litellm["api"] != OPENCODE_API:
        raise ModelDockError("OpenCode litellm provider already points at a different API; refusing to overwrite it")
    if "npm" in litellm and litellm["npm"] != "@ai-sdk/openai-compatible":
        raise ModelDockError("OpenCode litellm provider uses a different adapter; refusing to overwrite it")
    litellm.setdefault("name", "LiteLLM (local gateway)")
    litellm.setdefault("npm", "@ai-sdk/openai-compatible")
    litellm.setdefault("api", OPENCODE_API)
    if "env" not in litellm:
        litellm["env"] = ["LITELLM_MASTER_KEY"]
    elif not isinstance(litellm["env"], list):
        raise ModelDockError("OpenCode litellm provider env must be an array")
    elif "LITELLM_MASTER_KEY" not in litellm["env"]:
        litellm["env"].append("LITELLM_MASTER_KEY")
    models = litellm.setdefault("models", {})
    if not isinstance(models, dict):
        raise ModelDockError("OpenCode litellm provider models must be an object")
    auto = models.setdefault("auto", {})
    if not isinstance(auto, dict):
        raise ModelDockError("OpenCode litellm auto model must be an object")
    auto.setdefault("name", "LiteLLM auto")
    after["model"] = "litellm/auto"

    enabled = after.get("enabled_providers")
    if isinstance(enabled, list):
        if "litellm" not in enabled:
            enabled.append("litellm")
    elif enabled is not None:
        raise ModelDockError("OpenCode enabled_providers must be an array")

    changed = _changed_paths(before, after)
    if not dry_run:
        _write_json(target, after)
        try:
            validated = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ModelDockError("OpenCode config validation failed after writing") from exc
        if (
            not isinstance(validated, dict)
            or validated.get("model") != "litellm/auto"
            or validated.get("provider", {}).get("litellm", {}).get("api") != OPENCODE_API
        ):
            raise ModelDockError("OpenCode config validation failed after writing")
    return {
        "client": "opencode",
        "status": "configured",
        "path": str(target),
        "changed": changed,
        "written": not dry_run,
        "preserved_unrelated_config": True,
        "provider": "litellm",
        "model": "litellm/auto",
        "api": OPENCODE_API,
    }


def configure_hermes(path: Path | None = None, *, dry_run: bool = False) -> dict[str, Any]:
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - package dependency normally supplies this
        raise ModelDockError("PyYAML is required to configure Hermes") from exc

    target = (path or HERMES_CONFIG).expanduser()
    if target.exists():
        try:
            before = yaml.safe_load(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise ModelDockError(f"Hermes config is not valid YAML: {target}") from exc
        if before is None:
            before = {}
        if not isinstance(before, dict):
            raise ModelDockError("Hermes config root must be a mapping")
    else:
        before = {}

    after = copy.deepcopy(before)
    model = after.setdefault("model", {})
    if not isinstance(model, dict):
        raise ModelDockError("Hermes model config must be a mapping")
    model.update(
        {
            "default": "auto",
            "provider": "custom:ModelDock",
            "base_url": HERMES_API,
        }
    )
    if not model.get("api_key"):
        model["api_key"] = "${LITELLM_MASTER_KEY}"

    providers = after.setdefault("custom_providers", [])
    if not isinstance(providers, list):
        raise ModelDockError("Hermes custom_providers must be a list")
    modeldock = next(
        (entry for entry in providers if isinstance(entry, dict) and entry.get("name") == "ModelDock"),
        None,
    )
    if modeldock is None:
        modeldock = {"name": "ModelDock"}
        providers.append(modeldock)
    else:
        expected = {
            "base_url": HERMES_API,
            "key_env": "LITELLM_MASTER_KEY",
            "model": "auto",
            "discover_models": False,
        }
        conflicts = [
            key for key, value in expected.items() if key in modeldock and modeldock[key] != value
        ]
        if conflicts:
            raise ModelDockError(
                "Hermes ModelDock provider has conflicting values: " + ", ".join(sorted(conflicts))
            )
    modeldock.update(
        {
            "base_url": HERMES_API,
            "key_env": "LITELLM_MASTER_KEY",
            "model": "auto",
            "discover_models": False,
        }
    )
    catalog = modeldock.setdefault("models", {})
    if not isinstance(catalog, dict):
        raise ModelDockError("Hermes ModelDock provider models must be a mapping")
    catalog.setdefault("auto", {"description": "ModelDock auto through LiteLLM"})

    changed = _changed_paths(before, after)
    if not dry_run:
        _write_yaml(target, after)
        try:
            validated = yaml.safe_load(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise ModelDockError("Hermes config validation failed after writing") from exc
        if not isinstance(validated, dict) or validated.get("model", {}).get("provider") != "custom:ModelDock":
            raise ModelDockError("Hermes config validation failed after writing")
    return {
        "client": "hermes",
        "status": "configured",
        "path": str(target),
        "changed": changed,
        "written": not dry_run,
        "preserved_unrelated_config": True,
        "provider": "custom:ModelDock",
        "model": "auto",
        "api": HERMES_API,
    }


def manual_client_config(client: str) -> dict[str, Any]:
    if client == "claude":
        return {
            "client": "claude",
            "status": "manual",
            "written": False,
            "reason": "Claude Code exposes environment-based routing rather than a safe persistent provider catalog",
            "steps": [
                'export ANTHROPIC_BASE_URL="http://localhost:4000"',
                'export ANTHROPIC_API_KEY="$LITELLM_MASTER_KEY"',
                'export ANTHROPIC_MODEL="auto"',
                'export ANTHROPIC_CUSTOM_MODEL_OPTION="auto"',
                'export ANTHROPIC_CUSTOM_MODEL_OPTION_NAME="ModelDock auto"',
            ],
        }
    return {
        "client": "cline",
        "status": "manual",
        "written": False,
        "reason": "Cline stores provider credentials and settings in VS Code secret storage without a supported CLI-editable file",
        "steps": [
            "Open Cline provider settings in VS Code",
            "Choose OpenAI Compatible",
            "Set Base URL to http://localhost:4000/v1",
            "Set Model ID to auto",
            "Load LITELLM_MASTER_KEY into the Cline secret field without writing it to a file",
        ],
    }


def configure_clients(
    clients: list[str],
    *,
    dry_run: bool = False,
    opencode_path: Path | None = None,
    hermes_path: Path | None = None,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for client in clients:
        if client == "opencode":
            results.append(configure_opencode(opencode_path, dry_run=dry_run))
        elif client == "hermes":
            results.append(configure_hermes(hermes_path, dry_run=dry_run))
        elif client in {"claude", "cline"}:
            results.append(manual_client_config(client))
        else:
            raise ModelDockError(f"unsupported client: {client}")
    return {"clients": results, "dry_run": dry_run}


def run_setup(
    paths: RuntimePaths,
    endpoints: ServiceEndpoints,
    *,
    client: str | None = None,
    dry_run: bool = False,
    yes: bool = False,
    as_json: bool = False,
) -> tuple[int, dict[str, Any]]:
    plan = setup_plan(paths, client)
    if dry_run:
        return 0, plan
    if plan["blockers"]:
        raise ModelDockError("setup is blocked: " + "; ".join(plan["blockers"]))
    if not yes:
        if not sys.stdin.isatty():
            raise ModelDockError("setup requires confirmation; rerun with --yes or inspect with --dry-run")
        answer = input("Proceed with ModelDock setup? [y/N] ").strip().lower()
        if answer not in {"y", "yes"}:
            raise ModelDockError("setup cancelled")

    root = Path(plan["repository"])
    installer = root / "scripts" / "install.sh"
    environment = os.environ.copy()
    environment["LITELLM_RUNTIME_DIR"] = str(paths.root)
    completed = subprocess.run(
        ["bash", str(installer)],
        cwd=root,
        env=environment,
        check=False,
        stdout=subprocess.PIPE if as_json else None,
        text=True,
    )
    if completed.returncode != 0:
        raise ModelDockError(f"stack installer failed with exit code {completed.returncode}")

    result: dict[str, Any] = {
        "setup": "complete",
        "runtime_dir": str(paths.root),
        "services": endpoint_health(endpoints, paths),
        "preserved_existing_state": True,
    }
    from .registry import LiteLLMConfig

    result["litellm"] = LiteLLMConfig(paths.config).configure_modeldock()
    if client:
        result["client"] = configure_clients([client] if client != "all" else ["opencode", "hermes", "claude", "cline"])
    return 0, result
