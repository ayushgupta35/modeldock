# Architecture

```mermaid
flowchart LR
    CLI[ModelDock CLI] -->|inspect + mutate runtime state| S[(Ignored runtime state)]
    Cline[Cline / VS Code] -->|OpenAI-compatible /v1| L[LiteLLM]
    OpenCode[OpenCode] -->|OpenAI-compatible /v1| L
    Hermes[Hermes] -->|OpenAI-compatible /v1| L
    Claude[Claude Code] -->|Anthropic Messages| L
    Lite[Lite CLI / Codex] -->|authenticated API| L
    A[Adaptive policy hook] -. route + context shaping .-> L
    W[client wrappers] -->|service checks + prewarm| L
    L -->|ollama_chat| O[Ollama]
    O --> M[Selected local model]
    L -. optional complexity routing .-> R[OpenRouter]
    L -->|usage records| P[(PostgreSQL)]
    D[launchd] --> L
    D --> O
```

ModelDock is the installable lifecycle and decision utility around the
existing gateway. Its registry, route state, checksums, and reversible config
backups live under ignored runtime state; it does not put model weights,
credentials, or generated configuration in the repository.

## Request path

Cline, OpenCode, Hermes, and compatible Lite CLI commands use
`/v1/chat/completions`. Claude Code uses the Anthropic-compatible
`/v1/messages` route; its `ANTHROPIC_BASE_URL` must be the gateway root because
the client appends `/v1/messages`.

The public model id is `auto`. In the base configuration it maps to
`ollama_chat/<OLLAMA_MODEL>` at the local Ollama endpoint. Optional OpenRouter
onboarding replaces that single route with LiteLLM's heuristic complexity
router. Additional user-selected local models can be registered in ignored runtime
configuration without changing the public `auto` contract.

The optional adaptive policy hook runs before the provider call. It may
preserve `auto`, select a configured safe alias under memory pressure, stabilize
reusable prefixes, and compact stale context. It does not collect usage
metrics or replace LiteLLM's token/cost observability. See
[adaptive.md](adaptive.md).

- simple and medium requests use the local deployment;
- complex and reasoning requests use the configured local/cloud pool;
- classifier failures default to local;
- cloud failures fall back to local.

The five friendly cloud aliases remain independently callable after
onboarding. Their OpenRouter credential stays in LiteLLM's credential store.
Local Ollama deployments use zero local pricing.

## Runtime boundaries

Tracked files contain templates and scripts only. The generated runtime
directory contains the environment file, virtual environment, rendered
configuration, launchd plists, logs, and backups. PostgreSQL data and Ollama
model files are external runtime state and are never copied into git.

The launchd agents keep the HTTP services available. The model itself is
loaded on demand, and the client wrappers optionally prewarm it with a bounded
keep-alive. This avoids starting duplicate daemons while limiting idle memory
usage.

## Failure and rollback behavior

The installer preserves existing runtime configuration and credentials. The
OpenRouter onboarding script creates a runtime backup before changing the
model list. The model-switch script similarly backs up the active config and
restarts only LiteLLM. Client wrappers fail with an actionable error when a
registered deployment or managed service is unavailable rather than silently
passing a cold request through.

## Data retention

LiteLLM's exact spend-log rows are configured for 90-day retention with daily
cleanup. Aggregate usage tables are retained separately. See
[retention.md](retention.md).
