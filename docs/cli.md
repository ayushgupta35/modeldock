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
modeldock setup [--yes] [--client opencode]
modeldock config opencode [--dry-run] [--path <file>]
modeldock client configure opencode [--dry-run] [--path <file>]
```

`setup --dry-run` is read-only. Without `--yes`, a real setup asks for
confirmation when attached to a terminal and refuses noninteractive changes.
The command reuses existing runtime state and delegates service installation
to the repository's existing installer. `config opencode` is client-only and
does not start services.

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
