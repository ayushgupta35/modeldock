<div align="center">
  <img src="assets/ollama-litellm-router.svg" alt="Ollama LiteLLM Router: a local-first model gateway for macOS" width="900">
</div>

<h1 align="center">Ollama LiteLLM Router</h1>

<p align="center">
  A local-first <strong>Ollama + LiteLLM</strong> gateway for macOS, with
  optional OpenRouter routing and one stable model contract for OpenCode,
  Claude Code, Hermes, Cline, and the Lite CLI.
</p>

<p align="center">
  <a href="https://github.com/ayushgupta35/ollama-litellm-router/actions/workflows/validate.yml"><img src="https://github.com/ayushgupta35/ollama-litellm-router/actions/workflows/validate.yml/badge.svg" alt="Validation workflow"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-6f42c1.svg" alt="Apache License 2.0"></a>
  <a href="https://www.apple.com/macos/"><img src="https://img.shields.io/badge/platform-macOS-f05a28.svg" alt="macOS"></a>
</p>

This repository packages a reproducible **local LLM gateway** for Apple
Silicon Macs. Ollama runs local models, LiteLLM provides an OpenAI-compatible
and Anthropic-compatible API, OpenRouter supplies optional cloud fallbacks,
launchd keeps the services available, and PostgreSQL stores bounded usage
records. The default client-facing model is `auto`.

> **Scope:** tracked files contain source scripts, safe configuration
> templates, documentation, and validation. Credentials, generated runtime
> state, logs, databases, virtual environments, and model files are ignored.

## What this adds beyond Ollama + LiteLLM

A conventional Ollama + LiteLLM setup is already a strong model server and
gateway. LiteLLM remains the source of truth for API compatibility, provider
retries, authentication, token accounting, spend records, and cost
calculation. This project adds the decision and performance layer around that
gateway:

| Concern | Conventional setup | This project adds |
|---|---|---|
| Route choice | Static model/config choice or LiteLLM's configured router | Hardware pressure, Ollama residency, request complexity, and explicit privacy gating |
| Agent context | Client-specific history and tool serialization | Bounded prefix normalization, duplicate tool-output/schema removal, and stale-context compaction |
| Model loading | On-demand provider load | CLI-triggered prewarm, recent-route prediction, and memory-pressure skip/unload policy |
| Bring-your-own models | Manual Ollama/LiteLLM edits | Installable CLI direction for `model add` and `route set` evaluation-driven workflows |
| Observability | LiteLLM dashboards, usage, tokens, and costs | No duplicate observability; only explainable route metadata when enabled |

This is **not** a fixed list of recommended models. The catalog below contains
replaceable examples and defaults; users can bring any compatible Ollama model
or import a supported Hugging Face model into ignored local runtime storage.
The proposed product/CLI name is **RouteForge**: a provisional name for
forging a hardware-aware route across local and cloud models behind one client
contract. It is documentation-only in this release; the GitHub repository and
package are not being renamed. The planned CLI shape is:

```text
routeforge model add <ollama-or-hugging-face-model>
routeforge route set <model-name>
```

`model add` is intended to discover/download/import/register and validate a
model in one flow. `route set` is intended to run quick compatibility,
quality, latency, and memory checks before promoting a model into policy-aware
`auto` routing. Those command flows are product direction, not a claim that
the current release implements every step.

### Reproducible sample evaluation

The tracked evaluator compares a conventional pass-through fixture with the
adaptive context layer and exercises normal, memory-pressure, and local-
privacy route decisions. On an Apple Silicon Mac with 16 GiB unified memory,
one deliberately repetitive coding-agent stress fixture measured:

| Metric | Baseline | Adaptive | Result |
|---|---:|---:|---:|
| Input characters | 38,601 | 581 | **98.49% fewer** |
| Estimated input tokens | 9,738 | 189 | **9,549 fewer** |
| Duplicate tool messages | 1 retained | 0 duplicate | **1 removed** |
| Duplicate tool schemas | 2 entries | 1 entry | **50% fewer schema chars** |
| Warm authenticated request, `n=5` | — | median **115.17 ms** | measured warm path only |

Measured routing outcomes from the same fixture and policy probes:

| Scenario | Decision |
|---|---|
| Normal memory, representative coding request | `auto` |
| Critical memory, cloud explicitly allowed | configured cloud alias: `Amazon Ergo` |
| Critical memory, `adaptive_privacy=local` | configured local fallback: `Qwen 2.5 Coder 3B` |

```mermaid
flowchart LR
    B["Baseline: 38,601 chars<br/>9,738 estimated tokens"] --> G1["LiteLLM gateway"]
    A["RouteForge adaptive layer<br/>dedupe + compact + route"] --> C["Adaptive: 581 chars<br/>189 estimated tokens"]
    C --> G2["LiteLLM gateway"]
    G1 --> O["Provider request"]
    G2 --> O
```

