# ModelDock

<p align="center">
  <img src="assets/modeldock.svg" alt="ModelDock routes developer requests through adaptive policy, LiteLLM, and local or optional cloud models" width="100%">
</p>

<p align="center">
  <strong>Reduce the cold-start tax on local LLMs.</strong><br>
  Adaptive routing, context reduction, and prewarming around your existing Ollama + LiteLLM stack.
</p>

<p align="center">
  <a href="https://github.com/ayushgupta35/modeldock/actions/workflows/validate.yml"><img src="https://github.com/ayushgupta35/modeldock/actions/workflows/validate.yml/badge.svg" alt="Validation workflow"></a>
  <a href="https://docs.python.org/3/"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11 or newer"></a>
  <a href="https://github.com/ayushgupta35/modeldock/blob/master/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-6f42c1" alt="Apache 2.0 license"></a>
  <img src="https://img.shields.io/badge/platform-macOS--first-111827" alt="macOS first">
</p>

<p align="center">
  <a href="#quickstart"><strong>Install in minutes</strong></a> ·
  <a href="#what-modeldock-is">See the architecture</a> ·
  <a href="docs/evaluation.md">Read the measurements</a>
</p>

## What ModelDock is

ModelDock is a **model-agnostic performance layer** for developer AI clients.
It sits in front of **Ollama + LiteLLM** and makes the request path more
deliberate:

| Before the gateway call | What ModelDock adds |
|---|---|
| A model may be unloaded | Residency-aware prewarming with bounded keep-alive |
| Context may repeat stale output | Safe compaction and duplicate tool/schema reduction |
| Hardware pressure is invisible to routing | Hardware-aware local-first decisions |
| Cloud fallback can be accidental | Explicit privacy gates and safe fallback behavior |
| Client setup can overwrite user state | Additive, backed-up configuration merges |

It works with arbitrary Ollama tags and explicitly selected Hugging Face
artifacts. LiteLLM remains authoritative for authentication, provider routing,
exact tokenization, spend, cost, retries, and observability.

<p align="center">
  <img src="assets/modeldock-architecture.svg" alt="Architecture: developer clients flow through ModelDock route, compact, prewarm, and privacy decisions into LiteLLM, then to local Ollama by default or an explicitly enabled cloud provider" width="100%">
</p>

> **Why it exists:** traditional Ollama setups can pay a model-load penalty
> after weights are unloaded, while large prompts amplify latency and memory
> pressure. ModelDock reduces avoidable cold starts and context waste without
> claiming that every model load can be eliminated.

## Quickstart

```bash
git clone https://github.com/ayushgupta35/modeldock.git
cd modeldock
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .

modeldock setup --dry-run
modeldock setup --yes
modeldock config --all --dry-run
modeldock config --all
```

The current truthful install path is a Python virtual environment. There is no
published Homebrew tap yet, so `brew install modeldock` is not claimed to work.
Setup reuses existing Ollama, LiteLLM, PostgreSQL, credentials, launchd
services, providers, callbacks, routers, databases, and client settings.
OpenCode and Hermes are merged additively with backups. Claude Code receives an
additive `~/.claude/settings.json` env/helper configuration; Cline receives a
non-secret handoff and an explicit one-time VS Code SecretStorage step.

Installed commands also work outside the checkout: ModelDock discovers the
active managed LiteLLM runtime from explicit paths, environment variables,
launchd, known runtime locations, and repository markers before falling back
to `~/.modeldock`. If discovery finds competing configs, it refuses to guess;
choose one explicitly with `modeldock --config /path/to/config.yaml ...`.

For an existing LiteLLM proxy with a pre-minted key, inspect first and pass the
controlled source explicitly:

```bash
modeldock auth status
modeldock setup --dry-run --litellm-api-key-env EXISTING_LITELLM_KEY
modeldock setup --yes --litellm-api-key-file ~/.config/modeldock/litellm.key
```

ModelDock never derives a key from a hash, prints a key, copies it into client
config, or replaces an external secret. Partial installations are supported;
`modeldock setup --components opencode,hermes` applies only those additive
client changes.

## Measured results

### Five-fixture context benchmark

Controlled deterministic run, `n=5`, using a simple question, duplicated tool
output, repeated file context, a long stale conversation, and repeated tool
schemas. Token values are **estimates** using `ceil(characters / 4)`, not
provider tokenizer output.

| Metric | Before | After | Result |
|---|---:|---:|---:|
| Estimated input tokens | 16,026 | 6,346 | **60.40% fewer** |
| Context characters | 63,048 | 25,028 | **60.30% fewer** |
| Tool-schema characters | 1,044 | 348 | **66.67% fewer** |
| Duplicate messages / tool entries | 1 / 4 | 0 / 0 | **5 removed** |
| Compacted samples | 0 | 1 of 5 | **1 compacted** |
| Projected cost at hypothetical `$2 / 1M` input tokens | — | `$0.019360` | scenario only |

