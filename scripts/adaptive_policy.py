#!/usr/bin/env python3
"""Local-first routing, prompt-prefix stabilization, and context shaping.

This module intentionally owns policy only. LiteLLM remains responsible for
proxying, provider retries, usage records, token accounting, and cost data.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

try:
    from litellm.integrations.custom_logger import CustomLogger
except ImportError:  # Tests and the standalone CLI do not require LiteLLM.
    class CustomLogger:  # type: ignore[no-redef]
        pass


VOLATILE_KEYS = frozenset(
    {
        "request_id",
        "trace_id",
        "turn_id",
        "timestamp",
        "created_at",
        "updated_at",
        "nonce",
    }
)
DECISION_MARKERS = re.compile(
    r"\b(decided|decision|implemented|changed|fix(?:ed)?|todo|requirement|constraint|"
    r"architecture|contract|regression|must not|do not)\b",
    re.IGNORECASE,
)
CODE_MARKERS = re.compile(
    r"```|(?:^|[\s`])(?:/|\.{0,2}/)?[\w.-]+/[\w./-]+\.(?:py|js|ts|tsx|go|rs|java|rb|sh|yaml|yml|json|md)\b",
    re.IGNORECASE | re.MULTILINE,
)


def _truthy(value: object, default: bool = False) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _object_dict(value: Any) -> dict[str, Any]:
    slots = getattr(value, "__slots__", ())
    return {name: getattr(value, name) for name in slots}


def _strip_volatile(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _strip_volatile(item)
            for key, item in sorted(value.items(), key=lambda item: str(item[0]))
            if str(key) not in VOLATILE_KEYS
        }
    if isinstance(value, list):
        return [_strip_volatile(item) for item in value]
    return value


def _deduplicate_mappings(items: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        normalized = _strip_volatile(item)
        key = _canonical(normalized)
        if key in seen:
            continue
        seen.add(key)
        result.append(normalized)
    return result


def _message_text(message: Mapping[str, Any]) -> str:
    content = message.get("content", "")
    if isinstance(content, str):
        return content
    return _canonical(content)


def _messages_text(messages: Iterable[Mapping[str, Any]]) -> str:
    return "\n".join(_message_text(message) for message in messages)


class HardwareSnapshot:
    __slots__ = ("total_bytes", "available_bytes", "pressure", "source")

    def __init__(self, total_bytes: int, available_bytes: int, pressure: str, source: str = "unknown"):
        self.total_bytes = total_bytes
        self.available_bytes = available_bytes
        self.pressure = pressure
        self.source = source

    @property
    def available_ratio(self) -> float:
        if self.total_bytes <= 0:
            return 0.0
        return self.available_bytes / self.total_bytes


class ResidencySnapshot:
    __slots__ = ("loaded_models", "source")

    def __init__(self, loaded_models: Iterable[str] = (), source: str = "unavailable"):
        self.loaded_models = tuple(loaded_models)
        self.source = source

    def contains(self, model: str) -> bool:
        return model in self.loaded_models


class RequestProfile:
    __slots__ = ("complexity", "score", "chars", "message_count", "tool_count", "has_code", "privacy")

    def __init__(
        self,
        complexity: str,
        score: int,
        chars: int,
        message_count: int,
        tool_count: int,
        has_code: bool,
        privacy: str,
    ):
        self.complexity = complexity
        self.score = score
        self.chars = chars
        self.message_count = message_count
        self.tool_count = tool_count
        self.has_code = has_code
        self.privacy = privacy


class RouteDecision:
    __slots__ = ("model", "original_model", "route_kind", "reason", "profile", "hardware", "residency")

    def __init__(
        self,
        model: str,
        original_model: str,
        route_kind: str,
        reason: Iterable[str],
        profile: RequestProfile,
        hardware: HardwareSnapshot,
        residency: ResidencySnapshot,
    ):
        self.model = model
        self.original_model = original_model
        self.route_kind = route_kind
        self.reason = tuple(reason)
        self.profile = profile
        self.hardware = hardware
        self.residency = residency

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "original_model": self.original_model,
            "route_kind": self.route_kind,
            "reason": self.reason,
            "profile": _object_dict(self.profile),
            "hardware": _object_dict(self.hardware),
            "residency": _object_dict(self.residency),
        }


class PrefixCache:
    """A process-local cache of normalized reusable prefixes.

    The default mode stores canonical prefix objects only in memory. The
    metadata mode stores hashes and timestamps, never prompt content. The
    cache is scoped by namespace and is invalidated when its policy version
    changes. It never writes request bodies, tokens, or responses to disk.
    """

    def __init__(self, mode: str = "memory", ttl_seconds: int = 1800, max_entries: int = 64):
        self.mode = mode
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._entries: dict[str, tuple[float, Any]] = {}
        self._namespaces: dict[str, str] = {}

    def invalidate(self, namespace: str | None = None) -> None:
        if namespace is None:
            self._entries.clear()
            self._namespaces.clear()
            return
        prefix = namespace + ":"
        self._entries = {
            key: value for key, value in self._entries.items() if not key.startswith(prefix)
        }
        self._namespaces.pop(namespace, None)

    def prepare(
        self,
        namespace: str,
        system_messages: list[Mapping[str, Any]],
        tools: list[Mapping[str, Any]],
        policy_version: str,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool, str]:
        if self.mode == "off":
            return [dict(item) for item in system_messages], [dict(item) for item in tools], False, ""

        if self._namespaces.get(namespace) != policy_version:
            self.invalidate(namespace)
            self._namespaces[namespace] = policy_version

        normalized_system = [_strip_volatile(item) for item in system_messages]
        normalized_tools = _deduplicate_mappings(tools)
        key_material = {"system": normalized_system, "tools": normalized_tools}
        prefix_hash = hashlib.sha256(_canonical(key_material).encode("utf-8")).hexdigest()
        key = f"{namespace}:{prefix_hash}"
        now = time.time()
        entry = self._entries.get(key)
        if entry and now - entry[0] <= self.ttl_seconds:
            cached = entry[1]
            if cached.get("metadata_only"):
                return copy.deepcopy(normalized_system), copy.deepcopy(normalized_tools), True, prefix_hash
            return copy.deepcopy(cached["system"]), copy.deepcopy(cached["tools"]), True, prefix_hash

        value = (
            {"metadata_only": True}
            if self.mode == "metadata"
            else {"system": normalized_system, "tools": normalized_tools}
        )
        self._entries[key] = (now, value)
        if len(self._entries) > self.max_entries:
            oldest = min(self._entries, key=lambda item: self._entries[item][0])
            self._entries.pop(oldest, None)
        return copy.deepcopy(normalized_system), copy.deepcopy(normalized_tools), False, prefix_hash


class ContextOptimizer:
    """Deduplicate repeated tool output and compact stale, unprotected turns."""

    def __init__(self, budget_tokens: int = 8192) -> None:
        self.budget_tokens = max(1024, budget_tokens)

    @property
    def budget_chars(self) -> int:
        # A conservative approximation; LiteLLM/Ollama remain authoritative for
        # actual tokenization and context errors.
        return self.budget_tokens * 4

    @staticmethod
    def deduplicate(messages: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        seen_tool_output: set[str] = set()
        for message in messages:
            item = dict(message)
            role = str(item.get("role", ""))
            if role == "tool":
                key = _canonical(
                    {
                        "tool_call_id": item.get("tool_call_id"),
                        "name": item.get("name"),
                        "content": item.get("content"),
                    }
                )
                if key in seen_tool_output:
                    continue
                seen_tool_output.add(key)
            result.append(item)
        return result

    @staticmethod
    def _protected(message: Mapping[str, Any], index: int, total: int) -> bool:
        role = str(message.get("role", ""))
        text = _message_text(message)
        if role in {"system", "developer"}:
            return True
        if role == "tool":
            return True
        if index >= max(0, total - 3):
            return True
        if message.get("tool_calls") or message.get("function_call"):
            return True
        return bool(DECISION_MARKERS.search(text) or CODE_MARKERS.search(text))

    def compact(self, messages: list[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
        messages = self.deduplicate(list(messages))
        total_chars = len(_messages_text(messages))
        if total_chars <= self.budget_chars:
            return messages, False

        total = len(messages)
        kept: list[dict[str, Any]] = []
        omitted = 0
        marker_inserted = False
        for index, message in enumerate(messages):
            if self._protected(message, index, total):
                kept.append(dict(message))
            else:
                omitted += 1
                if not marker_inserted:
                    kept.append(
                        {
                            "role": "system",
                            "content": (
                                "[Earlier conversation context was compacted by the local "
                                "policy layer. Decisions, code changes, tool calls, and recent "
                                "turns were preserved.]"
                            ),
                        }
                    )
                    marker_inserted = True

        # If protected content itself exceeds the budget, keep it intact rather
        # than deleting decisions or code. The provider will enforce its limit.
        return kept, omitted > 0


def _run(command: list[str], timeout: float = 1.0) -> str:
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return completed.stdout.strip()


def probe_hardware() -> HardwareSnapshot:
    total = 0
    available = 0
    source = "unknown"
    if sys.platform == "darwin":
        try:
            total = int(_run(["sysctl", "-n", "hw.memsize"]) or "0")
        except ValueError:
            total = 0
        vm_stat = _run(["vm_stat"], timeout=1.5)
        page_size_match = re.search(r"page size of (\d+) bytes", vm_stat)
        page_size = int(page_size_match.group(1)) if page_size_match else 4096
        pages: dict[str, int] = {}
        for line in vm_stat.splitlines():
            match = re.match(r"([^:]+):\s+([\d.]+)\.", line)
            if match:
                pages[match.group(1).strip()] = int(float(match.group(2)))
        available = sum(
            pages.get(name, 0)
            for name in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable")
        ) * page_size
        source = "macOS vm_stat"
        pressure = "normal"
        pressure_output = _run(["memory_pressure", "-Q"], timeout=1.5)
        percent_match = re.search(r"free percentage:\s*(\d+)%", pressure_output, re.IGNORECASE)
        if percent_match:
            free_percent = int(percent_match.group(1))
            pressure = "critical" if free_percent < 8 else "elevated" if free_percent < 18 else "normal"
        elif total and available / total < 0.08:
            pressure = "critical"
        elif total and available / total < 0.18:
            pressure = "elevated"
        return HardwareSnapshot(total, available, pressure, source)

    return HardwareSnapshot(total, available, "unknown", source)


def probe_residency(base_url: str = "http://127.0.0.1:11434") -> ResidencySnapshot:
    request = urllib.request.Request(base_url.rstrip("/") + "/api/ps")
    try:
        with urllib.request.urlopen(request, timeout=1.5) as response:
            payload = json.load(response)
    except (OSError, ValueError, urllib.error.URLError):
        return ResidencySnapshot()
    names = tuple(
        str(item.get("name"))
        for item in payload.get("models", [])
        if isinstance(item, Mapping) and item.get("name")
    )
    return ResidencySnapshot(names, "ollama /api/ps")


def catalog_metadata_from_config(path: str | Path | None) -> dict[str, dict[str, Any]]:
    """Return public model names and their provider/capability metadata without PyYAML."""

    if not path:
        return {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    metadata: dict[str, dict[str, Any]] = {}
    current: str | None = None
    for line in lines:
        match = re.match(r"\s*-\s+model_name:\s*(.+?)\s*$", line)
        if match:
            current = match.group(1).strip().strip("'\"")
            continue
        if current:
            model_match = re.search(r"\bmodel:\s*([^\s#]+)", line)
            if model_match:
                target = model_match.group(1).strip().strip("'\"")
                if target.startswith("ollama_chat/"):
                    metadata[current] = {
                        "kind": "local",
                        "target": target,
                        "num_ctx": 8192,
                        "small_local": bool(re.search(r"(?:^|[:\-_])(?:0\.5|1|1\.5|2|3|4)b(?:\b|$)", target, re.I)),
                    }
                    continue
                if re.match(r"^(?:openrouter|gemini|anthropic|openai|deepseek|groq|together|vertex|bedrock)/", target):
                    metadata[current] = {
                        "kind": "cloud",
                        "target": target,
                        "num_ctx": 128000,
                        "small_local": False,
                    }
                    continue
            ctx_match = re.search(r"\bnum_ctx:\s*(\d+)", line)
            if ctx_match and current in metadata:
                metadata[current]["num_ctx"] = int(ctx_match.group(1))
                continue
        if line and not line.startswith((" ", "\t", "#", "-")):
            current = None
    return metadata


def catalog_from_config(path: str | Path | None) -> dict[str, str]:
    """Return public model names and their provider kind without PyYAML."""

    return {name: str(info["kind"]) for name, info in catalog_metadata_from_config(path).items()}


def _estimate_request_tokens(messages: list[Mapping[str, Any]], tools: list[Mapping[str, Any]]) -> int:
    message_chars = len(_messages_text(messages))
    tool_chars = sum(len(json.dumps(tool, sort_keys=True, ensure_ascii=False)) for tool in tools)
    return max(1, (message_chars + tool_chars + 3) // 4)


def classify_request(messages: list[Mapping[str, Any]], tools: list[Mapping[str, Any]], privacy: str) -> RequestProfile:
    text = _messages_text(messages)
    chars = len(text)
    score = 0
    if chars > 4000:
        score += 1
    if chars > 12000:
        score += 1
    if len(tools) >= 2:
        score += 1
    if CODE_MARKERS.search(text):
        score += 1
    if DECISION_MARKERS.search(text):
        score += 1
    if re.search(r"\b(reason|debug|refactor|migrate|architecture|multi[- ]step)\b", text, re.I):
        score += 1
    score = min(score, 3)
    complexity = ("simple", "medium", "complex", "complex")[score]
    return RequestProfile(complexity, score, chars, len(messages), len(tools), bool(CODE_MARKERS.search(text)), privacy)


class AdaptivePolicy:
    def __init__(
        self,
        *,
        config_path: str | Path | None = None,
        state_path: str | Path | None = None,
        hardware_probe: Callable[[], HardwareSnapshot] = probe_hardware,
        residency_probe: Callable[[], ResidencySnapshot] | None = None,
        cache: PrefixCache | None = None,
    ) -> None:
        self.config_path = str(config_path or os.environ.get("LITELLM_ADAPTIVE_CONFIG", ""))
        raw_state_path = state_path or os.environ.get("LITELLM_ADAPTIVE_STATE", "")
        self.state_path = Path(raw_state_path) if raw_state_path else None
        self.hardware_probe = hardware_probe
        self.residency_probe = residency_probe or (
            lambda: probe_residency(os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434"))
        )
        self.catalog_meta = catalog_metadata_from_config(self.config_path)
        self.catalog = {name: str(info["kind"]) for name, info in self.catalog_meta.items()}
        self.cache = cache or PrefixCache(
            mode=os.environ.get("LITELLM_ADAPTIVE_CACHE_MODE", "memory").lower(),
            ttl_seconds=_int_env("LITELLM_ADAPTIVE_CACHE_TTL_SECONDS", 1800),
            max_entries=_int_env("LITELLM_ADAPTIVE_CACHE_MAX_ENTRIES", 64),
        )
        self.policy_version = os.environ.get("LITELLM_ADAPTIVE_POLICY_VERSION", "1")

    def _local_model(self, *, prefer_larger: bool = False) -> str:
        configured = os.environ.get("LITELLM_ADAPTIVE_LOCAL_MODEL", "").strip()
        if not prefer_larger and configured and configured in self.catalog and self.catalog[configured] == "local":
            return configured
        if prefer_larger:
            for name, info in self.catalog_meta.items():
                if info.get("kind") == "local" and name != "auto" and not info.get("small_local"):
                    return name
        for name, kind in self.catalog.items():
            if kind == "local" and name != "auto":
                return name
        return "auto"

    def _local_ctx(self, model_name: str) -> int:
        info = self.catalog_meta.get(model_name)
        if info and isinstance(info.get("num_ctx"), int):
            return int(info["num_ctx"])
        return _int_env("LITELLM_ADAPTIVE_CONTEXT_TOKENS", 8192)

    def _cloud_model(self, *, reasoning: bool = False) -> str:
        if reasoning:
            configured_reasoning = os.environ.get("LITELLM_ADAPTIVE_REASONING_MODEL", "").strip()
            if (
                configured_reasoning
                and configured_reasoning in self.catalog
                and self.catalog[configured_reasoning] == "cloud"
            ):
                return configured_reasoning
        configured = os.environ.get("LITELLM_ADAPTIVE_CLOUD_MODEL", "").strip()
        if configured and configured in self.catalog and self.catalog[configured] == "cloud":
            return configured
        for name, kind in self.catalog.items():
            if kind == "cloud":
                return name
        return ""

    def decide(
        self,
        data: Mapping[str, Any],
        *,
        hardware: HardwareSnapshot | None = None,
        residency: ResidencySnapshot | None = None,
    ) -> RouteDecision:
        original_model = str(data.get("model", "auto"))
        messages = [item for item in data.get("messages", []) if isinstance(item, Mapping)]
        tools = [item for item in data.get("tools", []) if isinstance(item, Mapping)]
        metadata = data.get("metadata") if isinstance(data.get("metadata"), Mapping) else {}
        adaptive_metadata = metadata.get("adaptive") if isinstance(metadata.get("adaptive"), Mapping) else {}
        privacy = str(
            adaptive_metadata.get(
                "privacy",
                data.get("adaptive_privacy", os.environ.get("LITELLM_ADAPTIVE_DEFAULT_PRIVACY", "standard")),
            )
        ).lower()
        if privacy not in {"local", "cloud", "standard"}:
            privacy = "local"
        profile = classify_request(messages, tools, privacy)
        hardware = hardware or self.hardware_probe()
        residency = residency or self.residency_probe()
        reasons: list[str] = []
        selected = original_model
        route_kind = self.catalog.get(original_model, "existing")

        if original_model == "auto" and _truthy(os.environ.get("LITELLM_ADAPTIVE_ENABLED"), True):
            local = self._local_model()
            local_for_tools = self._local_model(prefer_larger=True)
            cloud = self._cloud_model(reasoning=profile.score >= 3)
            allow_cloud = privacy in {"cloud", "standard"} and _truthy(
                os.environ.get("LITELLM_ADAPTIVE_ALLOW_CLOUD"), False
            )
            local_tag = os.environ.get("OLLAMA_MODEL", "")
            local_resident = bool(local_tag and residency.contains(local_tag))
            total_tokens = _estimate_request_tokens(messages, tools)
            local_safe_tokens = int(self._local_ctx(local) * 0.55)
            cloud_tool_threshold = _int_env("LITELLM_ADAPTIVE_CLOUD_TOOL_THRESHOLD", 4)
            needs_heavy_tools = len(tools) >= cloud_tool_threshold
            exceeds_local_ctx = total_tokens > local_safe_tokens

            if hardware.pressure == "critical":
                reasons.append("critical memory pressure")
                if allow_cloud and cloud and (profile.score >= 2 or needs_heavy_tools or exceeds_local_ctx):
                    selected, route_kind = cloud, "cloud"
                    reasons.append("complex request moved to configured cloud fallback")
                else:
                    selected, route_kind = local, "local"
                    reasons.append("cloud disallowed or unavailable; kept local fallback")
            elif allow_cloud and cloud and needs_heavy_tools:
                selected, route_kind = cloud, "cloud"
                reasons.append(f"tool-heavy request ({len(tools)} tools) routed to tool-capable cloud model")
            elif allow_cloud and cloud and exceeds_local_ctx:
                selected, route_kind = cloud, "cloud"
                reasons.append(f"prompt (~{total_tokens} tokens) exceeds local context budget")
            elif hardware.pressure == "elevated" and profile.score >= 2 and allow_cloud and cloud:
                selected, route_kind = cloud, "cloud"
                reasons.append("elevated memory pressure on a complex request")
            elif allow_cloud and cloud and profile.score >= 2:
                selected, route_kind = cloud, "cloud"
                reasons.append("complex request routed to capable cloud model")
            elif len(tools) > 0 and local_for_tools != local and local_for_tools != "auto":
                selected, route_kind = local_for_tools, "local"
                reasons.append("tool request routed to larger local model")
            elif local_resident and profile.score <= 1 and len(tools) == 0 and local != "auto":
                selected, route_kind = local, "local"
                reasons.append("resident local deployment avoids an unnecessary router hop")
            else:
                reasons.append("LiteLLM auto router retained")

        return RouteDecision(
            selected,
            original_model,
            route_kind,
            tuple(reasons or ["explicit model preserved"]),
            profile,
            hardware,
            residency,
        )

    def transform(self, data: Mapping[str, Any]) -> tuple[dict[str, Any], RouteDecision, dict[str, Any]]:
        transformed = copy.deepcopy(dict(data))
        messages = [item for item in transformed.get("messages", []) if isinstance(item, Mapping)]
        tools = [item for item in transformed.get("tools", []) if isinstance(item, Mapping)]
        decision = self.decide(transformed)
        metadata = transformed.get("metadata") if isinstance(transformed.get("metadata"), Mapping) else {}
        adaptive_metadata = metadata.get("adaptive") if isinstance(metadata.get("adaptive"), Mapping) else {}
        namespace = str(adaptive_metadata.get("cache_namespace", os.environ.get("LITELLM_ADAPTIVE_NAMESPACE", "default")))
        system_messages = [item for item in messages if str(item.get("role", "")) in {"system", "developer"}]
        normalized_system, normalized_tools, cache_hit, prefix_hash = self.cache.prepare(
            namespace,
            system_messages,
            tools,
            self.policy_version,
        )
        if decision.route_kind == "cloud":
            context_budget = _int_env("LITELLM_ADAPTIVE_CLOUD_CONTEXT_TOKENS", 65536)
        else:
            context_budget = _int_env(
                "LITELLM_ADAPTIVE_CONTEXT_TOKENS",
                8192 if decision.profile.complexity != "simple" else 4096,
            )
        optimizer = ContextOptimizer(context_budget)
        compacted_messages, compacted = optimizer.compact(messages)
        if normalized_system:
            system_indexes = [
                index
                for index, item in enumerate(compacted_messages)
                if str(item.get("role", "")) in {"system", "developer"}
            ]
            for index, replacement in zip(system_indexes, normalized_system):
                compacted_messages[index] = replacement
        transformed["messages"] = compacted_messages
        if normalized_tools:
            transformed["tools"] = normalized_tools
        if decision.model != decision.original_model:
            transformed["model"] = decision.model
        state = {
            "selected_model": decision.model,
            "route_kind": decision.route_kind,
            "client": os.environ.get("LITELLM_ADAPTIVE_CLIENT", "unknown"),
            "complexity": decision.profile.complexity,
            "privacy": decision.profile.privacy,
            "timestamp": int(time.time()),
        }
        self._write_state(state)
        details = {
            "cache_hit": cache_hit,
            "prefix_hash": prefix_hash,
            "context_compacted": compacted,
            "route": decision.as_dict(),
        }
        return transformed, decision, details

    def _write_state(self, state: Mapping[str, Any]) -> None:
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=self.state_path.parent,
                prefix=".adaptive-state.",
                delete=False,
            ) as handle:
                json.dump(dict(state), handle, sort_keys=True)
                handle.write("\n")
                temporary = Path(handle.name)
            os.replace(temporary, self.state_path)
        except OSError:
            return

    def prewarm_plan(
        self,
        registered_model: str,
        *,
        hardware: HardwareSnapshot | None = None,
        residency: ResidencySnapshot | None = None,
    ) -> dict[str, Any]:
        hardware = hardware or self.hardware_probe()
        residency = residency or self.residency_probe()
        loaded = residency.contains(registered_model)
        state: dict[str, Any] = {}
        if self.state_path:
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
        if hardware.pressure == "critical":
            action = "unload" if _truthy(os.environ.get("LITELLM_ADAPTIVE_UNLOAD_ON_PRESSURE"), False) else "skip"
            return {
                "action": action,
                "reason": "critical memory pressure",
                "registered_model": registered_model,
                "loaded": loaded,
                "hardware": _object_dict(hardware),
            }
        if loaded:
            return {
                "action": "skip",
                "reason": "registered local model is already resident",
                "registered_model": registered_model,
                "loaded": True,
                "hardware": _object_dict(hardware),
            }
        if state.get("route_kind") == "cloud" and time.time() - float(state.get("timestamp", 0)) < 900:
            return {
                "action": "skip",
                "reason": "recent routing decision predicts a cloud request",
                "registered_model": registered_model,
                "loaded": False,
                "hardware": _object_dict(hardware),
            }
        return {
            "action": "prewarm",
            "reason": "local route is likely or no recent route prediction exists",
            "registered_model": registered_model,
            "loaded": False,
            "hardware": _object_dict(hardware),
        }


class AdaptivePolicyLogger(CustomLogger):
    """LiteLLM pre-call hook; it does not log requests or responses."""

    def __init__(self) -> None:
        self.policy = AdaptivePolicy()

    async def async_pre_call_hook(
        self,
        user_api_key_dict: Any,
        cache: Any,
        data: dict,
        call_type: Any,
    ) -> dict | None:
        if not _truthy(os.environ.get("LITELLM_ADAPTIVE_ENABLED"), True):
            return None
        transformed, decision, details = self.policy.transform(data)
        if _truthy(os.environ.get("LITELLM_ADAPTIVE_EXPLAIN"), False):
            print(
                "adaptive route:",
                json.dumps(
                    {
                        "model": decision.model,
                        "kind": decision.route_kind,
                        "reason": decision.reason,
                        "complexity": decision.profile.complexity,
                        "cache_hit": details["cache_hit"],
                        "context_compacted": details["context_compacted"],
                    },
                    sort_keys=True,
                ),
                file=sys.stderr,
            )
        return transformed


proxy_handler_instance = AdaptivePolicyLogger()


def _cli() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    plan_parser = subparsers.add_parser("prewarm-plan")
    plan_parser.add_argument("--config", required=False)
    plan_parser.add_argument("--state", required=False)
    plan_parser.add_argument("--registered-model", required=True)
    plan_parser.add_argument("--json", action="store_true")
    route_parser = subparsers.add_parser("route")
    route_parser.add_argument("--config", required=False)
    route_parser.add_argument("--state", required=False)
    route_parser.add_argument("--input", default="-")
    inspect_parser = subparsers.add_parser("inspect")
    inspect_parser.add_argument("--config", required=False)
    inspect_parser.add_argument("--state", required=False)

    args = parser.parse_args()
    policy = AdaptivePolicy(config_path=args.config, state_path=args.state)
    if args.command == "prewarm-plan":
        result = policy.prewarm_plan(args.registered_model)
    elif args.command == "inspect":
        result = {
            "hardware": _object_dict(policy.hardware_probe()),
            "residency": _object_dict(policy.residency_probe()),
            "catalog": policy.catalog,
        }
    else:
        raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
        data = json.loads(raw)
        transformed, decision, details = policy.transform(data)
        result = {"request": transformed, "decision": decision.as_dict(), "cache": details}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
