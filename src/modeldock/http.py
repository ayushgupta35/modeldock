from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping

from .errors import ModelDockError
from .runtime import RuntimePaths, runtime_env


@dataclass(frozen=True)
class ServiceEndpoints:
    ollama: str = "http://127.0.0.1:11434"
    litellm: str = "http://127.0.0.1:4000"

    @classmethod
    def from_env(cls) -> "ServiceEndpoints":
        return cls(
            os.environ.get("OLLAMA_BASE_URL", cls.ollama).rstrip("/"),
            os.environ.get("LITELLM_BASE_URL", cls.litellm).rstrip("/"),
        )


def _request(
    url: str,
    *,
    method: str = "GET",
    payload: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 10,
) -> tuple[int, bytes, Mapping[str, str]]:
    data = None
    request_headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as exc:
        raise ModelDockError(f"request failed with HTTP {exc.code}: {url.rsplit('/', 1)[-1]}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ModelDockError(f"service is unavailable: {url.rsplit('/', 1)[-1]}") from exc


def json_request(
    url: str,
    *,
    method: str = "GET",
    payload: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 10,
) -> dict[str, Any]:
    _, body, _ = _request(url, method=method, payload=payload, headers=headers, timeout=timeout)
    try:
        value = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ModelDockError("service returned invalid JSON") from None
    if not isinstance(value, dict):
        raise ModelDockError("service returned an unexpected response")
    return value


def master_key(paths: RuntimePaths) -> str:
    key = runtime_env(paths).get("LITELLM_MASTER_KEY", "")
    if not key:
        raise ModelDockError("LiteLLM master key is not configured in the environment or runtime .env")
    return key


def ollama_tags(endpoints: ServiceEndpoints, timeout: float = 5) -> list[dict[str, Any]]:
    payload = json_request(f"{endpoints.ollama}/api/tags", timeout=timeout)
    models = payload.get("models", [])
    return [item for item in models if isinstance(item, dict)]


def ollama_ps(endpoints: ServiceEndpoints, timeout: float = 5) -> list[dict[str, Any]]:
    payload = json_request(f"{endpoints.ollama}/api/ps", timeout=timeout)
    models = payload.get("models", [])
    return [item for item in models if isinstance(item, dict)]


def ollama_unload(endpoints: ServiceEndpoints, tag: str, timeout: float = 180) -> None:
    json_request(
        f"{endpoints.ollama}/api/generate",
        method="POST",
        payload={
            "model": tag,
            "prompt": "",
            "stream": False,
            "keep_alive": 0,
            "options": {"num_predict": 1},
        },
        timeout=timeout,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if not any(item.get("name") == tag for item in ollama_ps(endpoints, timeout=10)):
            return
        time.sleep(0.5)
    raise ModelDockError(f"Ollama model remained resident after unload request: {tag}")


def ollama_show(endpoints: ServiceEndpoints, tag: str, timeout: float = 10) -> dict[str, Any]:
    return json_request(f"{endpoints.ollama}/api/show", method="POST", payload={"name": tag}, timeout=timeout)


def ollama_delete(endpoints: ServiceEndpoints, tag: str, timeout: float = 20) -> None:
    json_request(f"{endpoints.ollama}/api/delete", method="DELETE", payload={"name": tag}, timeout=timeout)


def ollama_pull(endpoints: ServiceEndpoints, tag: str, timeout: float = 900) -> dict[str, Any]:
    status, body, _ = _request(
        f"{endpoints.ollama}/api/pull",
        method="POST",
        payload={"name": tag, "stream": False},
        timeout=timeout,
    )
    if status < 200 or status >= 300:
        raise ModelDockError("Ollama model pull failed")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        payload = {"status": "completed"}
    return payload if isinstance(payload, dict) else {"status": "completed"}


def lite_models(endpoints: ServiceEndpoints, paths: RuntimePaths, timeout: float = 10) -> list[dict[str, Any]]:
    payload = json_request(
        f"{endpoints.litellm}/v1/models",
        headers={"Authorization": f"Bearer {master_key(paths)}"},
        timeout=timeout,
    )
    models = payload.get("data", [])
    return [item for item in models if isinstance(item, dict)]


def chat(
    endpoints: ServiceEndpoints,
    paths: RuntimePaths,
    model: str,
    prompt: str,
    *,
    timeout: float = 120,
    keep_alive: str | None = None,
) -> tuple[dict[str, Any], float]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 16,
        "temperature": 0,
        "stream": False,
    }
    if keep_alive:
        payload["keep_alive"] = keep_alive
    started = time.perf_counter()
    response = json_request(
        f"{endpoints.litellm}/v1/chat/completions",
        method="POST",
        payload=payload,
        headers={"Authorization": f"Bearer {master_key(paths)}"},
        timeout=timeout,
    )
    return response, round((time.perf_counter() - started) * 1000, 2)


def endpoint_health(endpoints: ServiceEndpoints, paths: RuntimePaths) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, url in (("ollama", f"{endpoints.ollama}/api/version"), ("litellm", f"{endpoints.litellm}/health/liveliness")):
        try:
            _, body, _ = _request(url, timeout=3)
            detail = body.decode("utf-8", errors="replace").strip()
            result[name] = {"ready": True, "detail": detail[:80] or "ready"}
        except ModelDockError as exc:
            result[name] = {"ready": False, "detail": str(exc)}
    result["credentials"] = {"configured": bool(runtime_env(paths).get("LITELLM_MASTER_KEY"))}
    return result
