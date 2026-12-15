# Adaptive policy layer

The project adds a small policy layer around LiteLLM's existing proxy. LiteLLM
still owns provider calls, retries, authentication, token accounting, spend
records, and cost calculation. This layer does **not** create dashboards,
duplicate metrics, or persist request/response bodies.

## What it does

### Hardware- and capability-aware routing

The pre-call hook reads macOS memory availability and pressure, the current
Ollama `/api/ps` residency list, model context metadata from `config.yaml`, and
a lightweight request profile:

- short conversational no-tool requests are `simple` and stay on the local
  Ollama deployment;
- longer, code-heavy, tool-heavy, or multi-step requests are `medium` or
  `complex`;
- `adaptive_privacy=local` prevents this layer from selecting a cloud alias;
- when `LITELLM_ADAPTIVE_ALLOW_CLOUD=1`, requests with heavy tool schemas
  (`>= LITELLM_ADAPTIVE_CLOUD_TOOL_THRESHOLD`, default `4`), estimated
  prompt+tool tokens exceeding the local model's safe context budget (`55%` of
  `num_ctx`), or `complex` classification route to a configured tool-capable
  cloud alias (`LITELLM_ADAPTIVE_CLOUD_MODEL` / `LITELLM_ADAPTIVE_REASONING_MODEL`);
- under critical memory pressure, complex/tool-heavy/oversized requests use a
  configured cloud alias only when cloud routing is explicitly allowed;
  otherwise the local fallback is retained;
- when cloud is disallowed and tools are present, the hook prefers a larger
  local model over a small 3B local model if one is registered;
- when no override applies, the request remains `auto` and LiteLLM's
  `complexity_router` decides the target model.

Cloud routes use `LITELLM_ADAPTIVE_CLOUD_CONTEXT_TOKENS` (default `65536`) so
prefix normalization and duplicate tool/message removal still run without
truncating cloud-sized contexts down to local `num_ctx` limits.

The decision is explainable without exposing prompt content. Set
`LITELLM_ADAPTIVE_EXPLAIN=1` for a concise local stderr line, or inspect a
request without sending it:

```bash
python3 scripts/adaptive_policy.py route --config .runtime/config.yaml <<'JSON'
{"model":"auto","messages":[{"role":"user","content":"Reply with exactly: OK"}]}
JSON
```

The callback is enabled by the generated runtime launcher. Set
`LITELLM_ADAPTIVE_ENABLED=0` in the runtime `.env` to restore LiteLLM-only
routing. Existing installations can enable the hook without reinstalling
dependencies:

```bash
./scripts/enable-adaptive.sh
./scripts/enable-adaptive.sh --restart
```

## Agent-aware prefix cache

The callback canonicalizes reusable `system`/`developer` prefixes and tool
schemas so repeated requests have stable serialized prefixes for Ollama's
provider-side prefix reuse. The default cache is process-local memory. It
stores no raw request on disk.

Controls:

| Variable | Default | Behavior |
|---|---:|---|
| `LITELLM_ADAPTIVE_CACHE_MODE` | `memory` | `off`, `memory`, or `metadata`; metadata stores only hashes/timestamps |
| `LITELLM_ADAPTIVE_CACHE_TTL_SECONDS` | `1800` | Expiry for reusable prefixes |
| `LITELLM_ADAPTIVE_CACHE_MAX_ENTRIES` | `64` | Per-process bounded entry count |
| `LITELLM_ADAPTIVE_NAMESPACE` | `default` | Privacy boundary for an agent/repository context |

Use a distinct namespace when switching repositories or identities. Changing
`LITELLM_ADAPTIVE_POLICY_VERSION` invalidates the process cache. The layer does
not claim to replace provider-native prompt caching or a client's own context
management.

## Code-context optimization

Before LiteLLM sends a request, the hook:

1. removes exact duplicate tool outputs;
2. canonicalizes stable tool schemas;
3. protects system/developer instructions, recent turns, tool calls,
   decisions, and code/file-change messages;
4. compacts only stale unprotected turns when an approximate model-aware
   character budget is exceeded.

The compaction marker says that earlier context was omitted. If protected
content alone exceeds the provider's context window, it is retained rather
than silently deleting a decision or code change. LiteLLM and the model remain
authoritative for exact token limits.

Set `LITELLM_ADAPTIVE_CONTEXT_TOKENS` to tune the conservative input budget.
This is an approximate guard, not a replacement for model tokenization.

## Adaptive prewarming

The existing client wrappers continue to prewarm only the registered local
Ollama deployment. The adaptive plan adds two safeguards:

- if the most recent policy decision was a cloud route, skip an unnecessary
  local model load for the next short window;
- under critical memory pressure, skip prewarming; optionally unload the
  registered model only when `LITELLM_ADAPTIVE_UNLOAD_ON_PRESSURE=1`.

Unloading is opt-in because it intentionally makes the next local request
cold. The plan stores only the last selected model, route kind, client name,
complexity class, privacy mode, and timestamp in ignored runtime state:

```bash
python3 scripts/adaptive_policy.py prewarm-plan \
  --config .runtime/config.yaml \
  --state .runtime/adaptive-state.json \
  --registered-model qwen2.5-coder:3b \
  --json
```

No model is permanently pinned by this feature. The existing bounded
`LITELLM_PREWARM_KEEP_ALIVE` still controls local residency.

## Privacy and limitations

- Cloud selection is disabled by default and is opt-in through
  `LITELLM_ADAPTIVE_ALLOW_CLOUD=1`. Set `adaptive_privacy=local` in request
  metadata to force a request to stay local even after that opt-in.
- The layer does not inspect repository files itself and does not persist
  prompt text, tool output, tokens, prices, or responses.
- It cannot recover context that a client has already omitted.
- Client-native context and tool serialization remain authoritative.
- The hook is a policy convenience, not a benchmark, telemetry system, or
  replacement for LiteLLM observability.

## Evaluation

Run the tracked evaluator to compare the same representative agent context
before and after adaptive processing:

```bash
python3 scripts/evaluate-adaptive.py --config .runtime/config.yaml
```

The default run is offline and has no credential or network requirement. It
reports character counts, estimated tokens, duplicate tool entries removed,
compaction, route decisions under normal/critical memory, and prewarm plans.
For a parameterized cost scenario, add a rate explicitly:

```bash
python3 scripts/evaluate-adaptive.py \
  --config .runtime/config.yaml \
  --input-rate-per-million 2
```

This calculates `estimated_input_tokens_saved / 1,000,000 × rate`; it does not
read LiteLLM spend data or claim actual dollars saved. To measure a safe live
warm path without unloading a managed model:

```bash
python3 scripts/evaluate-adaptive.py \
  --config .runtime/config.yaml \
  --runtime-dir .runtime \
  --live-warm-samples 5
```

Live mode reads the master key from the existing environment or ignored
runtime `.env`, never prints it, and labels the result as warm-only. It does
not claim a cold-versus-warm delta unless a separate controlled experiment is
performed. Full methodology and the latest recorded sample are in
[evaluation.md](evaluation.md).