The context/token figures are **measured for this synthetic stress fixture**;
tokens use `ceil(characters / 4)`, not a provider tokenizer. At a clearly
labeled scenario rate of **$2 per million input tokens**, the 9,549 estimated
tokens correspond to **$0.019098 projected input-cost avoidance for that one
fixture**:

```text
9,549 / 1,000,000 × $2 = $0.019098
```

That is not LiteLLM billing data and not a universal savings claim. The live
latency sample was warm-only: cold model loading was intentionally not forced
or measured because the evaluator does not unload managed models. Reproduce
or replace the fixture with:

```bash
python3 scripts/evaluate-adaptive.py --config .runtime/config.yaml \
  --input-rate-per-million 2
python3 scripts/evaluate-adaptive.py --config .runtime/config.yaml \
  --live-warm-samples 5
```

See [docs/evaluation.md](docs/evaluation.md) for the exact methodology,
limitations, and latest run metadata.

## Why this project

| Capability | What it provides |
|---|---|
| Local-first gateway | Ollama inference behind LiteLLM at `localhost:4000` |
| Automatic routing | `auto` selects a local model and can use configured cloud fallbacks |
| Adaptive policy | Hardware-aware routing, bounded prefix reuse, context shaping, and safe prewarm decisions |
| Client compatibility | OpenCode, Claude Code, Hermes, Cline/VS Code, and Lite CLI |
| macOS operations | launchd-managed services, safe restarts, and no duplicate daemons |
| Low-latency sessions | command-triggered prewarming before supported CLIs start |
| Usage controls | PostgreSQL-backed records with 90-day exact-row retention |
| Open-source workflow | templates, secret scans, shell validation, and CI |

## Architecture

```mermaid
flowchart LR
    C[OpenCode / Claude Code / Hermes / Cline / Lite CLI] -->|local API| L[LiteLLM]
    P[Adaptive policy layer] -->|route + context + prewarm decision| L
    L -->|ollama_chat| O[Ollama]
    O --> M[Local models]
    L -. optional fallback .-> R[OpenRouter]
    L -->|usage records| DB[(PostgreSQL)]
    D[launchd] --> L
    D --> O
    W[CLI wrappers] -. service checks + prewarm .-> L
```

By default, `auto` uses the selected local Ollama deployment. The optional
OpenRouter onboarding script enables LiteLLM's heuristic complexity router:
simple and medium requests stay local, while complex or reasoning requests
can use the configured local/cloud pool. Cloud credentials remain server-side.
See [docs/architecture.md](docs/architecture.md) and
[docs/openrouter.md](docs/openrouter.md). The adaptive policy layer is
described in [docs/adaptive.md](docs/adaptive.md); LiteLLM remains the only
source of token, cost, and usage observability.

## Model catalog

These are the public-friendly IDs exposed by the packaged configuration. The
live runtime may expose only the models that have been installed or enabled.

| Public model ID | Route | Availability |
|---|---|---|
| `auto` | LiteLLM automatic routing | Default; always present |
| `Qwen 2.5 Coder 3B` | Local Ollama | Default local deployment |
| `Amazon Ergo` | OpenRouter | Optional cloud onboarding |
| `DeepSeek V4.1 Flash 1017` | OpenRouter | Optional cloud onboarding |
| `Claude Haiku 5.5` | OpenRouter | Optional cloud onboarding |
| `Nemotron 3.5 Lightning (Free)` | OpenRouter | Optional cloud onboarding |
| `GPT-OSS 120B` | OpenRouter | Optional cloud onboarding |

Clients use these friendly IDs and never need raw Ollama tags or an
OpenRouter credential. See [docs/local-models.md](docs/local-models.md) for
generic local imports and [docs/openrouter.md](docs/openrouter.md) for cloud
setup. These names are replaceable examples, not a closed model catalog.

## Supported clients

| Client | Protocol | Guide |
|---|---|---|
| Cline in VS Code | OpenAI-compatible | [docs/cline.md](docs/cline.md) |
| OpenCode | OpenAI-compatible | [docs/opencode.md](docs/opencode.md) |
| Claude Code | Anthropic Messages | [docs/claude-code.md](docs/claude-code.md) |
| Hermes Agent | OpenAI-compatible | [docs/hermes.md](docs/hermes.md) |
| Lite CLI / Codex | LiteLLM CLI | [docs/lite-cli.md](docs/lite-cli.md) |

All supported clients call the local LiteLLM endpoint. The OpenCode catalog
uses one provider and mirrors the discoverable LiteLLM model IDs.

## Quick start

### Prerequisites

- macOS with a logged-in user session
- Homebrew and Python 3.11+
- `curl` and `launchctl`
- Ollama, or permission for the installer to install it
- PostgreSQL (the installer can install or reuse the Homebrew service)

### Install

```bash
git clone https://github.com/ayushgupta35/ollama-litellm-router.git
cd ollama-litellm-router
./scripts/install.sh
```

