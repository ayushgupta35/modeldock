from __future__ import annotations

import argparse
import difflib
import getpass
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from math import ceil
from pathlib import Path
from typing import Any, Callable

from .errors import ModelDockError
from .auth import (
    ApiCredential,
    credential_metadata,
    discover_api_key,
    is_managed_runtime,
    restore_runtime_backup,
    runtime_key_value,
    write_runtime_key,
)
from .catalog import (
    _catalog_model_ids,
    catalog_rows,
    sync_client_catalogs,
)
from .http import (
    ServiceEndpoints,
    chat,
    auth_status,
    endpoint_health,
    lite_models,
    ollama_delete,
    ollama_ps,
    ollama_pull,
    ollama_show,
    ollama_tags,
    ollama_unload,
)
from .onboarding import HERMES_CONFIG, OPENCODE_CONFIG, configure_clients, run_setup
from .registry import LiteLLMConfig, ModelRegistry, RouteStore
from .runtime import RuntimePaths, resolve_runtime_paths
from .sources import ModelSource, download_hf, hf_resolve_url
from .terminal import Terminal, compact_bytes


_NO_COLOR = False


class _ArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args: Any, **kwargs: Any):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> None:
        suggestion = ""
        if "unrecognized arguments:" in message:
            unknown = message.rsplit(":", 1)[-1].strip()
            candidate = unknown.split()[0] if unknown else ""
            choices = [
                "--all",
                "--cloud",
                "--dry-run",
                "--json",
                "--local",
                "--no-color",
                "--yes",
            ]
            match = difflib.get_close_matches(candidate, choices, n=1, cutoff=0.55)
            if match:
                suggestion = f" did you mean `{match[0]}`?"
        print(f"modeldock: {message}.{suggestion}", file=sys.stderr)
        raise SystemExit(2)