The original deliberately repetitive stress fixture remains a historical
reference: **98.06% fewer estimated input tokens** (9,738 → 189) and
**98.49% fewer context characters** (38,601 → 581), with a **115.17 ms warm
median**, `n=5`. Neither result is a universal savings guarantee or an actual
billing result.

### Controlled cold/warm run

One repeated local run used Apple Silicon arm64 macOS 14.6, 16 GiB unified
memory, context `12,288`, `keep_alive=30m`, and one existing local model as a
test fixture (`qwen2.5-coder:3b`; not a ModelDock requirement):

| Phase | Result |
|---|---:|
| Cold `auto` after named-model unload | **1,110.97 ms median**, `n=2`; range 1,107.04–1,114.91 ms |
| Warm `auto` requests | **162.91 ms median**, `n=5`; p95 182.46 ms |
| Separate prewarm follow-up | **120.43 ms**, `n=1`; prewarm request 747.13 ms |

This is controlled local evidence, not a universal benchmark. A different
model must still load, and memory pressure can force unloading. Reproduce the
methodology with `scripts/evaluate-adaptive.py`; see
[docs/evaluation.md](docs/evaluation.md) for limitations and historical runs.

## Core commands

| Goal | Command |
|---|---|
| Check the stack | `modeldock doctor` · `modeldock status` |
| Check LiteLLM auth | `modeldock auth status` |
| Store a validated key | `modeldock auth set --key-env EXISTING_LITELLM_KEY` |
| Browse models | `modeldock models --all` · `modeldock models --local` |
| Add a source | `modeldock model add ollama:<tag>` |
| Test a route | `modeldock model test auto` · `modeldock eval auto` |
| Prewarm a model | `modeldock prewarm auto` |
| Inspect routing | `modeldock route status` |
| Sync catalogs | `modeldock catalog sync --dry-run` |
| Configure clients | `modeldock config opencode` or `modeldock config --all` |
| Clear ModelDock cache | `modeldock cache clear` |

`modeldock config --all` reports `ADDED`, `REUSED`, `MANUAL`, and `BLOCKED`
components. Manual-only clients include exact setup steps, and a missing
LiteLLM config produces an actionable setup/`--config` note without blocking
safe client merges.

Use `--json` for machine-readable output and `--no-color` or `NO_COLOR=1` for
plain terminal output. `modeldock eval` supports repeated warm samples and
safe named-model cold samples:

```bash
modeldock eval auto \
  --cold-samples 2 \
  --warm-samples 5 \
  --ollama-model <exact-local-tag> \
  --keep-alive 30m
```

## Supported clients

| Client | Command | Safe boundary |
|---|---|---|
| OpenCode | `modeldock config opencode` | Atomic JSON merge; preserves providers and unknown fields |
| Hermes | `modeldock config hermes` | Atomic YAML merge; preserves skills, MCPs, tools, plugins, and providers |
| Claude Code | `modeldock config claude` | Additive settings/env helper; preserves unrelated settings |
| Cline | `modeldock config cline` | Non-secret handoff is written; API key entry remains in VS Code SecretStorage |

## Privacy and safety

- Local routing is the default; cloud routing requires explicit opt-in.
- No request/response bodies are persisted by the adaptive layer.
- Existing client and LiteLLM settings are backed up before writes.
- Conflicting or unrecognized config shapes fail instead of being overwritten.
- LiteLLM remains the source of truth for exact usage, spend, and cost data.

Read [SECURITY.md](SECURITY.md) before exposing services beyond loopback.

## Documentation

- [CLI reference](docs/cli.md) · [installation](docs/installation.md) · [model sources](docs/local-models.md)
- [adaptive policy](docs/adaptive.md) · [evaluation methodology](docs/evaluation.md) · [architecture](docs/architecture.md)
- [prewarming](docs/prewarm.md) · [testing](docs/testing.md) · [retention](docs/retention.md)
- [OpenCode](docs/opencode.md) · [Hermes](docs/hermes.md) · [Claude Code](docs/claude-code.md) · [Cline](docs/cline.md)
- [optional cloud routing (OpenRouter)](docs/openrouter.md) · [Gemini](docs/gemini.md) · [Lite CLI](docs/lite-cli.md) · [discoverability](docs/discoverability.md)
- [release checklist](docs/release.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md)

## Development

```bash
./scripts/validate.sh
./scripts/check-secrets.sh
PYTHONPATH=src:scripts python3 -m unittest discover -s tests -p 'test_*.py'
./scripts/test-cli-live.sh
git diff --check
```

The live matrix uses harmless prompts, isolated fixtures, and does not delete
user models. ModelDock is released under the [Apache License 2.0](LICENSE).
