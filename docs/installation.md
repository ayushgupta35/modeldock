# Installation and first-run onboarding

ModelDock is currently distributed from this repository as a Python package.
The supported paths are a fresh virtual environment with `pip install -e .`,
or the managed installer in `scripts/install.sh`:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
modeldock --help
```

There is no published Homebrew formula or tap yet. Do not use
`brew install modeldock` until a real formula exists. The planned future
experience is:

```bash
brew tap <owner>/modeldock
brew install modeldock
```

## Full-stack setup

Run the plan first:

```bash
modeldock setup --dry-run
```

The plan detects macOS, Python, Homebrew, Ollama, PostgreSQL, launchd, the
repository installer, and the selected runtime directory. It reports what will
be reused or created without installing packages, starting services, writing
secrets, or editing client files.

To apply the plan interactively:

```bash
modeldock setup
```

For automation, explicitly approve the changes:

```bash
modeldock setup --yes
```

Setup delegates stack lifecycle work to the existing idempotent installer. It
reuses an existing runtime `.env` and LiteLLM config, creates missing runtime
directories and launchd templates, installs only missing dependencies, starts
or reuses PostgreSQL/Ollama/LiteLLM, and runs health checks. It never prints
the master key. Use `MODELDOCK_REPO_ROOT` when invoking the installed package
from outside the checkout.

External package-manager and service operations are not one database
transaction: if a dependency install or health check fails, setup reports the
failure and stops rather than pretending success. Existing runtime files are
preserved, and rerunning the command is the supported recovery path.

If Homebrew permissions, macOS approval, account sign-in, or another external
decision is required, setup stops with the underlying actionable error; it
does not bypass the approval or silently continue with a partial stack.

Combine full setup with the supported client integration only when desired:

```bash
modeldock setup --client opencode --yes
```

Client setup is separate from full-stack setup, so an existing healthy stack
does not need to be reinstalled just to update OpenCode.

## OpenCode configuration

Preview the exact JSON paths that would change:

```bash
modeldock config opencode --dry-run
```

Apply the safe merge:

```bash
modeldock config opencode
```

The canonical equivalent is
`modeldock client configure opencode`. Both commands update only the
OpenCode LiteLLM provider, `litellm/auto` default model, gateway URL, and
`LITELLM_MASTER_KEY` environment reference. Existing unrelated keys,
providers, and model entries are preserved. Writes are atomic and retain a
`.bak` backup when replacing an existing file. The command validates the
resulting JSON and reports changed paths without printing secret values.

OpenCode is the only client onboarding command currently implemented. Cline,
Claude Code, and Hermes already have operational documentation and wrappers,
but no fake configuration commands are exposed until their config formats can
be edited and validated without damaging user settings.