def _normalize_argv(argv: list[str] | None) -> list[str] | None:
    if argv is None:
        argv = sys.argv[1:]
    aliases = {
        "-all": "--all",
        "-cloud": "--cloud",
        "-json": "--json",
        "-local": "--local",
        "-no-color": "--no-color",
    }
    normalized: list[str] = []
    global_flags: list[str] = []
    global_options: list[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--config" and index + 1 < len(argv):
            global_options.extend((token, argv[index + 1]))
            index += 2
            continue
        if token in {"--no-color", "-no-color"}:
            global_flags.append("--no-color")
        elif token == "--json":
            global_flags.append("--json")
        else:
            normalized.append(aliases.get(token, token))
        index += 1
    for flag in reversed(global_flags):
        if flag not in normalized:
            normalized.insert(0, flag)
    for option in reversed(global_options):
        normalized.insert(0, option)
    return normalized


def _hardware() -> dict[str, Any]:
    result: dict[str, Any] = {"platform": platform.platform(), "machine": platform.machine()}
    if sys.platform == "darwin":
        try:
            result["memory_bytes"] = int(
                subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip()
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    usage = shutil.disk_usage(Path.cwd())
    result["free_disk_bytes"] = usage.free
    return result


def _safe_model_name(source: ModelSource, requested: str | None) -> str:
    if requested:
        if not requested.strip() or any(char in requested for char in "\r\n\t"):
            raise ModelDockError("model name must be a single line")
        return requested.strip()
    return source.value if source.kind == "ollama" else f"hf:{source.value}"


def _terminal() -> Terminal:
    return Terminal(no_color=_NO_COLOR)


def _config_status(value: dict[str, Any]) -> str:
    status = str(value.get("status", "unknown"))
    if status in {"manual", "manual-only"}:
        return "manual"
    if status in {"blocked", "skipped"}:
        return status
    if status in {"configured", "added"}:
        return "added" if value.get("changed") else "reused"
    if status in {"unchanged", "reused"}:
        return "reused"
    return status


def _print_human(value: Any) -> None:
    terminal = _terminal()
    if isinstance(value, str):
        print(value)
        return
    if not isinstance(value, dict):
        for item in value:
            print(item)
        return

    if "filter" in value and "models" in value:
        _print_models(value["models"], str(value["filter"]), False)
        return
    if "authenticated" in value and "credentials" in value and "endpoint" in value:
        terminal.heading("LiteLLM authentication")
        credentials = value.get("credentials", {})
        terminal.key_values(
            [
                ("Status", terminal.status(str(value.get("status", "unknown")))),
                ("Endpoint", value.get("endpoint")),
                ("Source", credentials.get("source", "not found")),
                ("Key type", credentials.get("kind", "not configured")),
                ("Ownership", value.get("management", {}).get("mode", "unknown")),
                ("Models", value.get("model_count", "not checked")),
            ]
        )
        if value.get("error"):
            terminal.note(str(value["error"]))
        if value.get("action"):
            terminal.note(str(value["action"]))
        return
    if "active_route" in value and "services" in value:
        terminal.heading("ModelDock status")
        terminal.key_values(
            [
                ("Active route", value.get("active_route", "auto")),
                ("Route pool", ", ".join(value.get("route_pool", [])) or "empty"),
                ("Registered models", len(value.get("registered_models", []))),
                ("Runtime", value.get("runtime_dir")),
            ]
        )
        _print_services(value.get("services", {}))
        return
    if "checks" in value and "actions" in value and value.get("dry_run"):
        terminal.heading("ModelDock setup plan")
        terminal.key_values(
            [
                ("Runtime", value.get("runtime_dir")),
                ("Repository", value.get("repository") or "not found"),
                ("Blockers", ", ".join(value.get("blockers", [])) or "none"),
            ]
        )
        rows = [
            [name, terminal.status("ready" if detail.get("ok") else "failed"), detail.get("detail", "")]
            for name, detail in value.get("checks", {}).items()
            if isinstance(detail, dict)
        ]
        if rows:
            print()
            terminal.table(["Check", "Status", "Detail"], rows)
        components = value.get("components", {})
        if isinstance(components, dict) and components:
            print()
            terminal.heading("Components")
            terminal.table(
                ["Component", "Action", "Detail"],
                [
                    [name, terminal.status(str(detail.get("status", "unknown"))), detail.get("detail", "")]
                    for name, detail in components.items()
                    if isinstance(detail, dict)
                ],
            )
        terminal.note("Planned actions:")
        for action in value.get("actions", []):
            print(f"  - {action}")
        return
    if "hardware" in value and "services" in value:
        terminal.heading("ModelDock doctor")
        terminal.key_values(
            [
                ("Runtime", value.get("runtime_dir")),
                ("Config", "ready" if value.get("config_exists") else "missing"),
                ("Platform", value.get("platform")),
                ("Python", value.get("python")),
                ("Memory", compact_bytes(value.get("hardware", {}).get("memory_bytes"))),
                ("Free disk", compact_bytes(value.get("hardware", {}).get("free_disk_bytes"))),
            ]
        )
        _print_services(value.get("services", {}))
        return
    if {"active", "pool", "version"} <= value.keys():
        terminal.heading("Route status")
        terminal.key_values(
            [
                ("Active", value.get("active", "auto")),
                ("Adaptive pool", ", ".join(value.get("pool", [])) or "empty"),
            ]
        )
        return
    if "prewarmed" in value and "latency_ms" in value:
        terminal.heading(f"Prewarm: {value.get('model', 'auto')}")
        terminal.key_values(
            [
                ("Status", terminal.status("ok" if value.get("prewarmed") else "failed")),
                ("Latency", f"{value.get('latency_ms')} ms"),
                ("Keep-alive", value.get("keep_alive", "request default")),
            ]
        )
        return
    if "ok" in value and "latency_ms" in value and "model" in value:
        terminal.heading(f"Evaluation: {value.get('model')}")
        terminal.key_values(
            [
                ("Status", terminal.status("ok" if value.get("ok") else "failed")),
                ("Latency", f"{value.get('latency_ms')} ms"),
                ("Output", value.get("output_preview", "") or "empty"),
                ("Usage", "available" if value.get("usage_available") else "not returned"),
            ]
        )
        return
    if "cold" in value and "warm" in value and "model" in value:
        terminal.heading(f"Benchmark: {value.get('model')}")
        terminal.key_values(
            [
                ("Status", terminal.status(str(value.get("status", "unknown")))),
                ("Cold samples", (value.get("cold") or {}).get("sample_count", 0)),
                ("Warm samples", (value.get("warm") or {}).get("sample_count", 0)),
                ("Model unloaded", value.get("ollama_model") or "not requested"),
                ("Prewarm impact", value.get("prewarm_impact", {}).get("status", "unknown")),
            ]
        )
        rows = []
        for phase in ("cold", "warm"):
            summary = value.get(phase)
            if summary:
                rows.append(
                    [
                        phase,
                        summary.get("sample_count"),
                        f"{summary.get('median_ms')} ms",
                        f"{summary.get('p95_ms')} ms",
                        f"{summary.get('mean_ms')} ms",
                        f"{summary.get('range_ms')[0]}–{summary.get('range_ms')[1]} ms",
                    ]
                )
        if rows:
            print()
            terminal.table(["Phase", "N", "Median", "P95", "Mean", "Range"], rows)
        if value.get("errors"):
            terminal.note("Errors: " + "; ".join(value["errors"]))
        return
    if "setup" in value:
        terminal.heading("ModelDock setup")
        terminal.key_values(
            [
                ("Status", terminal.status(str(value.get("setup")))),
                ("Runtime", value.get("runtime_dir")),
                ("Existing state", "preserved" if value.get("preserved_existing_state") else "unchanged"),
            ]
        )
        if value.get("services"):
            _print_services(value["services"])
        return
    if "catalog" in value and "clients" in value:
        terminal.heading("Catalog sync")
        catalog = value["catalog"]
        terminal.key_values(
            [
                ("Source", catalog.get("source")),
                ("Authenticated", "yes" if catalog.get("authenticated") else "no"),
                ("Models", catalog.get("model_count", 0)),
                ("Mode", "dry-run" if value.get("dry_run") else "write"),
            ]
        )
        rows = [
            [
                client.get("client", "unknown"),
                terminal.status(str(client.get("status", "unknown"))),
                ", ".join(client.get("changed", [])) or "none",
            ]
            for client in value.get("clients", [])
        ]
        if rows:
            print()
            terminal.table(["Client", "Status", "Changed paths"], rows)
        return
    if "clients" in value and "dry_run" in value:
        terminal.heading("Client configuration")
        terminal.note("No files were written." if value.get("dry_run") else "Only additive changes were applied.")
        rows = []
        for client in value.get("clients", []):
            status = _config_status(client)
            rows.append(
                [
                    client.get("client", "unknown"),
                    terminal.status(status),
                    "yes" if client.get("written") else "no",
                    ", ".join(client.get("changed", [])) or "none",
                ]
            )
        if rows:
            terminal.table(["Client", "Status", "Written", "Changed paths"], rows)
        for client in value.get("clients", []):
            reason = client.get("reason")
            if reason:
                terminal.note(f"{client.get('client', 'client')}: {reason}")
            remediation = client.get("remediation")
            if remediation:
                terminal.note(f"  remediation: {remediation}")
            steps = client.get("steps")
            if steps:
                terminal.note(f"  manual setup for {client.get('client', 'client')}:")
                for step in steps:
                    print(f"    - {step}")
        if value.get("litellm"):
            litellm = value["litellm"]
            litellm_status = _config_status(litellm)
            print()
            terminal.key_values(
                [
                    ("LiteLLM", terminal.status(litellm_status)),
                    ("LiteLLM changes", ", ".join(litellm.get("changed", [])) or "none"),
                ]
            )
            if litellm.get("reason"):
                terminal.note(f"litellm: {litellm['reason']}")
            if litellm.get("remediation"):
                terminal.note(f"  remediation: {litellm['remediation']}")
        return
    terminal.key_values((key, item) for key, item in value.items())


def _print_services(services: Any) -> None:
    terminal = _terminal()
    rows = []
    if isinstance(services, dict):
        for name, detail in services.items():
            if isinstance(detail, dict):
                ready = detail.get("ready")
                status = "ready" if ready else "failed"
                rows.append([name, terminal.status(status), detail.get("detail", "")])
            else:
                rows.append([name, terminal.status("unknown"), detail])
    if rows:
        print()
        terminal.heading("Services")
        terminal.table(["Service", "Status", "Detail"], rows)


def _print(value: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))
        return
    _print_human(value)


def _print_models(rows: list[dict[str, Any]], filter_name: str, as_json: bool) -> None:
    if as_json:
        _print({"filter": filter_name, "count": len(rows), "models": rows}, True)
        return
    terminal = _terminal()
    terminal.heading(f"Model catalog · {filter_name}")
    if not rows:
        terminal.note("No models found for this filter.")
        return
    terminal.table(
        ["Model", "Source", "Provider", "Status"],
        [
            [
                row.get("id", "unknown"),
                row.get("source", "unknown"),
                row.get("provider", "unknown"),
                terminal.status(str(row.get("status", "unknown"))),
            ]
            for row in rows
        ],
    )


def _cmd_models(
    args: argparse.Namespace,
    paths: RuntimePaths,
    endpoints: ServiceEndpoints,
    registry: ModelRegistry,
    as_json: bool,
) -> int:
    if args.local:
        local = ollama_tags(endpoints)
        rows = catalog_rows([], local, registry.list())
        _print_models(rows, "local", as_json)
        return 0

    lite = lite_models(endpoints, paths)
    local = ollama_tags(endpoints)
    config_entries = LiteLLMConfig(paths.config).model_entries()
    rows = catalog_rows(lite, local, registry.list(), config_entries)
    filter_name = "cloud" if args.cloud else "all"
    if args.cloud:
        rows = [row for row in rows if row.get("source") == "cloud"]
    _print_models(rows, filter_name, as_json)
    return 0


def _cmd_catalog_sync(
    args: argparse.Namespace,
    paths: RuntimePaths,
    endpoints: ServiceEndpoints,
    as_json: bool,
) -> int:
    lite = lite_models(endpoints, paths)
    model_ids = _catalog_model_ids(lite)
    clients = (
        ["opencode", "hermes", "claude", "cline"]
        if args.client == "all"
        else [args.client]
    )
    result = sync_client_catalogs(
        clients,
        model_ids,
        opencode_path=Path(args.opencode_path).expanduser() if args.opencode_path else OPENCODE_CONFIG,
        hermes_path=Path(args.hermes_path).expanduser() if args.hermes_path else HERMES_CONFIG,
        dry_run=args.dry_run,
    )
    result["catalog"] = {
        "authenticated": True,
        "model_count": len(model_ids),
        "model_ids": model_ids,
        "source": "LiteLLM /v1/models",
    }
    _print(result, as_json)
    return 0


def _model_test(
    paths: RuntimePaths,
    endpoints: ServiceEndpoints,
    model: str,
    prompt: str,
    timeout: float,
    keep_alive: str | None = None,
) -> dict[str, Any]:
    response, latency_ms = chat(
        endpoints,
        paths,
        model,
        prompt,
        timeout=timeout,
        keep_alive=keep_alive,
    )
    choices = response.get("choices", [])
    if not choices:
        raise ModelDockError("LiteLLM returned no choices")
    message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
    content = message.get("content", "") if isinstance(message, dict) else ""
    output_chars = len(content) if isinstance(content, str) else 0
    usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
    return {
        "model": model,
        "ok": True,
        "latency_ms": latency_ms,
        "output_preview": content[:120] if isinstance(content, str) else "",
        "output_characters": output_chars,
        "estimated_output_tokens": max(1, (output_chars + 3) // 4) if output_chars else 0,
        "usage_available": bool(usage),
        "usage": usage,
    }


def _require_record(registry: ModelRegistry, name: str) -> dict[str, Any]:
    record = registry.find(name)
    if record is None and name != "auto":
        raise ModelDockError(f"model is not registered: {name}")
    return record or {"name": "auto", "source": "configured", "kind": "local"}


def _cmd_doctor(paths: RuntimePaths, endpoints: ServiceEndpoints, as_json: bool) -> int:
    health = endpoint_health(endpoints, paths)
    result = {
        "runtime_dir": str(paths.root),
        "config_exists": paths.config.is_file(),
        "platform": platform.system(),
        "python": platform.python_version(),
        "hardware": _hardware(),
        "services": health,
    }
    _print(result, as_json)
    return 0 if all(item.get("ready") for item in health.values() if isinstance(item, dict) and "ready" in item) else 1


def _cmd_status(paths: RuntimePaths, endpoints: ServiceEndpoints, registry: ModelRegistry, routes: RouteStore, as_json: bool) -> int:
    result = {
        "runtime_dir": str(paths.root),
        "active_route": routes.get().get("active", "auto"),
        "route_pool": routes.get().get("pool", []),
        "registered_models": registry.list(),
        "services": endpoint_health(endpoints, paths),
    }
    _print(result, as_json)
    return 0


def _cmd_model_list(paths: RuntimePaths, endpoints: ServiceEndpoints, registry: ModelRegistry, as_json: bool) -> int:
    result: dict[str, Any] = {"registered": registry.list(), "ollama": [], "litellm": []}
    warnings: list[str] = []
    try:
        result["ollama"] = ollama_tags(endpoints)
    except ModelDockError as exc:
        warnings.append(str(exc))
    try:
        result["litellm"] = lite_models(endpoints, paths)
    except ModelDockError as exc:
        warnings.append(str(exc))
    if warnings:
        result["warnings"] = warnings
    _print(result, as_json)
    return 0


def _cmd_model_add(args: argparse.Namespace, paths: RuntimePaths, endpoints: ServiceEndpoints, registry: ModelRegistry, as_json: bool) -> int:
    source = ModelSource.parse(args.source)
    name = _safe_model_name(source, args.name)
    config = LiteLLMConfig(paths.config)
    result: dict[str, Any] = {"name": name, "source": f"{source.kind}:{source.value}", "dry_run": args.dry_run}

    if source.kind == "ollama":
        installed = False
        try:
            installed = any(item.get("name") == source.value for item in ollama_tags(endpoints))
        except ModelDockError as exc:
            if not args.dry_run:
                raise
            result["inventory_warning"] = str(exc)
        if not installed and not args.no_pull and not args.dry_run:
            result["pull"] = ollama_pull(endpoints, source.value)
            installed = True
        if not installed and not args.dry_run:
            raise ModelDockError(f"Ollama model is not installed: {source.value}")
        result["installed"] = installed
        record = {
            "name": name,
            "source": f"ollama:{source.value}",
            "kind": "local",
            "provider_model": f"ollama_chat/{source.value}",
            "ollama_tag": source.value,
            "context_tokens": args.context,
        }
        if not args.dry_run:
            registry.upsert(record)
            result["config_changed"] = config.register(
                name,
                record["provider_model"],
                api_base=endpoints.ollama,
                num_ctx=args.context,
            )
            result["recorded"] = True
        else:
            result["recorded"] = False
        _print(result, as_json)
        return 0

    if not args.file:
        raise ModelDockError("Hugging Face model add requires explicit --file; refusing to guess a large artifact")
    artifact = Path(args.file).expanduser()
    if args.dry_run:
        result["download_url"] = hf_resolve_url(source.value, args.file, args.revision)
        result["artifact"] = str(artifact)
        _print(result, as_json)
        return 0
    destination = paths.root / "model-cache" / source.value / artifact.name
    if artifact.is_file():
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copy2(artifact, destination)
        digest = hashlib.sha256(destination.read_bytes()).hexdigest()
        size = destination.stat().st_size
    else:
        destination, size, digest = download_hf(source.value, args.file, destination, args.revision)
    record = {
        "name": name,
        "source": f"hf:{source.value}",
        "kind": "local",
        "artifact_path": str(destination),
        "artifact_bytes": size,
        "sha256": digest,
        "provider_model": None,
        "import_required": True,
        "context_tokens": args.context,
    }
    registry.upsert(record)
    result.update({"recorded": True, "artifact": str(destination), "bytes": size, "sha256": digest, "import_required": True})
    _print(result, as_json)
    return 0


def _cmd_model_test(args: argparse.Namespace, paths: RuntimePaths, endpoints: ServiceEndpoints, registry: ModelRegistry, as_json: bool) -> int:
    _require_record(registry, args.model)
    result = _model_test(paths, endpoints, args.model, args.prompt, args.timeout)
    _print(result, as_json)
    return 0


def _cmd_model_remove(args: argparse.Namespace, paths: RuntimePaths, endpoints: ServiceEndpoints, registry: ModelRegistry, routes: RouteStore, as_json: bool) -> int:
    if args.model == "auto":
        raise ModelDockError("the stable auto model cannot be removed")
    record = registry.find(args.model)
    if record is None:
        _print(
            {"removed": False, "config_changed": False, "model": args.model, "local_artifact_deleted": False},
            as_json,
        )
        return 0
    if args.model in routes.get().get("pool", []) or routes.get().get("active") == args.model:
        raise ModelDockError("remove the model from routes before unregistering it")
    removed = registry.remove(args.model)
    changed = LiteLLMConfig(paths.config).remove(args.model) if removed else False
    result = {"removed": bool(removed), "config_changed": changed, "model": args.model, "local_artifact_deleted": False}
    if args.delete_local and record.get("artifact_path"):
        artifact = Path(str(record["artifact_path"])).resolve()
        if artifact.is_file() and paths.root.resolve() in artifact.parents:
            artifact.unlink()
            result["local_artifact_deleted"] = True
    if args.delete_local and record.get("ollama_tag"):
        ollama_delete(endpoints, str(record["ollama_tag"]))
        result["ollama_model_deleted"] = True
    _print(result, as_json)
    return 0


def _cmd_route(args: argparse.Namespace, paths: RuntimePaths, endpoints: ServiceEndpoints, registry: ModelRegistry, routes: RouteStore, as_json: bool) -> int:
    value = routes.get()
    if args.route_command == "status":
        _print(value, as_json)
        return 0
    if args.route_command == "use":
        _require_record(registry, args.model)
        value["active"] = args.model
        _print(routes.save(value), as_json)
        return 0
    if args.route_command == "add":
        _require_record(registry, args.model)
        if not args.skip_test:
            _model_test(paths, endpoints, args.model, "Reply with exactly: OK", args.timeout)
        value["pool"] = sorted(set(value.get("pool", []) + [args.model]))
        _print(routes.save(value), as_json)
        return 0
    if args.model == "auto":
        raise ModelDockError("auto is the stable route and cannot be removed from the adaptive pool")
    value["pool"] = [item for item in value.get("pool", []) if item != args.model]
    if value.get("active") == args.model:
        value["active"] = "auto"
    _print(routes.save(value), as_json)
    return 0


def _latency_summary(values: list[float]) -> dict[str, Any] | None:
    if not values:
        return None
    ordered = sorted(values)
    p95_index = min(len(ordered) - 1, max(0, ceil(len(ordered) * 0.95) - 1))
    return {
        "sample_count": len(values),
        "min_ms": round(ordered[0], 2),
        "median_ms": round(statistics.median(ordered), 2),
        "mean_ms": round(statistics.mean(ordered), 2),
        "p95_ms": round(ordered[p95_index], 2),
        "max_ms": round(ordered[-1], 2),
        "range_ms": [round(ordered[0], 2), round(ordered[-1], 2)],
    }


def _live_eval_benchmark(
    args: argparse.Namespace,
    paths: RuntimePaths,
    endpoints: ServiceEndpoints,
) -> dict[str, Any]:
    warm_samples = args.warm_samples if args.warm_samples is not None else args.samples
    cold_samples = max(0, args.cold_samples)
    if cold_samples and not args.ollama_model:
        raise ModelDockError(
            "--ollama-model is required with --cold-samples so only a named local model is unloaded"
        )
    cold: list[float] = []
    warm: list[float] = []
    errors: list[str] = []
    for _ in range(cold_samples):
        try:
            ollama_unload(endpoints, args.ollama_model)
            cold.append(
                _model_test(
                    paths,
                    endpoints,
                    args.model,
                    args.prompt,
                    args.timeout,
                    args.keep_alive,
                )["latency_ms"]
            )
        except ModelDockError as exc:
            errors.append(str(exc))
            break
    for _ in range(max(0, warm_samples)):
        try:
            warm.append(
                _model_test(
                    paths,
                    endpoints,
                    args.model,
                    args.prompt,
                    args.timeout,
                    args.keep_alive,
                )["latency_ms"]
            )
        except ModelDockError as exc:
            errors.append(str(exc))
            break
    return {
        "status": "measured" if cold or warm else "failed",
        "model": args.model,
        "cold": _latency_summary(cold),
        "warm": _latency_summary(warm),
        "keep_alive": args.keep_alive,
        "ollama_model": args.ollama_model or None,
        "prewarm_impact": {
            "status": "not_measured",
            "reason": "Use `modeldock prewarm` separately; benchmark does not add an extra model load.",
        },
        "errors": errors,
        "label": "local authenticated LiteLLM requests; cold samples unload only the named Ollama model",
    }


def _cmd_eval(args: argparse.Namespace, paths: RuntimePaths, endpoints: ServiceEndpoints, registry: ModelRegistry, as_json: bool) -> int:
    record = _require_record(registry, args.model)
    if args.samples > 1 or args.cold_samples or args.warm_samples is not None:
        result = _live_eval_benchmark(args, paths, endpoints)
    else:
        result = _model_test(paths, endpoints, args.model, args.prompt, args.timeout)
    result.update(
        {
            "hardware": _hardware(),
            "source": record.get("source"),
            "privacy_default": "local",
            "routing_contract": "auto preserved",
        }
    )
    _print(result, as_json)
    return 0


def _cmd_prewarm(args: argparse.Namespace, paths: RuntimePaths, endpoints: ServiceEndpoints, registry: ModelRegistry, routes: RouteStore, as_json: bool) -> int:
    model = args.model or routes.get().get("active", "auto")
    _require_record(registry, model)
    response, latency_ms = chat(
        endpoints,
        paths,
        model,
        "Reply with exactly: OK",
        timeout=args.timeout,
        keep_alive=args.keep_alive,
    )
    result = {
        "model": model,
        "latency_ms": latency_ms,
        "keep_alive": args.keep_alive,
        "prewarmed": bool(response.get("choices")),
    }
    _print(result, as_json)
    return 0


def _cmd_cache_clear(paths: RuntimePaths, as_json: bool) -> int:
    removed = 0
    if paths.cache.exists():
        for child in paths.cache.iterdir():
            if child.is_file():
                child.unlink()
                removed += 1
    _print({"removed_files": removed}, as_json)
    return 0


def _cmd_setup(
    args: argparse.Namespace,
    paths: RuntimePaths,
    endpoints: ServiceEndpoints,
    as_json: bool,
) -> int:
    _, result = run_setup(
        paths,
        endpoints,
        client=args.client,
        dry_run=args.dry_run,
        yes=args.yes,
        as_json=as_json,
        components=args.components,
        skip_components=args.skip_components,
    )
    _print(result, as_json)
    return 0


def _input_credential(
    args: argparse.Namespace,
    paths: RuntimePaths,
) -> ApiCredential:
    key_env = getattr(args, "key_env", None)
    key_file = getattr(args, "key_file", None)
    if key_env and key_file:
        raise ModelDockError("choose only one of --key-env or --key-file")
    if key_env:
        return discover_api_key(paths, api_key_env=key_env)
    if key_file:
        return discover_api_key(paths, api_key_file=key_file)
    if not sys.stdin.isatty():
        raise ModelDockError(
            "auth set requires --key-env, --key-file, or an interactive terminal for a secure prompt"
        )
    value = getpass.getpass("LiteLLM API key (input hidden): ").strip()
    if not value:
        raise ModelDockError("no API key was provided")
    return ApiCredential(value, "interactive prompt", "api_key", "interactive prompt")


def _kickstart_managed_litellm(paths: RuntimePaths) -> None:
    if not is_managed_runtime(paths):
        raise ModelDockError(
            "the selected key is not owned by a ModelDock-managed launchd runtime; "
            "refusing to restart an external service"
        )
    label = "local.litellm.router"
    domain = f"gui/{os.getuid()}/{label}"
    completed = subprocess.run(
        ["launchctl", "kickstart", "-k", domain],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise ModelDockError("could not restart the managed LiteLLM launchd service")


def _cmd_auth_set(
    args: argparse.Namespace,
    paths: RuntimePaths,
    endpoints: ServiceEndpoints,
    as_json: bool,
) -> int:
    credential = _input_credential(args, paths)
    models = lite_models(endpoints, paths, credential=credential)
    target = args.target_env
    existing = runtime_key_value(paths, target)
    if existing is not None and existing != credential.value:
        raise ModelDockError(
            f"{target} already exists in the runtime; use `modeldock auth replace --yes` "
            "for an explicit replacement"
        )
    stored = write_runtime_key(paths, target, credential.value, replace=False)
    result = {
        "status": "unchanged" if not stored["changed"] else "configured",
        "target": target,
        "source": credential.source,
        "key_type": credential.kind,
        "model_count": len(models),
        "stored": stored,
        "redacted": True,
        "validated_before_write": True,
        "secret_written_to_client_config": False,
    }
    _print(result, as_json)
    return 0


def _cmd_auth_replace(
    args: argparse.Namespace,
    paths: RuntimePaths,
    endpoints: ServiceEndpoints,
    as_json: bool,
) -> int:
    if not args.yes:
        raise ModelDockError("auth replace is destructive; rerun with --yes after reviewing the target")
    if not is_managed_runtime(paths):
        raise ModelDockError(
            "auth replace is limited to a ModelDock-managed runtime; external LiteLLM keys are "
            "never replaced without an explicit external service/config workflow"
        )
    target = args.target_env
    current = runtime_key_value(paths, target)
    if current is None:
        raise ModelDockError(
            f"managed key {target} is not present in {paths.env_file}; refusing to guess or replace an external key"
        )
    credential = _input_credential(args, paths)
    if target != "LITELLM_MASTER_KEY":
        models = lite_models(endpoints, paths, credential=credential)
        stored = write_runtime_key(paths, target, credential.value, replace=True)
        result = {
            "status": "unchanged" if not stored["changed"] else "replaced",
            "target": target,
            "source": credential.source,
            "model_count": len(models),
            "stored": stored,
            "validated_before_write": True,
            "service_restarted": False,
            "redacted": True,
        }
        _print(result, as_json)
        return 0

    stored = write_runtime_key(paths, target, credential.value, replace=True)
    try:
        _kickstart_managed_litellm(paths)
        models = lite_models(endpoints, paths, credential=credential)
    except ModelDockError:
        restore_runtime_backup(paths, stored.get("backup"))
        try:
            _kickstart_managed_litellm(paths)
        except ModelDockError:
            pass
        raise
    result = {
        "status": "replaced",
        "target": target,
        "source": credential.source,
        "model_count": len(models),
        "stored": stored,
        "validated_before_write": False,
        "validated_after_restart": True,
        "service_restarted": True,
        "redacted": True,
    }
    _print(result, as_json)
    return 0


def _cmd_auth_status(
    paths: RuntimePaths,
    endpoints: ServiceEndpoints,
    as_json: bool,
) -> int:
    _print(auth_status(endpoints, paths), as_json)
    return 0


def _cmd_config_client(
    args: argparse.Namespace,
    paths: RuntimePaths,
    endpoints: ServiceEndpoints,
    as_json: bool,
) -> int:
    client = getattr(args, "client_name", None) or getattr(args, "config_name", None)
    configure_all = client == "all" or getattr(args, "configure_all", False)
    if configure_all:
        clients = ["opencode", "hermes", "claude", "cline"]
    else:
        clients = [client]
    explicit_config = getattr(args, "config_path", None)
    explicit_litellm = getattr(args, "litellm_path", None)
    nested_path = getattr(args, "path", None)
    litellm_path = (
        Path(explicit_config).expanduser()
        if explicit_config
        else Path(explicit_litellm).expanduser()
        if explicit_litellm
        else Path(nested_path).expanduser()
        if client == "litellm" and nested_path
        else paths.config
    )
    if client == "litellm":
        try:
            result = LiteLLMConfig(litellm_path).configure_modeldock(dry_run=args.dry_run)
        except ModelDockError as exc:
            if "does not exist" not in str(exc):
                raise
            result = {
                "client": "litellm",
                "status": "blocked",
                "path": str(litellm_path),
                "changed": [],
                "written": False,
                "dry_run": args.dry_run,
                "preserved_unrelated_config": True,
                "reason": str(exc),
                "remediation": (
                    "run `modeldock setup --dry-run` to plan the missing stack, or "
                    "rerun with `--config PATH` for an existing LiteLLM config"
                ),
            }
        result["authentication"] = credential_metadata(
            paths,
            api_key_env=getattr(args, "api_key_env", None),
            api_key_file=getattr(args, "api_key_file", None),
        )
        result["status"] = _config_status(result)
        _print(result, as_json)
        return 0

    results: list[dict[str, Any]] = []
    for selected_client in clients:
        try:
            configured = configure_clients(
                [selected_client],
                paths=paths,
                dry_run=args.dry_run,
                opencode_path=Path(args.path).expanduser()
                if selected_client == "opencode" and getattr(args, "path", None)
                else (
                    Path(args.opencode_path).expanduser()
                    if selected_client == "opencode" and getattr(args, "opencode_path", None)
                    else None
                ),
                hermes_path=Path(args.path).expanduser()
                if selected_client == "hermes" and getattr(args, "path", None)
                else (
                    Path(args.hermes_path).expanduser()
                    if selected_client == "hermes" and getattr(args, "hermes_path", None)
                    else None
                ),
                claude_path=Path(args.path).expanduser()
                if selected_client == "claude" and getattr(args, "path", None)
                else None,
                key_env=(
                    getattr(args, "key_env", None)
                    or getattr(args, "api_key_env", None)
                    or endpoints.api_key_env
                ),
                key_file=(
                    Path(args.key_file).expanduser()
                    if getattr(args, "key_file", None)
                    else (
                        Path(args.api_key_file).expanduser()
                        if getattr(args, "api_key_file", None)
                        else endpoints.api_key_file
                    )
                ),
                yes=bool(getattr(args, "yes", False)),
                open_settings=bool(getattr(args, "open_settings", False)),
            )
            results.extend(configured["clients"])
        except ModelDockError as exc:
            if not configure_all:
                raise
            results.append(
                {
                    "client": selected_client,
                    "status": "blocked",
                    "written": False,
                    "changed": [],
                    "reason": str(exc),
                    "remediation": f"inspect the {selected_client} config and rerun after resolving the conflict",
                }
            )
    for item in results:
        item["status"] = _config_status(item)
    result = {"clients": results, "dry_run": args.dry_run}
    if configure_all:
        try:
            result["litellm"] = LiteLLMConfig(litellm_path).configure_modeldock(dry_run=args.dry_run)
        except ModelDockError as exc:
            result["litellm"] = {
                "client": "litellm",
                "status": "blocked",
                "path": str(litellm_path),
                "changed": [],
                "written": False,
                "dry_run": args.dry_run,
                "preserved_unrelated_config": True,
                "reason": str(exc),
                "remediation": (
                    "run `modeldock setup --dry-run` to plan missing components, or "
                    "rerun with `--config PATH` for an existing LiteLLM config"
                ),
            }
        result["litellm"]["status"] = _config_status(result["litellm"])
    _print(result, as_json)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="modeldock",
        description="Install, test, route, and prewarm local or optional cloud models.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument(
        "--runtime-dir",
        help="runtime state directory (default: discovered managed runtime, then ~/.modeldock)",
    )
    parser.add_argument(
        "--config",
        dest="config_path",
        help="explicit LiteLLM config path (overrides runtime discovery)",
    )
    parser.add_argument("--ollama-url", help="Ollama base URL")
    parser.add_argument("--litellm-url", help="LiteLLM base URL")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--no-color", action="store_true", help="disable colors and status glyphs")
    parser.add_argument("--api-key-env", help="read the LiteLLM key from this environment variable")
    parser.add_argument("--api-key-file", help="read the LiteLLM key from this local file")
    sub = parser.add_subparsers(
        dest="command",
        required=True,
        parser_class=_ArgumentParser,
    )
    setup = sub.add_parser("setup", help="plan or run the full local stack onboarding")
    setup.add_argument("--dry-run", action="store_true", help="show checks and planned changes without modifying anything")
    setup.add_argument("--yes", action="store_true", help="run noninteractively and approve setup changes")
    setup.add_argument("--components", "--only", dest="components", help="comma-separated components to apply")
    setup.add_argument("--skip-components", help="comma-separated components to skip")
    setup.add_argument("--litellm-api-key-env", help="use this existing key environment variable during setup")
    setup.add_argument("--litellm-api-key-file", help="use this existing key file during setup")
    setup.add_argument(
        "--client",
        choices=["all", "opencode", "hermes", "claude", "cline"],
        help="configure one client, or all supported clients, after stack setup",
    )
    setup.add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    setup.add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub.add_parser("doctor", help="check runtime, services, and credential presence")
    sub.add_parser("status", help="show service and ModelDock state")
    sub.choices["doctor"].add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub.choices["doctor"].add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub.choices["status"].add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub.choices["status"].add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    models = sub.add_parser("models", help="show the LiteLLM and local model catalogs")
    model_filter = models.add_mutually_exclusive_group()
    model_filter.add_argument("--all", action="store_true", help="show LiteLLM and local Ollama models")
    model_filter.add_argument("--local", action="store_true", help="show local Ollama/runtime models only")
    model_filter.add_argument("--cloud", action="store_true", help="show confirmed cloud-backed LiteLLM models only")
    models.add_argument("--json", dest="command_json", action="store_true", help="emit machine-readable JSON")
    models.add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    models.add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    model = sub.add_parser("model", help="manage model sources and registrations")
    model_sub = model.add_subparsers(dest="model_command", required=True)
    model_sub.add_parser("list", help="list registered and discoverable models")
    model_sub.choices["list"].add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    model_sub.choices["list"].add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    add = model_sub.add_parser("add", help="add an explicit ollama:<tag> or hf:<repo> source")
    add.add_argument("source")
    add.add_argument("--name")
    add.add_argument("--file", help="explicit Hugging Face filename")
    add.add_argument("--revision", default="main")
    add.add_argument("--context", type=int, default=8192)
    add.add_argument("--no-pull", action="store_true")
    add.add_argument("--dry-run", action="store_true")
    test = model_sub.add_parser("test", help="send a harmless completion through LiteLLM")
    test.add_argument("model")
    test.add_argument("--prompt", default="Reply with exactly: OK")
    test.add_argument("--timeout", type=float, default=120)
    test.add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    test.add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    remove = model_sub.add_parser("remove", help="unregister a model without deleting local weights")
    remove.add_argument("model")
    remove.add_argument("--delete-local", action="store_true")
    route = sub.add_parser("route", help="manage the ModelDock adaptive route state")
    route_sub = route.add_subparsers(dest="route_command", required=True)
    route_sub.add_parser("status", help="show active route and adaptive pool")
    use = route_sub.add_parser("use", help="set the active ModelDock route")
    use.add_argument("model")
    add_route = route_sub.add_parser("add", help="promote a registered model into the adaptive pool")
    add_route.add_argument("model")
    add_route.add_argument("--skip-test", action="store_true")
    add_route.add_argument("--timeout", type=float, default=120)
    remove_route = route_sub.add_parser("remove", help="remove a model from the adaptive pool")
    remove_route.add_argument("model")
    evaluate = sub.add_parser("eval", help="run a quick live compatibility and latency evaluation")
    evaluate.add_argument("model")
    evaluate.add_argument("--prompt", default="Reply with exactly: OK")
    evaluate.add_argument("--timeout", type=float, default=120)
    evaluate.add_argument("--samples", type=int, default=1, help="number of warm samples (default: 1)")
    evaluate.add_argument("--cold-samples", type=int, default=0, help="controlled cold samples; requires --ollama-model")
    evaluate.add_argument("--warm-samples", type=int, help="override the warm sample count")
    evaluate.add_argument("--ollama-model", default="", help="exact local Ollama tag to unload for cold samples")
    evaluate.add_argument("--keep-alive", default="30m", help="keep-alive label recorded with the benchmark")
    evaluate.add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    evaluate.add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    prewarm = sub.add_parser("prewarm", help="warm a model through the LiteLLM gateway")
    prewarm.add_argument("model", nargs="?")
    prewarm.add_argument("--keep-alive", default=os.environ.get("LITELLM_PREWARM_KEEP_ALIVE", "30m"))
    prewarm.add_argument("--timeout", type=float, default=120)
    prewarm.add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    prewarm.add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    cache = sub.add_parser("cache", help="manage safe local cache metadata")
    cache_sub = cache.add_subparsers(dest="cache_command", required=True)
    cache_sub.add_parser("clear", help="clear ModelDock cache files only")
    catalog = sub.add_parser("catalog", help="synchronize authenticated model catalogs")
    catalog_sub = catalog.add_subparsers(dest="catalog_command", required=True)
    sync = catalog_sub.add_parser("sync", help="add missing LiteLLM models to supported client catalogs")
    sync.add_argument(
        "--client",
        choices=["all", "opencode", "hermes", "claude", "cline"],
        default="all",
        help="client catalog to reconcile (default: all)",
    )
    sync.add_argument("--opencode-path", help="OpenCode JSON path")
    sync.add_argument("--hermes-path", help="Hermes YAML path")
    sync.add_argument("--dry-run", action="store_true", help="show changes without writing client files")
    sync.add_argument("--json", dest="command_json", action="store_true", help="emit machine-readable JSON")
    sync.add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sync.add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    client = sub.add_parser("client", help="configure supported client integrations")
    client_sub = client.add_subparsers(dest="client_command", required=True)
    configure = client_sub.add_parser("configure", help="configure clients additively and safely")
    configure_sub = configure.add_subparsers(dest="client_name", required=True)
    for client_name, help_text in {
        "opencode": "configure OpenCode for the local LiteLLM gateway",
        "hermes": "configure Hermes for the local LiteLLM gateway",
        "claude": "show safe Claude Code environment setup steps",
        "cline": "configure non-secret Cline handoff and show the one-time SecretStorage step",
        "litellm": "add ModelDock's hook and alias without replacing LiteLLM settings",
    }.items():
        client_parser = configure_sub.add_parser(client_name, help=help_text)
        client_parser.add_argument("--path", help="client config path (OpenCode JSON or Hermes YAML)")
        client_parser.add_argument("--dry-run", action="store_true", help="show changes without writing the file")
        client_parser.add_argument("--yes", action="store_true", help="approve replacing conflicting target settings")
        client_parser.add_argument("--open", dest="open_settings", action="store_true", help="open Cline settings after writing its handoff")
        client_parser.add_argument("--key-env", help="key environment variable name for Claude/Cline")
        client_parser.add_argument("--key-file", help="read the key from this local file")
        if client_name == "litellm":
            client_parser.add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
            client_parser.add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    all_clients = configure_sub.add_parser("all", help="configure supported clients additively; show the Cline SecretStorage step")
    all_clients.add_argument("--opencode-path", help="OpenCode JSON path")
    all_clients.add_argument("--hermes-path", help="Hermes YAML path")
    all_clients.add_argument("--litellm-path", help="LiteLLM YAML path")
    all_clients.add_argument("--dry-run", action="store_true", help="show changes without writing files")
    all_clients.add_argument("--yes", action="store_true", help="approve replacing conflicting target settings")
    all_clients.add_argument("--open", dest="open_settings", action="store_true", help="open Cline settings after writing its handoff")
    all_clients.add_argument("--key-env", help="key environment variable name for Claude/Cline")
    all_clients.add_argument("--key-file", help="read the key from this local file")
    config = sub.add_parser("config", help="friendly aliases for client configuration")
    config.add_argument("--all", dest="configure_all", action="store_true", help="configure all supported clients")
    config.add_argument("--opencode-path", help="OpenCode JSON path when using --all")
    config.add_argument("--hermes-path", help="Hermes YAML path when using --all")
    config.add_argument("--litellm-path", help="LiteLLM YAML path when using --all")
    config.add_argument("--config", dest="config_path", default=argparse.SUPPRESS, help="explicit LiteLLM YAML path")
    config.add_argument("--dry-run", action="store_true", help="show changes without writing files")
    config.add_argument("--yes", action="store_true", help="approve replacing conflicting target settings")
    config.add_argument("--open", dest="open_settings", action="store_true", help="open Cline settings after writing its handoff")
    config.add_argument("--key-env", help="key environment variable name for Claude/Cline")
    config.add_argument("--key-file", help="read the key from this local file")
    config_sub = config.add_subparsers(dest="config_name", required=False)
    for client_name, help_text in {
        "opencode": "configure OpenCode for the local LiteLLM gateway",
        "hermes": "configure Hermes for the local LiteLLM gateway",
        "claude": "configure Claude Code through user settings and a safe key helper",
        "cline": "configure non-secret Cline handoff and show the one-time SecretStorage step",
    }.items():
        client_parser = config_sub.add_parser(client_name, help=help_text)
        client_parser.add_argument("--path", help="client config path (OpenCode JSON or Hermes YAML)")
        client_parser.add_argument("--dry-run", action="store_true", help="show changes without writing the file")
        client_parser.add_argument("--yes", action="store_true", help="approve replacing conflicting target settings")
        client_parser.add_argument("--open", dest="open_settings", action="store_true", help="open Cline settings after writing its handoff")
        client_parser.add_argument("--key-env", help="key environment variable name for Claude/Cline")
        client_parser.add_argument("--key-file", help="read the key from this local file")
    litellm_alias = config_sub.add_parser("litellm", help="add ModelDock's hook and alias without replacing LiteLLM settings")
    litellm_alias.add_argument("--path", help="LiteLLM YAML path (default: runtime config)")
    litellm_alias.add_argument("--config", dest="config_path", default=argparse.SUPPRESS, help="explicit LiteLLM YAML path")
    litellm_alias.add_argument("--dry-run", action="store_true", help="show changes without writing the file")
    litellm_alias.add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    litellm_alias.add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    auth = sub.add_parser("auth", help="inspect LiteLLM key discovery and authentication")
    auth_sub = auth.add_subparsers(dest="auth_command", required=True)
    auth_status_parser = auth_sub.add_parser("status", help="show redacted key-source and authentication status")
    auth_status_parser.add_argument("--api-key-env", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    auth_status_parser.add_argument("--api-key-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    auth_set = auth_sub.add_parser("set", help="validate and store an existing LiteLLM key for this runtime")
    auth_set.add_argument("--key-env", help="read a pre-minted key from this environment variable")
    auth_set.add_argument("--key-file", help="read a pre-minted key from this local file")
    auth_set.add_argument(
        "--target-env",
        default="MODELDOCK_LITELLM_API_KEY",
        help="protected runtime variable to update (default: MODELDOCK_LITELLM_API_KEY)",
    )
    auth_replace = auth_sub.add_parser("replace", help="explicitly replace a managed runtime key")
    auth_replace.add_argument("--key-env", help="read a pre-minted replacement key from this environment variable")
    auth_replace.add_argument("--key-file", help="read a pre-minted replacement key from this local file")
    auth_replace.add_argument(
        "--target-env",
        choices=["MODELDOCK_LITELLM_API_KEY", "LITELLM_MASTER_KEY"],
        default="MODELDOCK_LITELLM_API_KEY",
    )
    auth_replace.add_argument("--yes", action="store_true", help="approve replacement and any managed service restart")
    auth_rotate = auth_sub.add_parser("rotate", help="explicit alias for auth replace")
    auth_rotate.add_argument("--key-env", help="read a pre-minted replacement key from this environment variable")
    auth_rotate.add_argument("--key-file", help="read a pre-minted replacement key from this local file")
    auth_rotate.add_argument(
        "--target-env",
        choices=["MODELDOCK_LITELLM_API_KEY", "LITELLM_MASTER_KEY"],
        default="MODELDOCK_LITELLM_API_KEY",
    )
    auth_rotate.add_argument("--yes", action="store_true", help="approve replacement and any managed service restart")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(_normalize_argv(argv))
    global _NO_COLOR
    _NO_COLOR = bool(args.no_color)
    paths = resolve_runtime_paths(args.runtime_dir, getattr(args, "config_path", None))
    configured_endpoints = ServiceEndpoints.from_env()
    setup_key_env = getattr(args, "litellm_api_key_env", None)
    setup_key_file = getattr(args, "litellm_api_key_file", None)
    selected_key_env = setup_key_env or args.api_key_env or configured_endpoints.api_key_env
    selected_key_file = setup_key_file or args.api_key_file or configured_endpoints.api_key_file
    if selected_key_env and selected_key_file:
        parser.error("choose only one of --api-key-env/--api-key-file or --litellm-api-key-env/--litellm-api-key-file")
    endpoints = ServiceEndpoints(
        ollama=args.ollama_url.rstrip("/") if args.ollama_url else configured_endpoints.ollama,
        litellm=args.litellm_url.rstrip("/") if args.litellm_url else configured_endpoints.litellm,
        api_key_env=selected_key_env,
        api_key_file=selected_key_file,
    )
    registry = ModelRegistry(paths)
    routes = RouteStore(paths)
    output_json = args.json or getattr(args, "command_json", False)
    try:
        if args.command == "setup":
            return _cmd_setup(args, paths, endpoints, output_json)
        if args.command == "doctor":
            return _cmd_doctor(paths, endpoints, output_json)
        if args.command == "status":
            return _cmd_status(paths, endpoints, registry, routes, output_json)
        if args.command == "models":
            return _cmd_models(args, paths, endpoints, registry, output_json)
        if args.command == "model":
            if args.model_command == "list":
                return _cmd_model_list(paths, endpoints, registry, output_json)
            if args.model_command == "add":
                return _cmd_model_add(args, paths, endpoints, registry, output_json)
            if args.model_command == "test":
                return _cmd_model_test(args, paths, endpoints, registry, output_json)
            return _cmd_model_remove(args, paths, endpoints, registry, routes, output_json)
        if args.command == "route":
            return _cmd_route(args, paths, endpoints, registry, routes, output_json)
        if args.command == "eval":
            return _cmd_eval(args, paths, endpoints, registry, output_json)
        if args.command == "prewarm":
            return _cmd_prewarm(args, paths, endpoints, registry, routes, output_json)
        if args.command == "client":
            if args.client_command == "configure":
                return _cmd_config_client(args, paths, endpoints, output_json)
        if args.command == "config":
            if not args.configure_all and not args.config_name:
                parser.error("config requires a client name or --all")
            return _cmd_config_client(args, paths, endpoints, output_json)
        if args.command == "catalog":
            if args.catalog_command == "sync":
                return _cmd_catalog_sync(args, paths, endpoints, output_json)
            parser.error("catalog requires a subcommand")
        if args.command == "auth":
            if args.auth_command == "status":
                return _cmd_auth_status(paths, endpoints, output_json)
            if args.auth_command == "set":
                return _cmd_auth_set(args, paths, endpoints, output_json)
            if args.auth_command in {"replace", "rotate"}:
                return _cmd_auth_replace(args, paths, endpoints, output_json)
            parser.error("auth requires a subcommand")
        if args.command == "cache":
            return _cmd_cache_clear(paths, output_json)
        parser.error("unsupported command")
    except ModelDockError as exc:
        print(f"modeldock: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("modeldock: interrupted", file=sys.stderr)
        return 130
