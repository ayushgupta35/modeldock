# ModelDock

<p align="center">
  <img src="assets/modeldock.svg" alt="ModelDock routes, compacts, and prewarms requests between developer clients, LiteLLM, Ollama, and optional cloud providers" width="100%">
</p>

<p align="center">
  <strong>Local-first model routing for developer tools.</strong><br>
  Bring any Ollama or Hugging Face model. Keep LiteLLM's gateway and observability. Let ModelDock make the request path faster, smaller, and safer.
</p>

<p align="center">
  <a href="https://github.com/ayushgupta35/modeldock/actions/workflows/validate.yml"><img src="https://github.com/ayushgupta35/modeldock/actions/workflows/validate.yml/badge.svg" alt="Validation workflow"></a>
  <a href="https://pypi.org/"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11 or newer"></a>
  <a href="https://github.com/ayushgupta35/modeldock/blob/master/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-6f42c1" alt="Apache 2.0 license"></a>
  <img src="https://img.shields.io/badge/platform-macOS--first-111827" alt="macOS first">
</p>

## The measured story

> **60.30% fewer estimated input tokens** — 16,026 → 6,346<br>
> **60.40% fewer context characters** — 63,048 → 25,028

Measured across **5 deterministic coding-agent fixtures**: a simple question,
duplicated tool output, repeated file context, a long stale conversation, and
repeated tool schemas. This is bundled fixture evidence, not a universal
guarantee. The run removed **1 duplicate message**, removed **4 duplicate tool
entries**, compacted **1 sample**, and reduced tool-schema text **66.67%**
(1,044 → 348 characters). At a clearly hypothetical `$2 / 1,000,000 input
tokens`, the run is **$0.019360 projected**—not an actual bill or LiteLLM spend
result.

| What the 5-fixture run measures | Before | After | Result |
|---|---:|---:|---:|
| Estimated input tokens | 16,026 | 6,346 | **60.40% fewer** |
| Context characters | 63,048 | 25,028 | **60.30% fewer** |
| Tool-schema characters | 1,044 | 348 | **66.67% fewer** |
| Duplicate messages / tool entries | 1 / 4 | 0 / 0 | **5 removed** |
| Compacted samples | 0 | 1 | **1 compacted** |

<sub>Reproduce it with <code>python3 scripts/evaluate-adaptive.py --config config/config.example.yaml --samples 5 --input-rate-per-million 2</code>. See the <a href="docs/evaluation.md">methodology and limitations</a>.</sub>

### Historical single-fixture result

The original stress fixture measured **98.06% fewer estimated input tokens**
(9,738 → 189) and **98.49% fewer context characters** (38,601 → 581), with
**1 duplicate tool message** removed and a **115.17 ms warm median** across
`n=5` authenticated requests. It remains useful as a deliberately repetitive
stress case, but is not representative of the 5-fixture aggregate above.

| Historical fixture measure | Before | After | Result |
|---|---:|---:|---:|
| Estimated input tokens | 9,738 | 189 | **98.06% fewer** |
| Context characters | 38,601 | 581 | **98.49% fewer** |
| Duplicate tool messages | 1 | 0 | **1 removed** |
| Warm request latency | — | 115.17 ms median | measured, `n=5` |

At the same hypothetical rate, that historical fixture was **$0.019098
projected**. Neither figure is actual billing or a promise of per-request
savings.

## Local LLMs without the cold-start tax

Traditional Ollama setups can unload weights between sessions, so the next
request pays the model-load cost again. Large prompts also amplify latency and
memory pressure. **ModelDock's product goal** is to reduce avoidable cold
starts with adaptive prewarming, residency-aware routing, context reduction,
and safe fallback behavior—not to promise that every model load is instant.

The latest controlled repeated run on the managed local runtime measured:

| Phase | Result |
|---|---:|
| Cold `auto` requests after unloading the named Ollama model | **1,110.97 ms median**, `n=2`; range 1,107.04–1,114.91 ms |
| Following warm requests | **162.91 ms median**, `n=5`; p95 182.46 ms |
| Separate prewarm follow-up | **120.43 ms**, `n=1`; prewarm request 747.13 ms |
| Runtime state after samples | model resident; services unchanged |

Hardware was Apple Silicon arm64 macOS with 16 GiB unified memory; the local
model was `qwen2.5-coder:3b`, configured context `12,288`, and `keep_alive=30m`.
The repeated cold/warm run and the one-sample prewarm comparison are measured
local results, not universal benchmarks. A different model still must load, and
memory pressure can force unloading. The earlier single-run result remains
historical: cold **1,090.30 ms**, warm median **258.25 ms** (`n=5`, range
153.69–286.94 ms).
Reproduce the controlled check with:

```bash
python3 scripts/evaluate-adaptive.py \
  --config .runtime/config.yaml \
  --runtime-dir .runtime \
  --live-model auto \
  --live-ollama-model qwen2.5-coder:3b \
  --live-cold-samples 2 \
  --live-warm-samples 5 \
  --live-context-tokens 12288 \
  --input-rate-per-million 2
```

