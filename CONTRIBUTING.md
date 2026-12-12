# Contributing

Thanks for helping improve this project. Contributions should preserve the
repository's two primary goals: a reproducible macOS installation and a safe,
local-first LiteLLM/Ollama workflow.

## Before you start

- Read [README.md](README.md) and the relevant guide in `docs/`.
- Do not use a real API key, database dump, log, model file, or personal
  machine path in a commit.
- Keep runtime state in the ignored `.runtime/` directory or another ignored
  location.
- Do not change GitHub repository visibility or add a license as part of a
  code change unless the maintainers explicitly request it.

## Development workflow

```bash
git clone https://github.com/ayushgupta35/modeldock.git
cd modeldock
./scripts/validate.sh
./scripts/check-secrets.sh
git diff --check
```

The repository checks are intentionally runnable without starting services or
downloading model weights. If you test the live router, keep generated files,
credentials, logs, and databases outside tracked paths.

## Making changes

- Update templates and documentation together when behavior changes.
- Keep `auto` as the stable client-facing model unless a change explicitly
  revises the public contract.
- Keep provider credentials server-side; never add an upstream API key to a
  client config or shell script.
- Prefer existing helpers and reversible runtime scripts over one-off commands.
- Document platform or client limitations precisely rather than promising
  unsupported catalog behavior.
- Add focused validation for new scripts, config invariants, or security
  boundaries.

Use shellcheck or the repository's available shell tooling when changing
shell scripts. Keep shell commands non-interactive and safe to rerun.

## Pull requests

Describe:

1. the user-visible or operational behavior that changed;
2. the files and runtime boundaries affected;
3. validation commands and their results;
4. any compatibility, latency, memory, or provider-cost trade-off.

Do not include secrets in screenshots, logs, stack traces, or PR descriptions.
Small documentation improvements are welcome, especially when they clarify
installation, rollback, security, or client compatibility.

## Public release checklist

Before making a fork or repository public:

- confirm the selected open-source license is present and referenced;
- confirm `.env`, `.runtime/`, logs, databases, virtual environments, and model
  files are ignored and untracked;
- run `scripts/validate.sh`, `scripts/check-secrets.sh`, and `git diff --check`;
- search the final diff for credentials, bearer tokens, private URLs, and
  machine-specific paths;
- review cloud routing and data-retention defaults for the intended audience.

## License

Contributions to this repository are distributed under the
[Apache License 2.0](LICENSE), subject to its terms.
