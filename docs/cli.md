# ModelDock CLI

The package entry point is `modeldock`. Use `--json` before or after a command
for machine-readable output and `--runtime-dir` to isolate state:

```bash
modeldock --runtime-dir /path/to/runtime --json status
```

Human output uses aligned tables and readable status markers when attached to a
color-capable terminal. Piped output is plain text. Set `NO_COLOR=1` or pass
`--no-color` to force plain output. JSON output never contains ANSI decoration.
The common single-dash compatibility forms `-local`, `-all`, `-cloud`, `-json`,
and `-no-color` are accepted; canonical documentation uses double dashes.
Unknown options produce a concise suggestion instead of a Python traceback.

## Runtime and config discovery

When `--runtime-dir` or `--config PATH` is not supplied, ModelDock resolves an
existing installation in this order:

1. `MODELDOCK_CONFIG` or `LITELLM_CONFIG`
2. `MODELDOCK_RUNTIME_DIR` or `LITELLM_RUNTIME_DIR`
3. the active LiteLLM launchd service and its plist
4. known managed locations such as `~/litellm-ollama-stack/.runtime`
5. a repository `.runtime` discovered from the current directory or
   `MODELDOCK_REPO_ROOT`
6. a new, unused `~/.modeldock` state directory

The resolver never creates a replacement LiteLLM config because the current
working directory changed. If two valid configs exist at the same discovery
level, the command stops with both paths and tells you to choose one with
`--config PATH`. The explicit option can appear before or after the command:

```text
modeldock --config ~/.config/litellm/config.yaml config --all
modeldock config --all --config ~/.config/litellm/config.yaml
```

`config --all` is additive and reports each component as `ADDED`, `REUSED`,
`MANUAL`, or `BLOCKED`. Missing LiteLLM config does not prevent safe OpenCode
or Hermes merges; the summary explains the missing path and suggests
`modeldock setup --dry-run` or an explicit `--config PATH`. Claude Code is
configured through its supported settings/helper path, while Cline reports the
remaining SecretStorage step with exact setup instructions.

## Diagnostics

```text
modeldock doctor
modeldock status
modeldock auth status
```

`doctor` checks runtime files, Ollama, LiteLLM, and whether an authenticated
key source is configured. It never prints the key. `status` reports registered
models, route state, and service readiness. `auth status` checks the
unauthenticated liveliness endpoint separately from authenticated
`/v1/models` access and reports only the source name, key type, ownership
(`managed`, `external`, or `unconfigured`), and model count.

ModelDock discovers keys only from controlled local sources, in this order:
an explicit selector, an explicit key file, known process environment names
(`MODELDOCK_LITELLM_API_KEY`, `LITELLM_API_KEY`, `LITELLM_PROXY_API_KEY`,
`LITELLM_MASTER_KEY`), the selected runtime `.env`, configured env files,
launchd `EnvironmentVariables`, and documented LiteLLM config references. A
scoped LiteLLM API key is preferred over a master key. If no key is found,
authenticated commands stop with a remediation; ModelDock cannot derive a key
from a hash or process response and never rotates an external secret.

Use an explicit source without exposing the value:

```text
modeldock --api-key-env EXISTING_LITELLM_KEY models --all
modeldock models --all --api-key-file ~/.config/modeldock/litellm.key
```

For a pre-minted key that should be available to this ModelDock runtime,
validate it before storing it in the protected runtime `.env`:

```text
modeldock auth set --key-env EXISTING_LITELLM_KEY
modeldock auth set --key-file ~/.config/modeldock/litellm.key
```

The default storage variable is `MODELDOCK_LITELLM_API_KEY`; it is not copied
into client configs or tracked files. Replacing a managed runtime key is
explicit and backed up:

```text
modeldock auth replace --key-env NEW_KEY --yes
modeldock auth replace --target-env LITELLM_MASTER_KEY --key-file /secure/new.key --yes
```

The master-key form restarts only a ModelDock-owned launchd service and rolls
back on validation failure. External LiteLLM configurations are refused by
default; use the external service's own documented key-management workflow.

## Onboarding

```text
modeldock setup --dry-run
modeldock setup [--yes] [--client all|opencode|hermes|claude|cline]
modeldock setup [--components opencode,hermes] [--skip-components ollama]
modeldock config --all [--dry-run]
modeldock config opencode|hermes [--dry-run] [--path <file>]
modeldock config claude|cline [--dry-run]
modeldock config litellm [--dry-run] [--path <file>]
modeldock client configure all|opencode|hermes|claude|cline|litellm
```

