# ModelDock CLI

The package entry point is `modeldock`. Use `--json` before a command for
machine-readable output and `--runtime-dir` to isolate state:

```bash
modeldock --runtime-dir /path/to/runtime --json status
```

## Diagnostics

```text
modeldock doctor
modeldock status
```

`doctor` checks runtime files, Ollama, LiteLLM, and whether a master key is
configured. It never prints the key. `status` reports registered models, route
state, and service readiness.

## Onboarding

```text
modeldock setup --dry-run
modeldock setup [--yes] [--client all|opencode|hermes|claude|cline]
modeldock config --all [--dry-run]
modeldock config opencode|hermes [--dry-run] [--path <file>]
modeldock config claude|cline [--dry-run]
modeldock config litellm [--dry-run] [--path <file>]
modeldock client configure all|opencode|hermes|claude|cline|litellm
```

`setup --dry-run` is read-only. Without `--yes`, a real setup asks for
confirmation when attached to a terminal and refuses noninteractive changes.
The command reuses existing runtime state and delegates service installation
to the repository's existing installer. Client configuration is additive:
OpenCode and Hermes are written with atomic backups, existing unknown keys,
skills, MCPs, tools, providers, and credentials are preserved, and repeated
runs are idempotent. Claude Code is environment-only and Cline uses VS Code
secret storage, so those commands make no unsafe file edits and print manual
steps instead of claiming success.

`config litellm` is also additive. It registers the adaptive pre-call hook and
a namespaced `modeldock-auto` alias only when the existing `auto` deployment
is present. Existing LiteLLM model lists, routers, callbacks, database,
logging, credentials, and observability settings are never replaced. A
missing or conflicting required shape fails clearly; use `--dry-run` first.

## Models

```text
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

## Routes and evaluation

```text
modeldock route status
modeldock route add <name>
modeldock route remove <name>
modeldock route use <name>
modeldock eval <name>
modeldock prewarm [<name>]
```

`route add` runs a harmless completion before promotion unless `--skip-test`
is supplied. Route state is atomic JSON under the runtime directory. The
stable client-facing `auto` alias is never removed. `eval` reports measured
request latency and response availability; it does not duplicate LiteLLM
usage or spend accounting.

## Cache

```text
modeldock cache clear
```

This clears ModelDock cache metadata only. It does not clear Ollama weights,
LiteLLM databases, or the adaptive hook's process-local prefix cache.
