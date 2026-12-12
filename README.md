# ModelDock

**Install, test, route, and prewarm local LLMs without giving up LiteLLM.**

ModelDock is a macOS-first developer utility for arbitrary Ollama models and
explicitly selected Hugging Face artifacts. Ollama provides local inference;
LiteLLM provides the OpenAI/Anthropic gateway, provider auth, retries, token
accounting, and cost observability. ModelDock adds the decision/performance
layer around them:

- hardware- and residency-aware routing;
- local-only privacy gates and cloud opt-in;
- bounded prefix normalization and stale-context compaction;
- safe, process-local cache behavior; and
- adaptive prewarming without duplicate daemons.

It is not a model-training lab, a fixed model catalog, or a replacement for
LiteLLM observability. Examples are replaceable; bring your own model.

[![Validation](https://github.com/ayushgupta35/ollama-litellm-router/actions/workflows/validate.yml/badge.svg)](https://github.com/ayushgupta35/ollama-litellm-router/actions/workflows/validate.yml)
[![Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-6f42c1.svg)](LICENSE)

Released under the [Apache License 2.0](LICENSE).

## Five-minute start

```bash
git clone https://github.com/ayushgupta35/ollama-litellm-router.git
cd ollama-litellm-router
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
modeldock --help
modeldock doctor
modeldock model list
```

For the managed macOS stack (launchd, PostgreSQL, LiteLLM, Ollama, and client
prewarm wrappers), run `./scripts/install.sh` first, then use
`.runtime/.venv/bin/modeldock` or activate that environment. Runtime state,
credentials, logs, databases, and model files remain ignored.

## First-run onboarding

```bash
modeldock setup --dry-run
modeldock setup --yes
modeldock config --all --dry-run
modeldock config --all
```

`setup` plans, confirms, or applies the existing full-stack installer
idempotently; `config --all` applies only additive migrations. OpenCode and
Hermes are merged atomically, LiteLLM keeps its existing providers, callbacks,
router, database, and observability settings, and Claude Code/Cline receive
honest manual instructions because their settings are environment- or
secret-store-backed. See [docs/installation.md](docs/installation.md) for
backups, preservation guarantees, and the future Homebrew distribution
roadmap. There is no ModelDock Homebrew tap yet.

## Core commands

```bash
modeldock doctor
modeldock status
modeldock model list
modeldock model add ollama:<tag>
modeldock model add hf:<owner/repo> --file <explicit-file>
modeldock model test auto
modeldock model remove <registered-name>
modeldock eval auto
modeldock route status
modeldock route add <registered-name>
modeldock route remove <registered-name>
modeldock route use <registered-name>
modeldock prewarm auto
modeldock cache clear
modeldock config opencode
modeldock config hermes
modeldock config claude
modeldock config cline
modeldock config litellm
```

Every command has `--help`, safe nonzero errors, JSON output via the global
`--json` flag, and no secret-bearing output. Hugging Face additions require an
explicit file; ModelDock refuses to guess or download an impractical artifact.
`model remove` unregisters by default and does not delete model weights.

The client-facing `auto` contract remains stable. Cloud routes are opt-in;
`adaptive_privacy=local` keeps a request local. Route changes are stored
atomically under the runtime directory and can be reverted with `route use`.

## Why this differs from plain Ollama + LiteLLM

```mermaid
flowchart LR
    C[Developer client] --> P[ModelDock policy layer]
    P -->|route + compact + prewarm| L[LiteLLM]
    L --> O[Ollama]
    L -. opt-in .-> R[Cloud provider]
    O --> M[User-selected local model]
```

LiteLLM remains responsible for gateway behavior and observability. ModelDock
decides when a local model fits current hardware, whether privacy permits a
cloud fallback, how repeated agent context is bounded, and whether a prewarm
is worth the memory cost. It does not create a second token/cost dashboard.

## Reproducible evaluation

The tracked offline fixture is a deliberately repetitive coding-agent context
with stale scan output, duplicate tool output, duplicate tool schemas, a
preserved decision, and a current code-change request. On Apple Silicon macOS
with a 16 GiB memory fixture:

| Metric | Baseline | Adaptive | Classification |
|---|---:|---:|---|
| Input characters | 38,601 | 581 | measured fixture result |
| Estimated input tokens | 9,738 | 189 | estimated as `ceil(chars / 4)` |
| Duplicate tool messages | 1 duplicate | 0 duplicates | measured |
| Tool-schema characters | 348 | 174 | measured, 50% reduction |
| Warm authenticated request, `n=5` | — | median 115.17 ms | measured warm-only |

At an explicitly supplied scenario rate of `$2 / 1,000,000` input tokens,
9,549 estimated tokens equal **$0.019098 projected** for this one fixture:
`9,549 / 1,000,000 × $2`. That is not a bill or LiteLLM spend data. Cold
latency was not forced or claimed.

```bash
python3 scripts/evaluate-adaptive.py --config .runtime/config.yaml \
  --input-rate-per-million 2
python3 scripts/evaluate-adaptive.py --config .runtime/config.yaml \
  --live-warm-samples 5
```

The exact run metadata, route decisions, limitations, and fixture details are
in [docs/evaluation.md](docs/evaluation.md). Results are not universal
benchmarks.

## Security and boundaries

- Credentials stay in the ignored runtime `.env` and server-side LiteLLM.
- No request/response bodies are persisted by the adaptive layer.
- Local privacy is the default; cloud routing requires explicit opt-in.
- Model artifacts, generated configs, logs, databases, and caches are ignored.
- `auto` remains the stable client-facing model; raw provider IDs stay in
  runtime configuration.

Read [SECURITY.md](SECURITY.md) and [docs/architecture.md](docs/architecture.md)
before exposing services beyond loopback.

## Documentation and testing

- [CLI reference](docs/cli.md)
- [Installation and onboarding](docs/installation.md)
- [Model sources](docs/local-models.md)
- [Routing and evaluation](docs/evaluation.md)
- [Adaptive policy](docs/adaptive.md)
- [Optional cloud routing](docs/openrouter.md)
- [Testing](docs/testing.md)
- [Prewarming](docs/prewarm.md)
- [Lite CLI](docs/lite-cli.md)
- [Retention](docs/retention.md)
- [Discoverability](docs/discoverability.md)
- [Release checklist](docs/release.md)
- [Contributing](CONTRIBUTING.md)

Offline checks:

```bash
./scripts/validate.sh
./scripts/check-secrets.sh
PYTHONPATH=src:scripts python3 -m unittest discover -s tests -p 'test_*.py'
git diff --check
```

After installing the package and starting the managed services, run the safe
live matrix:

```bash
./scripts/test-cli-live.sh
```

The live matrix sends only harmless `Reply with exactly: OK` requests, checks
expected failure paths, and does not delete user models.
