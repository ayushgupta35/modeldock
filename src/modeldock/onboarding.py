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
OPENCODE_API = "http://localhost:4000/v1"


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
    litellm.update(
        {
            "name": "LiteLLM (local gateway)",
            "env": ["LITELLM_MASTER_KEY"],
            "npm": "@ai-sdk/openai-compatible",
            "api": OPENCODE_API,
        }
    )
    models = litellm.setdefault("models", {})
    if not isinstance(models, dict):
        raise ModelDockError("OpenCode litellm provider models must be an object")
    auto = models.setdefault("auto", {})
    if not isinstance(auto, dict):
        raise ModelDockError("OpenCode litellm auto model must be an object")
    auto["name"] = "LiteLLM auto"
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
        "path": str(target),
        "changed": changed,
        "written": not dry_run,
        "preserved_unrelated_config": True,
        "provider": "litellm",
        "model": "litellm/auto",
        "api": OPENCODE_API,
    }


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
    if client == "opencode":
        result["client"] = configure_opencode()
    elif client:
        raise ModelDockError(f"unsupported client setup: {client}")
    return 0, result
