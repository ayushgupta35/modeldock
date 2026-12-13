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
the master key.

Installed commands can run from any working directory. ModelDock first checks
explicit `--runtime-dir`/`--config` values, configured environment variables,
the active LiteLLM launchd plist, known managed runtime locations, and the
repository runtime marker before falling back to `~/.modeldock`. If multiple
valid configs are found at the same level, it refuses to guess and reports an
explicit `--config PATH` remediation. `MODELDOCK_REPO_ROOT` remains available
when the repository checkout is not discoverable.

External package-manager and service operations are not one database
transaction: if a dependency install or health check fails, setup reports the
failure and stops rather than pretending success. Existing runtime files are
preserved, and rerunning the command is the supported recovery path.

If Homebrew permissions, macOS approval, account sign-in, or another external
decision is required, setup stops with the underlying actionable error; it
does not bypass the approval or silently continue with a partial stack.

## Existing LiteLLM and key discovery

ModelDock is an adaptive integration layer, not an all-or-nothing replacement
distribution. It can reuse any combination of an existing LiteLLM proxy,
database, Ollama installation, launchd/service owner, and client configuration.
`modeldock setup --dry-run` reports each component independently and does not
write or rotate credentials.

For an existing LiteLLM deployment with a pre-minted key, pass the source
explicitly:

```bash
modeldock setup --dry-run --litellm-api-key-env EXISTING_LITELLM_KEY
modeldock setup --yes --litellm-api-key-file ~/.config/modeldock/litellm.key
```

The selector tells ModelDock how to authenticate; it does not copy the key
into tracked files or client configuration. `modeldock auth status` reports
the discovered source name/type, whether `/v1/models` accepts it, and whether
the source is ModelDock-managed or external. If no controlled key is
available, setup stops and asks for `--litellm-api-key-env`,
`--litellm-api-key-file`, or an explicit key-management decision. It never
guesses from a hash, scrapes a process response, or replaces an external key.

To persist a validated key for ModelDock-only use:

```bash
modeldock auth set --key-env EXISTING_LITELLM_KEY
modeldock auth status
```

The value is stored only in the protected runtime `.env` under
`MODELDOCK_LITELLM_API_KEY`; provider/client files continue to use environment
references. `auth replace`/`auth rotate` require `--yes`, create a backup, and
refuse external LiteLLM ownership. Replacing a ModelDock-managed master key
restarts its own launchd service and rolls back if authenticated validation
fails.

Common partial-installation examples:

```bash
# Keep an existing proxy/database; configure only client files.
modeldock setup --components opencode,hermes --yes

# Keep an existing Ollama service; add the missing ModelDock/LiteLLM pieces.
modeldock setup --skip-components ollama --dry-run
```

Combine full setup with a supported client integration only when desired:

```bash
modeldock setup --client all --yes
```

Client setup is separate from full-stack setup, so an existing healthy stack
does not need to be reinstalled just to update client configuration. The
`all` flow configures OpenCode and Hermes by atomic additive merges, reports
manual-only Claude Code and Cline instructions, and applies the LiteLLM
extension without replacing an existing LiteLLM installation or config.

## Additive client and LiteLLM configuration

Preview the exact JSON paths that would change:

```bash
modeldock config --all --dry-run
```

Apply the safe merge:

```bash
modeldock config --all
```

`config --all` does not require every component to be file-editable. It writes
safe OpenCode/Hermes changes, reports Claude Code and Cline as `MANUAL` with
their exact environment/UI steps, and reports a missing or conflicting
LiteLLM config as `BLOCKED` with a setup or `--config PATH` remediation rather
than raising a raw exception.

Individual commands are `modeldock config opencode`, `hermes`, `claude`,
`cline`, and `litellm`; the canonical namespace is
`modeldock client configure <client>`. OpenCode updates only its LiteLLM
provider/default. Hermes adds a named `custom:ModelDock` provider and selects
`auto`, while preserving existing YAML sections. LiteLLM adds only the
adaptive callback and `modeldock-auto` alias when a valid `auto` deployment
exists. Existing providers, model lists, routers, callbacks, database/logging
settings, credentials, skills, MCPs, and unknown fields remain in place.
Writes are atomic and retain a `.bak` backup; changed paths are reported and
secret values are never printed.

Claude Code and Cline are intentionally manual-only: Claude Code has no
supported persistent provider catalog, and Cline stores settings in VS Code
secret storage. The commands return actionable setup steps without editing
those stores or destroying existing skills, MCPs, tools, providers, or
credentials. See [hermes.md](hermes.md), [claude-code.md](claude-code.md),
and [cline.md](cline.md) for client-specific details.