`setup --dry-run` is read-only. Without `--yes`, a real setup asks for
confirmation when attached to a terminal and refuses noninteractive changes.
The plan classifies Python/ModelDock, Ollama, LiteLLM package/proxy/config/key,
database, launchd ownership, and each client independently as `reuse`,
`configure`, `install`, `blocked`, or `manual-only`. This supports partial
installations: an existing proxy/database can be reused while only missing
components are selected for addition. `--components` (also `--only`) and
`--skip-components` limit the approved actions.

Without a component restriction, setup reuses existing runtime state and
delegates service installation to the repository's existing installer. Client configuration is additive:
OpenCode and Hermes are written with atomic backups, existing unknown keys,
skills, MCPs, tools, providers, and credentials are preserved, and repeated
runs are idempotent. Claude Code receives an additive supported settings/env
configuration with a runtime key helper. Cline receives a non-secret handoff;
its API key still requires one-time entry in VS Code SecretStorage.

`config litellm` is also additive. It registers the adaptive pre-call hook
directly against the existing `auto` deployment (without duplicating `auto`
into a second alias). Existing LiteLLM model lists, routers, callbacks, database,
logging, credentials, and observability settings are never replaced. A
missing or conflicting required shape fails clearly; use `--dry-run` first.

## Models

```text
modeldock models --all [--json]
modeldock models --local [--json]
modeldock models --cloud [--json]
modeldock model list
modeldock model add ollama:<tag>
modeldock model add hf:<owner/repo> --file <explicit-file>
modeldock model test <name>
modeldock model remove <name>
```

Ollama additions are idempotent and pull only the requested tag. Hugging Face
additions require an explicit file and store the artifact under ignored
runtime state. The command records a checksum and refuses insufficient disk
headroom. Non-GGUF or non-Ollama-compatible artifacts remain an explicit
import step rather than being silently converted. Removal unregisters first;
`--delete-local` is an explicit destructive opt-in.

`models --all` authenticates with a discovered LiteLLM API key (preferring a
scoped key over the master key), fetches `/v1/models`, and merges those entries
with installed Ollama tags. `--local`
only reads Ollama/runtime state; `--cloud` includes only entries whose
provider metadata is confidently recognized as cloud-backed. Unknown or
gateway-only metadata is shown as `source=unknown` rather than guessed.
`model list` remains the backward-compatible registry/service view.

## Catalog synchronization

```text
modeldock catalog sync --dry-run
modeldock catalog sync --client opencode --json
modeldock catalog sync --client all \
  --opencode-path ~/.config/opencode/opencode.json \
  --hermes-path ~/.hermes/config.yaml
```

Catalog sync authenticates with a discovered LiteLLM API key and uses
`/v1/models` as the source of model IDs. It adds only missing entries to the
file-based OpenCode and Hermes catalogs, creates a backup before a real write,
preserves unknown keys/providers/skills/MCPs/tools, keeps the existing `auto`
default, and reports changed paths. Repeated syncs are idempotent. A
non-object entry or conflicting required provider shape fails instead of being
overwritten. `--dry-run` performs discovery and validation but writes nothing.

Claude Code and Cline are included in `--client all` with explicit results:
Claude Code is configured through its supported settings/helper path, while
Cline reports the remaining SecretStorage action. Sync does not scrape or
rewrite Cline's secret store.
The LiteLLM key authenticates catalog discovery; it is not copied into client
files and is never printed.

## Routes and evaluation

```text
modeldock route status
modeldock route add <name>
modeldock route remove <name>
modeldock route use <name>
modeldock eval <name> [--samples N] [--warm-samples N]
modeldock eval <name> --cold-samples N --warm-samples N \
  --ollama-model <exact-local-tag>
modeldock prewarm [<name>]
```

`route add` runs a harmless completion before promotion unless `--skip-test`
is supplied. Route state is atomic JSON under the runtime directory. The
stable client-facing `auto` alias is never removed. `eval` reports measured
request latency and response availability; it does not duplicate LiteLLM
usage or spend accounting. `--samples` controls warm samples, while
`--cold-samples` unloads only the explicitly named `--ollama-model` before each
cold request and `--warm-samples` controls the follow-up warm sample count.
The benchmark records mean, median, p95, min, max, and range where samples are
available. It refuses a cold run without an exact Ollama tag and leaves
prewarm-impact measurement separate so a benchmark does not add an extra model
load implicitly.

## Cache

```text
modeldock cache clear
```

This clears ModelDock cache metadata only. It does not clear Ollama weights,
LiteLLM databases, or the adaptive hook's process-local prefix cache.