Add `--live-prewarm-samples 1` to measure one unload → prewarm → follow-up
sequence separately. The latest sequence measured a 747.13 ms prewarm request
followed by a 120.43 ms request.

## What ModelDock does

ModelDock is the decision and performance layer around **Ollama + LiteLLM**:

- **Routes** requests using hardware pressure, residency, task complexity, and privacy policy.
- **Compacts** repeated tool output, stale context, and reusable prefixes within explicit safety boundaries.
- **Prewarms** the likely next local model without starting duplicate daemons or keeping large models resident forever.
- **Onboards** arbitrary Ollama and explicitly selected Hugging Face artifacts, tests them, and keeps route state reversible.
- **Preserves** LiteLLM's gateway, provider auth, retries, token accounting, cost tracking, and observability instead of cloning them.

### Why not plain Ollama + LiteLLM?

```mermaid
flowchart LR
    C[OpenCode / Hermes / Claude / Cline] --> D[ModelDock policy]
    D -->|route · compact · prewarm| L[LiteLLM]
    L --> O[Ollama]
    L -. cloud opt-in .-> X[Provider]
```

Plain Ollama serves a model. LiteLLM provides the gateway. **ModelDock decides
what should happen before the gateway call**—with local-first privacy defaults
and no second token/cost dashboard.

## Install in five minutes

```bash
git clone https://github.com/ayushgupta35/modeldock.git
cd modeldock
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
modeldock --help
```

For the managed macOS stack:

```bash
modeldock setup --dry-run
modeldock setup --yes
modeldock config --all --dry-run
modeldock config --all
```

This reuses existing LiteLLM/Ollama/PostgreSQL services and configuration.
OpenCode and Hermes are merged additively with backups; LiteLLM's existing
providers, routers, callbacks, database, credentials, and observability remain
untouched. Claude Code and Cline receive manual instructions because their
settings are environment- or secret-store-backed. There is no published
Homebrew tap yet; use the Python install path above.

## Core commands

```bash
modeldock doctor
modeldock status
modeldock models --all
modeldock models --local
modeldock model list
modeldock model add ollama:<tag>
modeldock model add hf:<owner/repo> --file <explicit-file>
modeldock model test auto
modeldock eval auto
modeldock prewarm auto
modeldock route status
modeldock route add <model>
modeldock catalog sync --dry-run
modeldock config opencode|hermes|claude|cline|litellm
modeldock cache clear
```

Every command has `--help`, safe nonzero errors, and optional `--json` output.
`auto` remains the stable client-facing route. Model files, credentials,
runtime state, logs, databases, and generated configs stay local and ignored.
`models --all` authenticates to LiteLLM with the existing master key and merges
its catalog with installed Ollama tags; `models --local` never needs that key.
`catalog sync` adds only missing LiteLLM model IDs to OpenCode/Hermes catalogs,
keeps `auto` and all existing client data, and reports Claude Code/Cline as
manual-only because their catalog storage is not safely file-editable. The key
authenticates discovery; it is not model metadata and is never printed or
written into a catalog.

## Supported clients

| Client | ModelDock action | Safe boundary |
|---|---|---|
| OpenCode | `modeldock config opencode` | Atomic JSON merge; preserves providers and unknown fields |
| Hermes | `modeldock config hermes` | Atomic YAML merge; preserves skills, MCPs, tools, plugins, and providers |
| Claude Code | `modeldock config claude` | Manual environment steps; no unsupported persistent catalog write |
| Cline | `modeldock config cline` | Manual VS Code setup; no secret-storage scraping or overwrite |

## Privacy and safety

- Local routing is the default; cloud routing requires explicit opt-in.
- No request/response bodies are persisted by the adaptive layer.
- Existing client and LiteLLM settings are backed up before writes.
- Conflicting or unrecognized config shapes fail clearly instead of being overwritten.
- LiteLLM remains authoritative for exact tokenization, spend, cost, and provider observability.

Read [SECURITY.md](SECURITY.md) before exposing services beyond loopback.

## Docs and verification

- [CLI reference](docs/cli.md) · [installation](docs/installation.md) · [model sources](docs/local-models.md)
- [adaptive policy](docs/adaptive.md) · [evaluation methodology](docs/evaluation.md) · [architecture](docs/architecture.md)
- [client guides: OpenCode](docs/opencode.md) · [Hermes](docs/hermes.md) · [Claude Code](docs/claude-code.md) · [Cline](docs/cline.md)
- [testing](docs/testing.md) · [prewarming](docs/prewarm.md) · [optional cloud routing](docs/openrouter.md) · [Lite CLI](docs/lite-cli.md)
- [discoverability](docs/discoverability.md) · [release checklist](docs/release.md)

ModelDock is released under the [Apache License 2.0](LICENSE). See
[CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) for project
guidance.

```bash
./scripts/validate.sh
./scripts/check-secrets.sh
PYTHONPATH=src:scripts python3 -m unittest discover -s tests -p 'test_*.py'
./scripts/test-cli-live.sh
git diff --check
```

The live matrix uses harmless prompts, isolated fixtures, and does not delete
user models. Results above are measured fixture evidence, not promises of
universal savings.
