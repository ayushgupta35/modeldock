# Lite CLI and PKCE login

The official LiteLLM `lite` client is optional. It can route Codex, OpenCode,
and Claude Code through this local proxy without changing the existing
wrappers or client configuration.

## Isolated installation

Install the CLI in a user-local virtual environment so it cannot change the
proxy's `.runtime/.venv`:

```bash
CLI_DIR="$HOME/.local/share/litellm-cli"
python3 -m venv "$CLI_DIR"
"$CLI_DIR/bin/python" -m pip install --upgrade "litellm[cli]==1.111.1"
ln -sfn "$CLI_DIR/bin/lite" "$HOME/.local/bin/lite"
```

The pinned version matches the proxy package recorded in
[`dependencies.env`](../dependencies.env). `~/.local/bin` must precede other
local command directories in a login shell:

```bash
zsh -lic 'type -a lite'
```

The CLI package includes `keyring`, which lets macOS store the secret half of a
PKCE login in Keychain.

## Key-based access

The existing runtime master key remains valid for scripts and direct API
clients. Keep it in the environment rather than in command arguments:

```bash
set -a
source "$HOME/modeldock/.runtime/.env"
set +a
export LITELLM_PROXY_URL=http://127.0.0.1:4000
export LITELLM_PROXY_API_KEY="$LITELLM_MASTER_KEY"
lite models list
```

Do not put the key in shell history, a config file, or a process argument.

## Browser PKCE login

The current local proxy serves `/.well-known/litellm-cli-auth`, so the
browser-based flow can be used without enabling `EXPERIMENTAL_UI_LOGIN` or
changing the launchd service:

```bash
export LITELLM_PROXY_URL=http://127.0.0.1:4000
lite login --pkce
```

Approve the login in the browser. After success:

```bash
unset LITELLM_PROXY_API_KEY LITELLM_MASTER_KEY
lite whoami
lite models list
lite opencode run -m litellm/auto 'Reply with exactly: OK'
```

The access and refresh credentials are stored in macOS Keychain. The
owner-only `~/.litellm/token.json` file contains login metadata and endpoint
information, not the refresh token. `lite whoami` shows the token lifetime;
the CLI renews a PKCE credential on use. `lite logout` clears the local
credential and revokes the refresh token at the proxy.

This flow still uses the proxy's configured user/team policy and model access.
It does not create a new LiteLLM virtual key, change the public `auto` route,
or expose the OpenRouter credential to a client. If the browser login page is
not configured on another deployment, configure that deployment's supported
identity provider before attempting PKCE; do not emulate SSO with the master
key.

## Claude Code and other agents

`lite claude --config-claude` can configure Claude Code with a renewing
`apiKeyHelper`. `lite codex` and `lite opencode` export the proxy endpoint and
the authenticated token for the child process. These commands are convenience
launchers; the existing `opencode`, `claude`, and `hermes` wrappers remain the
recommended path when command-triggered Ollama prewarming is required.