The installer creates an ignored `.runtime/` directory, renders LiteLLM
configuration, starts or reuses PostgreSQL and launchd agents, and can install
the `opencode`, `claude`, and `hermes` prewarm wrappers. It does not commit
credentials or download arbitrary model weights.

The adaptive policy/evaluation layer is enabled by default after installation
but can be disabled with `LITELLM_ADAPTIVE_ENABLED=0`. It never replaces
LiteLLM's usage or cost observability.

Choose a different local Ollama deployment during installation:

```bash
OLLAMA_MODEL=qwen2.5-coder:7b ./scripts/install.sh
```

### Verify

```bash
./.runtime/status.sh
./scripts/validate.sh
./scripts/check-secrets.sh
git diff --check
```

For a harmless authenticated completion, load the runtime key only into the
environment:

```bash
set -a
source .runtime/.env
set +a
curl -fsS http://127.0.0.1:4000/v1/chat/completions \
  -H "Authorization: Bearer $LITELLM_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"Reply with exactly: OK"}],"stream":false}'
```

Never paste credentials into tracked files, shell history, screenshots, or
issues.

## Configuration and runtime boundaries

- `config/config.example.yaml` is the safe LiteLLM template.
- `scripts/` contains installation, lifecycle, prewarm, import, and validation
  tools.
- `docs/` contains client, routing, retention, and operational guides.
- `docs/adaptive.md` documents the opt-in privacy controls and adaptive
  decision layer around LiteLLM.
- `.runtime/` is ignored generated state: environment files, virtualenv,
  rendered configuration, launchd plists, logs, backups, and transient data.
- Ollama model storage and PostgreSQL data remain outside Git.

To relocate generated state, set the same runtime directory for installation
and later wrapper invocations:

```bash
export LITELLM_RUNTIME_DIR="$HOME/.local/share/ollama-litellm-router"
./scripts/install.sh
```

The root `.env` is also ignored and can be used as a user-editable credential
file. The live launchd service reads the runtime `.env`.

## OpenRouter onboarding

OpenRouter is optional. Add a credential named `OpenRouter`, then run:

```bash
./scripts/configure-openrouter.sh enable
./.runtime/start-router.sh
```

The script fetches current official pricing, keeps the local route intact,
creates a rollback backup, and exposes friendly cloud aliases. Gemini
Hydrogen is intentionally not included because that name does not identify a
unique current OpenRouter model. See [docs/openrouter.md](docs/openrouter.md).

## Prewarm and operations

The wrappers reuse the launchd-managed LiteLLM and Ollama services, check
model residency, and send one minimal warm-up request only when needed before
starting the real client. The default bounded keep-alive is four hours; set
`LITELLM_PREWARM_KEEP_ALIVE` or `LITELLM_PREWARM_SKIP=1` when appropriate.
See [docs/prewarm.md](docs/prewarm.md).

## Bring your own models

Use the generic local import guidance in
[docs/local-models.md](docs/local-models.md) for any compatible Ollama or
Hugging Face model. The example `Qwen 2.5 Coder 3B` deployment is not a
product limitation: the decision layer reads the active runtime catalog, so
model names, sizes, and provider choices can change without changing the
client-facing `auto` contract.

LiteLLM records usage in PostgreSQL. Exact spend-log rows are retained for 90
days and cleaned daily; aggregate usage is retained separately. The default
listeners bind to loopback. Do not expose them to a network without adding
authentication, TLS, and an access-control boundary. See
[docs/retention.md](docs/retention.md).

## Lite CLI and keyless login

The optional official `litellm[cli]` package supports API-key access and
browser-based OAuth authorization-code + PKCE through `lite login --pkce`.
PKCE requires the proxy's supported login discovery flow; it does not copy an
OpenRouter key into a client. See [docs/lite-cli.md](docs/lite-cli.md).

## Security and privacy

Read [SECURITY.md](SECURITY.md) before reporting a vulnerability. Never commit
`.env`, `.runtime/`, logs, databases, virtual environments, model files,
launchd output, or API credentials. Provider credentials stay in LiteLLM, not
in client catalogs.

## Discoverability and canonical links

The canonical public repository is
<https://github.com/ayushgupta35/ollama-litellm-router>. Search engines may
take time to crawl a new or recently renamed public repository; no indexing
time is guaranteed. See [docs/discoverability.md](docs/discoverability.md) for
canonical links and release hygiene.

## Maintenance and contribution

Update the pinned LiteLLM version in `requirements.txt` and `dependencies.env`
together, then run the repository checks. See
[CONTRIBUTING.md](CONTRIBUTING.md) for the documentation, security, and
validation workflow.

To remove generated router state without uninstalling Homebrew, Ollama, or
PostgreSQL:

```bash
./scripts/uninstall.sh --yes
```

This repository is licensed under the
[Apache License 2.0](LICENSE), with copyright held by Ayush Gupta, 2026.
