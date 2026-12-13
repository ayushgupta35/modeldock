from __future__ import annotations

import copy
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .errors import ModelDockError
from .http import ServiceEndpoints, endpoint_health
from .auth import credential_metadata, discover_api_key, is_managed_runtime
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


def _probe(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=1.0):
            return True
    except (OSError, urllib.error.URLError, TimeoutError):
        return False


def _launchd_loaded(label: str, plist: Path | None = None) -> bool:
    if not _available("launchctl"):
        return False
    if plist is not None and not plist.is_file():
        return False
    result = subprocess.run(
        ["launchctl", "print", f"gui/{os.getuid()}/{label}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


def setup_plan(
    paths: RuntimePaths,
    client: str | None = None,
    endpoints: ServiceEndpoints | None = None,
) -> dict[str, Any]:
    endpoints = endpoints or ServiceEndpoints.from_env()
    root = repository_root()
    ollama_ready = _probe(f"{endpoints.ollama}/api/version")
    litellm_ready = _probe(f"{endpoints.litellm}/health/liveliness")
    credentials = credential_metadata(
        paths,
        api_key_env=endpoints.api_key_env,
        api_key_file=endpoints.api_key_file,
    )
    auth_authenticated = False
    auth_error = None
    if litellm_ready and credentials.get("configured"):
        try:
            from .http import lite_models

            credential = discover_api_key(
                paths,
                api_key_env=endpoints.api_key_env,
                api_key_file=endpoints.api_key_file,
            )
            lite_models(endpoints, paths, timeout=5, credential=credential)
            auth_authenticated = True
        except ModelDockError as exc:
            auth_error = str(exc)
    managed_runtime = is_managed_runtime(paths)
    litellm_package = (paths.root / ".venv" / "bin" / "litellm").is_file() or _available("litellm")
    launchd_present = (paths.root / "launchd" / "local.litellm.router.plist").is_file()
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
    components: dict[str, dict[str, Any]] = {
        "modeldock": {
            "status": "reuse",
            "detail": "current package is available",
        },
        "python": {
            "status": "reuse" if checks["python"]["ok"] else "blocked",
            "detail": checks["python"]["detail"],
        },
        "ollama": {
            "status": "reuse" if ollama_ready else ("install" if checks["ollama"]["ok"] else "missing"),
            "detail": "HTTP API ready" if ollama_ready else checks["ollama"]["detail"],
            "managed": _launchd_loaded(
                "local.ollama.serve",
                paths.root / "launchd" / "local.ollama.serve.plist",
            ),
        },
        "litellm_package": {
            "status": "reuse" if litellm_package else "install",
            "detail": "package available" if litellm_package else "LiteLLM executable not found",
        },
        "litellm_proxy": {
            "status": "reuse" if litellm_ready else ("configure" if root else "blocked"),
            "detail": "liveliness endpoint ready" if litellm_ready else "proxy not reachable",
            "managed": _launchd_loaded(
                "local.litellm.router",
                paths.root / "launchd" / "local.litellm.router.plist",
            ),
        },
        "litellm_config": {
            "status": "reuse" if paths.config.is_file() else "configure",
            "detail": str(paths.config),
        },
        "litellm_auth": {
            "status": (
                "reuse"
                if auth_authenticated
                else ("blocked" if credentials.get("configured") or litellm_ready else "configure")
            ),
            "detail": (
                (
                    f"{credentials.get('kind')} from {credentials.get('source')}; authenticated"
                    if auth_authenticated
                    else auth_error
                )
                if credentials.get("configured")
                else "existing key required for authenticated operations"
            ),
            "managed": managed_runtime,
            "redacted": True,
        },
        "database": {
            "status": "reuse" if checks["postgresql"]["ok"] else "install",
            "detail": checks["postgresql"]["detail"],
        },
        "launchd": {
            "status": "reuse" if launchd_present or litellm_ready else ("configure" if root else "manual-only"),
            "detail": (
                "generated LiteLLM plist present"
                if launchd_present
                else ("external service appears healthy" if litellm_ready else "no ModelDock plist detected")
            ),
            "managed": managed_runtime,
        },
        "opencode": {
            "status": "configure",
            "detail": str(OPENCODE_CONFIG),
            "manual": False,
        },
        "hermes": {
            "status": "configure",
            "detail": str(HERMES_CONFIG),
            "manual": False,
        },
        "claude": {
            "status": "manual-only",
            "detail": "environment routing; no safe persistent catalog",
            "manual": True,
        },
        "cline": {
            "status": "manual-only",
            "detail": "VS Code secret storage; no safe file edit",
            "manual": True,
        },
    }
    if litellm_ready and not credentials.get("configured") and not managed_runtime:
        blockers.append(
            "an existing LiteLLM proxy is reachable but no controlled API key was found; "
            "provide --litellm-api-key-env NAME or --litellm-api-key-file PATH"
        )
    if litellm_ready and credentials.get("configured") and not auth_authenticated:
        blockers.append(
            "the discovered LiteLLM key was rejected; provide a valid existing key with "
            "--litellm-api-key-env NAME or --litellm-api-key-file PATH"
        )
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
        "components": components,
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


def configure_opencode(
    path: Path | None = None,
    *,
    dry_run: bool = False,
    key_env: str = "LITELLM_MASTER_KEY",
) -> dict[str, Any]:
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
        litellm["env"] = [key_env]
    elif not isinstance(litellm["env"], list):
        raise ModelDockError("OpenCode litellm provider env must be an array")
    elif key_env not in litellm["env"]:
        litellm["env"].append(key_env)
    models = litellm.setdefault("models", {})
    if not isinstance(models, dict):
        raise ModelDockError("OpenCode litellm provider models must be an object")
    auto = models.setdefault("auto", {})
    if not isinstance(auto, dict):
        raise ModelDockError("OpenCode litellm auto model must be an object")
    auto.setdefault("name", "LiteLLM auto")
    after.setdefault("model", "litellm/auto")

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


def configure_hermes(
    path: Path | None = None,
    *,
    dry_run: bool = False,
    key_env: str = "LITELLM_MASTER_KEY",
) -> dict[str, Any]:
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
    model.setdefault("default", "auto")
    model.setdefault("provider", "custom:ModelDock")
    model.setdefault("base_url", HERMES_API)
    if not model.get("api_key"):
        model["api_key"] = "${" + key_env + "}"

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
            "key_env": key_env,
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
            "key_env": key_env,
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
        if not isinstance(validated, dict) or not any(
            isinstance(item, dict) and item.get("name") == "ModelDock"
            for item in validated.get("custom_providers", [])
        ):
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
                'export ANTHROPIC_API_KEY="${LITELLM_API_KEY:-$LITELLM_MASTER_KEY}"',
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
    key_env: str = "LITELLM_MASTER_KEY",
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for client in clients:
        if client == "opencode":
            results.append(configure_opencode(opencode_path, dry_run=dry_run, key_env=key_env))
        elif client == "hermes":
            results.append(configure_hermes(hermes_path, dry_run=dry_run, key_env=key_env))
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
    components: str | None = None,
    skip_components: str | None = None,
) -> tuple[int, dict[str, Any]]:
    plan = setup_plan(paths, client, endpoints)
    selected = {
        item.strip().lower()
        for item in (components or "").split(",")
        if item.strip()
    }
    skipped = {
        item.strip().lower()
        for item in (skip_components or "").split(",")
        if item.strip()
    }
    plan["selection"] = {
        "components": sorted(selected),
        "skipped": sorted(skipped),
    }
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
    core_components = {"stack", "ollama", "litellm", "postgres", "database", "launchd"}
    run_installer = not selected or bool(selected & core_components)
    run_installer = run_installer and not core_components.issubset(skipped)
    if skipped & core_components:
        run_installer = False
    if plan["components"]["litellm_proxy"]["status"] == "reuse" and not plan["components"]["litellm_proxy"].get(
        "managed", False
    ):
        # The bundled installer owns launchd services and cannot safely install
        # only one missing dependency beside an externally owned proxy.
        run_installer = False
    if run_installer:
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
        "setup": "complete" if run_installer else "partial",
        "runtime_dir": str(paths.root),
        "services": endpoint_health(endpoints, paths),
        "preserved_existing_state": True,
        "selection": plan["selection"],
    }
    from .registry import LiteLLMConfig

    if paths.config.is_file():
        result["litellm"] = LiteLLMConfig(paths.config).configure_modeldock()
    else:
        result["litellm"] = {
            "status": "manual",
            "written": False,
            "reason": "LiteLLM config path is not available for additive migration",
        }
    if client:
        clients = [client] if client != "all" else ["opencode", "hermes", "claude", "cline"]
        if selected:
            clients = [item for item in clients if item in selected or "clients" in selected]
        if clients:
            result["client"] = configure_clients(
                clients,
                key_env=endpoints.api_key_env or "LITELLM_MASTER_KEY",
            )
    return 0, result
