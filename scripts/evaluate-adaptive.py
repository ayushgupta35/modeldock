#!/usr/bin/env python3
"""Reproducibly compare the offline baseline and adaptive policy layer.

The default run never contacts LiteLLM, Ollama, OpenRouter, or PostgreSQL.
Use --live-warm-samples to measure the local authenticated warm path. An
explicit --live-cold-samples run unloads only the named Ollama model through
Ollama's keep_alive=0 request, then measures the next LiteLLM request. The key
is read from the environment or an ignored runtime .env and is never printed.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from adaptive_policy import (  # noqa: E402
    AdaptivePolicy,
    ContextOptimizer,
    HardwareSnapshot,
    PrefixCache,
    ResidencySnapshot,
    _deduplicate_mappings,
    _messages_text,
)


def _estimate_tokens(chars: int) -> int:
    """Conservative English/code estimate; provider tokenizers remain authoritative."""

    return math.ceil(chars / 4)


def _commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(SCRIPT_DIR.parent), "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _runtime_key(runtime_dir: Path) -> str:
    if os.environ.get("LITELLM_MASTER_KEY"):
        return os.environ["LITELLM_MASTER_KEY"]
    env_file = runtime_dir / ".env"
    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("LITELLM_MASTER_KEY="):
                return line.partition("=")[2]
    except OSError:
        pass
    return ""


def _fixture() -> dict[str, Any]:
    repeated_tool_output = (
        "Files inspected: src/router.py, src/cache.py, tests/test_router.py\n"
        "No credentials or model files are present in the worktree."
    )
    stale_context = (
        "Historical repository scan output: "
        + ("unchanged generated metadata and old tool output. " * 760)
    )
    return {
        "name": "duplicated_tool_output",
        "model": "auto",
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a coding agent. Preserve decisions, never expose secrets, "
                    "and return a concise implementation summary."
                ),
            },
            {"role": "user", "content": stale_context},
            {"role": "tool", "tool_call_id": "scan-1", "content": repeated_tool_output},
            {"role": "tool", "tool_call_id": "scan-1", "content": repeated_tool_output},
            {
                "role": "assistant",
                "content": "Decision: keep the client-facing auto contract and preserve the API boundary.",
            },
            {
                "role": "user",
                "content": (
                    "Implement the routing change in scripts/adaptive_policy.py and add "
                    "tests/test_adaptive_policy.py. Do not change credentials."
                ),
            },
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a repository file",
                    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a repository file",
                    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
                },
            },
        ],
    }


def _fixture_corpus() -> list[dict[str, Any]]:
    duplicate = _fixture()
    return [
        duplicate,
        {
            "name": "simple_question",
            "model": "auto",
            "messages": [
                {"role": "system", "content": "Answer briefly and preserve privacy."},
                {"role": "user", "content": "What command lists local models?"},
            ],
            "tools": [],
        },
        {
            "name": "repeated_file_context",
            "model": "auto",
            "messages": [
                {"role": "system", "content": "You are a coding agent."},
                {"role": "user", "content": "src/app.py contains the request handler."},
                {"role": "user", "content": "src/app.py contains the request handler."},
                {"role": "user", "content": "tests/test_app.py covers the request handler."},
                {"role": "user", "content": "Implement the smallest safe change."},
            ],
            "tools": [],
        },
        {
            "name": "long_stale_conversation",
            "model": "auto",
            "messages": [
                {"role": "system", "content": "Keep the latest decision and never expose secrets."},
                {
                    "role": "user",
                    "content": "Old repository status: generated files unchanged. " * 480,
                },
                {"role": "assistant", "content": "Acknowledged the historical status."},
                {"role": "user", "content": "The current task is to improve CLI output."},
            ],
            "tools": [],
        },
        {
            "name": "tool_schema_repetition",
            "model": "auto",
            "messages": [
                {"role": "system", "content": "Use tools only when needed."},
                {"role": "user", "content": "Inspect the current test failure."},
            ],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": "read_file",
                        "description": "Read a repository file",
                        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
                    },
                }
            ]
            * 4,
        },
    ]


def _metric(before: int, after: int) -> dict[str, Any]:
    reduction = max(0, before - after)
    return {
        "before": before,
        "after": after,
        "reduction": reduction,
        "reduction_percent": round((reduction / before) * 100, 2) if before else 0.0,
    }


def _latency_summary(values: list[float]) -> dict[str, Any] | None:
    if not values:
        return None
    ordered = sorted(values)
    p95_index = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * 0.95) - 1))
    return {
        "sample_count": len(values),
        "min": round(ordered[0], 2),
        "median": round(statistics.median(ordered), 2),
        "mean": round(statistics.mean(ordered), 2),
        "p95": round(ordered[p95_index], 2),
        "max": round(ordered[-1], 2),
        "range": [round(ordered[0], 2), round(ordered[-1], 2)],
    }


def _live_warm_samples(runtime_dir: Path, model: str, samples: int) -> dict[str, Any]:
    key = _runtime_key(runtime_dir)
    if not key:
        return {"status": "unavailable", "reason": "LITELLM_MASTER_KEY is not available"}

    payload = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
            "max_tokens": 1,
            "temperature": 0,
            "stream": False,
        }
    ).encode("utf-8")
    request_times: list[float] = []
    errors: list[str] = []
    url = os.environ.get("LITELLM_BASE_URL", "http://127.0.0.1:4000").rstrip("/")
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    for _ in range(max(1, samples)):
        request = urllib.request.Request(
            url + "/v1/chat/completions",
            data=payload,
            headers=headers,
            method="POST",
        )
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                body = json.load(response)
            if not body.get("choices"):
                raise ValueError("response contained no choices")
            request_times.append((time.perf_counter() - started) * 1000)
        except (OSError, ValueError, urllib.error.URLError) as exc:
            errors.append(type(exc).__name__)

    if not request_times:
        return {"status": "failed", "errors": errors}
    return {
        "status": "measured",
        "sample_count": len(request_times),
        "latency_ms": _latency_summary(request_times),
        "errors": errors,
        "label": "warm authenticated LiteLLM request; not a cold-load benchmark",
    }


def _json_request(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 120,
) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = json.load(response)
    if not isinstance(body, dict):
        raise ValueError("response was not an object")
    return body


def _ollama_loaded_models(ollama_url: str) -> list[str]:
    with urllib.request.urlopen(ollama_url.rstrip("/") + "/api/ps", timeout=10) as response:
        body = json.load(response)
    return [
        item.get("name", "")
        for item in body.get("models", [])
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ]


def _unload_ollama_model(ollama_url: str, ollama_model: str) -> None:
    _json_request(
        ollama_url.rstrip("/") + "/api/generate",
        {
            "model": ollama_model,
            "prompt": "",
            "stream": False,
            "keep_alive": 0,
            "options": {"num_predict": 1},
        },
        timeout=180,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if ollama_model not in _ollama_loaded_models(ollama_url):
            return
        time.sleep(0.5)
    raise TimeoutError("Ollama model remained resident after keep_alive=0")


def _timed_live_request(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
) -> float:
    started = time.perf_counter()
    body = _json_request(url, payload, headers=headers, timeout=180)
    if not body.get("choices"):
        raise ValueError("response contained no choices")
    return (time.perf_counter() - started) * 1000


def _live_cold_warm_samples(
    runtime_dir: Path,
    model: str,
    ollama_model: str,
    cold_samples: int,
    warm_samples: int,
    prewarm_samples: int,
    keep_alive: str,
    context_tokens: int | None,
) -> dict[str, Any]:
    key = _runtime_key(runtime_dir)
    if not key:
        return {"status": "unavailable", "reason": "LITELLM_MASTER_KEY is not available"}
    if not ollama_model:
        return {
            "status": "unavailable",
            "reason": "--live-ollama-model is required for a controlled unload",
        }

    litellm_url = os.environ.get("LITELLM_BASE_URL", "http://127.0.0.1:4000").rstrip("/")
    ollama_url = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    headers = {"Authorization": f"Bearer {key}"}
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
        "max_tokens": 1,
        "temperature": 0,
        "stream": False,
        "keep_alive": keep_alive,
    }
    cold_times: list[float] = []
    warm_times: list[float] = []
    prewarm_request_times: list[float] = []
    prewarm_followup_times: list[float] = []
    errors: list[str] = []
    for _ in range(max(1, cold_samples)):
        try:
            _unload_ollama_model(ollama_url, ollama_model)
            cold_times.append(
                _timed_live_request(
                    litellm_url + "/v1/chat/completions",
                    headers,
                    payload,
                )
            )
        except (OSError, ValueError, TimeoutError, urllib.error.URLError) as exc:
            errors.append(type(exc).__name__)
            break
    for _ in range(max(0, warm_samples)):
        try:
            warm_times.append(
                _timed_live_request(
                    litellm_url + "/v1/chat/completions",
                    headers,
                    payload,
                )
            )
        except (OSError, ValueError, TimeoutError, urllib.error.URLError) as exc:
            errors.append(type(exc).__name__)
            break
    for _ in range(max(0, prewarm_samples)):
        try:
            _unload_ollama_model(ollama_url, ollama_model)
            prewarm_request_times.append(
                _timed_live_request(
                    litellm_url + "/v1/chat/completions",
                    headers,
                    payload,
                )
            )
            prewarm_followup_times.append(
                _timed_live_request(
                    litellm_url + "/v1/chat/completions",
                    headers,
                    payload,
                )
            )
        except (OSError, ValueError, TimeoutError, urllib.error.URLError) as exc:
            errors.append(type(exc).__name__)
            break

    if not cold_times and not warm_times and not prewarm_request_times:
        return {"status": "failed", "errors": errors}

    def summary(values: list[float]) -> dict[str, Any] | None:
        if not values:
            return None
        ordered = sorted(values)
        return _latency_summary(values)

    try:
        resident_after = ollama_model in _ollama_loaded_models(ollama_url)
    except (OSError, ValueError, urllib.error.URLError):
        resident_after = None
    return {
        "status": "measured",
        "model": model,
        "ollama_model": ollama_model,
        "context_tokens": context_tokens if context_tokens is not None else "not supplied",
        "keep_alive": keep_alive,
        "cold": summary(cold_times),
        "warm": summary(warm_times),
        "prewarm_impact": {
            "status": "measured" if prewarm_followup_times else "not_requested",
            "prewarm_request": summary(prewarm_request_times),
            "followup_after_prewarm": summary(prewarm_followup_times),
            "comparison": "follow-up latency after an explicit prewarm request; compare with cold summary",
        },
        "resident_after_samples": resident_after,
        "errors": errors,
        "label": "controlled local measurement; cold samples unload only the named Ollama model",
    }


def _evaluate_single_fixture(args: argparse.Namespace, fixture: dict[str, Any]) -> dict[str, Any]:
    baseline_messages = fixture["messages"]
    baseline_tools = fixture["tools"]
    baseline_chars = len(_messages_text(baseline_messages))
    baseline_tool_chars = sum(len(json.dumps(tool, sort_keys=True)) for tool in baseline_tools)
    optimizer = ContextOptimizer(budget_tokens=args.context_tokens)
    optimized_messages, compacted = optimizer.compact(baseline_messages)
    optimized_chars = len(_messages_text(optimized_messages))
    optimized_tools = _deduplicate_mappings(baseline_tools)
    optimized_tool_chars = sum(len(json.dumps(tool, sort_keys=True)) for tool in optimized_tools)
    duplicate_messages_removed = len(baseline_messages) - len(optimizer.deduplicate(baseline_messages))
    duplicate_tools_removed = len(baseline_tools) - len(optimized_tools)

    normal_hardware = HardwareSnapshot(16 * 1024**3, 4 * 1024**3, "normal", "evaluation fixture")
    critical_hardware = HardwareSnapshot(16 * 1024**3, 1 * 1024**3, "critical", "evaluation fixture")
    residency = ResidencySnapshot((), "evaluation fixture")
    policy = AdaptivePolicy(
        config_path=args.config,
        state_path=None,
        hardware_probe=lambda: normal_hardware,
        residency_probe=lambda: residency,
        cache=PrefixCache(mode="memory"),
    )
    normal_decision = policy.decide(fixture, hardware=normal_hardware, residency=residency)
    with _temporary_env(
        {
            "LITELLM_ADAPTIVE_ALLOW_CLOUD": "1",
            "LITELLM_ADAPTIVE_DEFAULT_PRIVACY": "standard",
        }
    ):
        pressure_decision = policy.decide(fixture, hardware=critical_hardware, residency=residency)
    with _temporary_env({"LITELLM_ADAPTIVE_ALLOW_CLOUD": "0"}):
        local_decision = policy.decide(
            {**fixture, "adaptive_privacy": "local"},
            hardware=critical_hardware,
            residency=residency,
        )

    prewarm_plan = policy.prewarm_plan(
        os.environ.get("OLLAMA_MODEL", "configured-local-model"),
        hardware=normal_hardware,
        residency=residency,
    )
    before_tokens = _estimate_tokens(baseline_chars + baseline_tool_chars)
    after_tokens = _estimate_tokens(optimized_chars + optimized_tool_chars)
    token_savings = before_tokens - after_tokens
    result: dict[str, Any] = {
        "status": "measured",
        "run_at_utc": datetime.now(timezone.utc).isoformat(),
        "commit": _commit(),
        "hardware": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "fixture_total_memory_gib": 16,
        },
        "methodology": {
            "sample_count": 1,
            "fixture": fixture.get("name", "fixture"),
            "token_estimate": "ceil(characters / 4); estimate only, not a provider tokenizer result",
            "baseline": "same fixture with no adaptive deduplication or compaction",
            "adaptive": "ContextOptimizer plus policy decisions; no provider call in the default run",
            "latency": "not measured offline; optional live mode measures warm authenticated requests only",
        },
        "context": {
            "input_characters": _metric(baseline_chars, optimized_chars),
            "estimated_input_tokens": _metric(before_tokens, after_tokens),
            "tool_schema_characters": _metric(baseline_tool_chars, optimized_tool_chars),
            "duplicate_messages_removed": duplicate_messages_removed,
            "duplicate_tool_entries_removed": duplicate_tools_removed,
            "compacted": compacted,
        },
        "routing": {
            "normal_memory": normal_decision.as_dict(),
            "critical_memory_cloud_opt_in": pressure_decision.as_dict(),
            "critical_memory_local_privacy": local_decision.as_dict(),
        },
        "prewarm": {
            "plan": prewarm_plan,
            "cold_request_latency_ms": None,
            "cold_latency_note": "optional live mode unloads only the explicitly named Ollama model",
        },
        "savings": {
            "estimated_input_tokens_saved": token_savings,
            "projected_cost_formula": "estimated_input_tokens_saved / 1_000_000 * input_rate_usd_per_million",
            "projected_cost_usd": (
                round(token_savings / 1_000_000 * args.input_rate_per_million, 6)
                if args.input_rate_per_million is not None
                else None
            ),
            "input_rate_usd_per_million": args.input_rate_per_million,
            "rate_label": (
                "user-supplied scenario rate; not LiteLLM billing data"
                if args.input_rate_per_million is not None
                else "not supplied"
            ),
        },
    }
    return result


def evaluate(args: argparse.Namespace) -> dict[str, Any]:
    corpus = _fixture_corpus()
    sample_count = max(1, args.samples)
    selected = [corpus[index % len(corpus)] for index in range(sample_count)]
    runs = [_evaluate_single_fixture(args, fixture) for fixture in selected]

    def aggregate(field: str) -> dict[str, Any]:
        before = sum(run["context"][field]["before"] for run in runs)
        after = sum(run["context"][field]["after"] for run in runs)
        return _metric(before, after)

    result = runs[0]
    result["run_at_utc"] = datetime.now(timezone.utc).isoformat()
    result["methodology"] = {
        **result["methodology"],
        "sample_count": sample_count,
        "fixtures": [fixture["name"] for fixture in selected],
        "aggregate": "sum of deterministic fixture inputs; reductions are estimates where labeled",
    }
    result["context"] = {
        "input_characters": aggregate("input_characters"),
        "estimated_input_tokens": aggregate("estimated_input_tokens"),
        "tool_schema_characters": aggregate("tool_schema_characters"),
        "duplicate_messages_removed": sum(
            run["context"]["duplicate_messages_removed"] for run in runs
        ),
        "duplicate_tool_entries_removed": sum(
            run["context"]["duplicate_tool_entries_removed"] for run in runs
        ),
        "compacted_samples": sum(1 for run in runs if run["context"]["compacted"]),
        "fixture_breakdown": [
            {
                "fixture": run["methodology"]["fixture"],
                "input_characters": run["context"]["input_characters"],
                "estimated_input_tokens": run["context"]["estimated_input_tokens"],
                "tool_schema_characters": run["context"]["tool_schema_characters"],
                "duplicate_messages_removed": run["context"]["duplicate_messages_removed"],
                "duplicate_tool_entries_removed": run["context"]["duplicate_tool_entries_removed"],
                "compacted": run["context"]["compacted"],
            }
            for run in runs
        ],
    }
    token_savings = result["context"]["estimated_input_tokens"]["reduction"]
    result["savings"] = {
        "estimated_input_tokens_saved": token_savings,
        "projected_cost_formula": "estimated_input_tokens_saved / 1_000_000 * input_rate_usd_per_million",
        "projected_cost_usd": (
            round(token_savings / 1_000_000 * args.input_rate_per_million, 6)
            if args.input_rate_per_million is not None
            else None
        ),
        "input_rate_usd_per_million": args.input_rate_per_million,
        "rate_label": (
            "user-supplied scenario rate; not LiteLLM billing data"
            if args.input_rate_per_million is not None
            else "not supplied"
        ),
    }
    if args.live_warm_samples:
        result["live"] = _live_warm_samples(
            Path(args.runtime_dir),
            args.live_model,
            args.live_warm_samples,
        )
    if args.live_cold_samples:
        result["live_cold_warm"] = _live_cold_warm_samples(
            Path(args.runtime_dir),
            args.live_model,
            args.live_ollama_model,
            args.live_cold_samples,
            args.live_warm_samples,
            args.live_prewarm_samples,
            args.live_keep_alive,
            args.live_context_tokens,
        )
    return result


class _temporary_env:
    def __init__(self, values: dict[str, str]):
        self.values = values
        self.previous: dict[str, str | None] = {}

    def __enter__(self):
        for key, value in self.values.items():
            self.previous[key] = os.environ.get(key)
            os.environ[key] = value

    def __exit__(self, *_: object) -> None:
        for key, previous in self.previous.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    root = SCRIPT_DIR.parent
    parser.add_argument("--config", default=str(root / ".runtime" / "config.yaml"))
    parser.add_argument("--runtime-dir", default=str(root / ".runtime"))
    parser.add_argument("--context-tokens", type=int, default=8192)
    parser.add_argument(
        "--samples",
        type=int,
        default=5,
        help="number of deterministic fixture samples; fixtures repeat cyclically",
    )
    parser.add_argument(
        "--input-rate-per-million",
        type=float,
        default=None,
        help="optional scenario rate in USD per million input tokens; never read from LiteLLM",
    )
    parser.add_argument("--live-warm-samples", type=int, default=0)
    parser.add_argument(
        "--live-prewarm-samples",
        type=int,
        default=0,
        help="opt-in unload, prewarm, and follow-up samples for prewarm impact",
    )
    parser.add_argument("--live-model", default="auto")
    parser.add_argument(
        "--live-cold-samples",
        type=int,
        default=0,
        help="opt-in controlled cold samples; unloads only --live-ollama-model",
    )
    parser.add_argument(
        "--live-ollama-model",
        default="",
        help="exact Ollama tag to unload before each cold sample",
    )
    parser.add_argument(
        "--live-keep-alive",
        default="30m",
        help="keep_alive sent to the LiteLLM request during live samples",
    )
    parser.add_argument(
        "--live-context-tokens",
        type=int,
        default=None,
        help="context size to record for the live measurement",
    )
    parser.add_argument("--output", help="optional JSON output path; stdout is always emitted")
    args = parser.parse_args()
    result = evaluate(args)
    rendered = json.dumps(result, indent=2, sort_keys=True)
    print(rendered)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
