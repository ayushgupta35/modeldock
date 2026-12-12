# Testing

ModelDock separates deterministic repository checks from service-dependent
checks.

## Offline checks

These require Python 3.11 and package dependencies but no Ollama, LiteLLM,
PostgreSQL, credentials, or model weights:

```bash
./scripts/validate.sh
./scripts/check-secrets.sh
PYTHONPATH=src:scripts python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 -m py_compile src/modeldock/*.py scripts/*.py
git diff --check
```

The unit suite covers source parsing, atomic registry and route state,
LiteLLM config edits, CLI help/error handling, mocked provider flows, adaptive
routing, prefix invalidation, context compaction, and prewarm decisions.

## Package smoke test

```bash
tmp="$(mktemp -d)"
python3 -m venv "$tmp/venv"
"$tmp/venv/bin/python" -m pip install --upgrade pip
"$tmp/venv/bin/python" -m pip install .
"$tmp/venv/bin/modeldock" --help
"$tmp/venv/bin/modeldock" --runtime-dir "$tmp/runtime" cache clear
rm -rf "$tmp"
```

## Live matrix

Install the package and start the managed local services, then run:

```bash
./scripts/test-cli-live.sh
```

The matrix tests every command's help path, diagnostics, model discovery,
route state, cache clearing, one harmless `auto` completion, evaluation,
prewarming, expected failures for a missing model and an unspecified
Hugging Face file, plus route add/use/remove and idempotent model removal in
an isolated temporary runtime fixture. It uses the current runtime but does
not delete models or modify tracked files. Cold-load benchmarks are
intentionally not part of the matrix because they require an explicit model
unload and can disrupt active work.
